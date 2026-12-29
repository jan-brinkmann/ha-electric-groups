"""Reconstruct an energy sensor's Recorder history after it recovers."""

from datetime import UTC, timedelta
from math import floor, isfinite

from homeassistant.components.recorder.core import Recorder
from homeassistant.components.recorder.db_schema import (
    States,
    Statistics,
    StatisticsRuns,
    StatisticsShortTerm,
)
from homeassistant.components.recorder.statistics import (
    get_short_term_statistics_run_cache,
)
from homeassistant.const import (
    ATTR_UNIT_OF_MEASUREMENT,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
    UnitOfEnergy,
)
from homeassistant.util import dt as dt_util
from homeassistant.util.json import json_loads_object
from homeassistant.util.unit_conversion import EnergyConverter
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from .energy import EnergyGap, EnergyPoint
from .statistics import copy_energy_states, energy_statistics_metadata

_KWH = UnitOfEnergy.KILO_WATT_HOUR
_MISSING_STATES = ("", STATE_UNAVAILABLE, STATE_UNKNOWN)
_FIVE_MINUTES = int(StatisticsShortTerm.duration.total_seconds())
_HOUR = int(Statistics.duration.total_seconds())


def _retention_start(recorder: Recorder) -> float:
    """Return the lower time bound for the Recorder state history."""
    return (dt_util.utcnow() - timedelta(days=recorder.keep_days)).timestamp()


def _interpolate(gap: EnergyGap, timestamp: float) -> float:
    """Return the kWh reading at a timestamp between the saved endpoints."""
    start, end = gap["start"], gap["end"]
    fraction = (timestamp - start["timestamp"]) / (
        end["timestamp"] - start["timestamp"]
    )
    return start["value"] + (end["value"] - start["value"]) * fraction


def _interval_ends(after: float, through: float, seconds: int) -> range:
    """Return UTC interval ends strictly after the start and through the end."""
    first = (floor(after / seconds) + 1) * seconds
    return range(first, floor(through) + 1, seconds)


def _read_point(row: States) -> tuple[EnergyPoint, str] | None:
    """Read a finite kWh value and the original unit from a recorded state."""
    if (
        row.state is None
        or row.last_updated_ts is None
        or row.state_attributes is None
        or (shared_attrs := row.state_attributes.shared_attrs) is None
    ):
        return None
    unit = json_loads_object(shared_attrs).get(ATTR_UNIT_OF_MEASUREMENT)
    if not isinstance(unit, str) or unit not in EnergyConverter.VALID_UNITS:
        return None
    try:
        value = EnergyConverter.convert(float(row.state), unit, _KWH)
    except ValueError:
        return None
    if not isfinite(value):
        return None
    return EnergyPoint(timestamp=row.last_updated_ts, value=value), unit


def _find_recovery(
    session: Session, metadata_id: int, gap: EnergyGap
) -> tuple[States, EnergyPoint, str] | None:
    """Find the first recorded live reading, even if Storage missed its recovery."""
    for row in session.scalars(
        select(States)
        .where(
            States.metadata_id == metadata_id,
            States.last_updated_ts > gap["start"]["timestamp"],
            States.last_updated_ts <= gap["end"]["timestamp"],
            States.origin_idx.is_not(None),
            States.state.not_in(_MISSING_STATES),
        )
        .order_by(States.last_updated_ts, States.state_id)
    ):
        if (reading := _read_point(row)) is not None:
            point, unit = reading
            return row, point, unit
    return None


