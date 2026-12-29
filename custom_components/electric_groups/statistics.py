"""Read and write group and meter histories in Home Assistant Recorder."""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from functools import partial
from itertools import product
from math import ceil, floor, fsum, isclose, isfinite
from typing import Literal

from homeassistant.components.recorder import is_entity_recorded
from homeassistant.components.recorder.core import Recorder
from homeassistant.components.recorder.db_schema import (
    StateAttributes,
    States,
    StatesMeta,
    Statistics,
    StatisticsBase,
    StatisticsMeta,
    StatisticsRuns,
    StatisticsShortTerm,
)
from homeassistant.components.recorder.history import (
    get_full_significant_states_with_session,
)
from homeassistant.components.recorder.models import (
    StatisticData,
    StatisticMeanType,
    StatisticMetaData,
)
from homeassistant.components.recorder.statistics import (
    StatisticsRow,
    get_last_short_term_statistics,
    get_last_statistics,
    get_metadata,
    get_short_term_statistics_run_cache,
    statistics_during_period,
)
from homeassistant.components.recorder.tasks import RecorderTask
from homeassistant.components.sensor import (
    ATTR_STATE_CLASS,
    SensorDeviceClass,
    SensorStateClass,
)
from homeassistant.const import (
    ATTR_DEVICE_CLASS,
    ATTR_UNIT_OF_MEASUREMENT,
    STATE_UNAVAILABLE,
    UnitOfEnergy,
)
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.json import json_bytes
from homeassistant.helpers.recorder import session_scope
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import EnergyConverter
from sqlalchemy import delete, desc, func, literal, or_, select, union_all, update
from sqlalchemy.orm import Session
from sqlalchemy.sql import Select

from .const import MEASUREMENTS
from .energy import EnergyState, MeterCheckpoint, energy_deviation
from .sources import Reading, SourceWeights, read_measurement

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_UNIT = UnitOfEnergy.KILO_WATT_HOUR
_FIVE_MINUTES = 300
_HOUR = 3600
_SAMPLE_OFFSET = 0.000002


@dataclass
class HistorySeries:
    """Statistics and retained state samples for one group entity."""

    hourly: list[StatisticData] = field(default_factory=list)
    short_term: list[StatisticData] = field(default_factory=list)
    samples: list[tuple[float, float | None]] = field(default_factory=list)


@dataclass
class HistoryTarget:
    """One output series and its write policy in the shared Recorder transaction."""

    metadata: StatisticMetaData
    state_class: SensorStateClass
    series: HistorySeries
    replace: bool
    source_ids: frozenset[str]


@dataclass
class History:
    """Reconstructed output series, live checkpoint, and read-only input IDs."""

    energy: HistorySeries = field(default_factory=HistorySeries)
    deviation: HistorySeries = field(default_factory=HistorySeries)
    continuation: bool = False
    source_ids: frozenset[str] = frozenset()
    state: EnergyState = field(
        default_factory=lambda: EnergyState(
            total=0.0, meters={}, history_imported=False
        )
    )


@dataclass(frozen=True)
class RecordedReading:
    """A Recorder consumption sum with an optional live meter checkpoint."""

    reading: Reading | None
    total: float


