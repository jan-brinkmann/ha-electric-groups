"""Publish group energy, power, active-device counts, and diagnostics."""

import logging
from asyncio import Task, gather, shield
from collections.abc import Callable, Collection
from functools import partial
from math import fsum
from typing import Any, cast

from homeassistant.components.recorder import get_instance, is_entity_recorded
from homeassistant.components.recorder.core import Recorder
from homeassistant.components.sensor import (
    ATTR_STATE_CLASS,
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigSubentry
from homeassistant.const import (
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
    EntityCategory,
    UnitOfEnergy,
)
from homeassistant.core import (
    CoreState,
    Event,
    EventStateReportedData,
    HomeAssistant,
    State,
    callback,
    split_entity_id,
)
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import (
    EventStateChangedData,
    async_call_later,
    async_track_entity_registry_updated_event,
    async_track_state_change_event,
    async_track_state_report_event,
)
from homeassistant.helpers.start import async_at_started
from sqlalchemy.exc import SQLAlchemyError

from . import (
    ElectricGroupsEntry,
    GroupStorage,
    availability_signal,
    energy_deviation_signal,
    group_device_info,
    source_status_signal,
)
from .active_devices import GroupActiveDevicesSensor
from .const import (
    ATTR_HISTORY_REBUILD_ID,
    CONF_CHANGED_METERS,
    CONF_HISTORY_REBUILD_ID,
    CONF_IMPORT_HISTORY,
    CONF_PREVIOUS_STATISTIC,
    CONF_PREVIOUS_STATISTICS,
    CONF_REBUILD_ENERGY_SOURCES,
    CONF_SOURCES,
    CONTINUATIONS,
    DEVIATION,
    DOMAIN,
    GROUP_DIFFERENCE,
    ISSUE_PENDING_ENERGY_REPORTS,
    LEGACY_CONTINUATIONS,
    MEASUREMENTS,
)
from .energy import (
    EnergyAccumulator,
    EnergyGap,
    EnergyPoint,
    EnergyState,
    energy_deviation,
)
from .history_rebuild import HistoryState, rebuild_store
from .interpolation import fill_energy_gap, find_recorded_energy_gaps
from .source_status import SourceStatus, SourceStatusState
from .sources import Reading, SourceWeights, read_measurement
from .statistics import (
    History,
    HistoryTarget,
    async_recorder_job,
    async_wait_for_recorder,
    import_power_history,
    prepare_history,
    prepare_power_history,
    rebuild_history,
    write_history,
)

_LOGGER = logging.getLogger(__name__)
_HISTORY_RETRY_DELAY = 60
_GAP_RETRY_DELAY = 60
_ENERGY_REPAIR_DELAY = 60


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ElectricGroupsEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up each group device and any history sensors on the current meter."""
    for group in entry.subentries.values():
        device_info = group_device_info(group)
        if group.subentry_type in CONTINUATIONS:
            sources = group.data[CONF_SOURCES]
            sensors: list[SensorEntity] = []
            power = None
            if sources[SensorDeviceClass.POWER]:
                power = PowerContinuationSensor(entry, group)
                sensors.append(power)
            if sources[SensorDeviceClass.ENERGY]:
                sensors.append(GroupEnergySensor(entry, group, None, power=power))
            for kind in MEASUREMENTS:
                if sources[kind]:
                    sensors.extend(
                        (
                            ContinuationReadingSensor(group, device_info, kind),
                            GroupSourceStatusSensor(
                                group, device_info, kind, entry.runtime_data
                            ),
                        )
                    )
            async_add_entities(sensors, config_subentry_id=group.subentry_id)
            continue
        # Reserve the diagnostic's entity ID before energy history can be imported.
        entities: list[SensorEntity] = [
            GroupEnergyDeviationSensor(group, device_info, entry.runtime_data),
            GroupEnergySensor(entry, group, device_info),
        ]
        power_sources = group.data[CONF_SOURCES][SensorDeviceClass.POWER]
        if group.subentry_type != GROUP_DIFFERENCE or any(
            weight > 0 for weight in power_sources.values()
        ):
            entities.append(
                GroupPowerSensor(
                    group, device_info, SensorDeviceClass.POWER, entry.runtime_data
                )
            )
        else:
            registry = er.async_get(hass)
            if entity_id := registry.async_get_entity_id(
                "sensor", entry.domain, f"{group.subentry_id}_{SensorDeviceClass.POWER}"
            ):
                registry.async_remove(entity_id)
        entities.extend(
            GroupSourceStatusSensor(group, device_info, kind, entry.runtime_data)
            for kind in MEASUREMENTS
        )
        entities.append(GroupActiveDevicesSensor(group, device_info))
        async_add_entities(entities, config_subentry_id=group.subentry_id)


class ContinuationReadingSensor(SensorEntity):
    """Show a continued reading on the group device without a second statistic."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_available = False

    def __init__(
        self, group: ConfigSubentry, device_info: DeviceInfo, kind: SensorDeviceClass
    ) -> None:
        """Bind the display to the output's unique ID across meter changes."""
        self._attr_device_info = device_info
        self._attr_unique_id = f"{group.subentry_id}_{kind}_display"
        self._attr_translation_key = f"{kind}_display"
        self._attr_native_unit_of_measurement = MEASUREMENTS[kind][1]
        self._attr_suggested_display_precision = (
            3 if kind == SensorDeviceClass.ENERGY else 1
        )
        self._attr_icon = (
            "mdi:lightning-bolt" if kind == SensorDeviceClass.ENERGY else "mdi:flash"
        )
        self._kind = kind
        self._output_id = f"{group.subentry_id}_{kind}"
        self._subscriptions: list[Callable[[], None]] = []

    async def async_added_to_hass(self) -> None:
        """Track the original output after Home Assistant registers it."""
        await super().async_added_to_hass()
        self.async_on_remove(self._async_unsubscribe)
        self._async_subscribe()

    @callback
    def _async_unsubscribe(self) -> None:
        """Release both listeners before a rename or platform unload."""
        for cancel in self._subscriptions:
            cancel()
        self._subscriptions.clear()

    @callback
    def _async_subscribe(self) -> None:
        """Follow the output even when its entity ID changes."""
        self._async_unsubscribe()
        entity_id = er.async_get(self.hass).async_get_entity_id(
            "sensor", DOMAIN, self._output_id
        )
        if entity_id is None:
            self._attr_available = False
            return
        self._subscriptions.extend(
            (
                async_track_state_change_event(
                    self.hass, entity_id, self._async_changed
                ),
                async_track_entity_registry_updated_event(
                    self.hass, entity_id, self._async_registry_changed
                ),
            )
        )
        self._async_read(self.hass.states.get(entity_id))

    @callback
    def _async_registry_changed(
        self, event: Event[er.EventEntityRegistryUpdatedData]
    ) -> None:
        """Rebind on rename and clear the reading when the output is removed."""
        if "old_entity_id" in event.data or event.data["action"] == "remove":
            self._async_subscribe()
            self.async_write_ha_state()

    @callback
    def _async_changed(self, event: Event[EventStateChangedData]) -> None:
        """Publish the new value or availability of the continued sensor."""
        self._async_read(event.data["new_state"])
        self.async_write_ha_state()

    @callback
    def _async_read(self, state: State | None) -> None:
        """Normalize the value for display without registering another meter."""
        reading = read_measurement(state, self._kind)
        self._attr_available = reading is not None
        self._attr_native_value = reading.value if reading else None


class GroupEnergyDeviationSensor(SensorEntity):
    """Offer an opt-in comparison with Recorder statistics for changes over time."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = False
    _attr_has_entity_name = True
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_should_poll = False
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 3
    _attr_translation_key = DEVIATION

    def __init__(
        self, group: ConfigSubentry, device_info: DeviceInfo, storage: GroupStorage
    ) -> None:
        """Bind the diagnostic to the group's live deviation."""
        self._attr_device_info = device_info
        self._attr_unique_id = f"{group.subentry_id}_{DEVIATION}"
        self._group_id = group.subentry_id
        self._storage = storage

    async def async_added_to_hass(self) -> None:
        """Publish updates even when the group's own energy value stays the same."""
        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                energy_deviation_signal(self._group_id),
                self.async_write_ha_state,
            )
        )

    @property
    def native_value(self) -> float | None:
        """Return the most recent comparable deviation in kWh."""
        return self._storage.energy_deviations.get(self._group_id)

    @property
    def available(self) -> bool:
        """Require a group value and confirmed readings from every energy source."""
        return self.native_value is not None


