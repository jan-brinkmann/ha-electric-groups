"""Read and rebuild Electric Groups energy and deviation from Recorder statistics."""

import asyncio
import logging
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
from homeassistant.components.recorder.history import get_significant_states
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
from sqlalchemy import (
    delete,
    desc,
    func,
    insert,
    literal,
    or_,
    select,
    union_all,
    update,
)
from sqlalchemy.orm import Session
from sqlalchemy.sql import Select

from .energy import (
    EnergyAccumulator,
    EnergyState,
    MeterCheckpoint,
    energy_deviation,
)
from .membership import UNRESTRICTED, MembershipWindow
from .sources import Reading, SourceWeights, read_measurement

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_UNIT = UnitOfEnergy.KILO_WATT_HOUR
_FIVE_MINUTES = 300
_HOUR = 3600
_SAMPLE_OFFSET = 0.000002
_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class DisplayHistory:
    """Registry creation time and prior successful sync for this group's display."""

    created_at: float
    synchronized: bool


@dataclass
class HistorySeries:
    """Statistics and retained state samples for one group entity."""

    hourly: list[StatisticData] = field(default_factory=list)
    short_term: list[StatisticData] = field(default_factory=list)
    samples: list[tuple[float, float | None]] = field(default_factory=list)


@dataclass
class History:
    """The reconstructed energy and deviation series and their live checkpoint."""

    energy: HistorySeries = field(default_factory=HistorySeries)
    deviation: HistorySeries = field(default_factory=HistorySeries)
    state: EnergyState = field(
        default_factory=lambda: EnergyState(
            total=0.0, meters={}, history_imported=False
        )
    )


@dataclass(frozen=True)
class RecordedReading:
    """A Recorder consumption sum with the corresponding sensor reading."""

    reading: Reading
    total: float


@dataclass(frozen=True)
class _PartialInterval:
    """Meter readings and consumption for the portion of a five-minute bucket used."""

    opening: Reading
    closing: Reading
    change: float


type _WindowEdges = tuple[_PartialInterval | None, _PartialInterval | None]


def _read_partial_interval(
    recorder: Recorder, entity_id: str, start: float, end: float
) -> _PartialInterval | None:
    """Use retained meter states for a partial interval, excluding its end instant."""
    states = get_significant_states(
        recorder.hass,
        dt_util.utc_from_timestamp(start),
        dt_util.utc_from_timestamp(end),
        [entity_id],
        significant_changes_only=False,
    )
    accumulator = EnergyAccumulator()
    opening = closing = None
    for state in states.get(entity_id, ()):
        if isinstance(state, dict):
            continue
        reading = read_measurement(state, SensorDeviceClass.ENERGY)
        if reading is None:
            continue
        if opening is None:
            opening = reading
        if accumulator.update(
            entity_id,
            reading,
            1,
            state.attributes.get(ATTR_STATE_CLASS) == SensorStateClass.TOTAL_INCREASING,
        ):
            closing = reading
    if opening is None or closing is None:
        return None
    return _PartialInterval(opening, closing, accumulator.total)


def _window_edges(
    recorder: Recorder, entity_id: str, window: MembershipWindow, through: float
) -> _WindowEdges:
    """Read only the incomplete buckets at membership boundaries.

    When both times fall in one bucket, the opening interval covers the entire
    window. A missing state history leaves the complete statistics usable.
    """
    opening = closing = None
    if isfinite(window.start) and window.start % _FIVE_MINUTES:
        first_end = ceil(window.start / _FIVE_MINUTES) * _FIVE_MINUTES
        if min(first_end, window.end) <= through:
            opening = _read_partial_interval(
                recorder, entity_id, window.start, min(first_end, window.end)
            )
        if window.end <= first_end:
            return opening, None
    if window.end <= through and window.end % _FIVE_MINUTES:
        closing = _read_partial_interval(
            recorder,
            entity_id,
            floor(window.end / _FIVE_MINUTES) * _FIVE_MINUTES,
            window.end,
        )
    return opening, closing