def combine_statistics(
    hourly: dict[str, list[StatisticsRow]],
    short_term: dict[str, list[StatisticsRow]],
    weights: SourceWeights,
    *,
    state_since: float | None = None,
    historical_refs: frozenset[str] = frozenset(),
) -> History:
    """Combine sums and compare contemporaneous meter readings at interval ends.

    Energy carries forward the last known consumption sum. Deviation requires a
    valid reading for every configured source in the interval being compared.
    Historical statistics contribute only their sums, even without meter states.
    """
    result = History(continuation=bool(historical_refs))
    events: dict[float, dict[str, RecordedReading]] = {}
    latest: dict[str, RecordedReading] = {}
    deviation_samples = result.deviation.samples
    next_sample_end = None
    for rows, duration, energy_rows, deviation_rows in (
        (hourly, _HOUR, result.energy.hourly, result.deviation.hourly),
        (
            short_term,
            _FIVE_MINUTES,
            result.energy.short_term,
            result.deviation.short_term,
        ),
    ):
        interval_readings: dict[float, dict[str, RecordedReading]] = {}
        for ref, records in rows.items():
            for row in records:
                value, total = row.get("state"), row.get("sum")
                if total is None or not isfinite(total):
                    continue
                reading = None
                if ref not in historical_refs and value is not None and isfinite(value):
                    reading = Reading(value, row.get("last_reset"))
                if reading is None and not historical_refs:
                    continue
                end = row["start"] + duration
                interval_readings.setdefault(end, {})[ref] = RecordedReading(
                    reading, total
                )

        # Energy uses the five-minute reading in place of its hourly counterpart.
        # Keep each interval's readings separately for the deviation comparison.
        for end, readings in interval_readings.items():
            events[end] = events[end] | readings if end in events else readings
        latest.clear()
        for end, updates in sorted(events.items()):
            latest.update(updates)
            sample_time = end - _SAMPLE_OFFSET
            sample = (
                duration == _FIVE_MINUTES
                and state_since is not None
                and sample_time >= state_since
            )
            emit_statistic = end in interval_readings
            if not (emit_statistic or sample):
                continue
            total = fsum(weights[ref] * row.total for ref, row in latest.items())
            compared_readings = interval_readings.get(end, updates)
            deviation = (
                energy_deviation(
                    total,
                    (
                        weights[ref] * row.reading.value
                        for ref, row in compared_readings.items()
                        if row.reading is not None
                    ),
                )
                if not historical_refs and compared_readings.keys() == weights.keys()
                else None
            )
            if emit_statistic:
                start = dt_util.utc_from_timestamp(end - duration)
                energy_rows.append(StatisticData(start=start, state=total, sum=total))
                if deviation is not None:
                    # The recorded meter readings give one comparison per interval.
                    deviation_rows.append(
                        StatisticData(
                            start=start, mean=deviation, min=deviation, max=deviation
                        )
                    )
            if sample:
                # Keep the sample on the carry-forward side of Recorder's
                # strict cutoff one microsecond before the next interval.
                result.energy.samples.append((sample_time, total))
                if (
                    next_sample_end is not None
                    and end > next_sample_end
                    and deviation_samples
                    and deviation_samples[-1][1] is not None
                ):
                    deviation_samples.append((next_sample_end - _SAMPLE_OFFSET, None))
                if deviation is not None:
                    # Leave room for a gap marker before Recorder's cutoff.
                    deviation_samples.append((sample_time - _SAMPLE_OFFSET, deviation))
                elif deviation_samples and deviation_samples[-1][1] is not None:
                    deviation_samples.append((sample_time, None))
                next_sample_end = end + (_FIVE_MINUTES if emit_statistic else _HOUR)

    if deviation_samples and deviation_samples[-1][1] is not None:
        # End the deviation before Recorder looks up the next interval's start.
        deviation_samples.append((deviation_samples[-1][0] + _SAMPLE_OFFSET, None))

    result.state = EnergyState(
        total=fsum(weights[ref] * row.total for ref, row in latest.items()),
        meters={
            ref: MeterCheckpoint(
                value=row.reading.value,
                last_reset=row.reading.last_reset,
                weight=weights[ref],
            )
            for ref, row in latest.items()
            if row.reading is not None
        },
        history_imported=False,
    )
    return result


def _last_target_row(recorder: Recorder, entity_id: str) -> StatisticsRow | None:
    """Find the last target row, preferring the short-term checkpoint."""
    for getter in (get_last_short_term_statistics, get_last_statistics):
        rows = getter(recorder.hass, 1, entity_id, False, {"state", "sum"})
        if matching_rows := rows.get(entity_id):
            return matching_rows[0]
    return None


def _last_compiled_interval(session: Session) -> datetime | None:
    """Return the UTC start of Recorder's most recently committed statistics run."""
    last_run = session.scalar(select(func.max(StatisticsRuns.start)))
    return last_run.replace(tzinfo=UTC) if last_run is not None else None


@dataclass(frozen=True)
class _PeriodSum:
    """A meter's cumulative sum and checkpoint details for a Recorder interval."""

    start: float
    end: float
    total: float
    unit: str
    state: float | None
    last_reset: float | None