class GroupSourceStatusSensor(SensorEntity):
    """Show why a measurement is partial or unavailable on the group device."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(
        self,
        group: ConfigSubentry,
        device_info: DeviceInfo,
        kind: SensorDeviceClass,
        storage: GroupStorage,
    ) -> None:
        """Bind the status entity to one group measurement and its device."""
        self._attr_device_info = device_info
        self._attr_translation_key = f"{kind}_source_status"
        self._attr_unique_id = f"{group.subentry_id}_{self._attr_translation_key}"
        other_measurement_states = (
            (SourceStatusState.MISSING_BASE,)
            if kind == SensorDeviceClass.ENERGY
            else (SourceStatusState.WAITING_FOR_REPORTS,)
        )
        self._attr_options = [
            state.value
            for state in SourceStatusState
            if state not in other_measurement_states
            and (
                state != SourceStatusState.IMPORTING_HISTORY
                or kind == SensorDeviceClass.ENERGY
                or group.subentry_type in CONTINUATIONS
            )
        ]
        self._status_key = group.subentry_id, kind
        self._storage = storage
        self._default_status = SourceStatus.untracked(
            len(group.data[CONF_SOURCES][kind])
        )

    async def async_added_to_hass(self) -> None:
        """Publish status changes independently of the measurement entity."""
        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                source_status_signal(*self._status_key),
                self.async_write_ha_state,
            )
        )

    @property
    def native_value(self) -> str:
        """Return the translated status key for the last source evaluation."""
        return self._storage.source_statuses.get(
            self._status_key, self._default_status
        ).state.value

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Expose counts and the entities that explain the source status."""
        return self._storage.source_statuses.get(
            self._status_key, self._default_status
        ).attributes()