def _merge_window_edges(
    ref: str,
    window: MembershipWindow,
    edges: _WindowEdges,
    openings: dict[str, RecordedReading],
    short_term: dict[float, dict[str, RecordedReading]],
) -> None:
    """Anchor partial changes to the adjacent Recorder sums on the five-minute grid."""
    opening, closing = edges
    if opening is not None:
        end = ceil(window.start / _FIVE_MINUTES) * _FIVE_MINUTES
        anchor = openings.get(ref)
        total = anchor.total if anchor is not None else opening.change
        openings[ref] = RecordedReading(opening.opening, total - opening.change)
        short_term.setdefault(end, {})[ref] = RecordedReading(opening.closing, total)
    if closing is None:
        return
    end = ceil(window.end / _FIVE_MINUTES) * _FIVE_MINUTES
    previous = short_term.get(end - _FIVE_MINUTES, {}).get(ref)
    if previous is None and window.start == end - _FIVE_MINUTES:
        previous = openings.setdefault(ref, RecordedReading(closing.opening, 0.0))
    if previous is not None:
        short_term.setdefault(end, {})[ref] = RecordedReading(
            closing.closing, previous.total + closing.change
        )


def combine_statistics(
    hourly: dict[str, list[StatisticsRow]],
    short_term: dict[str, list[StatisticsRow]],
    weights: SourceWeights,
    *,
    state_since: float | None = None,
    windows: dict[str, MembershipWindow] | None = None,
    edges: dict[str, _WindowEdges] | None = None,
) -> History:
    """Combine sums and compare contemporaneous meter readings at interval ends.

    Count complete intervals and any retained partial boundary readings. Carry
    the final sum and comparison forward after membership ends.
    """
    result = History()
    windows = windows or {}
    latest: dict[str, RecordedReading] = {}
    deviation_samples = result.deviation.samples
    next_sample_end = None
    intervals: dict[int, dict[float, dict[str, RecordedReading]]] = {}
    first_readings: dict[str, tuple[float, RecordedReading]] = {}
    for rows, duration in ((hourly, _HOUR), (short_term, _FIVE_MINUTES)):
        interval_readings = intervals[duration] = {}
        for ref, records in rows.items():
            window = windows.get(ref, UNRESTRICTED)
            for row in records:
                value, total = row.get("state"), row.get("sum")
                if (
                    value is None
                    or total is None
                    or not isfinite(value)
                    or not isfinite(total)
                ):
                    continue
                interval_start = row["start"]
                end = interval_start + duration
                if end < window.start or end > window.end:
                    continue
                recorded = RecordedReading(Reading(value, row.get("last_reset")), total)
                # The earliest sum at or after the start is an opening anchor.
                # Prefer the five-minute reading when both resolutions meet here.
                if window.start != UNRESTRICTED.start and (
                    ref not in first_readings or end <= first_readings[ref][0]
                ):
                    first_readings[ref] = end, recorded
                if window.covers_interval(interval_start, end):
                    interval_readings.setdefault(end, {})[ref] = recorded

    openings = {ref: recorded for ref, (_, recorded) in first_readings.items()}
    for ref, boundary_readings in (edges or {}).items():
        _merge_window_edges(
            ref, windows[ref], boundary_readings, openings, intervals[_FIVE_MINUTES]
        )
    opening_sums = {ref: row.total for ref, row in openings.items()}
    opening_values = {ref: row.reading.value for ref, row in openings.items()}
    hourly_latest: dict[str, RecordedReading] = {}
    total = 0.0
    deviation = None
    for end in sorted(intervals[_HOUR].keys() | intervals[_FIVE_MINUTES].keys()):
        hourly_updates = intervals[_HOUR].get(end, {})
        short_updates = intervals[_FIVE_MINUTES].get(end, {})
        latest.update(hourly_updates)
        latest.update(short_updates)
        # Preserve hourly roll-ups for unrestricted meters. A restricted meter
        # must carry the same final change forward at both resolutions.
        hourly_latest.update(hourly_updates)
        if windows:
            hourly_latest.update(
                (ref, row) for ref, row in short_updates.items() if ref in windows
            )
        total = fsum(
            weights[ref] * (row.total - opening_sums.get(ref, 0.0))
            for ref, row in latest.items()
        )
        for duration, readings, energy_rows, deviation_rows in (
            (_HOUR, hourly_updates, result.energy.hourly, result.deviation.hourly),
            (
                _FIVE_MINUTES,
                short_updates,
                result.energy.short_term,
                result.deviation.short_term,
            ),
        ):
            if not readings:
                continue
            expected = weights.keys()
            if windows:
                expected = {
                    ref
                    for ref in weights
                    if windows.get(ref, UNRESTRICTED).covers_interval(
                        end - duration, end
                    )
                }
                if edges:
                    expected.update(readings.keys() & edges.keys())
            interval_total = total
            if duration == _HOUR:
                interval_total = fsum(
                    weights[ref] * (row.total - opening_sums.get(ref, 0.0))
                    for ref, row in hourly_latest.items()
                )
            # The comparison must carry the same final readings as the total.
            compared = hourly_latest if duration == _HOUR else latest
            deviation = (
                energy_deviation(
                    interval_total,
                    (
                        weights[ref]
                        * (row.reading.value - opening_values.get(ref, 0.0))
                        for ref, row in compared.items()
                    ),
                )
                if readings.keys() == expected
                else None
            )
            start = dt_util.utc_from_timestamp(end - duration)
            energy_rows.append(
                StatisticData(start=start, state=interval_total, sum=interval_total)
            )
            if deviation is not None:
                deviation_rows.append(
                    StatisticData(
                        start=start, mean=deviation, min=deviation, max=deviation
                    )
                )
        sample_time = end - _SAMPLE_OFFSET
        if state_since is None or sample_time < state_since:
            continue
        # Keep the sample on the carry-forward side of Recorder's strict cutoff.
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
        next_sample_end = end + (_FIVE_MINUTES if short_updates else _HOUR)

    if deviation_samples and deviation_samples[-1][1] is not None:
        # End the deviation before Recorder looks up the next interval's start.
        deviation_samples.append((deviation_samples[-1][0] + _SAMPLE_OFFSET, None))

    result.state = EnergyState(
        total=total,
        meters={
            ref: MeterCheckpoint(
                value=row.reading.value,
                last_reset=row.reading.last_reset,
                weight=weights[ref],
            )
            for ref, row in latest.items()
        },
        history_imported=False,
    )
    for ref, window in windows.items():
        if (meter := result.state["meters"].get(ref)) is None:
            continue
        if ref in openings:
            meter["window_start"] = window.start
            meter["opening_value"] = opening_values[ref]
        if isfinite(window.end):
            meter["window_end"] = window.end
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