def _energy_sums_at(
    table: type[StatisticsBase],
    entity_ids: set[str],
    earliest_start: float,
    latest_start: float,
    *,
    boundary: Literal["opening", "first", "closing"],
    resolution: int,
) -> Select[
    tuple[
        str | None,
        str | None,
        float,
        float | None,
        float | None,
        float | None,
        str,
        int,
        float,
    ]
]:
    """Select the requested energy sum within an inclusive range of interval starts.

    Select the earliest interval for a fallback baseline and the latest otherwise.
    A five-minute statistic ending on an hour boundary can serve as an hourly sum.
    """
    seconds = table.duration.total_seconds()
    row_id = (
        select(table.id)
        .where(
            table.metadata_id == StatisticsMeta.id,
            table.start_ts.between(earliest_start, latest_start),
            table.sum.is_not(None),
        )
        .order_by(
            table.start_ts.asc() if boundary == "first" else table.start_ts.desc()
        )
        .limit(1)
        .correlate(StatisticsMeta)
        .scalar_subquery()
    )
    return (
        select(
            StatisticsMeta.statistic_id,
            StatisticsMeta.unit_of_measurement,
            (table.start_ts + seconds).label("interval_end"),
            table.sum,
            table.state,
            table.last_reset_ts,
            literal(boundary).label("boundary"),
            literal(resolution).label("resolution"),
            literal(seconds).label("interval_seconds"),
        )
        .select_from(StatisticsMeta)
        .join(table, table.id == row_id)
        .where(
            StatisticsMeta.statistic_id.in_(entity_ids),
            StatisticsMeta.has_sum.is_(True),
            StatisticsMeta.unit_of_measurement.in_(EnergyConverter.VALID_UNITS),
            or_(
                StatisticsMeta.unit_class.is_(None),
                StatisticsMeta.unit_class == EnergyConverter.UNIT_CLASS,
            ),
        )
    )


def read_period_energy(
    recorder: Recorder,
    entity_ids: set[str],
    start: datetime,
    end: datetime,
    rolling: bool = False,
) -> dict[str, float | None]:
    """Read changes in recorded energy sums in kWh on the Recorder read executor.

    Match the resolution of the opening and closing checkpoints for rolling
    periods when possible. If there is no suitable opening checkpoint, measure
    between distinct observations inside the period, treating a copied hourly
    sum as the same observation. Return None for a meter with data but without
    two comparable sums. Omit meters without a completed statistic in the period.
    """
    if not entity_ids:
        return {}
    start_ts = start.timestamp()
    end_ts = end.timestamp()
    queries = []
    for table, resolution in (
        (StatisticsShortTerm, _FIVE_MINUTES),
        (Statistics, _HOUR),
    ):
        opening_start = ceil(start_ts / resolution) * resolution - resolution
        queries.append(
            _energy_sums_at(
                table,
                entity_ids,
                opening_start,
                opening_start,
                boundary="opening",
                resolution=resolution,
            )
        )
        # A roll-up that starts before the cutoff can contain only earlier readings.
        for boundary in ("first", "closing"):
            queries.append(
                _energy_sums_at(
                    table,
                    entity_ids,
                    start_ts,
                    end_ts - resolution,
                    boundary=boundary,
                    resolution=resolution,
                )
            )
    if rolling:
        # The short-term sum on the last hour boundary can be available before
        # the corresponding hourly roll-up.
        last_hour_end = floor(end_ts / _HOUR) * _HOUR
        closing_bucket_start = last_hour_end - _FIVE_MINUTES
        queries.append(
            _energy_sums_at(
                StatisticsShortTerm,
                entity_ids,
                max(start_ts, closing_bucket_start),
                closing_bucket_start,
                boundary="closing",
                resolution=_HOUR,
            )
        )
    # Read both boundaries in one snapshot, including during a history rebuild.
    # Prefer the five-minute statistic when both intervals end at the same time.
    query = union_all(*queries).order_by(desc("interval_end"), "interval_seconds")
    opening_sums: dict[tuple[str, int], _PeriodSum] = {}
    closing_sums: dict[tuple[str, int], _PeriodSum] = {}
    first_sums: dict[str, _PeriodSum] = {}
    with session_scope(session=recorder.get_session(), read_only=True) as session:
        for (
            entity_id,
            unit,
            interval_end,
            total,
            state,
            last_reset,
            boundary,
            resolution,
            seconds,
        ) in session.execute(query):
            assert entity_id is not None and unit is not None and total is not None
            if not isfinite(total):
                continue
            sample = _PeriodSum(
                interval_end - seconds, interval_end, total, unit, state, last_reset
            )
            if boundary == "first":
                earliest = first_sums.get(entity_id)
                if earliest is None or sample.end < earliest.end:
                    first_sums[entity_id] = sample
            else:
                sums = opening_sums if boundary == "opening" else closing_sums
                sums.setdefault((entity_id, resolution), sample)

    readings: dict[str, float | None] = {}
    for entity_id in entity_ids:
        keys = ((entity_id, _FIVE_MINUTES), (entity_id, _HOUR))
        starts = tuple(opening_sums.get(key) for key in keys)
        ends = tuple(closing_sums.get(key) for key in keys)
        if not any(ends):
            continue
        pairs = zip(starts, ends, strict=True) if rolling else product(starts, ends)
        window = max(
            (
                (first, last)
                for first, last in pairs
                if first and last and first.end < last.end
            ),
            key=lambda pair: (pair[1].end, -pair[0].end),
            default=None,
        )
        if window is None:
            first = first_sums.get(entity_id)
            last: _PeriodSum | None = max(
                (sample for sample in ends if sample), key=lambda sample: sample.end
            )
            if (
                first is not None
                and last.start < first.end < last.end
                and (last.total, last.state, last.last_reset)
                == (first.total, first.state, first.last_reset)
            ):
                # The hourly roll-up can repeat the first short-term observation.
                last = ends[0]
            if first is None or last is None or first.end >= last.end:
                readings[entity_id] = None
                continue
        else:
            first, last = window
        value = EnergyConverter.convert(last.total - first.total, last.unit, _UNIT)
        if isfinite(value):
            readings[entity_id] = value
    return readings


