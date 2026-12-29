"""Control group members and configure measurement availability."""

from collections.abc import Callable
from typing import Any

from homeassistant.components.homeassistant.const import DOMAIN as HOMEASSISTANT_DOMAIN
from homeassistant.components.homeassistant.const import HomeAssistantService
from homeassistant.components.switch import SwitchEntity
from homeassistant.components.switch_as_x.const import DOMAIN as SWITCH_AS_X_DOMAIN
from homeassistant.config_entries import ConfigSubentry
from homeassistant.const import (
    ATTR_ENTITY_ID,
    CONF_ENTITY_ID,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
    EntityStateAttribute,
    Platform,
)
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import (
    EventStateChangedData,
    async_track_state_change_event,
)

from . import ElectricGroupsEntry, GroupStorage, availability_signal, group_device_info
from .const import (
    CONF_DEVICES,
    CONF_REQUIRE_ALL_ON,
    CONF_SOURCES,
    CONTINUATIONS,
    DOMAIN,
    ENTITY_FIELDS,
    GROUP_SUM,
)
from .sources import CONTROL_DOMAINS, device_controls, member_device_ids

_GROUP_SWITCH = "group_switch"
_MEMBERSHIP_CHANGES = {"device_id", "disabled_by", "entity_category", "options"}
_DEFAULTS_INITIALIZED = "group_switch_defaults_initialized"
_VISIBLE_DEFAULT_APPLIED = "group_switch_visible_default_applied"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ElectricGroupsEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add an availability switch to each group and a control switch to sum groups."""
    _async_prepare_group_switches(hass, entry)
    for group in entry.subentries.values():
        if group.subentry_type in CONTINUATIONS:
            continue
        entities: list[SwitchEntity] = [
            RequireAllSourcesSwitch(group, entry.runtime_data)
        ]
        if group.subentry_type == GROUP_SUM:
            entities.append(GroupSwitch(group))
        async_add_entities(entities, config_subentry_id=group.subentry_id)


@callback
def _async_prepare_group_switches(
    hass: HomeAssistant, entry: ElectricGroupsEntry
) -> None:
    """Apply opt-in defaults to existing switches and record new registrations."""
    registry = er.async_get(hass)
    pending: set[str] = set()
    for group in entry.subentries.values():
        if group.subentry_type != GROUP_SUM:
            continue
        unique_id = f"{group.subentry_id}_{_GROUP_SWITCH}"
        if entity_id := registry.async_get_entity_id(
            Platform.SWITCH, DOMAIN, unique_id
        ):
            _async_initialize_group_switch(
                registry, registry.entities[entity_id], migrate=True
            )
        else:
            pending.add(unique_id)

    if not pending:
        return

    @callback
    def async_registration_created(
        event: Event[er.EventEntityRegistryUpdatedData],
    ) -> None:
        """Remember that the registry applied the defaults during registration."""
        if (
            pending
            and event.data["action"] == "create"
            and (entity := registry.async_get(event.data["entity_id"])) is not None
            and entity.platform == DOMAIN
            and entity.domain == Platform.SWITCH
            and entity.unique_id in pending
        ):
            pending.remove(entity.unique_id)
            _async_initialize_group_switch(registry, entity, migrate=False)

    entry.async_on_unload(
        hass.bus.async_listen(
            er.EVENT_ENTITY_REGISTRY_UPDATED, async_registration_created
        )
    )


@callback
def _async_initialize_group_switch(
    registry: er.EntityRegistry, entity: er.RegistryEntry, *, migrate: bool
) -> None:
    """Apply the activation requirement and correct the former hidden default once."""
    options = entity.options.get(DOMAIN, {})
    if options.get(_VISIBLE_DEFAULT_APPLIED):
        return
    if (
        migrate
        and not options.get(_DEFAULTS_INITIALIZED)
        and entity.disabled_by
        in (
            None,
            er.RegistryEntryDisabler.CONFIG_ENTRY,
            er.RegistryEntryDisabler.DEVICE,
        )
    ):
        registry.async_update_entity(
            entity.entity_id, disabled_by=er.RegistryEntryDisabler.INTEGRATION
        )
    if entity.hidden_by is er.RegistryEntryHider.INTEGRATION:
        registry.async_update_entity(entity.entity_id, hidden_by=None)
    registry.async_update_entity_options(
        entity.entity_id,
        DOMAIN,
        {**options, _DEFAULTS_INITIALIZED: True, _VISIBLE_DEFAULT_APPLIED: True},
    )


class GroupSwitch(SwitchEntity):
    """Offer opt-in control of a group's member relays and lights."""

    _attr_entity_registry_enabled_default = False
    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = _GROUP_SWITCH
    _unrecorded_attributes = frozenset({ATTR_ENTITY_ID})

    def __init__(self, group: ConfigSubentry) -> None:
        """Bind the switch to its group and its configured state mode."""
        self._attr_unique_id = f"{group.subentry_id}_{_GROUP_SWITCH}"
        self._attr_device_info = group_device_info(group)
        self._data = group.data
        self._require_all_on = group.data.get(CONF_REQUIRE_ALL_ON, False)
        self._source_refs: set[str] = set().union(
            *group.data[CONF_SOURCES].values(),
            *(group.data.get(field, ()) for field in ENTITY_FIELDS),
        )
        self._member_ids: set[str] = set()
        self._watched_entity_ids: set[str] = set()
        self._control_ids: list[str] = []
        self._unsub_states: Callable[[], None] | None = None

    async def async_added_to_hass(self) -> None:
        """Track member controls and refresh them when the registries change."""
        await super().async_added_to_hass()
        self.async_on_remove(self._async_unsubscribe)
        self.async_on_remove(
            self.hass.bus.async_listen(
                er.EVENT_ENTITY_REGISTRY_UPDATED, self._async_registry_changed
            )
        )
        self.async_on_remove(
            self.hass.bus.async_listen(
                dr.EVENT_DEVICE_REGISTRY_UPDATED, self._async_device_changed
            )
        )
        self._async_bind_controls()

    @callback
    def _async_unsubscribe(self) -> None:
        """Stop watching the previous set of control entities."""
        if self._unsub_states is not None:
            self._unsub_states()
            self._unsub_states = None

    @callback
    def _async_bind_controls(self) -> None:
        """Resolve enabled member controls and prefer lights wrapping their relays."""
        registry = er.async_get(self.hass)
        self._member_ids = member_device_ids(self.hass, self._data, is_difference=False)
        controls = {
            entity_id
            for device_id in self._member_ids
            for entity_id in device_controls(registry, device_id)
        }
        self._watched_entity_ids = controls | {
            entity_id
            for ref in self._source_refs
            if (entity_id := er.async_resolve_entity_id(registry, ref)) is not None
        }
        self._async_unsubscribe()
        targets = set()
        wrapped_relays = set()
        for entity_id in sorted(controls):
            if (relay := self._async_wrapped_relay(registry, entity_id)) is not None:
                if relay in wrapped_relays:
                    continue
                wrapped_relays.add(relay)
            targets.add(entity_id)
        self._control_ids = sorted(targets - wrapped_relays)
        self._attr_extra_state_attributes = {ATTR_ENTITY_ID: self._control_ids}
        if self._control_ids:
            self._unsub_states = async_track_state_change_event(
                self.hass, self._control_ids, self._async_state_changed
            )
        self._async_state_changed()

    @callback
    def _async_wrapped_relay(
        self, registry: er.EntityRegistry, entity_id: str
    ) -> str | None:
        """Resolve the relay behind a Switch as X light, including during setup."""
        entity = registry.entities[entity_id]
        if entity.domain != Platform.LIGHT or entity.platform != SWITCH_AS_X_DOMAIN:
            return None
        ref = entity.options.get(SWITCH_AS_X_DOMAIN, {}).get(CONF_ENTITY_ID)
        if (
            entity.config_entry_id is not None
            and (
                entry := self.hass.config_entries.async_get_entry(
                    entity.config_entry_id
                )
            )
            is not None
        ):
            ref = entry.options.get(CONF_ENTITY_ID, ref)
        return (
            er.async_resolve_entity_id(registry, ref) if isinstance(ref, str) else None
        )

    @callback
    def _async_registry_changed(
        self, event: Event[er.EventEntityRegistryUpdatedData]
    ) -> None:
        """Rebind when a control or selected meter changes its registry entry."""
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
            self._async_bind_controls()

    @callback
    def _async_device_changed(
        self, event: Event[dr.EventDeviceRegistryUpdatedData]
    ) -> None:
        """Rebind when a member is removed or a selected device is restored."""
        action, device_id = event.data["action"], event.data["device_id"]
        if (
            action == "remove"
            and device_id in self._member_ids
            or action == "create"
            and device_id in self._data.get(CONF_DEVICES, ())
        ):
            self._async_bind_controls()

    @callback
    def _async_state_changed(
        self, event: Event[EventStateChangedData] | None = None
    ) -> None:
        """Publish the any/all state using Home Assistant group availability rules."""
        member_states = [
            self.hass.states.get(entity_id) for entity_id in self._control_ids
        ]
        states = {
            state.state if state is not None else STATE_UNAVAILABLE
            for state in member_states
        }
        self._attr_available = bool(states - {STATE_UNAVAILABLE})
        self._attr_assumed_state = any(
            state is not None
            and state.attributes.get(EntityStateAttribute.ASSUMED_STATE)
            for state in member_states
        )
        if self._require_all_on:
            self._attr_is_on = (
                None
                if states & {STATE_UNKNOWN, STATE_UNAVAILABLE}
                else states == {STATE_ON}
            )
        elif STATE_ON in states:
            self._attr_is_on = True
        else:
            self._attr_is_on = False if STATE_OFF in states else None
        if event is not None:
            self.async_set_context(event.context)
        self.async_write_ha_state()

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn on all of the current member controls."""
        await self._async_call_members(HomeAssistantService.TURN_ON)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn off all of the current member controls."""
        await self._async_call_members(HomeAssistantService.TURN_OFF)

    async def _async_call_members(self, service: HomeAssistantService) -> None:
        """Forward the command and its context to the relays and lights together."""
        if self._control_ids:
            await self.hass.services.async_call(
                HOMEASSISTANT_DOMAIN,
                service,
                {ATTR_ENTITY_ID: self._control_ids},
                blocking=True,
                context=self._context,
            )


class RequireAllSourcesSwitch(SwitchEntity):
    """Require complete energy and power readings for their respective sensors."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "require_all_measurement_sources"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, group: ConfigSubentry, storage: GroupStorage) -> None:
        """Bind the switch and its persisted setting to a single group."""
        self._group_id = group.subentry_id
        self._storage = storage
        self._attr_is_on = storage.require_all_sources.get(self._group_id, False)
        # Keep the registry entry of the original energy-only switch.
        self._attr_unique_id = f"{self._group_id}_require_all_energy_sources"
        self._attr_device_info = group_device_info(group)

    async def async_added_to_hass(self) -> None:
        """Publish setting changes before waiting on storage writes."""
        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                availability_signal(self._group_id),
                self._async_setting_changed,
            )
        )

    @callback
    def _async_setting_changed(self) -> None:
        """Reflect the group's current setting in the switch state."""
        self._attr_is_on = self._storage.require_all_sources.get(self._group_id, False)
        self.async_write_ha_state()

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Require all configured sources for each measurement."""
        await self._storage.async_set_source_availability(self._group_id, True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Allow each sensor to operate with its available sources."""
        await self._storage.async_set_source_availability(self._group_id, False)