def read_member_energy(
    recorder: Recorder,
    entity_ids: set[str],
    start: datetime,
    end: datetime,
    rolling: bool,
    windows: dict[str, MembershipWindow],
    membership_only: bool,
) -> dict[str, float | None]:
    """Intersect the selected period with each window and batch matching bounds.

    The current meter view requests the full recorded membership of restricted
    devices. A period entirely outside membership has zero consumption.
    """
    readings: dict[str, float | None] = {}
    periods: dict[tuple[datetime, datetime, bool], set[str]] = {}
    start_ts, end_ts = start.timestamp(), end.timestamp()
    for entity_id in entity_ids:
        if membership_only and entity_id not in windows:
            continue
        window = windows.get(entity_id, UNRESTRICTED)
        opening = max(start_ts, window.start)
        closing = min(end_ts, window.end)
        if opening >= closing:
            readings[entity_id] = 0.0
            continue
        bounds = (
            dt_util.utc_from_timestamp(opening),
            dt_util.utc_from_timestamp(closing),
            membership_only and window.start == UNRESTRICTED.start,
        )
        periods.setdefault(bounds, set()).add(entity_id)
    for (opening_date, closing_date, from_origin), ids in periods.items():
        readings.update(
            read_period_energy(
                recorder,
                ids,
                opening_date,
                closing_date,
                rolling and opening_date == start and closing_date == end,
                from_origin,
            )
        )
    for entity_id in entity_ids & windows.keys():
        window = windows[entity_id]
        if window.start >= end_ts or window.end <= start_ts:
            continue
        # A selected period may cut off one or both membership boundaries.
        clipped = MembershipWindow(
            window.start if window.start >= start_ts else UNRESTRICTED.start,
            window.end if window.end <= end_ts else UNRESTRICTED.end,
        )
        opening, closing = _window_edges(recorder, entity_id, clipped, end_ts)
        if opening is None and closing is None:
            continue
        value = readings.get(entity_id)
        if value is None:
            # A short membership can contain no complete statistics interval.
            first = ceil(max(start_ts, window.start) / _FIVE_MINUTES)
            last = floor(min(end_ts, window.end) / _FIVE_MINUTES)
            if first < last:
                continue
            value = 0.0
        readings[entity_id] = (
            value
            + (opening.change if opening else 0.0)
            + (closing.change if closing else 0.0)
        )
    return readings