def prepare_history(
    recorder: Recorder,
    entity_id: str,
    source_ids: dict[str, str],
    weights: SourceWeights,
    pending: EnergyState | None,
    *,
    previous_statistic: str | None = None,
    replacement: bool = False,
    rebuild_sources: frozenset[str] = frozenset(),
) -> History | None:
    """Prepare an import, a replacement, or a full rebuild from original meters."""
    if entity_id in source_ids.values() or previous_statistic == entity_id:
        raise HomeAssistantError(f"{entity_id} cannot be both a source and an output")
    if rebuild_sources:
        if not source_ids or source_ids.keys() != weights.keys():
            raise HomeAssistantError("Continuation rebuild needs the current meter")
        if entity_id in rebuild_sources or not rebuild_sources.isdisjoint(
            source_ids.values()
        ):
            raise HomeAssistantError(
                "Continuation rebuild needs distinct energy sources"
            )
        # A rebuild must ignore even a matching output checkpoint. The original
        # statistics may have been corrected without changing their final sum.
        return _read_member_history(
            recorder,
            source_ids | {statistic: statistic for statistic in rebuild_sources},
            weights | dict.fromkeys(rebuild_sources, 1),
            historical_refs=rebuild_sources,
        )
    if replacement:
        if previous_statistic is not None:
            raise HomeAssistantError("A replacement must use the output's own history")
        previous_statistic = entity_id
    if (row := _last_target_row(recorder, entity_id)) is not None:
        if (
            pending is not None
            and (not replacement or "continuation_sum" in pending)
            and all(
                value is not None
                and isclose(value, pending.get("continuation_sum", pending["total"]))
                for value in (row.get("state"), row.get("sum"))
            )
        ):
            return None
        if not replacement:
            raise HomeAssistantError(f"{entity_id} already has Recorder statistics")

    if previous_statistic is None:
        return _read_member_history(recorder, source_ids, weights)
    if previous_statistic in source_ids.values():
        raise HomeAssistantError("The current meter cannot continue its own history")
    history = _read_member_history(
        recorder,
        source_ids | {previous_statistic: previous_statistic},
        weights | {previous_statistic: 1},
        historical_refs=frozenset({previous_statistic}),
    )
    if replacement and pending is not None and row is not None:
        # A replacement can happen before Recorder compiles the last live change.
        # Keep that change in the live checkpoint, outside the completed intervals.
        previous_sum = row.get("sum")
        if previous_sum is None:
            raise HomeAssistantError(f"Missing energy sum for {entity_id}")
        base = pending.get("continuation_base", pending["total"])
        if not history.state["meters"] and history.state["total"] == previous_sum:
            # With no imported change, keep all existing Recorder states intact.
            history = History(continuation=True)
            history.state["total"] = previous_sum
        history.state["continuation_base"] = base
        history.state["continuation_sum"] = history.state["total"]
        history.state["total"] = fsum((history.state["total"], base, -previous_sum))
    if replacement:
        # Only the integration's own series may be both read and rewritten.
        history.source_ids = frozenset(source_ids.values())
    return history


def _compatible_statistics(
    recorder: Recorder, statistic_ids: set[str], kind: SensorDeviceClass
) -> dict[str, int]:
    """Resolve Recorder metadata for the requested units and aggregation type."""
    converter, _ = MEASUREMENTS[kind]
    metadata = get_metadata(recorder.hass, statistic_ids=statistic_ids)
    return {
        key: metadata_id
        for key, (metadata_id, meta) in metadata.items()
        if meta["unit_of_measurement"] in converter.VALID_UNITS
        and meta["unit_class"] in (None, converter.UNIT_CLASS)
        and (
            meta["has_sum"]
            if kind == SensorDeviceClass.ENERGY
            else meta["mean_type"] == StatisticMeanType.ARITHMETIC
        )
    }


