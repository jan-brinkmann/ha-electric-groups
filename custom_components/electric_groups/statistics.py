"""Import and rebuild Recorder history from signed cumulative member statistics."""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from functools import partial
from math import fsum, isclose, isfinite
from typing import Literal

from homeassistant.components.recorder.core import Recorder
from homeassistant.components.recorder.db_schema import (
    StateAttributes,
    States,
    StatesMeta,
    Statistics,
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
    UnitOfEnergy,
)
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.json import json_bytes
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import EnergyConverter
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from .energy import EnergyState, MeterCheckpoint
from .sources import Reading, SourceWeights

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_UNIT = UnitOfEnergy.KILO_WATT_HOUR
_FIVE_MINUTES = 300
_HOUR = 3600
_SAMPLE_OFFSET = 0.000002


@dataclass
class History:
    """Calculated statistics, retained state samples, and live meter checkpoints."""

    hourly: list[StatisticData] = field(default_factory=list)
    short_term: list[StatisticData] = field(default_factory=list)
    state: EnergyState = field(
        default_factory=lambda: EnergyState(
            total=0.0, meters={}, history_imported=False
        )
    )
    samples: list[tuple[float, float]] = field(default_factory=list)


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
    """Combine sums at interval ends and optionally sample retained state history."""
    result = History()
    events: dict[float, dict[str, RecordedReading]] = {}
    latest: dict[str, RecordedReading] = {}
    for rows, duration, output in (
        (hourly, _HOUR, result.hourly),
        (short_term, _FIVE_MINUTES, result.short_term),
    ):
        ends: set[float] = set()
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
                events.setdefault(end, {})[ref] = RecordedReading(
                    Reading(value, row.get("last_reset")), total
                )
                ends.add(end)

        # Hourly rows enter the timeline only when their hour ends. Five-minute
        # rows win when both readings for a meter end at the same time.
        latest.clear()
        for end, updates in sorted(events.items()):
            latest.update(updates)
            sample_time = end - _SAMPLE_OFFSET
            sample = (
                duration == _FIVE_MINUTES
                and state_since is not None
                and sample_time >= state_since
            )
            emit_statistic = end in ends
            if not (emit_statistic or sample):
                continue
            total = fsum(weights[ref] * row.total for ref, row in latest.items())
            if emit_statistic:
                output.append(
                    StatisticData(
                        start=dt_util.utc_from_timestamp(end - duration),
                        state=total,
                        sum=total,
                    )
                )
            if sample:
                # Keep the sample on the carry-forward side of Recorder's
                # strict cutoff one microsecond before the next interval.
                result.samples.append((sample_time, total))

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


def prepare_history(
    recorder: Recorder,
    entity_id: str,
    source_ids: dict[str, str],
    weights: SourceWeights,
    pending: EnergyState | None,
) -> History | None:
    """Read compatible member rows, or confirm a previously committed import."""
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
    *,
    state_since: float | None = None,
) -> History:
    """Combine member statistics in kWh through Recorder's latest completed run."""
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
    return combine_statistics(series[0], series[1], weights, state_since=state_since)


def rebuild_history(
    recorder: Recorder,
    entity_id: str,
    source_ids: dict[str, str],
    weights: SourceWeights,
) -> EnergyState:
    """Replace the target's history and return the checkpoint for live readings."""
    retention_start = dt_util.utcnow() - timedelta(days=recorder.keep_days)
    history = _read_member_history(
        recorder, source_ids, weights, state_since=retention_start.timestamp()
    )
    write_history(recorder, entity_id, history, replace=True)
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


def write_history(
    recorder: Recorder, entity_id: str, history: History, *, replace: bool = False
) -> None:
    """Commit statistics and, for a rebuild, replace the target's recorded states."""
    has_readings = bool(history.state["meters"])
    if not replace and not has_readings:
        return
    if not replace and _last_target_row(recorder, entity_id) is not None:
        raise HomeAssistantError(
            f"{entity_id} acquired Recorder statistics during import"
        )

    latest_id = None
    with recorder.get_session() as session, session.begin():
        manager = recorder.statistics_meta_manager
        existing = manager.get_many(session, statistic_ids={entity_id})
        metadata_id = existing[entity_id][0] if entity_id in existing else None
        if replace:
            _replace_recorded_states(recorder, session, entity_id, history.samples)
            if metadata_id is not None:
                for table in (Statistics, StatisticsShortTerm):
                    session.execute(
                        delete(table).where(table.metadata_id == metadata_id)
                    )
        if has_readings:
            _, metadata_id = manager.update_or_add(
                session, energy_statistics_metadata(entity_id), existing
            )
            latest_id = _insert_statistics(session, metadata_id, history)

    if replace:
        recorder.states_manager.evict_purged_entity_ids({entity_id})
    if metadata_id is not None:
        cache = get_short_term_statistics_run_cache(recorder.hass)
        if latest_id is None:
            cache.remove_metadata_ids({metadata_id})
        else:
            cache.set_latest_id_for_metadata_id(metadata_id, latest_id)
    if replace:
        with recorder.get_session() as session:
            recorder.states_manager.load_from_db(session)


def _insert_statistics(
    session: Session, metadata_id: int, history: History
) -> int | None:
    """Insert completed statistics and return the most recent short-term row ID."""
    last_run = _last_compiled_interval(session)
    if last_run is None:
        return None
    short_term = history.short_term.copy()
    total = history.state["total"]
    if not short_term or short_term[-1]["start"] < last_run:
        short_term.append(StatisticData(start=last_run, state=total, sum=total))

    session.add_all(Statistics.from_stats(metadata_id, row) for row in history.hourly)
    recent_rows = [
        StatisticsShortTerm.from_stats(metadata_id, row) for row in short_term
    ]
    session.add_all(recent_rows)
    session.flush()
    return recent_rows[-1].id


def _replace_recorded_states(
    recorder: Recorder,
    session: Session,
    entity_id: str,
    samples: list[tuple[float, float]],
) -> None:
    """Replace the entity's state rows with synthetic cumulative kWh readings."""
    metadata_id = recorder.states_meta_manager.get(entity_id, session, True)
    if metadata_id is not None:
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

    encoded = json_bytes(
        {
            ATTR_DEVICE_CLASS: SensorDeviceClass.ENERGY,
            ATTR_STATE_CLASS: SensorStateClass.TOTAL,
            ATTR_UNIT_OF_MEASUREMENT: _UNIT,
        }
    )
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
            state=str(value),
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
