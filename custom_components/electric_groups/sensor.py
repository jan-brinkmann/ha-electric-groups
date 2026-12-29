"""Publish group energy, power, active-device counts, and diagnostics."""

import logging
from asyncio import Event as AsyncEvent
from asyncio import Task, gather, shield
from collections.abc import Callable, Collection
from datetime import datetime
from functools import partial
from math import fsum
from typing import Any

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
)
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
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
    BASE_DISPLAY_KEYS,
    CONF_HISTORY_REBUILD_ID,
    CONF_IMPORT_HISTORY,
    CONF_MEMBER_WINDOWS,
    CONF_SHOW_ON_BASE_DEVICE,
    CONF_SOURCES,
    DEVIATION,
    DOMAIN,
    GROUP_DIFFERENCE,
    ISSUE_PENDING_ENERGY_REPORTS,
    MEASUREMENTS,
)
from .energy import (
    EnergyAccumulator,
    EnergyGap,
    EnergyPoint,
    EnergyState,
    energy_deviation,
    signed_reading,
)
from .history_rebuild import rebuild_store
from .interpolation import fill_energy_gap, find_recorded_energy_gaps
from .membership import MembershipWindow, async_track_membership, source_windows
from .source_status import SourceStatus, SourceStatusState
from .sources import Reading, SourceWeights, async_base_device, read_measurement
from .statistics import (
    DisplayHistory,
    async_recorder_job,
    async_wait_for_recorder,
    display_id_in_use,
    prepare_history,
    rebuild_history,
    sync_energy_display,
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
    """Set up each group and its optional readings on the existing base device."""
    registry = er.async_get(hass)
    for group in entry.subentries.values():
        device_info = group_device_info(group)
        is_difference = group.subentry_type == GROUP_DIFFERENCE
        base = (
            async_base_device(hass, group.data, is_difference=is_difference)
            if group.data.get(CONF_SHOW_ON_BASE_DEVICE)
            else None
        )
        # Reserve the diagnostic's entity ID before energy history can be imported.
        entities: list[SensorEntity] = [
            GroupEnergyDeviationSensor(group, device_info, entry.runtime_data),
        ]
        power_sources = group.data[CONF_SOURCES][SensorDeviceClass.POWER]
        measurements = {SensorDeviceClass.ENERGY}
        if not is_difference or any(weight > 0 for weight in power_sources.values()):
            measurements.add(SensorDeviceClass.POWER)
        for kind, display_key in BASE_DISPLAY_KEYS.items():
            display = (
                GroupBaseDisplaySensor(group, base, kind)
                if base is not None and kind in measurements
                else None
            )
            if kind in measurements:
                entities.append(
                    GroupEnergySensor(
                        entry,
                        group,
                        device_info,
                        display.registration_done if display is not None else None,
                    )
                    if kind == SensorDeviceClass.ENERGY
                    else GroupPowerSensor(group, device_info, kind, entry.runtime_data)
                )
            elif entity_id := registry.async_get_entity_id(
                "sensor", DOMAIN, f"{group.subentry_id}_{kind}"
            ):
                registry.async_remove(entity_id)

            if display is not None:
                entities.append(display)
            elif entity_id := registry.async_get_entity_id(
                "sensor", DOMAIN, f"{group.subentry_id}_{display_key}"
            ):
                registry.async_remove(entity_id)
        entities.extend(
            GroupSourceStatusSensor(group, device_info, kind, entry.runtime_data)
            for kind in MEASUREMENTS
        )
        entities.append(GroupActiveDevicesSensor(group, device_info))
        async_add_entities(entities, config_subentry_id=group.subentry_id)


class GroupBaseDisplaySensor(SensorEntity):
    """Follow a group reading and expose energy history on the base device."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_available = False

    def __init__(
        self, group: ConfigSubentry, base: dr.AnyDeviceEntry, kind: SensorDeviceClass
    ) -> None:
        """Attach to the original device without registering a new device identity."""
        self.device_entry = base
        self._attr_translation_key = BASE_DISPLAY_KEYS[kind]
        self._attr_unique_id = f"{group.subentry_id}_{self._attr_translation_key}"
        self._attr_translation_placeholders = {"group": group.title}
        self._attr_device_class = kind
        self._attr_native_unit_of_measurement = MEASUREMENTS[kind][1]
        if kind == SensorDeviceClass.ENERGY:
            # History uses hourly statistics beyond Recorder's state retention.
            self._attr_state_class = SensorStateClass.TOTAL
        self._attr_suggested_display_precision = (
            3 if kind == SensorDeviceClass.ENERGY else 1
        )
        self._source_unique_id = f"{group.subentry_id}_{kind}"
        self.registration_done = AsyncEvent()
        self._unsub_source: Callable[[], None] | None = None

    async def async_prepare_to_add_to_hass(self) -> None:
        """Avoid reusing a deleted sensor's recorded ID before the first state write."""
        # Also release the group's history job if Core skips a disabled display.
        self.async_on_remove(self.registration_done.set)
        await super().async_prepare_to_add_to_hass()
        if self._attr_device_class != SensorDeviceClass.ENERGY:
            return
        registry = er.async_get(self.hass)
        if registry.async_get_entity_id("sensor", DOMAIN, self._attr_unique_id):
            return
        base = self.device_entry
        assert base is not None
        name = base.name_by_user or base.name or ""
        suggested = f"{name} {self.suggested_object_id}"
        recorder = get_instance(self.hass)
        reserved: set[str] = set()
        # Recorder's task queue waits for HA startup. Use a read-only executor
        # query here so entity registration can also run during startup.
        while True:
            candidate = registry.async_get_available_entity_id(
                "sensor", suggested, reserved_entity_ids=reserved
            )
            if not await recorder.async_add_executor_job(
                display_id_in_use, recorder, candidate
            ):
                if reserved:
                    self.entity_id = candidate
                return
            reserved.add(candidate)

    async def async_added_to_hass(self) -> None:
        """Follow the group sensor by registry identity across entity renames."""
        await super().async_added_to_hass()
        self.async_on_remove(self._async_unsubscribe)
        self._async_subscribe()
        self.registration_done.set()

    @callback
    def _async_unsubscribe(self) -> None:
        """Release the listeners on the previous group entity ID."""
        if self._unsub_source is not None:
            self._unsub_source()
            self._unsub_source = None

    @callback
    def _async_subscribe(self) -> None:
        """Read the initial value and listen for changes to the published state."""
        self._async_unsubscribe()
        entity_id = er.async_get(self.hass).async_get_entity_id(
            "sensor", DOMAIN, self._source_unique_id
        )
        if entity_id is None:
            self._attr_available = False
            return
        unsub_state = async_track_state_change_event(
            self.hass, entity_id, self._async_state_changed
        )
        unsub_registry = async_track_entity_registry_updated_event(
            self.hass, entity_id, self._async_registry_changed
        )

        @callback
        def unsubscribe() -> None:
            """Stop tracking the group sensor's state and registry entry."""
            unsub_state()
            unsub_registry()

        self._unsub_source = unsubscribe
        self._async_set_reading(self.hass.states.get(entity_id))

    @callback
    def _async_registry_changed(
        self, event: Event[er.EventEntityRegistryUpdatedData]
    ) -> None:
        """Rebind after a rename or mark the display unavailable on removal."""
        if "old_entity_id" in event.data or event.data["action"] == "remove":
            self._async_subscribe()
            self.async_write_ha_state()

    @callback
    def _async_state_changed(self, event: Event[EventStateChangedData]) -> None:
        """Mirror the published value, including availability and history imports."""
        self._async_set_reading(event.data["new_state"])
        # A rebuild can replace the unavailable marker with historical readings.
        # Preserve the group's forced publication of that marker on both entities.
        previous = event.data["old_state"]
        current = event.data["new_state"]
        self._attr_force_update = (
            self._attr_device_class == SensorDeviceClass.ENERGY
            and previous is not None
            and current is not None
            and previous.state == current.state == STATE_UNAVAILABLE
        )
        try:
            self.async_write_ha_state()
        finally:
            self._attr_force_update = False

    @callback
    def _async_set_reading(self, state: State | None) -> None:
        """Normalize the group reading to the display's native unit."""
        reading = read_measurement(state, self._attr_device_class)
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
        """Require a group value and confirmed readings for the comparison."""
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
            else (
                SourceStatusState.WAITING_FOR_REPORTS,
                SourceStatusState.IMPORTING_HISTORY,
            )
        )
        self._attr_options = [
            state.value
            for state in SourceStatusState
            if state not in other_measurement_states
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
        device_info: DeviceInfo,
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
        self._data = group.data
        self._weights: SourceWeights = group.data[CONF_SOURCES][device_class]
        self._active_weights = self._weights
        self._windows: dict[str, MembershipWindow] = {}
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
    def _async_subscribe(self, boundary_time: datetime | None = None) -> None:
        """Resolve source IDs and subscribe to active readings and date changes."""
        self._async_unsubscribe()
        registry = er.async_get(self.hass)
        self._windows = source_windows(
            registry, self._data, self._weights, is_difference=self._is_difference
        )
        inactive, unsubscribe = async_track_membership(
            self.hass, self._windows, self._async_membership_changed, boundary_time
        )
        if unsubscribe is not None:
            self._unsub_sources.append(unsubscribe)
        self._active_weights = (
            {
                ref: weight
                for ref, weight in self._weights.items()
                if ref not in inactive
            }
            if inactive
            else self._weights
        )
        self._source_ids = {
            ref: entity_id
            for ref in self._weights
            if (entity_id := er.async_resolve_entity_id(registry, ref)) is not None
        }
        if self._source_ids:
            self._unsub_sources.append(
                async_track_entity_registry_updated_event(
                    self.hass,
                    list(self._source_ids.values()),
                    self._async_registry_changed,
                )
            )
        active_ids = self._active_entity_ids
        if active_ids:
            self._unsub_sources.append(
                async_track_state_change_event(
                    self.hass, active_ids, self._async_state_changed
                )
            )

    @property
    def _active_entity_ids(self) -> list[str]:
        """Return the resolved IDs of sources eligible for live readings."""
        return [
            entity_id
            for ref, entity_id in self._source_ids.items()
            if ref in self._active_weights
        ]

    @callback
    def _async_membership_changed(self, boundary_time: datetime | None) -> None:
        """Rebase entering meters and refresh power even without a new report."""
        self._async_subscribe(boundary_time)
        self._async_refresh()
        self.async_write_ha_state()

    @callback
    def _async_registry_changed(
        self, event: Event[er.EventEntityRegistryUpdatedData]
    ) -> None:
        """Follow renames, removals and transfers between member devices."""
        if (
            "old_entity_id" in event.data
            or event.data["action"] == "remove"
            or (
                self._data.get(CONF_MEMBER_WINDOWS)
                and "device_id" in event.data.get("changes", {})
            )
        ):
            self._async_membership_changed(None)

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
        missing = self._active_weights.keys() - available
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
            elif not self._active_weights:
                state = SourceStatusState.OUTSIDE_WINDOW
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
                total_sources=len(self._active_weights),
                available_sources=available_sources,
                missing_sources=missing_ids,
                pending_reports=pending_ids,
                unresolved_sources=len(missing) - len(missing_ids),
                outside_window=tuple(
                    sorted(
                        self._source_ids[ref]
                        for ref in self._weights.keys() - self._active_weights.keys()
                        if ref in self._source_ids
                    )
                ),
            ),
        )