class GroupSensor(SensorEntity):
    """Listen for source updates, registry renames and availability settings."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_available = False
    _attr_device_class: SensorDeviceClass

    def __init__(
        self,
        group: ConfigSubentry,
        device_info: DeviceInfo | None,
        device_class: SensorDeviceClass,
        storage: GroupStorage,
    ) -> None:
        """Bind a sensor to the saved sources for its measurement."""
        self._attr_unique_id = f"{group.subentry_id}_{device_class}"
        self._attr_device_info = device_info
        self._attr_device_class = device_class
        self._attr_translation_key = str(device_class)
        self._attr_native_unit_of_measurement = MEASUREMENTS[device_class][1]
        self._group_id = group.subentry_id
        self._storage = storage
        self._is_difference = group.subentry_type == GROUP_DIFFERENCE
        self._continuation = group.subentry_type in CONTINUATIONS
        previous = group.data.get(CONF_PREVIOUS_STATISTICS, {})
        self._previous_statistic = previous.get(
            device_class, group.data.get(CONF_PREVIOUS_STATISTIC)
        )
        self._reserved_ids = set(previous.values())
        if self._previous_statistic:
            self._reserved_ids.add(self._previous_statistic)
        self._group_name = group.title
        self._weights: SourceWeights = group.data[CONF_SOURCES][device_class]
        self._meter_refs = set(self._weights)
        if self._continuation:
            self._meter_refs = {
                ref for weights in group.data[CONF_SOURCES].values() for ref in weights
            }
            if LEGACY_CONTINUATIONS.get(group.subentry_type) == device_class:
                self._attr_translation_key = None
                self._attr_name = group.title
            else:
                self._attr_translation_key = f"continuation_{device_class}"
                self._attr_translation_placeholders = {"name": group.title}
        self._source_ids: dict[str, str] = {}
        self._unsub_sources: list[Callable[[], None]] = []

    async def async_added_to_hass(self) -> None:
        """Subscribe to inputs and publish the initial measurement and diagnostics."""
        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                availability_signal(self._group_id),
                self._async_availability_changed,
            )
        )
        self.async_on_remove(self._async_unsubscribe)
        self.async_on_remove(
            partial(
                self._storage.async_set_source_status,
                self._group_id,
                self._attr_device_class,
                None,
            )
        )
        self._async_subscribe()
        self._async_refresh()
        if self._continuation:
            self._async_link_device()

    @property
    def _require_all_sources(self) -> bool:
        """Return whether this sensor requires all of its configured sources."""
        return self._storage.require_all_sources.get(self._group_id, False)

    @callback
    def _async_availability_changed(self) -> None:
        """Apply the new setting and publish any availability or value change."""
        previous = self._attr_available, self.native_value
        self._async_refresh()
        if previous != (self._attr_available, self.native_value):
            self.async_write_ha_state()

    @callback
    def _async_unsubscribe(self) -> None:
        """Remove any callbacks for the previous set of entity IDs."""
        for unsubscribe in self._unsub_sources:
            unsubscribe()
        self._unsub_sources.clear()

    @callback
    def _async_subscribe(self) -> None:
        """Resolve stable source references and listen on their current entity IDs."""
        self._async_unsubscribe()
        registry = er.async_get(self.hass)
        self._source_ids = {
            ref: entity_id
            for ref in self._weights
            if (entity_id := er.async_resolve_entity_id(registry, ref)) is not None
        }
        entity_ids = list(self._source_ids.values())
        if entity_ids:
            self._unsub_sources.append(
                async_track_state_change_event(
                    self.hass, entity_ids, self._async_state_changed
                )
            )
        registry_ids = {
            entity_id
            for ref in self._meter_refs
            if (entity_id := er.async_resolve_entity_id(registry, ref)) is not None
        }
        if registry_ids:
            self._unsub_sources.append(
                async_track_entity_registry_updated_event(
                    self.hass, registry_ids, self._async_registry_changed
                )
            )

    @property
    def suggested_object_id(self) -> str | None:
        """Reserve the archived statistic ID even if its entity was deleted."""
        if not self._continuation:
            return super().suggested_object_id
        name = self._group_name
        if self._attr_translation_key:
            name = f"{name} {self._attr_device_class}"
        entity_id = er.async_get(self.hass).async_get_available_entity_id(
            "sensor",
            name,
            reserved_entity_ids=self._reserved_ids,
        )
        return split_entity_id(entity_id)[1]

    @callback
    def _async_registry_changed(
        self, event: Event[er.EventEntityRegistryUpdatedData]
    ) -> None:
        """Rebind renamed sources and follow changes to the current meter's device."""
        if "old_entity_id" in event.data or event.data["action"] == "remove":
            self._async_subscribe()
            self._async_refresh()
            self.async_write_ha_state()
        if self._continuation and (
            event.data["action"] == "remove"
            or "device_id" in event.data.get("changes", {})
        ):
            self._async_link_device()

    @callback
    def _async_link_device(self) -> None:
        """Update only this sensor's device association in the entity registry."""
        registry = er.async_get(self.hass)
        output = registry.async_get(self.entity_id)
        if (
            output is None
            or output.platform != DOMAIN
            or output.unique_id != self._attr_unique_id
            or output.config_subentry_id != self._group_id
        ):
            return
        devices = {
            meter.device_id
            for ref in self._meter_refs
            if (meter := registry.async_get(ref)) is not None
        }
        device_id = next(iter(devices)) if len(devices) == 1 else None
        if output.device_id != device_id:
            registry.async_update_entity(output.entity_id, device_id=device_id)

    @callback
    def _async_state_changed(self, event: Event[EventStateChangedData]) -> None:
        """Update the published group measurement after an input changes."""
        self._async_refresh()
        self.async_write_ha_state()

    @callback
    def _async_refresh(self) -> None:
        """Update the sensor using the latest source states."""
        raise NotImplementedError

    @callback
    def _async_source_state(self, ref: str) -> State | None:
        """Return the current state for a source, even if its registry ID changed."""
        entity_id = self._source_ids.get(ref)
        return self.hass.states.get(entity_id) if entity_id is not None else None

    @callback
    def _async_update_source_status(
        self,
        available: Collection[str],
        *,
        pending: Collection[str] = (),
        state: SourceStatusState | None = None,
    ) -> None:
        """Describe source coverage and count only usable readings in partial mode."""
        missing = self._weights.keys() - available
        missing_ids = tuple(
            sorted(self._source_ids[ref] for ref in missing if ref in self._source_ids)
        )
        pending_ids = tuple(
            sorted(self._source_ids[ref] for ref in pending if ref in available)
        )
        available_sources = len(available)
        if not self._require_all_sources:
            available_sources -= len(pending_ids)
        if state is None:
            if not self._weights:
                state = SourceStatusState.NO_SOURCES
            elif not available_sources:
                state = SourceStatusState.NO_READINGS
            elif not missing and not pending:
                state = SourceStatusState.COMPLETE
            elif self.available:
                state = SourceStatusState.PARTIAL
            else:
                state = SourceStatusState.MISSING_SOURCES
        self._storage.async_set_source_status(
            self._group_id,
            self._attr_device_class,
            SourceStatus(
                state=state,
                total_sources=len(self._weights),
                available_sources=available_sources,
                missing_sources=missing_ids,
                pending_reports=pending_ids,
                unresolved_sources=len(missing) - len(missing_ids),
            ),
        )


