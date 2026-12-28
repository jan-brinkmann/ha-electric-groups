"""Provide virtual electricity meters configured as Home Assistant subentries."""

from collections.abc import Callable
from dataclasses import dataclass, field

from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.storage import Store
from homeassistant.helpers.translation import (
    async_invalidate_translations,
    async_load_integrations,
)
from homeassistant.helpers.typing import ConfigType
from homeassistant.setup import async_when_setup

from .const import (
    CONF_METER_HISTORY,
    CONF_NAME_PREFIXES,
    CONF_REQUIRE_ALL_SOURCES_DEFAULT,
    CONTINUATIONS,
    DEVIATION,
    DOMAIN,
    GROUP_DIFFERENCE,
    MEMBERS_PANEL_PATH,
    NAME,
)
from .history_rebuild import (
    HistoryState,
    async_rebuild_lock,
    async_restore_rebuild_configs,
    rebuild_store,
)
from .members import async_register_members_panel
from .name_prefixes import SIGNAL_NAME_PREFIXES_CHANGED
from .source_status import SourceStatus, source_status_signal
from .sources import continuation_meters

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

_PLATFORMS = [Platform.SENSOR, Platform.SWITCH]
_SAVE_DELAY = 10


@dataclass
class GroupStorage:
    """Share meter checkpoints, availability settings, and live diagnostics."""

    store: Store[dict[str, HistoryState]]
    states: dict[str, HistoryState]
    availability_store: Store[dict[str, bool]]
    require_all_sources: dict[str, bool]
    energy_recovery_callbacks: dict[str, Callable[[], bool]] = field(
        default_factory=dict
    )
    source_statuses: dict[tuple[str, SensorDeviceClass], SourceStatus] = field(
        default_factory=dict
    )
    energy_deviations: dict[str, float] = field(default_factory=dict)

    @callback
    def async_update(self, group_id: str, state: HistoryState) -> None:
        """Schedule a write of the history checkpoint and any live energy totals."""
        self.states[group_id] = state
        self.store.async_delay_save(self.states.copy, _SAVE_DELAY)

    async def async_save(self) -> None:
        """Flush current checkpoints before unloading or committing history."""
        await self.store.async_save(self.states.copy())

    async def async_set_source_availability(
        self, group_id: str, require_all: bool
    ) -> None:
        """Apply and save the switch setting independently of meter checkpoints."""
        self.require_all_sources[group_id] = require_all
        async_dispatcher_send(self.store.hass, availability_signal(group_id))
        await self.async_save_availability()

    async def async_save_availability(self) -> None:
        """Flush settings before a reload or after a switch change."""
        await self.availability_store.async_save(self.require_all_sources.copy())

    @callback
    def async_set_source_status(
        self, group_id: str, kind: SensorDeviceClass, status: SourceStatus | None
    ) -> None:
        """Notify the diagnostic entity when a measurement changes or unloads."""
        key = group_id, kind
        if self.source_statuses.get(key) == status:
            return
        if status is None:
            del self.source_statuses[key]
        else:
            self.source_statuses[key] = status
        async_dispatcher_send(self.store.hass, source_status_signal(group_id, kind))

    @callback
    def async_set_energy_deviation(self, group_id: str, value: float | None) -> None:
        """Publish the deviation or clear it when a comparison is unavailable."""
        if self.energy_deviations.get(group_id) == value:
            return
        if value is None:
            del self.energy_deviations[group_id]
        else:
            self.energy_deviations[group_id] = value
        async_dispatcher_send(self.store.hass, energy_deviation_signal(group_id))


type ElectricGroupsEntry = ConfigEntry[GroupStorage]


def availability_signal(group_id: str) -> str:
    """Return the signal sent when the group's availability setting changes."""
    return f"{DOMAIN}_source_availability_{group_id}"


def energy_deviation_signal(group_id: str) -> str:
    """Return the signal sent when the group's energy deviation changes."""
    return f"{DOMAIN}_{DEVIATION}_{group_id}"