def read_period_energy(
    recorder: Recorder,
    entity_ids: set[str],
    start: datetime,
    end: datetime,
    rolling: bool = False,
    from_origin: bool = False,
) -> dict[str, float | None]:
    """Read changes in recorded energy sums in kWh on the Recorder read executor.

    Match the resolution of the opening and closing checkpoints for rolling
    periods when possible. If there is no suitable opening checkpoint, measure
    between distinct observations inside the period, treating a copied hourly
    sum as the same observation. Return None for a meter with data but without
    two comparable sums. Omit meters without a completed statistic in the period.
    For a membership without a start date, use the complete recorded sum.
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
        if from_origin:
            last = max((sample for sample in ends if sample), key=lambda row: row.end)
            value = EnergyConverter.convert(last.total, last.unit, _UNIT)
            if isfinite(value):
                readings[entity_id] = value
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
            last = max(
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
    windows: dict[str, MembershipWindow] | None = None,
) -> History | None:
    """Read both series or confirm a previously committed import."""
    if (row := _last_target_row(recorder, entity_id)) is not None:
        if pending is not None and all(
            value is not None and isclose(value, pending["total"])
            for value in (row.get("state"), row.get("sum"))
        ):
            return None
        raise HomeAssistantError(f"{entity_id} already has Recorder statistics")

    return _read_member_history(recorder, source_ids, weights, windows)


def _read_member_history(
    recorder: Recorder,
    source_ids: dict[str, str],
    weights: SourceWeights,
    windows: dict[str, MembershipWindow] | None,
) -> History:
    """Build both series through Recorder's latest completed statistics run."""
    refs_by_id = {entity_id: ref for ref, entity_id in source_ids.items()}
    if not refs_by_id:
        return History()
    metadata = get_metadata(recorder.hass, statistic_ids=set(refs_by_id))
    compatible = {
        key
        for key, (_, meta) in metadata.items()
        if meta["has_sum"]
        and meta["unit_of_measurement"] in EnergyConverter.VALID_UNITS
        and meta["unit_class"] in (None, EnergyConverter.UNIT_CLASS)
    }
    if not compatible:
        return History()

    with recorder.get_session() as session:
        last_run = _last_compiled_interval(session)
    if last_run is None:
        return History()
    short_end = last_run + StatisticsShortTerm.duration
    hourly_end = short_end.replace(minute=0)
    periods: list[tuple[Literal["hour", "5minute"], datetime]] = [
        ("hour", hourly_end),
        ("5minute", short_end),
    ]
    series = []
    for period, end in periods:
        rows = statistics_during_period(
            recorder.hass,
            _EPOCH,
            end,
            compatible,
            period,
            {"energy": _UNIT},
            {"state", "sum", "last_reset"},
        )
        series.append({refs_by_id[key]: values for key, values in rows.items()})
    retention_start = dt_util.utcnow() - timedelta(days=recorder.keep_days)
    edges = {
        ref: _window_edges(recorder, source_ids[ref], window, short_end.timestamp())
        for ref, window in (windows or {}).items()
        if ref in source_ids and window.end > retention_start.timestamp()
    }
    history = combine_statistics(
        series[0],
        series[1],
        weights,
        state_since=retention_start.timestamp(),
        windows=windows,
        edges=edges,
    )
    if windows:
        # A finished member contributes to the total but has no live checkpoint.
        now = dt_util.utcnow().timestamp()
        for ref, window in windows.items():
            if (
                not window.contains(now)
                and (meter := history.state["meters"].pop(ref, None)) is not None
            ):
                history.state.setdefault("expired_readings", {})[ref] = meter
    return history