class GroupEnergySensor(GroupSensor):
    """Track meter deltas and interpolate gaps after source outages."""

    _attr_state_class = SensorStateClass.TOTAL
    _attr_suggested_display_precision = 3
    _unrecorded_attributes = frozenset({ATTR_HISTORY_REBUILD_ID})

    def __init__(
        self,
        entry: ElectricGroupsEntry,
        group: ConfigSubentry,
        device_info: DeviceInfo,
        display_registration: AsyncEvent | None,
    ) -> None:
        """Restore saved totals or wait for the requested import or rebuild."""
        super().__init__(
            group, device_info, SensorDeviceClass.ENERGY, entry.runtime_data
        )
        self._entry = entry
        self._display_registration = display_registration
        self._group_name = group.title
        self._accumulator = EnergyAccumulator()
        self._base_entity_ids: set[str] = set()
        self._history_task: Task[None] | None = None
        self._rebuild_task: Task[EnergyState | None] | None = None
        self._cancel_retry: Callable[[], None] | None = None
        self._gap_task: Task[None] | None = None
        self._cancel_gap_retry: Callable[[], None] | None = None
        self._check_recorded_gaps = False
        self._repair_issue_id = f"{ISSUE_PENDING_ENERGY_REPORTS}_{self._group_id}"
        self._repair_entity_ids: tuple[str, ...] = ()
        self._cancel_repair_check: Callable[[], None] | None = None
        stored = self._storage.states.get(self._group_id)
        rebuild_id = group.data.get(CONF_HISTORY_REBUILD_ID)
        self._pending_rebuild_id: str | None = (
            rebuild_id
            if rebuild_id is not None
            and (stored is None or stored.get("history_rebuild_id") != rebuild_id)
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
        if stored is not None and not self._waiting_for_history:
            self._accumulator.restore(stored, self._weights)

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
        if self._waiting_for_history or self._data.get(CONF_SHOW_ON_BASE_DEVICE):
            self.async_on_remove(self._async_cancel_history)
            self.async_on_remove(async_at_started(self.hass, self._async_start_history))
            if self._data.get(CONF_SHOW_ON_BASE_DEVICE):
                self.async_on_remove(
                    self.hass.bus.async_listen(
                        er.EVENT_ENTITY_REGISTRY_UPDATED,
                        self._async_display_registry_changed,
                    )
                )
        elif self._accumulator.display_history_id is not None:
            self._accumulator.display_history_id = None
            self._accumulator.display_history_pending = False
            self._storage.async_update(self._group_id, self._accumulator.snapshot())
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

    async def async_will_remove_from_hass(self) -> None:
        """Wait for a dispatched rebuild to finish committing its checkpoint."""
        if self._rebuild_task is not None:
            await gather(self._rebuild_task, return_exceptions=True)
        await super().async_will_remove_from_hass()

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
                        partial(
                            fill_energy_gap,
                            entity_id=self.entity_id,
                            gap=gaps[0],
                            display_entity_id=self._async_display_entity_id(),
                        ),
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
    def _async_subscribe(self, boundary_time: datetime | None = None) -> None:
        """Watch changed states and repeated readings from the group's meters."""
        super()._async_subscribe(boundary_time)
        if self._is_difference:
            self._base_entity_ids = {
                entity_id
                for ref, entity_id in self._source_ids.items()
                if self._weights[ref] > 0
            }
        active_ids = self._active_entity_ids
        if active_ids:
            self._unsub_sources.append(
                async_track_state_report_event(
                    self.hass, active_ids, self._async_state_reported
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

    @callback
    def _async_start_history(self, hass: HomeAssistant) -> None:
        """Start after the platform has registered the optional display sensor."""
        self._history_task = self._entry.async_create_task(
            hass,
            self._async_update_history(),
            "update Electric Groups history",
            eager_start=False,
        )

    @callback
    def _async_cancel_history(self) -> None:
        """Cancel queued history work and retries when the sensor goes away."""
        if self._cancel_retry is not None:
            self._cancel_retry()
        if self._history_task is not None:
            self._history_task.cancel()

    async def _async_update_history(self) -> None:
        """Import or rebuild once, or backfill a newly enabled display in place."""
        entity_id = self.entity_id
        if self._display_registration is not None:
            await self._display_registration.wait()
        try:
            if not self._waiting_for_history:
                await self._async_sync_display()
                return
            if not is_entity_recorded(self.hass, entity_id):
                if self._pending_rebuild_id is not None:
                    raise HomeAssistantError(f"Recorder excludes {entity_id}")
                _LOGGER.warning(
                    "Skipping statistics for %s because Recorder excludes it",
                    entity_id,
                )
            else:
                recorder = get_instance(self.hass)
                if (rebuild_id := self._pending_rebuild_id) is not None:
                    checkpoint = await self._async_rebuild_history(recorder, rebuild_id)
                    if checkpoint is None:
                        return
                else:
                    checkpoint = await self._async_initial_history(recorder)
                self._accumulator.restore(checkpoint, self._weights)
                if self._data.get(CONF_SHOW_ON_BASE_DEVICE):
                    # The group import may have committed before a restart or
                    # before the display was enabled.
                    await self._async_sync_display()
        except (HomeAssistantError, SQLAlchemyError, ValueError) as err:
            _LOGGER.warning(
                "Updating energy history for %s failed. Retrying in %s s: %s",
                entity_id,
                _HISTORY_RETRY_DELAY,
                err,
            )
            self._cancel_retry = async_call_later(
                self.hass, _HISTORY_RETRY_DELAY, self._async_retry_history
            )
            return

        rebuilt = self._pending_rebuild_id is not None
        self._accumulator.history_imported = True
        self._pending_rebuild_id = None
        self._waiting_for_history = False
        self._async_refresh(publish=True)
        self._storage.async_update(self._group_id, self._accumulator.snapshot())
        if not self.available and (rebuilt or self._accumulator.display_history_id):
            # A history write can delete the unavailable state recorded during setup.
            self._attr_force_update = True
            try:
                self.async_write_ha_state()
            finally:
                self._attr_force_update = False
            return
        self.async_write_ha_state()

    @callback
    def _async_display_entity_id(self) -> str | None:
        """Resolve the enabled energy display and respect Recorder exclusions."""
        if not self._data.get(CONF_SHOW_ON_BASE_DEVICE):
            return None
        registry = er.async_get(self.hass)
        key = BASE_DISPLAY_KEYS[SensorDeviceClass.ENERGY]
        entity_id = registry.async_get_entity_id(
            "sensor", DOMAIN, f"{self._group_id}_{key}"
        )
        if (
            entity_id is None
            or registry.entities[entity_id].disabled
            or not is_entity_recorded(self.hass, entity_id)
        ):
            return None
        return entity_id

    @callback
    def _async_display_registry_changed(
        self, event: Event[er.EventEntityRegistryUpdatedData]
    ) -> None:
        """Invalidate the backfill when only the display is disabled or removed."""
        data = event.data
        if data["entity_id"] != self._accumulator.display_history_id:
            return
        if data["action"] == "remove":
            # A removed registry entry no longer reserves its entity ID.
            self._accumulator.display_history_id = None
            self._accumulator.display_history_pending = False
        elif data["action"] == "update" and "disabled_by" in data["changes"]:
            self._accumulator.display_history_pending = True
        else:
            return
        self._storage.async_update(self._group_id, self._accumulator.snapshot())

    @callback
    def _async_display_history(self, display_id: str | None) -> DisplayHistory | None:
        """Identify states published by this display and any completed backfill."""
        if display_id is None:
            return None
        entry = er.async_get(self.hass).entities[display_id]
        return DisplayHistory(
            created_at=entry.created_at.timestamp(),
            synchronized=self._accumulator.display_history_id == display_id,
        )

    async def _async_sync_display(self) -> None:
        """Backfill once per activation without pausing live readings."""
        display_id = self._async_display_entity_id()
        if not is_entity_recorded(self.hass, self.entity_id):
            display_id = None
        if display_id is None:
            if self._accumulator.display_history_id is not None:
                self._accumulator.display_history_pending = True
                self._storage.async_update(self._group_id, self._accumulator.snapshot())
            return
        if (
            self._accumulator.display_history_id == display_id
            and not self._accumulator.display_history_pending
        ):
            return
        synced = await async_recorder_job(
            get_instance(self.hass),
            partial(
                sync_energy_display,
                entity_id=self.entity_id,
                display_entity_id=display_id,
                display_history=self._async_display_history(display_id),
            ),
        )
        if not synced or self._async_display_entity_id() != display_id:
            return
        self._accumulator.display_history_id = display_id
        self._accumulator.display_history_pending = False
        self._storage.async_update(self._group_id, self._accumulator.snapshot())

    def _has_rebuild_request(self, rebuild_id: str) -> bool:
        """Check the current subentry snapshot from either the loop or Recorder."""
        group = self._entry.subentries.get(self._group_id)
        if group is None:
            return False
        data = group.data
        return (
            data.get(CONF_HISTORY_REBUILD_ID) == rebuild_id
            and data[CONF_SOURCES][SensorDeviceClass.ENERGY] == self._weights
            and data.get(CONF_MEMBER_WINDOWS) == self._data.get(CONF_MEMBER_WINDOWS)
            and data.get(CONF_SHOW_ON_BASE_DEVICE)
            == self._data.get(CONF_SHOW_ON_BASE_DEVICE)
        )

    async def _async_rebuild_history(
        self, recorder: Recorder, rebuild_id: str
    ) -> EnergyState | None:
        """Verify the confirmed request is on disk before dispatching Recorder work."""
        if not self._has_rebuild_request(rebuild_id):
            return None
        saved = await rebuild_store(self.hass, self._entry.entry_id).async_load() or {}
        if not self._has_rebuild_request(rebuild_id):
            return None
        saved_data = saved.get(self._group_id, {})
        if (
            saved_data.get(CONF_HISTORY_REBUILD_ID) != rebuild_id
            or saved_data.get(CONF_SOURCES, {}).get(SensorDeviceClass.ENERGY)
            != self._weights
            or saved_data.get(CONF_MEMBER_WINDOWS)
            != self._data.get(CONF_MEMBER_WINDOWS)
            or saved_data.get(CONF_SHOW_ON_BASE_DEVICE)
            != self._data.get(CONF_SHOW_ON_BASE_DEVICE)
        ):
            raise HomeAssistantError(
                "The energy history rebuild configuration is not saved"
            )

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
    ) -> EnergyState | None:
        """Rebuild all recorded group series and save the live energy checkpoint."""
        entity_id = self.entity_id
        deviation_entity_id = self._async_deviation_entity_id()
        display_entity_id = self._async_display_entity_id()
        source_ids = self._source_ids.copy()
        windows = self._windows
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
                display_entity_id=display_entity_id,
                windows=windows,
            )

        checkpoint = await async_recorder_job(recorder, rebuild_if_current)
        if checkpoint is None:
            return None
        self._set_history_source_rebuild_ids(checkpoint, source_rebuild_ids)
        checkpoint["history_rebuild_id"] = rebuild_id
        checkpoint["history_imported"] = True
        if display_entity_id is not None:
            checkpoint["display_history_id"] = display_entity_id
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

    async def _async_initial_history(self, recorder: Recorder) -> EnergyState:
        """Save the meter checkpoint before importing the new group's histories."""
        pending = self._storage.states.get(self._group_id)
        source_rebuild_ids = self._async_source_rebuild_ids()
        history = await async_recorder_job(
            recorder,
            partial(
                prepare_history,
                entity_id=self.entity_id,
                source_ids=self._source_ids.copy(),
                weights=self._weights,
                pending=pending,
                windows=self._windows,
            ),
        )
        if history is not None:
            pending = history.state
            display_entity_id = self._async_display_entity_id()
            self._set_history_source_rebuild_ids(pending, source_rebuild_ids)
            # Keep the checkpoint if Recorder commits before the first live update.
            self._storage.states[self._group_id] = pending
            await self._storage.async_save()
            display_written = await async_recorder_job(
                recorder,
                partial(
                    write_history,
                    entity_id=self.entity_id,
                    history=history,
                    deviation_entity_id=self._async_deviation_entity_id(),
                    display_entity_id=display_entity_id,
                    display_history=self._async_display_history(display_entity_id),
                ),
            )
            if display_written and display_entity_id is not None:
                pending["display_history_id"] = display_entity_id
        assert pending is not None
        return pending

    @callback
    def _async_retry_history(self, _now: object) -> None:
        """Retry a failed history operation while the energy sensor is loaded."""
        self._cancel_retry = None
        self._async_start_history(self.hass)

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
        for ref in self._active_weights:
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
        changed = self._accumulator.retain_sources(self._active_weights, self._windows)
        changed |= self._accumulator.update_availability(
            self._active_weights,
            readings,
            require_all=require_all,
            confirmed_ref=confirmed_ref,
            accept_current_readings=accept_current_readings,
        )
        pending_reports = self._accumulator.pending_reports
        for ref, (reading, increasing) in readings.items():
            if ref not in pending_reports:
                changed |= self._accumulator.update(
                    ref,
                    reading,
                    self._active_weights[ref],
                    increasing,
                    self._windows.get(ref),
                )
        value = (
            self._accumulator.total
            if self._accumulator.meters or (self._windows and not self._active_weights)
            else None
        )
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
        """Compare matching membership periods, freezing the final in-window reading."""
        if (
            (not available and not self._accumulator.expired_readings)
            or len(available) != len(self._active_weights)
            or self._accumulator.pending_reports
        ):
            return None
        return energy_deviation(
            self._attr_native_value,
            [
                *(signed_reading(self._accumulator.meters[ref]) for ref in available),
                *(
                    signed_reading(meter)
                    for meter in self._accumulator.expired_readings.values()
                ),
            ],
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
        for ref, weight in self._active_weights.items():
            reading = read_measurement(
                self._async_source_state(ref), SensorDeviceClass.POWER
            )
            if reading is None:
                continue
            has_base_reading |= weight > 0
            values[ref] = weight * reading.value
        self._attr_available = (
            has_base_reading if self._is_difference else bool(self._weights)
        ) and (
            not self._require_all_sources or len(values) == len(self._active_weights)
        )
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