def group_device_info(group: ConfigSubentry) -> DeviceInfo:
    """Identify the group device and link to its current members."""
    model = "Electrical sum group"
    if group.subentry_type == GROUP_DIFFERENCE:
        model = "Electrical difference group"
    elif group.subentry_type in CONTINUATIONS:
        model = "Meter history continuation"
    return DeviceInfo(
        identifiers={(DOMAIN, group.subentry_id)},
        name=group.title,
        manufacturer=NAME,
        model=model,
        entry_type=DeviceEntryType.SERVICE,
        configuration_url=f"homeassistant://{MEMBERS_PANEL_PATH}/{group.subentry_id}",
    )


def _group_store(
    hass: HomeAssistant, entry: ConfigEntry
) -> Store[dict[str, HistoryState]]:
    """Open the storage file belonging to this integration entry."""
    return Store(hass, 1, f"{DOMAIN}.{entry.entry_id}", atomic_writes=True)


def _availability_store(
    hass: HomeAssistant, entry: ConfigEntry
) -> Store[dict[str, bool]]:
    """Open settings storage separately from Recorder import checkpoints."""
    return Store(hass, 1, f"{DOMAIN}.{entry.entry_id}.availability", atomic_writes=True)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Set up the members page when the Home Assistant frontend is available."""
    async_when_setup(hass, "frontend", async_register_members_panel)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ElectricGroupsEntry) -> bool:
    """Load checkpoints and recover confirmed settings before setting up meters."""
    async_invalidate_translations(hass, {DOMAIN})
    await async_load_integrations(hass, {DOMAIN})
    store = _group_store(hass, entry)
    modes_store = _availability_store(hass, entry)
    saved = await store.async_load() or {}
    saved_modes = await modes_store.async_load() or {}
    await async_restore_rebuild_configs(hass, entry, saved)
    for group in entry.subentries.values():
        if group.subentry_type in CONTINUATIONS:
            # Repair incomplete lists as well as configurations predating the panel.
            history = continuation_meters(hass, group.data, group.subentry_type)
            if history == group.data.get(CONF_METER_HISTORY):
                continue
            hass.config_entries.async_update_subentry(
                entry, group, data={**group.data, CONF_METER_HISTORY: history}
            )
    states = {
        group_id: state
        for group_id, state in saved.items()
        if group_id in entry.subentries
    }
    modes = {
        group_id: saved_modes.get(
            group_id, group.data.get(CONF_REQUIRE_ALL_SOURCES_DEFAULT, False)
        )
        for group_id, group in entry.subentries.items()
        if group.subentry_type not in CONTINUATIONS
    }
    entry.runtime_data = GroupStorage(store, states, modes_store, modes)
    if states != saved:
        await entry.runtime_data.async_save()
    if modes != saved_modes:
        await entry.runtime_data.async_save_availability()

    loaded_groups = [group.as_dict() for group in entry.subentries.values()]
    name_prefixes = entry.options.get(CONF_NAME_PREFIXES)

    async def async_entry_updated(
        hass: HomeAssistant, entry: ElectricGroupsEntry
    ) -> None:
        """Publish prefix changes and reload meters after group edits."""
        nonlocal name_prefixes
        prefixes = entry.options.get(CONF_NAME_PREFIXES)
        if prefixes != name_prefixes:
            name_prefixes = prefixes
            async_dispatcher_send(hass, SIGNAL_NAME_PREFIXES_CHANGED)

        if loaded_groups != [group.as_dict() for group in entry.subentries.values()]:
            hass.config_entries.async_schedule_reload(entry.entry_id)

    entry.async_on_unload(entry.add_update_listener(async_entry_updated))
    await hass.config_entries.async_forward_entry_setups(entry, _PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ElectricGroupsEntry) -> bool:
    """Unload the platforms and persist their meter checkpoints and settings."""
    if not await hass.config_entries.async_unload_platforms(entry, _PLATFORMS):
        return False
    await entry.runtime_data.async_save()
    if entry.runtime_data.require_all_sources:
        await entry.runtime_data.async_save_availability()
    return True


async def async_remove_entry(hass: HomeAssistant, entry: ElectricGroupsEntry) -> None:
    """Remove stored checkpoints, settings, and rebuild requests for a deleted entry."""
    await _group_store(hass, entry).async_remove()
    await _availability_store(hass, entry).async_remove()
    async with async_rebuild_lock(hass):
        await rebuild_store(hass, entry.entry_id).async_remove()