def _completed_periods(
    session: Session,
) -> list[tuple[Literal["hour", "5minute"], datetime]]:
    """Return the hourly and five-minute cutoffs from Recorder's completed runs."""
    if (last_run := _last_compiled_interval(session)) is None:
        return []
    short_end = last_run + StatisticsShortTerm.duration
    return [("hour", short_end.replace(minute=0)), ("5minute", short_end)]


def has_recorded_history(
    recorder: Recorder, statistic: str, kind: SensorDeviceClass
) -> bool:
    """Check for a recorded sum or mean, including for a removed entity."""
    metadata = _compatible_statistics(recorder, {statistic}, kind)
    if statistic not in metadata:
        return False
    with recorder.get_session() as session:
        for period, end in _completed_periods(session):
            table = Statistics if period == "hour" else StatisticsShortTerm
            value = table.sum if kind == SensorDeviceClass.ENERGY else table.mean
            reading = session.scalar(
                select(value)
                .where(
                    table.metadata_id == metadata[statistic],
                    table.start_ts < end.timestamp(),
                    value.is_not(None),
                )
                .order_by(table.start_ts.desc())
                .limit(1)
            )
            if reading is not None and isfinite(reading):
                return True
    return False


def _read_statistics(
    recorder: Recorder, statistic_ids: set[str], kind: SensorDeviceClass
) -> list[dict[str, list[StatisticsRow]]]:
    """Read both resolutions in kWh or W through the latest completed intervals."""
    if not statistic_ids:
        return []
    compatible = _compatible_statistics(recorder, statistic_ids, kind)
    if not compatible:
        return []
    converter, unit = MEASUREMENTS[kind]
    with recorder.get_session() as session:
        periods = _completed_periods(session)
    return [
        statistics_during_period(
            recorder.hass,
            _EPOCH,
            end,
            set(compatible),
            period,
            {converter.UNIT_CLASS: unit},
            {"state", "sum", "last_reset"}
            if kind == SensorDeviceClass.ENERGY
            else {"mean", "min", "max"},
        )
        for period, end in periods
    ]


def _read_member_history(
    recorder: Recorder,
    source_ids: dict[str, str],
    weights: SourceWeights,
    *,
    historical_refs: frozenset[str] = frozenset(),
) -> History:
    """Build both series through Recorder's latest completed statistics run."""
    refs_by_id = {entity_id: ref for ref, entity_id in source_ids.items()}
    series = [
        {refs_by_id[key]: values for key, values in rows.items()}
        for rows in _read_statistics(
            recorder, set(refs_by_id), SensorDeviceClass.ENERGY
        )
    ]
    for ref in historical_refs:
        if not any(
            (total := row.get("sum")) is not None and isfinite(total)
            for period_rows in series
            for row in period_rows.get(ref, ())
        ):
            raise HomeAssistantError(f"No recorded energy history for {ref}")
    if not series:
        return History(source_ids=frozenset(refs_by_id))
    retention_start = dt_util.utcnow() - timedelta(days=recorder.keep_days)
    history = combine_statistics(
        series[0],
        series[1],
        weights,
        state_since=retention_start.timestamp(),
        historical_refs=historical_refs,
    )
    history.source_ids = frozenset(refs_by_id)
    return history


def rebuild_history(
    recorder: Recorder,
    entity_id: str,
    source_ids: dict[str, str],
    weights: SourceWeights,
    *,
    deviation_entity_id: str | None = None,
) -> EnergyState:
    """Replace both group histories and return the checkpoint for live readings."""
    history = _read_member_history(recorder, source_ids, weights)
    write_history(
        recorder,
        entity_id,
        history,
        replace=True,
        deviation_entity_id=deviation_entity_id,
    )
    return history.state


def energy_statistics_metadata(entity_id: str) -> StatisticMetaData:
    """Describe the group's cumulative kWh statistics to Recorder."""
    return StatisticMetaData(
        statistic_id=entity_id,
        source="recorder",
        name=None,
        unit_of_measurement=_UNIT,
        unit_class="energy",
        has_sum=True,
        mean_type=StatisticMeanType.NONE,
    )


def deviation_statistics_metadata(entity_id: str) -> StatisticMetaData:
    """Describe the signed kWh comparison as a measurement in Recorder."""
    return StatisticMetaData(
        statistic_id=entity_id,
        source="recorder",
        name=None,
        unit_of_measurement=_UNIT,
        unit_class="energy",
        has_sum=False,
        mean_type=StatisticMeanType.ARITHMETIC,
    )