def _recorded_gaps(
    session: Session, metadata_id: int, retention: float
) -> list[EnergyGap]:
    """Find retained unavailable spans bounded by actual group readings."""
    anchors: list[tuple[int, float, int]] = []
    previous_id: int | None = None
    outage_start: float | None = None
    states = session.execute(
        select(States.state_id, States.last_updated_ts, States.state)
        .where(
            States.metadata_id == metadata_id,
            States.last_updated_ts >= retention,
            States.origin_idx.is_not(None),
        )
        .order_by(States.last_updated_ts, States.state_id)
    ).yield_per(1000)
    for state_id, timestamp, state in states:
        if state is None or state == "":
            previous_id = outage_start = None
        elif state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            if previous_id is not None and outage_start is None:
                outage_start = timestamp
        else:
            if previous_id is not None and outage_start is not None:
                if timestamp > outage_start:
                    anchors.append((previous_id, outage_start, state_id))
                outage_start = None
            previous_id = state_id

    gaps = []
    for previous_id, outage_start, recovered_id in anchors:
        previous = session.get(States, previous_id)
        recovered = session.get(States, recovered_id)
        assert previous is not None and recovered is not None
        before, after = _read_point(previous), _read_point(recovered)
        if before is not None and after is not None:
            gaps.append(
                EnergyGap(
                    start=EnergyPoint(timestamp=outage_start, value=before[0]["value"]),
                    end=after[0],
                )
            )
    return gaps


def find_recorded_energy_gaps(recorder: Recorder, entity_id: str) -> list[EnergyGap]:
    """Find closed outages already stored in the Recorder's retained history."""
    with recorder.get_session() as session:
        metadata_id = recorder.states_meta_manager.get(entity_id, session, True)
        if metadata_id is None:
            return []
        return _recorded_gaps(session, metadata_id, _retention_start(recorder))


def _write_states(
    session: Session,
    recovered: States,
    gap: EnergyGap,
    unit: str,
    retention_start: float,
) -> None:
    """Replace unavailable history and reuse synthetic readings on a retry."""
    start = max(gap["start"]["timestamp"], retention_start)
    end = gap["end"]["timestamp"]
    if start >= end:
        return

    # Recorder uses the last state strictly before each interval end.
    # Give it the interpolated reading for that boundary inside the interval.
    samples = {
        max(start, boundary - 0.000001): boundary
        for boundary in _interval_ends(start, end, _FIVE_MINUTES)
    }
    if not samples:
        samples[(start + end) / 2] = (start + end) / 2
    samples.setdefault(start, start)
    for row in session.scalars(
        select(States).where(
            States.metadata_id == recovered.metadata_id,
            States.last_updated_ts >= start,
            States.last_updated_ts < end,
            or_(
                States.origin_idx.is_(None),
                States.state.is_(None),
                States.state.in_(_MISSING_STATES),
            ),
        )
    ):
        timestamp = row.last_updated_ts
        assert timestamp is not None
        sample_time = samples.pop(timestamp, timestamp)
        value = _interpolate(gap, sample_time)
        row.state = str(EnergyConverter.convert(value, _KWH, unit))
        row.attributes_id = recovered.attributes_id
        # A synthetic reading has no event origin, including when it replaces
        # an unavailable state. Recovery searches only consider live readings.
        row.origin_idx = None
        row.last_changed_ts = row.last_reported_ts = None

    session.add_all(
        States(
            metadata_id=recovered.metadata_id,
            attributes_id=recovered.attributes_id,
            state=str(
                EnergyConverter.convert(_interpolate(gap, sample_time), _KWH, unit)
            ),
            last_updated_ts=timestamp,
        )
        for timestamp, sample_time in samples.items()
    )


def _latest_statistic(
    session: Session,
    table: type[Statistics] | type[StatisticsShortTerm],
    metadata_id: int,
) -> Statistics | StatisticsShortTerm | None:
    """Read the latest entry by interval, independent of insertion order."""
    return session.scalar(
        select(table)
        .where(table.metadata_id == metadata_id)
        .order_by(table.start_ts.desc())
        .limit(1)
    )