class HistorySensor[CheckpointT: HistoryState](GroupSensor):
    """Coordinate Recorder imports and recovery across integration reloads."""

    def __init__(
        self,
        entry: ElectricGroupsEntry,
        group: ConfigSubentry,
        device_info: DeviceInfo | None,
        kind: SensorDeviceClass,
    ) -> None:
        """Determine whether a history request still needs to run."""
        super().__init__(group, device_info, kind, entry.runtime_data)
        self._entry = entry
        self._changed_meters = group.data.get(CONF_CHANGED_METERS, MEASUREMENTS)
        self._rebuild_sources = frozenset(
            group.data.get(CONF_REBUILD_ENERGY_SOURCES, ())
        )
        self._history_task: Task[None] | None = None
        self._rebuild_task: Task[CheckpointT | None] | None = None
        self._cancel_retry: Callable[[], None] | None = None
        stored = self._storage.states.get(self._group_id)
        rebuild_id = group.data.get(CONF_HISTORY_REBUILD_ID)
        self._pending_rebuild_id: str | None = (
            rebuild_id
            if rebuild_id is not None
            and (
                stored is None
                or stored.get("history_rebuild_id") != rebuild_id
                or (self._continuation and not stored["history_imported"])
            )
            else None
        )
        self._waiting_for_history = bool(
            self._pending_rebuild_id
            or (
                self._weights
                and group.data.get(CONF_IMPORT_HISTORY, False)
                and (stored is None or not stored["history_imported"])
            )
        )
        if self._rebuild_sources and kind not in self._changed_meters:
            # The energy sensor owns the shared checkpoint. Keep an unchanged
            # power sensor live throughout the energy-only rebuild.
            self._pending_rebuild_id = None
            self._waiting_for_history = False

    async def async_added_to_hass(self) -> None:
        """Start the import once Recorder can process history jobs."""
        await super().async_added_to_hass()
        # A pair has one import task and one durable energy checkpoint.
        if self._waiting_for_history and not (
            self._continuation
            and self._attr_device_class == SensorDeviceClass.POWER
            and len(self._meter_refs) == 2
        ):
            self.async_on_remove(self._async_cancel_import)
            self.async_on_remove(async_at_started(self.hass, self._async_start_import))

    async def async_will_remove_from_hass(self) -> None:
        """Wait for a dispatched rebuild to finish committing its checkpoint."""
        if self._rebuild_task is not None:
            await gather(self._rebuild_task, return_exceptions=True)
        await super().async_will_remove_from_hass()

    @callback
    def _async_start_import(self, hass: HomeAssistant) -> None:
        """Schedule the requested Recorder history work for the sensor."""
        self._history_task = self._entry.async_create_task(
            hass, self._async_import_history(), "import Electric Groups history"
        )

    @callback
    def _async_cancel_import(self) -> None:
        """Cancel queued history work and retries when the sensor goes away."""
        if self._cancel_retry is not None:
            self._cancel_retry()
        if self._history_task is not None:
            self._history_task.cancel()

    async def _async_import_history(self) -> None:
        """Apply the requested history operation before publishing live readings."""
        entity_id = self.entity_id
        checkpoint = None
        try:
            if not is_entity_recorded(self.hass, entity_id):
                if self._pending_rebuild_id is not None or self._continuation:
                    raise HomeAssistantError(f"Recorder excludes {entity_id}")
                _LOGGER.warning(
                    "Skipping statistics for %s because Recorder excludes it",
                    entity_id,
                )
            else:
                recorder = get_instance(self.hass)
                if (rebuild_id := self._pending_rebuild_id) is not None:
                    checkpoint = await self._async_rebuild_history(recorder, rebuild_id)
                else:
                    checkpoint = await self._async_initial_history(recorder)
                if checkpoint is None:
                    return
        except (HomeAssistantError, SQLAlchemyError, ValueError) as err:
            _LOGGER.warning(
                "Updating history for %s failed. Retrying in %s s: %s",
                entity_id,
                _HISTORY_RETRY_DELAY,
                err,
            )
            self._cancel_retry = async_call_later(
                self.hass, _HISTORY_RETRY_DELAY, self._async_retry_import
            )
            return

        rebuilt = self._pending_rebuild_id is not None
        self._pending_rebuild_id = None
        self._waiting_for_history = False
        self._async_finish_import(checkpoint)
        if rebuilt and not self.available:
            # The rebuild deleted the unavailable state recorded during setup.
            self._attr_force_update = True
            try:
                self.async_write_ha_state()
            finally:
                self._attr_force_update = False
            return
        self.async_write_ha_state()

    def _has_rebuild_request(self, rebuild_id: str) -> bool:
        """Check the current subentry snapshot from either the loop or Recorder."""
        group = self._entry.subentries.get(self._group_id)
        if group is None:
            return False
        data = group.data
        return (
            data.get(CONF_HISTORY_REBUILD_ID) == rebuild_id
            and data[CONF_SOURCES][self._attr_device_class] == self._weights
        )

    async def _async_rebuild_history(
        self, recorder: Recorder, rebuild_id: str
    ) -> CheckpointT | None:
        """Verify the confirmed request is on disk before dispatching Recorder work."""
        if not self._has_rebuild_request(rebuild_id):
            return None
        saved = await rebuild_store(self.hass, self._entry.entry_id).async_load() or {}
        if not self._has_rebuild_request(rebuild_id):
            return None
        saved_data = saved.get(self._group_id, {})
        if (
            saved_data.get(CONF_HISTORY_REBUILD_ID) != rebuild_id
            or saved_data.get(CONF_SOURCES, {}).get(self._attr_device_class)
            != self._weights
        ):
            raise HomeAssistantError("The history rebuild configuration is not saved")

        await async_wait_for_recorder(recorder)
        if not self._has_rebuild_request(rebuild_id):
            return None
        self._rebuild_task = self._entry.async_create_task(
            self.hass,
            self._async_commit_rebuild(recorder, rebuild_id),
            "rebuild Electric Groups history",
        )
        return await shield(self._rebuild_task)

    async def _async_commit_rebuild(
        self, recorder: Recorder, rebuild_id: str
    ) -> CheckpointT | None:
        """Commit a saved history request, or return None for a superseded request."""
        return await self._async_initial_history(recorder, replacement=rebuild_id)

    async def _async_initial_history(
        self, recorder: Recorder, *, replacement: str | None = None
    ) -> CheckpointT | None:
        """Import the selected history and return the checkpoint for live readings."""
        raise NotImplementedError

    @callback
    def _async_finish_import(self, checkpoint: CheckpointT | None) -> None:
        """Apply the imported history and start publishing live values."""
        raise NotImplementedError

    @callback
    def _async_retry_import(self, _now: object) -> None:
        """Retry a failed history operation while the sensor is loaded."""
        self._cancel_retry = None
        self._async_start_import(self.hass)