def power_statistics_metadata(entity_id: str) -> StatisticMetaData:
    """Describe a power continuation as an instantaneous measurement in watts."""
    converter, unit = MEASUREMENTS[SensorDeviceClass.POWER]
    return StatisticMetaData(
        statistic_id=entity_id,
        source="recorder",
        name=None,
        unit_of_measurement=unit,
        unit_class=converter.UNIT_CLASS,
        has_sum=False,
        mean_type=StatisticMeanType.ARITHMETIC,
    )


def _power_samples(
    recorder: Recorder, previous: str, current: str | None
) -> list[tuple[float, float | None]]:
    """Keep earlier readings up to the first new measurement in each interval."""
    end = dt_util.utcnow()
    with recorder.get_session() as session:
        states = get_full_significant_states_with_session(
            recorder.hass,
            session,
            end - timedelta(days=recorder.keep_days),
            end,
            entity_ids=[previous, current] if current else [previous],
            include_start_time_state=False,
            significant_changes_only=False,
        )
    intervals: dict[int, list[tuple[float, float | None]]] = {}
    for source in (previous, current):
        if source is None:
            continue
        samples: dict[int, list[tuple[float, float | None]]] = {}
        for state in states.get(source, ()):
            timestamp = state.last_updated_timestamp
            reading = read_measurement(state, SensorDeviceClass.POWER)
            # Startup placeholders before the first measurement must not mask
            # readings from the preceding device.
            if reading is None and not samples:
                continue
            samples.setdefault(floor(timestamp / _FIVE_MINUTES), []).append(
                (timestamp, reading.value if reading else None)
            )
        for interval, readings in samples.items():
            first = readings[0][0]
            earlier = [
                sample for sample in intervals.get(interval, ()) if sample[0] < first
            ]
            intervals[interval] = earlier + readings
    return [sample for interval in sorted(intervals) for sample in intervals[interval]]


def prepare_power_history(
    recorder: Recorder,
    entity_id: str,
    previous: str | None,
    current: str | None,
    *,
    retry: bool,
    replacement: bool = False,
) -> HistoryTarget | None:
    """Prepare watts for import, preferring the current meter in shared intervals.

    Only an explicit replacement may reuse the output's own history. Reapplying
    the same intervals is safe because the current meter always takes priority.
    """
    if entity_id in (previous, current) or (current and current == previous):
        raise HomeAssistantError("Power history requires distinct sources")
    source_ids = frozenset(source for source in (previous, current) if source)
    if replacement:
        if previous is not None:
            raise HomeAssistantError("A replacement must use the output's own history")
        previous = entity_id
    elif previous is None:
        raise HomeAssistantError("Missing previous power statistic")
    elif _last_target_row(recorder, entity_id) is not None:
        if retry:
            return None
        raise HomeAssistantError(f"{entity_id} already has Recorder statistics")
    sources = {previous, current} if current else {previous}
    periods = _read_statistics(recorder, sources, SensorDeviceClass.POWER)
    if not any(
        (mean := row.get("mean")) is not None and isfinite(mean)
        for rows in periods
        for row in rows.get(previous, ())
    ):
        raise HomeAssistantError(f"No recorded power statistics for {previous}")

    series = HistorySeries()
    for rows, output in zip(periods, (series.hourly, series.short_term), strict=True):
        intervals: dict[float, StatisticData] = {}
        for source in (previous, current):
            if source is None:
                continue
            for row in rows.get(source, ()):
                mean = row.get("mean")
                if mean is None or not isfinite(mean):
                    continue
                intervals[row["start"]] = StatisticData(
                    start=dt_util.utc_from_timestamp(row["start"]),
                    mean=mean,
                    min=row.get("min"),
                    max=row.get("max"),
                )
        output.extend(intervals[start] for start in sorted(intervals))
    series.samples = _power_samples(recorder, previous, current)
    return HistoryTarget(
        power_statistics_metadata(entity_id),
        SensorStateClass.MEASUREMENT,
        series,
        replacement,
        source_ids,
    )


def import_power_history(
    recorder: Recorder,
    entity_id: str,
    previous: str | None,
    current: str | None,
    *,
    retry: bool,
    replacement: bool = False,
) -> None:
    """Import or update a standalone power continuation."""
    target = prepare_power_history(
        recorder, entity_id, previous, current, retry=retry, replacement=replacement
    )
    if target is not None:
        _commit_history(recorder, [target])