def rebuild_history(
    recorder: Recorder,
    entity_id: str,
    source_ids: dict[str, str],
    weights: SourceWeights,
    *,
    deviation_entity_id: str | None = None,
    display_entity_id: str | None = None,
    windows: dict[str, MembershipWindow] | None = None,
) -> EnergyState:
    """Rebuild the group's recorded readings and return its live checkpoint."""
    history = _read_member_history(recorder, source_ids, weights, windows)
    write_history(
        recorder,
        entity_id,
        history,
        replace=True,
        deviation_entity_id=deviation_entity_id,
        display_entity_id=display_entity_id,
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


def display_id_in_use(recorder: Recorder, entity_id: str) -> bool:
    """Check a proposed ID before registering a display, including deleted entities."""
    with recorder.get_session() as session:
        return (
            session.scalar(
                select(StatesMeta.metadata_id).where(StatesMeta.entity_id == entity_id)
            )
            is not None
            or session.scalar(
                select(StatisticsMeta.id).where(
                    StatisticsMeta.statistic_id == entity_id
                )
            )
            is not None
        )


def _can_sync_display(
    recorder: Recorder,
    session: Session,
    entity_id: str,
    history: DisplayHistory | None,
) -> bool:
    """Protect unverified history, even if an ID was reused after registration.

    A fresh display can already have live states from its own setup. Only a
    successful previous sync establishes ownership of earlier backfilled rows.
    """
    if history is not None and history.synchronized:
        return True
    metadata_id = recorder.states_meta_manager.get(entity_id, session, True)
    if metadata_id is not None:
        states = select(States.state_id).where(States.metadata_id == metadata_id)
        if history is not None:
            states = states.where(States.last_updated_ts < history.created_at)
        if session.scalar(states.limit(1)) is not None:
            return False
    metadata = recorder.statistics_meta_manager.get(session, entity_id)
    if metadata is None:
        return True
    return not any(
        session.scalar(
            select(table.id).where(table.metadata_id == metadata[0]).limit(1)
        )
        is not None
        for table in (Statistics, StatisticsShortTerm)
    )


def sync_energy_display(
    recorder: Recorder,
    entity_id: str,
    display_entity_id: str,
    *,
    display_history: DisplayHistory | None = None,
) -> bool:
    """Backfill a newly enabled display directly from the group's Recorder rows.

    Run on Recorder's queue after pending states are committed. Share the existing
    attribute records and copy only the state and statistics rows needed for the
    display's separate entity ID. Never recalculate member consumption here.
    Return False if existing history cannot be attributed to this display.
    """
    if entity_id == display_entity_id:
        raise ValueError("The energy display must have its own entity ID")
    latest_statistics: dict[int, int | None] = {}
    with recorder.get_session() as session, session.begin():
        if not _can_sync_display(recorder, session, display_entity_id, display_history):
            _LOGGER.warning(
                "Preserving existing Recorder history for %s", display_entity_id
            )
            return False
        ids = recorder.states_meta_manager.get_many(
            (entity_id, display_entity_id), session, True
        )
        source_id = ids[entity_id]
        display_id = ids[display_entity_id]
        if display_id is None:
            raise HomeAssistantError(f"Recorder has not registered {display_entity_id}")
        if source_id is not None:
            _clear_states(session, display_id)
            copy_energy_states(session, source_id, display_id)

        manager = recorder.statistics_meta_manager
        existing = manager.get_many(
            session, statistic_ids={entity_id, display_entity_id}
        )
        if entity_id in existing:
            source_meta_id, source_meta = existing[entity_id]
            _backfill_imported_states(
                recorder,
                session,
                source_id,
                source_meta_id,
                source_meta,
                display_entity_id,
            )
            metadata = source_meta | {"statistic_id": display_entity_id}
            _, target_meta_id = manager.update_or_add(session, metadata, existing)
            for table in (Statistics, StatisticsShortTerm):
                session.execute(
                    delete(table).where(table.metadata_id == target_meta_id)
                )
                session.execute(
                    insert(table).from_select(
                        ["metadata_id", "start_ts", "state", "sum", "last_reset_ts"],
                        select(
                            literal(target_meta_id),
                            table.start_ts,
                            table.state,
                            table.sum,
                            table.last_reset_ts,
                        ).where(table.metadata_id == source_meta_id),
                    )
                )
            latest_statistics[target_meta_id] = session.scalar(
                select(StatisticsShortTerm.id)
                .where(StatisticsShortTerm.metadata_id == target_meta_id)
                .order_by(StatisticsShortTerm.start_ts.desc())
                .limit(1)
            )
    _refresh_history_caches(recorder, {display_entity_id}, latest_statistics)
    return True


def copy_energy_states(
    session: Session,
    source_id: int,
    display_id: int,
    *,
    interval: tuple[float, float] | None = None,
) -> None:
    """Copy retained group states, optionally replacing one outage interval."""
    readings = select(
        literal(display_id), States.last_updated_ts, States.state, States.attributes_id
    ).where(States.metadata_id == source_id, States.state.is_not(None))
    if interval is not None:
        start, end = interval
        if start >= end:
            return
        # A reload can leave a different number of unavailable rows on each sensor.
        # Copy the repaired interval, including its exact timestamps, only once.
        span = (States.last_updated_ts >= start, States.last_updated_ts < end)
        stale = session.scalars(
            select(States.state_id).where(States.metadata_id == display_id, *span)
        ).all()
        if stale:
            session.execute(
                update(States)
                .where(States.old_state_id.in_(stale))
                .values(old_state_id=None)
            )
            session.execute(
                delete(States).where(States.metadata_id == display_id, *span)
            )
        readings = readings.where(*span)
    session.execute(
        insert(States).from_select(
            ["metadata_id", "last_updated_ts", "state", "attributes_id"], readings
        )
    )


def _backfill_imported_states(
    recorder: Recorder,
    session: Session,
    source_id: int | None,
    statistics_id: int,
    metadata: StatisticMetaData,
    display_entity_id: str,
) -> None:
    """Cover the retained portion of older imports that only wrote statistics."""
    unit = metadata["unit_of_measurement"]
    if unit is None or unit not in EnergyConverter.VALID_UNITS:
        return
    since = (dt_util.utcnow() - timedelta(days=recorder.keep_days)).timestamp()
    first_state = session.scalar(
        select(func.min(States.last_updated_ts)).where(
            States.metadata_id == source_id, States.state.is_not(None)
        )
    )
    until = first_state if first_state is not None else dt_util.utcnow().timestamp()
    if until <= since:
        return

    samples: dict[float, float] = {}
    # Prefer five-minute readings when both resolutions end at the same instant.
    for table in (Statistics, StatisticsShortTerm):
        offset = table.duration.total_seconds() - _SAMPLE_OFFSET
        rows = session.execute(
            select(table.start_ts, table.state).where(
                table.metadata_id == statistics_id,
                table.start_ts >= since - offset,
                table.start_ts < until - offset,
                table.state.is_not(None),
            )
        )
        for start, state in rows:
            samples[start + offset] = EnergyConverter.convert(state, unit, _UNIT)
    if samples:
        _write_recorded_states(
            recorder,
            session,
            display_entity_id,
            SensorStateClass.TOTAL,
            sorted(samples.items()),
            replace=False,
        )


def write_history(
    recorder: Recorder,
    entity_id: str,
    history: History,
    *,
    replace: bool = False,
    deviation_entity_id: str | None = None,
    display_entity_id: str | None = None,
    display_history: DisplayHistory | None = None,
) -> bool:
    """Commit all series together and report whether the display was written."""
    has_readings = bool(history.energy.hourly or history.energy.short_term)
    if not replace and not has_readings:
        return False
    if not replace and _last_target_row(recorder, entity_id) is not None:
        raise HomeAssistantError(
            f"{entity_id} acquired Recorder statistics during import"
        )

    targets = [
        (energy_statistics_metadata(entity_id), SensorStateClass.TOTAL, history.energy)
    ]
    if deviation_entity_id is not None:
        record_deviation = is_entity_recorded(recorder.hass, deviation_entity_id)
        if replace or record_deviation:
            targets.append(
                (
                    deviation_statistics_metadata(deviation_entity_id),
                    SensorStateClass.MEASUREMENT,
                    history.deviation if record_deviation else HistorySeries(),
                )
            )

    updated_states: set[str] = set()
    latest_statistics: dict[int, int | None] = {}
    with recorder.get_session() as session, session.begin():
        display_written = False
        if display_entity_id is not None and is_entity_recorded(
            recorder.hass, display_entity_id
        ):
            # Only a confirmed rebuild may replace unverified history.
            if replace or _can_sync_display(
                recorder, session, display_entity_id, display_history
            ):
                targets.append(
                    (
                        energy_statistics_metadata(display_entity_id),
                        SensorStateClass.TOTAL,
                        history.energy,
                    )
                )
                display_written = True
            else:
                _LOGGER.warning(
                    "Preserving existing Recorder history for %s", display_entity_id
                )
        manager = recorder.statistics_meta_manager
        existing = manager.get_many(
            session, statistic_ids={meta["statistic_id"] for meta, _, _ in targets}
        )
        last_run = _last_compiled_interval(session) if has_readings else None
        for metadata, state_class, series in targets:
            target_id = metadata["statistic_id"]
            metadata_id = existing[target_id][0] if target_id in existing else None
            if (
                not replace
                and state_class == SensorStateClass.MEASUREMENT
                and _has_previous_history(
                    recorder, session, target_id, metadata_id, series
                )
            ):
                continue
            # A display may already have live statistics from its first activation.
            replace_target = replace or target_id == display_entity_id
            if replace_target or series.samples:
                _write_recorded_states(
                    recorder,
                    session,
                    target_id,
                    state_class,
                    series.samples,
                    replace_target,
                )
                updated_states.add(target_id)

            if replace_target and metadata_id is not None:
                for table in (Statistics, StatisticsShortTerm):
                    session.execute(
                        delete(table).where(table.metadata_id == metadata_id)
                    )
                latest_statistics[metadata_id] = None

            short_term = series.short_term
            # Anchor live energy statistics at the last compiled interval.
            if (
                state_class == SensorStateClass.TOTAL
                and last_run is not None
                and (not short_term or short_term[-1]["start"] < last_run)
            ):
                total = history.state["total"]
                short_term = [
                    *short_term,
                    StatisticData(start=last_run, state=total, sum=total),
                ]
            if series.hourly or short_term:
                _, metadata_id = manager.update_or_add(session, metadata, existing)
                latest_statistics[metadata_id] = _insert_statistics(
                    session, metadata_id, series.hourly, short_term
                )

    _refresh_history_caches(recorder, updated_states, latest_statistics)
    return display_written


def _refresh_history_caches(
    recorder: Recorder,
    updated_states: set[str],
    latest_statistics: dict[int, int | None],
) -> None:
    """Refresh Recorder's state links and latest statistics after commit."""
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


def _has_previous_history(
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


def _clear_states(session: Session, metadata_id: int) -> None:
    """Remove a target's history without leaving foreign keys to deleted states."""
    session.execute(
        update(States)
        .where(States.metadata_id == metadata_id, States.old_state_id.is_not(None))
        .values(old_state_id=None)
    )
    session.execute(delete(States).where(States.metadata_id == metadata_id))


def _write_recorded_states(
    recorder: Recorder,
    session: Session,
    entity_id: str,
    state_class: SensorStateClass,
    samples: list[tuple[float, float | None]],
    replace: bool,
) -> None:
    """Write synthetic kWh states and clear old rows when rebuilding."""
    metadata_id = recorder.states_meta_manager.get(entity_id, session, True)
    if replace and metadata_id is not None:
        _clear_states(session, metadata_id)
    if not samples:
        return
    if metadata_id is None:
        metadata = StatesMeta(entity_id=entity_id)
        session.add(metadata)
        session.flush()
        metadata_id = metadata.metadata_id

    attributes = {ATTR_STATE_CLASS: state_class, ATTR_UNIT_OF_MEASUREMENT: _UNIT}
    if state_class == SensorStateClass.TOTAL:
        attributes[ATTR_DEVICE_CLASS] = SensorDeviceClass.ENERGY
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
