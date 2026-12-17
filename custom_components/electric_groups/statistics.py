"""Read and rebuild Electric Groups energy and deviation from Recorder statistics."""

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

from .energy import EnergyState, MeterCheckpoint, energy_deviation
from .sources import Reading, SourceWeights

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


def combine_statistics(
    hourly: dict[str, list[StatisticsRow]],
    short_term: dict[str, list[StatisticsRow]],
    weights: SourceWeights,
    *,
    state_since: float | None = None,
) -> History:
    """Combine sums and compare contemporaneous meter readings at interval ends.

    Energy carries forward the last known consumption sum. Deviation requires a
    valid reading for every configured source in the interval being compared.
    """
    result = History()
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
                if (
                    value is None
                    or total is None
                    or not isfinite(value)
                    or not isfinite(total)
                ):
                    continue
                end = row["start"] + duration
                interval_readings.setdefault(end, {})[ref] = RecordedReading(
                    Reading(value, row.get("last_reset")), total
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
                    ),
                )
                if compared_readings.keys() == weights.keys()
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
) -> History | None:
    """Read both series or confirm a previously committed import."""
    if (row := _last_target_row(recorder, entity_id)) is not None:
        if pending is not None and all(
            value is not None and isclose(value, pending["total"])
            for value in (row.get("state"), row.get("sum"))
        ):
            return None
        raise HomeAssistantError(f"{entity_id} already has Recorder statistics")

    return _read_member_history(recorder, source_ids, weights)


def _read_member_history(
    recorder: Recorder,
    source_ids: dict[str, str],
    weights: SourceWeights,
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
    return combine_statistics(
        series[0], series[1], weights, state_since=retention_start.timestamp()
    )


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


def write_history(
    recorder: Recorder,
    entity_id: str,
    history: History,
    *,
    replace: bool = False,
    deviation_entity_id: str | None = None,
) -> None:
    """Commit eligible series together, preserving existing deviation on import."""
    has_readings = bool(history.state["meters"])
    if not replace and not has_readings:
        return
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
                and _has_deviation_history(
                    recorder, session, target_id, metadata_id, series
                )
            ):
                continue
            if replace or (
                state_class == SensorStateClass.MEASUREMENT and series.samples
            ):
                _write_recorded_states(
                    recorder, session, target_id, state_class, series.samples, replace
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

    if replace:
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
    entity_id: str,
    state_class: SensorStateClass,
    samples: list[tuple[float, float | None]],
    replace: bool,
) -> None:
    """Write synthetic kWh states and clear old rows when rebuilding."""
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
