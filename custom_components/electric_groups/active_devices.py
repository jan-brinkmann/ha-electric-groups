"""Count the group members known to be switched on."""

from collections.abc import Callable
from math import isclose

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigSubentry
from homeassistant.const import (
    ATTR_UNIT_OF_MEASUREMENT,
    STATE_OFF,
    STATE_ON,
    UnitOfPower,
)
from homeassistant.core import Event, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.event import (
    EventStateChangedData,
    async_track_state_change_event,
)

from .const import (
    ACTIVE_DEVICES,
    ATTR_DEVICE_DETECTION_ISSUES,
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
    """Publish the active-member count and identify members with unknown states."""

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
        self._controls: dict[str, list[str]] = {}
        self._power_inputs: dict[str, tuple[str, float]] = {}
        self._input_issues: dict[str, str] = {}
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
        """Resolve the current controls and threshold entities for group members."""
        registry = er.async_get(self.hass)
        self._member_ids = member_device_ids(
            registry, self._data, is_difference=self._is_difference
        )
        current_thresholds: dict[str, tuple[er.RegistryEntry, float]] = {}
        for saved_device_id, threshold in self._thresholds.items():
            entity = registry.async_get(threshold["entity_id"])
            if (
                entity is None
                or (device_id := entity.device_id) is None
                or device_id not in self._member_ids
            ):
                continue
            # If overrides converge on one member, prefer its own saved threshold.
            if device_id == saved_device_id or device_id not in current_thresholds:
                current_thresholds[device_id] = entity, threshold["watts"]

        # A saved override still suppresses relay detection if the sensor disappears.
        switchable_members = self._member_ids.difference(
            self._thresholds, current_thresholds
        )
        self._controls = {
            device_id: controls
            for device_id in switchable_members
            if (controls := device_controls(registry, device_id))
        }
        self._power_inputs = {
            device_id: (entity.entity_id, watts)
            for device_id, (entity, watts) in current_thresholds.items()
            if not entity.disabled
        }
        self._input_issues = {
            device_id: "unconfigured"
            if device_id in switchable_members
            else "unavailable"
            for device_id in self._member_ids.difference(
                self._controls, self._power_inputs
            )
        }

        inputs = {entity_id for entity_id, _ in self._power_inputs.values()}.union(
            *self._controls.values()
        )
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
        """Publish changes to the count or to the members with unknown states."""
        previous = self._attr_native_value, self.extra_state_attributes
        self._async_refresh()
        if previous != (self._attr_native_value, self.extra_state_attributes):
            self.async_write_ha_state()

    @callback
    def _async_refresh(self) -> None:
        """Count confirmed-on members and identify unresolved switch or power states."""
        states = self.hass.states
        count = 0
        issues = self._input_issues.copy()
        for device_id, controls in self._controls.items():
            values = {
                state.state if (state := states.get(entity_id)) is not None else None
                for entity_id in controls
            }
            if STATE_ON in values:
                count += 1
            elif values != {STATE_OFF}:
                issues[device_id] = "unavailable"

        for device_id, (entity_id, watts) in self._power_inputs.items():
            state = states.get(entity_id)
            if (
                state is None
                or (reading := read_measurement(state, SensorDeviceClass.POWER)) is None
            ):
                issues[device_id] = "unavailable"
                continue
            # Allow roundoff of a few floating-point steps only after conversion.
            if reading.value >= watts or (
                state.attributes[ATTR_UNIT_OF_MEASUREMENT] != UnitOfPower.WATT
                and isclose(reading.value, watts, rel_tol=1e-15)
            ):
                count += 1
        self._attr_native_value = count
        self._attr_extra_state_attributes = {ATTR_DEVICE_DETECTION_ISSUES: issues}