class GroupEnergySensor(HistorySensor[EnergyState]):
    """Track meter deltas and interpolate gaps after source outages."""

    _attr_state_class = SensorStateClass.TOTAL
    _attr_suggested_display_precision = 3
    _unrecorded_attributes = frozenset({ATTR_HISTORY_REBUILD_ID})

    def __init__(
        self,
        entry: ElectricGroupsEntry,
        group: ConfigSubentry,
        device_info: DeviceInfo | None,
        *,
        power: PowerContinuationSensor | None = None,
    ) -> None:
        """Restore saved totals or wait for the requested import or rebuild."""
        super().__init__(entry, group, device_info, SensorDeviceClass.ENERGY)
        self._power = power
        self._accumulator = EnergyAccumulator()
        self._base_entity_ids: set[str] = set()
        self._gap_task: Task[None] | None = None
        self._cancel_gap_retry: Callable[[], None] | None = None
        self._check_recorded_gaps = False
        self._repair_issue_id = f"{ISSUE_PENDING_ENERGY_REPORTS}_{self._group_id}"
        self._repair_entity_ids: tuple[str, ...] = ()
        self._cancel_repair_check: Callable[[], None] | None = None
        stored = cast(EnergyState | None, self._storage.states.get(self._group_id))
        if stored is not None and not self._waiting_for_history:
            self._accumulator.restore(stored, self._weights)

    @callback
    def _async_finish_import(self, checkpoint: EnergyState | None) -> None:
        """Resume counting from the saved meter readings after the import."""
        if checkpoint is not None:
            self._accumulator.restore(checkpoint, self._weights)
        self._accumulator.history_imported = True
        self._async_refresh(publish=True)
        self._storage.async_update(self._group_id, self._accumulator.snapshot())
        if self._power is not None and self._power._waiting_for_history:
            self._power.async_finish_pair()

    @property
    def extra_state_attributes(self) -> dict[str, str] | None:
        """Publish the rebuild marker with the reading so dependents can rebase."""
        rebuild_id = self._accumulator.history_rebuild_id
        return {ATTR_HISTORY_REBUILD_ID: rebuild_id} if rebuild_id is not None else None

    async def async_added_to_hass(self) -> None:
        """Track outages, schedule history work, and register diagnostic cleanup."""
        await super().async_added_to_hass()
        self.async_on_remove(
            partial(self._storage.async_set_energy_deviation, self._group_id, None)
        )
        self._storage.energy_recovery_callbacks[self._group_id] = (
            self._async_resume_energy
        )
        self.async_on_remove(self._async_remove_repair)
        self.async_on_remove(async_at_started(self.hass, self._async_update_repair))
        if is_entity_recorded(self.hass, self.entity_id):
            self.async_on_remove(
                async_track_state_change_event(
                    self.hass, [self.entity_id], self._async_track_energy_outage
                )
            )
            self.async_on_remove(self._async_cancel_gap_fill)
            if not self._waiting_for_history:
                self._check_recorded_gaps = True
                self._async_start_gap_fill()

    @callback
    def _async_track_energy_outage(self, event: Event[EventStateChangedData]) -> None:
        """Save the outage and queue its gap once a valid total is published."""
        state = event.data["new_state"]
        if state is None or self._waiting_for_history:
            return
        accumulator = self._accumulator
        timestamp = state.last_updated_timestamp
        if state.state == STATE_UNAVAILABLE:
            previous = read_measurement(
                event.data["old_state"], SensorDeviceClass.ENERGY
            )
            if previous is None or accumulator.outage is not None:
                return
            accumulator.outage = EnergyPoint(timestamp=timestamp, value=previous.value)
        elif (outage := accumulator.outage) is not None:
            if (reading := read_measurement(state, SensorDeviceClass.ENERGY)) is None:
                return
            accumulator.outage = None
            if timestamp > outage["timestamp"]:
                accumulator.pending_gaps.append(
                    EnergyGap(
                        start=outage,
                        end=EnergyPoint(timestamp=timestamp, value=reading.value),
                    )
                )
                self._async_start_gap_fill()
        else:
            previous = event.data["old_state"]
            was_unavailable = previous is None or previous.state in (
                STATE_UNAVAILABLE,
                STATE_UNKNOWN,
            )
            if was_unavailable and (
                read_measurement(state, SensorDeviceClass.ENERGY) is not None
            ):
                # The outage can have begun before the entity was loaded.
                self._check_recorded_gaps = True
                self._async_start_gap_fill()
            return
        self._storage.async_update(self._group_id, accumulator.snapshot())

    @callback
    def _async_start_gap_fill(self, _now: object = None) -> None:
        """Run one background worker per sensor, after state events are queued."""
        if self._gap_task is None and (
            self._accumulator.pending_gaps or self._check_recorded_gaps
        ):
            if self._cancel_gap_retry is not None:
                self._cancel_gap_retry()
                self._cancel_gap_retry = None
            self._gap_task = self._entry.async_create_background_task(
                self.hass,
                self._async_fill_gaps(),
                "fill Electric Groups energy gaps",
                eager_start=False,
            )

    async def _async_fill_gaps(self) -> None:
        """Apply saved gaps, repair retained history, and retry Recorder failures."""
        recorder = get_instance(self.hass)
        gaps = self._accumulator.pending_gaps
        checking_recorded_gaps = False
        try:
            while gaps or self._check_recorded_gaps:
                checking_recorded_gaps = not gaps
                if checking_recorded_gaps:
                    self._check_recorded_gaps = False
                    recorded_gaps = await async_recorder_job(
                        recorder,
                        partial(find_recorded_energy_gaps, entity_id=self.entity_id),
                    )
                    pending_starts = {gap["start"]["timestamp"] for gap in gaps}
                    gaps.extend(
                        gap
                        for gap in recorded_gaps
                        if gap["start"]["timestamp"] not in pending_starts
                    )
                    if recorded_gaps:
                        self._storage.async_update(
                            self._group_id, self._accumulator.snapshot()
                        )
                else:
                    await async_recorder_job(
                        recorder,
                        partial(fill_energy_gap, entity_id=self.entity_id, gap=gaps[0]),
                    )
                    gaps.pop(0)
                    self._storage.async_update(
                        self._group_id, self._accumulator.snapshot()
                    )
        except (HomeAssistantError, SQLAlchemyError, ValueError) as err:
            self._check_recorded_gaps |= checking_recorded_gaps
            _LOGGER.warning(
                "Energy gap interpolation for %s failed: %s", self.entity_id, err
            )
            self._cancel_gap_retry = async_call_later(
                self.hass, _GAP_RETRY_DELAY, self._async_start_gap_fill
            )
        finally:
            self._gap_task = None

    @callback
    def _async_cancel_gap_fill(self) -> None:
        """Cancel gap jobs and retries while retaining their stored checkpoints."""
        if self._cancel_gap_retry is not None:
            self._cancel_gap_retry()
        if self._gap_task is not None:
            self._gap_task.cancel()

    @property
    def _waiting_for_reports(self) -> bool:
        """Return whether strict mode is waiting for reports from online meters."""
        return (
            self._require_all_sources
            and self._accumulator.all_sources_available is True
            and bool(self._accumulator.pending_reports)
        )

    @property
    def _pending_entity_ids(self) -> tuple[str, ...]:
        """Return the sorted entity IDs still blocking recovery for online meters."""
        return tuple(
            sorted({self._source_ids[ref] for ref in self._accumulator.pending_reports})
        )

    @callback
    def _async_resume_energy(self) -> bool:
        """Resume energy with current readings and return whether it is available."""
        if not self._waiting_for_reports:
            return False
        self._async_refresh(accept_current_readings=True)
        if self.available:
            self.async_write_ha_state()
        return self.available

    @callback
    def _async_update_repair(self, hass: HomeAssistant) -> None:
        """Schedule or refresh the repair once Home Assistant has started."""
        if hass.state is not CoreState.running or not self._waiting_for_reports:
            self._async_clear_repair()
        elif self._repair_entity_ids:
            self._async_publish_repair()
        elif self._cancel_repair_check is None:
            self._cancel_repair_check = async_call_later(
                hass, _ENERGY_REPAIR_DELAY, self._async_create_repair
            )

    @callback
    def _async_create_repair(self, _now: object) -> None:
        """Publish the issue when the grace period expires while running."""
        self._cancel_repair_check = None
        if self.hass.state is CoreState.running:
            self._async_publish_repair()

    @callback
    def _async_publish_repair(self) -> None:
        """Create or update the issue when the list of blocking entities changes."""
        pending_entity_ids = self._pending_entity_ids
        if pending_entity_ids == self._repair_entity_ids:
            return
        self._repair_entity_ids = pending_entity_ids
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            self._repair_issue_id,
            config_entry_id=self._entry.entry_id,
            data={
                "entry_id": self._entry.entry_id,
                "group_id": self._group_id,
                "entity_ids": " ".join(pending_entity_ids),
            },
            is_fixable=True,
            severity=ir.IssueSeverity.WARNING,
            translation_key=ISSUE_PENDING_ENERGY_REPORTS,
            translation_placeholders={
                "group": self._group_name,
                "entities": ", ".join(pending_entity_ids),
            },
        )

    @callback
    def _async_clear_repair(self) -> None:
        """Cancel the grace period or remove the active repair issue."""
        if (cancel_check := self._cancel_repair_check) is not None:
            self._cancel_repair_check = None
            cancel_check()
        if self._repair_entity_ids:
            self._repair_entity_ids = ()
            ir.async_delete_issue(self.hass, DOMAIN, self._repair_issue_id)

    @callback
    def _async_remove_repair(self) -> None:
        """Remove the group's repair callback and issue when the sensor unloads."""
        self._storage.energy_recovery_callbacks.pop(self._group_id, None)
        self._async_clear_repair()

    @callback
    def _async_subscribe(self) -> None:
        """Watch changed states and repeated readings from the group's meters."""
        super()._async_subscribe()
        if self._is_difference:
            self._base_entity_ids = {
                entity_id
                for ref, entity_id in self._source_ids.items()
                if self._weights[ref] > 0
            }
        if self._source_ids:
            self._unsub_sources.append(
                async_track_state_report_event(
                    self.hass, self._source_ids.values(), self._async_state_reported
                )
            )

    @callback
    def _async_state_changed(self, event: Event[EventStateChangedData]) -> None:
        """Process a changed state and recognize follow-up reports for strict mode."""
        data = event.data
        self._async_source_update(
            data["entity_id"],
            read_measurement(data["new_state"], SensorDeviceClass.ENERGY),
            fresh=self._require_all_sources
            and read_measurement(data["old_state"], SensorDeviceClass.ENERGY)
            is not None,
        )

    @callback
    def _async_state_reported(self, event: Event[EventStateReportedData]) -> None:
        """Use repeated readings for base updates and strict recovery confirmation."""
        entity_id = event.data["entity_id"]
        require_all = self._require_all_sources
        if entity_id in self._base_entity_ids or (
            require_all and self._accumulator.pending_reports
        ):
            self._async_source_update(
                entity_id,
                read_measurement(event.data["new_state"], SensorDeviceClass.ENERGY),
                fresh=require_all,
            )

    @callback
    def _async_source_update(
        self, entity_id: str, reading: Reading | None, *, fresh: bool
    ) -> None:
        """Apply a source report and identify any valid strict-mode confirmation."""
        if self._waiting_for_history:
            self._async_refresh()
            return
        previous = self._attr_available, self._attr_native_value
        valid = reading is not None
        publish = not self._is_difference or (
            entity_id in self._base_entity_ids and valid
        )
        self._async_refresh(
            publish=publish, confirmed_entity_id=entity_id if fresh and valid else None
        )
        if publish or previous != (self._attr_available, self._attr_native_value):
            self.async_write_ha_state()

    async def _async_commit_rebuild(
        self, recorder: Recorder, rebuild_id: str
    ) -> EnergyState | None:
        """Commit a confirmed rebuild or attach the next meter to an existing series."""
        if self._continuation:
            return await super()._async_commit_rebuild(recorder, rebuild_id)
        entity_id = self.entity_id
        deviation_entity_id = self._async_deviation_entity_id()
        source_ids = self._source_ids.copy()
        source_rebuild_ids = self._async_source_rebuild_ids()

        def rebuild_if_current(instance: Recorder) -> EnergyState | None:
            """Skip a request superseded while it was queued in Recorder."""
            if not self._has_rebuild_request(rebuild_id):
                return None
            return rebuild_history(
                instance,
                entity_id=entity_id,
                source_ids=source_ids,
                weights=self._weights,
                deviation_entity_id=deviation_entity_id,
            )

        checkpoint = await async_recorder_job(recorder, rebuild_if_current)
        if checkpoint is None:
            return None
        self._set_history_source_rebuild_ids(checkpoint, source_rebuild_ids)
        checkpoint["history_rebuild_id"] = rebuild_id
        checkpoint["history_imported"] = True
        self._storage.states[self._group_id] = checkpoint
        await self._storage.async_save()
        return checkpoint

    @callback
    def _async_deviation_entity_id(self) -> str | None:
        """Return the registered diagnostic ID, including excluded entities."""
        return er.async_get(self.hass).async_get_entity_id(
            "sensor", DOMAIN, f"{self._group_id}_{DEVIATION}"
        )

    @callback
    def _async_source_rebuild_ids(self) -> dict[str, str]:
        """Capture the source baselines in effect before reading their statistics."""
        return {
            ref: rebuild_id
            for ref in self._source_ids
            if (state := self._async_source_state(ref)) is not None
            and isinstance(
                rebuild_id := state.attributes.get(ATTR_HISTORY_REBUILD_ID), str
            )
        }

    @staticmethod
    def _set_history_source_rebuild_ids(
        checkpoint: EnergyState, source_rebuild_ids: dict[str, str]
    ) -> None:
        """Let the imported meter checkpoints continue from those source baselines."""
        for ref, meter in checkpoint["meters"].items():
            if ref in source_rebuild_ids:
                meter["history_rebuild_id"] = source_rebuild_ids[ref]

    async def _async_initial_history(
        self, recorder: Recorder, *, replacement: str | None = None
    ) -> EnergyState | None:
        """Persist the checkpoint before importing or extending a recorded series."""
        if self._power is not None and self._power._waiting_for_history:
            return await self._async_pair_history(recorder, self._power, replacement)
        entity_id = self.entity_id
        pending = cast(EnergyState | None, self._storage.states.get(self._group_id))
        source_rebuild_ids = self._async_source_rebuild_ids()
        history = await async_recorder_job(
            recorder,
            partial(
                prepare_history,
                entity_id=entity_id,
                source_ids=self._source_ids.copy(),
                weights=self._weights,
                pending=pending,
                previous_statistic=self._previous_statistic,
                replacement=replacement is not None,
                rebuild_sources=self._rebuild_sources,
            ),
        )
        if history is not None:
            if replacement and not self._has_rebuild_request(replacement):
                return None
            pending = history.state
            if replacement:
                pending["history_rebuild_id"] = replacement
            self._set_history_source_rebuild_ids(pending, source_rebuild_ids)
            # Keep the checkpoint if Recorder commits before the first live update.
            self._storage.states[self._group_id] = pending
            await self._storage.async_save()
            deviation_entity_id = self._async_deviation_entity_id()

            def write_if_current(instance: Recorder) -> None:
                """Commit only while a requested meter change is still current."""
                if replacement:
                    if self._has_rebuild_request(replacement):
                        write_history(instance, entity_id, history, replace=True)
                    return
                write_history(
                    instance,
                    entity_id,
                    history,
                    deviation_entity_id=deviation_entity_id,
                )

            await async_recorder_job(recorder, write_if_current)
            if replacement and not self._has_rebuild_request(replacement):
                return None
        assert pending is not None
        return pending

    async def _async_pair_history(
        self,
        recorder: Recorder,
        power: PowerContinuationSensor,
        replacement: str | None,
    ) -> EnergyState | None:
        """Prepare both series, persist one checkpoint, and commit them atomically."""
        if (
            power.registry_entry is None
            or power.registry_entry.disabled
            or not is_entity_recorded(self.hass, power.entity_id)
        ):
            raise HomeAssistantError("Recorder needs both continuation sensors")
        entity_id = self.entity_id
        stored = self._storage.states.get(self._group_id)
        pending = (
            cast(EnergyState, stored)
            if stored is not None and "total" in stored
            else None
        )
        source_rebuild_ids = self._async_source_rebuild_ids()
        energy_sources = self._source_ids.copy()
        power_id = power.entity_id
        power_source = er.async_resolve_entity_id(
            er.async_get(self.hass), power._meter_ref
        )

        def prepare_pair(
            instance: Recorder,
        ) -> tuple[History | None, HistoryTarget | None]:
            """Read the selected inputs before either output is written."""
            energy_history = None
            power_history = None
            if SensorDeviceClass.ENERGY in self._changed_meters:
                energy_history = prepare_history(
                    instance,
                    entity_id,
                    energy_sources,
                    self._weights,
                    pending,
                    previous_statistic=self._previous_statistic,
                    replacement=self._previous_statistic is None,
                    rebuild_sources=self._rebuild_sources,
                )
            if SensorDeviceClass.POWER in self._changed_meters:
                power_history = prepare_power_history(
                    instance,
                    power_id,
                    power._previous_statistic,
                    power_source,
                    retry=pending is not None and not pending["history_imported"],
                    replacement=power._previous_statistic is None,
                )
            return energy_history, power_history

        history, power_history = await async_recorder_job(recorder, prepare_pair)
        if replacement and not self._has_rebuild_request(replacement):
            return None
        if history is not None:
            pending = history.state
            self._set_history_source_rebuild_ids(pending, source_rebuild_ids)
        if pending is None:
            raise HomeAssistantError("Missing energy checkpoint for continuation")
        if history is None and power_history is None:
            return pending
        pending = pending | {
            "history_imported": False,
            "history_rebuild_id": replacement,
        }
        self._storage.states[self._group_id] = pending
        await self._storage.async_save()

        def commit_pair(instance: Recorder) -> bool:
            """Skip stale requests and write the two outputs in one transaction."""
            if replacement and not self._has_rebuild_request(replacement):
                return False
            write_history(
                instance,
                entity_id,
                history or History(continuation=True),
                replace=bool(self._rebuild_sources) or self._previous_statistic is None,
                power=power_history,
            )
            return True

        if not await async_recorder_job(recorder, commit_pair):
            return None
        return pending

    @callback
    def _async_refresh(
        self,
        *,
        publish: bool = False,
        confirmed_entity_id: str | None = None,
        accept_current_readings: bool = False,
    ) -> None:
        """Track meter deltas and wait for confirmations where required.

        Retain the last trusted meter reading during dips and apparent resets.
        In partial mode, keep accumulating changes from confirmed sources.
        Repair can accept current readings when every energy source is available.
        Publish diagnostics even while live energy is blocked by a history import.
        Update the deviation independently of the group's publish cadence.
        """
        readings: dict[str, tuple[Reading, bool]] = {}
        confirmed_ref = None
        for ref in self._weights:
            state = self._async_source_state(ref)
            if (
                state is None
                or (reading := read_measurement(state, SensorDeviceClass.ENERGY))
                is None
            ):
                continue
            increasing = (
                state.attributes.get(ATTR_STATE_CLASS)
                == SensorStateClass.TOTAL_INCREASING
            )
            readings[ref] = reading, increasing
            if (
                confirmed_entity_id is not None
                and self._source_ids.get(ref) == confirmed_entity_id
            ):
                confirmed_ref = ref

        if self._waiting_for_history:
            self._async_update_source_status(
                readings.keys(), state=SourceStatusState.IMPORTING_HISTORY
            )
            return

        require_all = self._require_all_sources
        was_waiting = self._accumulator.all_sources_available is False or bool(
            self._accumulator.pending_reports
        )
        changed = self._accumulator.update_availability(
            self._weights,
            readings,
            require_all=require_all,
            confirmed_ref=confirmed_ref,
            accept_current_readings=accept_current_readings,
        )
        pending_reports = self._accumulator.pending_reports
        for ref, (reading, increasing) in readings.items():
            if ref not in pending_reports:
                changed |= self._accumulator.update(
                    ref, reading, self._weights[ref], increasing
                )
        value = self._accumulator.total if self._accumulator.meters else None
        all_available = self._accumulator.all_sources_available is True
        can_publish = not require_all or (all_available and not pending_reports)
        if self._is_difference:
            previous = self._accumulator.published_total
            if (
                can_publish
                and value is not None
                and (publish or not all_available or was_waiting or previous is None)
            ):
                self._accumulator.published_total = value
                changed |= value != previous
            value = self._accumulator.published_total

        if changed:
            self._storage.async_update(self._group_id, self._accumulator.snapshot())

        self._attr_available = bool(self._weights) and can_publish and value is not None
        self._attr_native_value = value if self._attr_available else None
        self._storage.async_set_energy_deviation(
            self._group_id, self._energy_deviation(readings.keys())
        )
        self._async_update_source_status(
            readings.keys(),
            pending=pending_reports,
            state=(
                SourceStatusState.WAITING_FOR_REPORTS
                if self._waiting_for_reports
                else None
            ),
        )
        self._async_update_repair(self.hass)

    def _energy_deviation(self, available: Collection[str]) -> float | None:
        """Return published energy minus the last trusted readings of all meters."""
        if len(available) != len(self._weights) or self._accumulator.pending_reports:
            return None
        return energy_deviation(
            self._attr_native_value,
            (
                self._weights[ref] * self._accumulator.meters[ref]["value"]
                for ref in available
            ),
        )