def _write_statistics(
    recorder: Recorder,
    session: Session,
    entity_id: str,
    gap: EnergyGap,
    retention: float,
) -> tuple[int, int] | None:
    """Upsert completed intervals and return the new short-term cache entry."""
    last_run = session.scalar(select(func.max(StatisticsRuns.start)))
    # Recorder can only catch up with hourly intervals inside its retention
    # window. Include older hours even when no statistics run reached them.
    compiled_until = retention
    if last_run is not None:
        compiled_until = max(
            compiled_until, last_run.replace(tzinfo=UTC).timestamp() + _FIVE_MINUTES
        )
    end = min(gap["end"]["timestamp"], compiled_until)
    start = gap["start"]["timestamp"]
    short_ends = _interval_ends(max(start, retention), end, _FIVE_MINUTES)
    hour_ends = _interval_ends(start, end, _HOUR)
    if not short_ends and not hour_ends:
        return None

    manager = recorder.statistics_meta_manager
    metadata = manager.get_many(session, statistic_ids={entity_id})
    if entity_id in metadata:
        metadata_id, meta = metadata[entity_id]
        unit = meta["unit_of_measurement"]
        if (
            unit is None
            or unit not in EnergyConverter.VALID_UNITS
            or not meta["has_sum"]
        ):
            return None
    else:
        _, metadata_id = manager.update_or_add(
            session, energy_statistics_metadata(entity_id), metadata
        )
        unit = _KWH

    recent = _latest_statistic(session, StatisticsShortTerm, metadata_id)
    baseline = recent or _latest_statistic(session, Statistics, metadata_id)
    # The group uses TOTAL and has no last_reset. Recorder's sum therefore
    # differs from its state by a constant determined at the first recording.
    offset = 0.0
    if baseline is not None and baseline.sum is not None and baseline.state is not None:
        offset = baseline.sum - baseline.state
    for table, ends in ((StatisticsShortTerm, short_ends), (Statistics, hour_ends)):
        if ends:
            _upsert_intervals(session, table, metadata_id, ends, gap, unit, offset)

    if short_ends:
        session.flush()
        recent = _latest_statistic(session, StatisticsShortTerm, metadata_id)
        if recent is not None:
            return metadata_id, recent.id
    return None


def _upsert_intervals(
    session: Session,
    table: type[Statistics] | type[StatisticsShortTerm],
    metadata_id: int,
    ends: range,
    gap: EnergyGap,
    unit: str,
    offset: float,
) -> None:
    """Set each affected row to the interpolated reading at the interval end."""
    existing = {
        row.start_ts: row
        for row in session.scalars(
            select(table).where(
                table.metadata_id == metadata_id,
                table.start_ts.between(ends[0] - ends.step, ends[-1] - ends.step),
            )
        )
    }
    for end in ends:
        start = end - ends.step
        value = EnergyConverter.convert(_interpolate(gap, end), _KWH, unit)
        total = value + offset
        if (row := existing.get(start)) is not None:
            row.state, row.sum = value, total
        else:
            session.add(
                table.from_stats_ts(
                    metadata_id, {"start_ts": start, "state": value, "sum": total}
                )
            )


def fill_energy_gap(
    recorder: Recorder,
    entity_id: str,
    gap: EnergyGap,
    *,
    display_entity_id: str | None = None,
) -> None:
    """Commit a group's interpolated readings and its display in one transaction."""
    retention = _retention_start(recorder)
    cache_entries: list[tuple[int, int]] = []
    with recorder.get_session() as session, session.begin():
        metadata_id = recorder.states_meta_manager.get(entity_id, session, True)
        if metadata_id is not None and (
            recovery := _find_recovery(session, metadata_id, gap)
        ):
            recovered, end, unit = recovery
            gap = EnergyGap(start=gap["start"], end=end)
            _write_states(session, recovered, gap, unit, retention)
            if (
                display_entity_id is not None
                and (
                    display_id := recorder.states_meta_manager.get(
                        display_entity_id, session, True
                    )
                )
                is not None
            ):
                session.flush()
                copy_energy_states(
                    session,
                    metadata_id,
                    display_id,
                    interval=(
                        max(gap["start"]["timestamp"], retention),
                        end["timestamp"],
                    ),
                )

        # The saved endpoints still suffice for statistics after a purge.
        for target in (entity_id, display_entity_id):
            if (
                target is not None
                and (
                    cache_entry := _write_statistics(
                        recorder, session, target, gap, retention
                    )
                )
                is not None
            ):
                cache_entries.append(cache_entry)

    for cache_entry in cache_entries:
        get_short_term_statistics_run_cache(
            recorder.hass
        ).set_latest_id_for_metadata_id(*cache_entry)
