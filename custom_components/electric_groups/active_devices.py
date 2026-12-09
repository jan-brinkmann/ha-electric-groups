"""Count the group members known to be switched on."""

from collections.abc import Callable

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigSubentry
from homeassistant.const import STATE_ON
from homeassistant.core import Event, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.event import (
    EventStateChangedData,
    async_track_state_change_event,
)

from .const import (
    ACTIVE_DEVICES,
    CONF_POWER_THRESHOLDS,
    CONF_SOURCES,
    ENTITY_FIELDS,
    GROUP_DIFFERENCE,
)
from .sources import (
    CONTROL_DOMAINS,
    PowerThreshold,
    device_controls,
    member_device_ids,
    read_measurement,
)

_MEMBERSHIP_CHANGES = {"device_id", "disabled_by", "entity_category"}


class GroupActiveDevicesSensor(SensorEntity):
    """Publish the number of distinct members whose controls or power indicate on."""

    _attr_has_entity_name = True
    _attr_icon = "mdi:power-plug"
    _attr_native_value = 0
    _attr_should_poll = False
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 0
    _attr_translation_key = ACTIVE_DEVICES

    def __init__(self, group: ConfigSubentry, device_info: DeviceInfo) -> None:
        """Keep the saved membership and overrides for this group's lifetime."""
        self._attr_device_info = device_info
        self._attr_unique_id = f"{group.subentry_id}_{ACTIVE_DEVICES}"
        self._data = group.data
        self._is_difference = group.subentry_type == GROUP_DIFFERENCE
        self._thresholds: dict[str, PowerThreshold] = group.data.get(
            CONF_POWER_THRESHOLDS, {}
        )
        self._source_refs: set[str] = set().union(
            *group.data[CONF_SOURCES].values(),
            *(group.data.get(field, ()) for field in ENTITY_FIELDS),
            (threshold["entity_id"] for threshold in self._thresholds.values()),
        )
        self._member_ids: set[str] = set()
        self._watched_entity_ids: set[str] = set()
        self._controls: list[list[str]] = []
        self._power_inputs: dict[str, float] = {}
        self._unsub_states: Callable[[], None] | None = None

    async def async_added_to_hass(self) -> None:
        """Discover the current inputs and follow changes until the group unloads."""
        await super().async_added_to_hass()
        self.async_on_remove(self._async_unsubscribe)
        self.async_on_remove(
            self.hass.bus.async_listen(
                er.EVENT_ENTITY_REGISTRY_UPDATED, self._async_registry_changed
            )
        )
        self._async_subscribe()
        self._async_refresh()

    @callback
    def _async_unsubscribe(self) -> None:
        """Remove the listeners for the previous input entity IDs."""
        if self._unsub_states is not None:
            self._unsub_states()
            self._unsub_states = None

    @callback
    def _async_subscribe(self) -> None:
        """Resolve one threshold or the eligible switches and lights for each member."""
        registry = er.async_get(self.hass)
        self._member_ids = member_device_ids(
            registry, self._data, is_difference=self._is_difference
        )
        self._controls = []
        self._power_inputs = {}
        for device_id in self._member_ids:
            if (threshold := self._thresholds.get(device_id)) is None:
                if controls := device_controls(registry, device_id):
                    self._controls.append(controls)
            elif (
                (entity := registry.async_get(threshold["entity_id"])) is not None
                and entity.device_id == device_id
                and not entity.disabled
            ):
                self._power_inputs[entity.entity_id] = threshold["watts"]

        inputs = set(self._power_inputs).union(*self._controls)
        self._watched_entity_ids = inputs | {
            entity_id
            for ref in self._source_refs
            if (entity_id := er.async_resolve_entity_id(registry, ref)) is not None
        }
        self._async_unsubscribe()
        if inputs:
            self._unsub_states = async_track_state_change_event(
                self.hass, inputs, self._async_state_changed
            )

    @callback
    def _async_registry_changed(
        self, event: Event[er.EventEntityRegistryUpdatedData]
    ) -> None:
        """Rebind when the registry changes a source or a member control."""
        data = event.data
        entity_id = data["entity_id"]
        old_entity_id = data.get("old_entity_id")
        if (
            data["action"] == "update"
            and old_entity_id is None
            and _MEMBERSHIP_CHANGES.isdisjoint(data["changes"])
        ):
            return
        entity = er.async_get(self.hass).async_get(entity_id)
        if (
            entity_id in self._watched_entity_ids
            or old_entity_id in self._watched_entity_ids
            or (
                entity is not None
                and (
                    entity.id in self._source_refs
                    or (
                        entity.device_id in self._member_ids
                        and entity.domain in CONTROL_DOMAINS
                    )
                )
            )
        ):
            self._async_subscribe()
            self._async_state_changed()

    @callback
    def _async_state_changed(
        self, _event: Event[EventStateChangedData] | None = None
    ) -> None:
        """Publish only when the number of known-on devices changes."""
        previous = self._attr_native_value
        self._async_refresh()
        if self._attr_native_value != previous:
            self.async_write_ha_state()

    @callback
    def _async_refresh(self) -> None:
        """Count each device once, using only live on states or valid power readings."""
        states = self.hass.states
        count = sum(
            any(states.is_state(entity_id, STATE_ON) for entity_id in controls)
            for controls in self._controls
        )
        for entity_id, watts in self._power_inputs.items():
            reading = read_measurement(states.get(entity_id), SensorDeviceClass.POWER)
            if reading is not None and reading.value >= watts:
                count += 1
        self._attr_native_value = count