class PowerContinuationSensor(HistorySensor[HistoryState]):
    """Keep the previous power series and publish only the current meter's watts."""

    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 1

    def __init__(self, entry: ElectricGroupsEntry, group: ConfigSubentry) -> None:
        """Use the current meter's registry reference for live readings."""
        super().__init__(entry, group, None, SensorDeviceClass.POWER)
        self._meter_ref = next(iter(self._weights))

    @callback
    def async_finish_pair(self) -> None:
        """Publish the latest watts once the joint import has committed."""
        self._waiting_for_history = False
        self._pending_rebuild_id = None
        self._async_refresh()
        self.async_write_ha_state()

    async def _async_initial_history(
        self, recorder: Recorder, *, replacement: str | None = None
    ) -> HistoryState | None:
        """Import once and reuse the sensor's own series on later meter changes."""
        entity_id = self.entity_id
        previous = self._previous_statistic
        current = self._source_ids.get(self._meter_ref)
        pending = self._storage.states.get(self._group_id)

        def import_if_current(instance: Recorder) -> bool:
            """Skip superseded requests before changing any Recorder data."""
            if replacement and not self._has_rebuild_request(replacement):
                return False
            import_power_history(
                instance,
                entity_id,
                previous,
                current,
                retry=pending is not None and not pending["history_imported"],
                replacement=replacement is not None,
            )
            return True

        if pending is None:
            # A reload after the transaction can recognize the committed series.
            self._storage.states[self._group_id] = HistoryState(history_imported=False)
            await self._storage.async_save()
        if not await async_recorder_job(recorder, import_if_current):
            return None
        checkpoint = HistoryState(history_imported=True, history_rebuild_id=replacement)
        self._storage.states[self._group_id] = checkpoint
        await self._storage.async_save()
        return checkpoint

    @callback
    def _async_finish_import(self, checkpoint: HistoryState | None) -> None:
        """Read the latest live value after the Recorder transaction."""
        self._async_refresh()

    @callback
    def _async_refresh(self) -> None:
        """Show the current watts, keeping missing readings distinct from zero."""
        reading = read_measurement(
            self._async_source_state(self._meter_ref), SensorDeviceClass.POWER
        )
        self._attr_available = reading is not None and not self._waiting_for_history
        self._attr_native_value = (
            reading.value if reading and self._attr_available else None
        )
        self._async_update_source_status(
            [self._meter_ref] if reading is not None else [],
            state=SourceStatusState.IMPORTING_HISTORY
            if self._waiting_for_history
            else None,
        )


class GroupPowerSensor(GroupSensor):
    """Add or subtract available power readings in watts."""

    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 1

    @callback
    def _async_refresh(self) -> None:
        """Sum usable readings and report any missing sources or difference base."""
        values: dict[str, float] = {}
        has_base_reading = False
        for ref, weight in self._weights.items():
            reading = read_measurement(
                self._async_source_state(ref), SensorDeviceClass.POWER
            )
            if reading is None:
                continue
            has_base_reading |= weight > 0
            values[ref] = weight * reading.value
        self._attr_available = (
            has_base_reading if self._is_difference else bool(self._weights)
        ) and (not self._require_all_sources or len(values) == len(self._weights))
        self._attr_native_value = (
            fsum(values.values()) if self._attr_available else None
        )
        self._async_update_source_status(
            values.keys(),
            state=(
                SourceStatusState.MISSING_BASE
                if self._is_difference and not has_base_reading
                else None
            ),
        )