def write_history(
    recorder: Recorder,
    entity_id: str,
    history: History,
    *,
    replace: bool = False,
    deviation_entity_id: str | None = None,
    power: HistoryTarget | None = None,
) -> None:
    """Commit energy and its associated power or deviation series together."""
    has_readings = bool(
        history.state["meters"] or history.energy.hourly or history.energy.short_term
    )
    targets: list[HistoryTarget] = []
    if has_readings or (replace and not history.continuation):
        if not replace and _last_target_row(recorder, entity_id) is not None:
            raise HomeAssistantError(
                f"{entity_id} acquired Recorder statistics during import"
            )
        targets.append(
            HistoryTarget(
                energy_statistics_metadata(entity_id),
                SensorStateClass.TOTAL,
                history.energy,
                replace,
                history.source_ids,
            )
        )
    if power is not None:
        targets.append(power)
    if deviation_entity_id is not None and targets:
        record_deviation = is_entity_recorded(recorder.hass, deviation_entity_id)
        if replace or record_deviation:
            targets.append(
                HistoryTarget(
                    deviation_statistics_metadata(deviation_entity_id),
                    SensorStateClass.MEASUREMENT,
                    history.deviation if record_deviation else HistorySeries(),
                    replace,
                    history.source_ids,
                )
            )
    if not targets:
        return
    _commit_history(
        recorder,
        targets,
        energy_total=(
            history.state.get("continuation_sum", history.state["total"])
            if has_readings
            else None
        ),
        include_energy_samples=history.continuation,
    )


def _commit_history(
    recorder: Recorder,
    targets: list[HistoryTarget],
    *,
    energy_total: float | None = None,
    include_energy_samples: bool = False,
) -> None:
    """Commit only output series atomically and refresh Recorder caches."""
    source_ids = set().union(*(target.source_ids for target in targets))
    ids = {target.metadata["statistic_id"] for target in targets}
    if ids & source_ids or len(ids) != len(targets):
        raise HomeAssistantError("Overlapping source or output statistics")
    updated_states: set[str] = set()
    latest_statistics: dict[int, int | None] = {}
    with recorder.get_session() as session, session.begin():
        manager = recorder.statistics_meta_manager
        existing = manager.get_many(session, statistic_ids=ids)
        last_run = (
            _last_compiled_interval(session) if energy_total is not None else None
        )
        for target in targets:
            metadata = target.metadata
            state_class = target.state_class
            series = target.series
            replace = target.replace
            target_id = metadata["statistic_id"]
            metadata_id = existing[target_id][0] if target_id in existing else None
            if (
                not replace
                and metadata["unit_class"] == EnergyConverter.UNIT_CLASS
                and state_class == SensorStateClass.MEASUREMENT
                and _has_deviation_history(
                    recorder, session, target_id, metadata_id, series
                )
            ):
                continue
            if replace or (
                series.samples
                and (
                    include_energy_samples
                    or state_class == SensorStateClass.MEASUREMENT
                )
            ):
                _write_recorded_states(
                    recorder, session, metadata, state_class, series.samples, replace
                )
                updated_states.add(target_id)

            if replace and metadata_id is not None:
                for table in (Statistics, StatisticsShortTerm):
                    session.execute(
                        delete(table).where(table.metadata_id == metadata_id)
                    )
                latest_statistics[metadata_id] = None

            short_term = series.short_term
            # Anchor live energy statistics at the last compiled interval.
            if (
                state_class == SensorStateClass.TOTAL
                and energy_total is not None
                and last_run is not None
                and (not short_term or short_term[-1]["start"] < last_run)
            ):
                short_term = [
                    *short_term,
                    StatisticData(start=last_run, state=energy_total, sum=energy_total),
                ]
            if series.hourly or short_term:
                _, metadata_id = manager.update_or_add(session, metadata, existing)
                latest_statistics[metadata_id] = _insert_statistics(
                    session, metadata_id, series.hourly, short_term
                )

    if any(target.replace for target in targets):
        recorder.states_manager.evict_purged_entity_ids(updated_states)
    if latest_statistics:
        cache = get_short_term_statistics_run_cache(recorder.hass)
        for metadata_id, latest_id in latest_statistics.items():
            if latest_id is None:
                cache.remove_metadata_ids({metadata_id})
            else:
                cache.set_latest_id_for_metadata_id(metadata_id, latest_id)
    if updated_states:
        with recorder.get_session() as session:
            recorder.states_manager.load_from_db(session)


def _has_deviation_history(
    recorder: Recorder,
    session: Session,
    entity_id: str,
    statistics_metadata_id: int | None,
    series: HistorySeries,
) -> bool:
    """Find existing statistics or states dated through the end of the backfill."""
    if statistics_metadata_id is not None and any(
        session.scalar(
            select(table.id).where(table.metadata_id == statistics_metadata_id).limit(1)
        )
        is not None
        for table in (StatisticsShortTerm, Statistics)
    ):
        return True
    if (
        not series.samples
        or (
            states_metadata_id := recorder.states_meta_manager.get(
                entity_id, session, True
            )
        )
        is None
    ):
        return False
    return (
        session.scalar(
            select(States.state_id)
            .where(
                States.metadata_id == states_metadata_id,
                States.last_updated_ts <= series.samples[-1][0],
            )
            .limit(1)
        )
        is not None
    )


def _insert_statistics(
    session: Session,
    metadata_id: int,
    hourly: list[StatisticData],
    short_term: list[StatisticData],
) -> int | None:
    """Insert completed statistics and return the most recent short-term row ID."""
    session.add_all(Statistics.from_stats(metadata_id, row) for row in hourly)
    if not short_term:
        return None
    recent_rows = [
        StatisticsShortTerm.from_stats(metadata_id, row) for row in short_term
    ]
    session.add_all(recent_rows)
    session.flush()
    return recent_rows[-1].id


def _write_recorded_states(
    recorder: Recorder,
    session: Session,
    statistics_metadata: StatisticMetaData,
    state_class: SensorStateClass,
    samples: list[tuple[float, float | None]],
    replace: bool,
) -> None:
    """Write normalized states and clear replaced rows within the transaction."""
    entity_id = statistics_metadata["statistic_id"]
    metadata_id = recorder.states_meta_manager.get(entity_id, session, True)
    if replace and metadata_id is not None:
        # Clear old-state references before deleting rows on databases with
        # immediate foreign key checks.
        session.execute(
            update(States)
            .where(States.metadata_id == metadata_id, States.old_state_id.is_not(None))
            .values(old_state_id=None)
        )
        session.execute(delete(States).where(States.metadata_id == metadata_id))
    if not samples:
        return
    if metadata_id is None:
        metadata = StatesMeta(entity_id=entity_id)
        session.add(metadata)
        session.flush()
        metadata_id = metadata.metadata_id

    attributes = {
        ATTR_STATE_CLASS: state_class,
        ATTR_UNIT_OF_MEASUREMENT: statistics_metadata["unit_of_measurement"],
    }
    if state_class == SensorStateClass.TOTAL:
        attributes[ATTR_DEVICE_CLASS] = SensorDeviceClass.ENERGY
    elif statistics_metadata["unit_class"] == SensorDeviceClass.POWER:
        attributes[ATTR_DEVICE_CLASS] = SensorDeviceClass.POWER
    encoded = json_bytes(attributes)
    attrs = encoded.decode()
    attrs_hash = StateAttributes.hash_shared_attrs_bytes(encoded)
    attributes_id = recorder.state_attributes_manager.get(attrs, attrs_hash, session)
    if attributes_id is None:
        attributes = StateAttributes(shared_attrs=attrs, hash=attrs_hash)
        session.add(attributes)
        session.flush()
        attributes_id = attributes.attributes_id

    session.add_all(
        States(
            metadata_id=metadata_id,
            attributes_id=attributes_id,
            last_updated_ts=timestamp,
            state=STATE_UNAVAILABLE if value is None else str(value),
        )
        for timestamp, value in samples
    )


@dataclass
class _HistoryTask[T](RecorderTask):
    """Run Recorder work in queue order and report completion to the event loop."""

    operation: Callable[[Recorder], T]
    future: asyncio.Future[T]

    def run(self, instance: Recorder) -> None:
        """Complete the future with a return value or the Recorder error."""
        if self.future.cancelled():
            return
        try:
            result = self.operation(instance)
        except Exception as err:
            complete = partial(self.future.set_exception, err)
        else:
            complete = partial(self.future.set_result, result)
        instance.hass.loop.call_soon_threadsafe(self._finish, complete)

    def _finish(self, complete: Callable[[], None]) -> None:
        """Resolve the awaiting coroutine unless the entity was unloaded."""
        if not self.future.done():
            complete()


async def async_wait_for_recorder(recorder: Recorder) -> None:
    """Wait for Recorder to open its database and queue startup statistics."""
    if not await asyncio.shield(recorder.async_db_ready):
        raise HomeAssistantError("The Recorder database is unavailable")
    await recorder.async_recorder_ready.wait()


async def async_recorder_job[T](
    recorder: Recorder, operation: Callable[[Recorder], T]
) -> T:
    """Run an operation after Recorder queues its startup statistics catch-up."""
    await async_wait_for_recorder(recorder)
    future = recorder.hass.loop.create_future()
    recorder.queue_task(_HistoryTask(operation, future))
    return await future
