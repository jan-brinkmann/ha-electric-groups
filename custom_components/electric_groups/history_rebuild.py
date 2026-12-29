"""Track history imports and persist confirmed rebuild settings."""

from asyncio import Lock
from typing import Any, NotRequired, TypedDict

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_NAME
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryNotReady, HomeAssistantError
from homeassistant.helpers.storage import Store
from homeassistant.util.hass_dict import HassKey

from .const import CONF_HISTORY_REBUILD_ID, CONF_REBUILD_CONFIG_REVISION, DOMAIN

type RebuildConfigs = dict[str, dict[str, Any]]

_REBUILD_LOCK: HassKey[Lock] = HassKey(f"{DOMAIN}_history_rebuild_lock")


class HistoryState(TypedDict):
    """Track a completed import and the most recent meter change or rebuild."""

    history_imported: bool
    history_rebuild_id: NotRequired[str | None]


@callback
def async_rebuild_lock(hass: HomeAssistant) -> Lock:
    """Serialize rebuild storage and group edits across integration reloads."""
    return hass.data.setdefault(_REBUILD_LOCK, Lock())


def rebuild_store(hass: HomeAssistant, entry_id: str) -> Store[RebuildConfigs]:
    """Open atomic storage for the latest settings of groups with rebuild requests."""
    return Store(hass, 1, f"{DOMAIN}.{entry_id}.rebuilds", atomic_writes=True)


async def async_save_rebuild_configs(
    hass: HomeAssistant, entry_id: str, configs: RebuildConfigs
) -> None:
    """Write settings under the rebuild lock and raise if the write fails."""
    if hass.is_stopping:
        raise HomeAssistantError("Home Assistant is shutting down")
    await rebuild_store(hass, entry_id).async_save(configs)
    # Store can log a write failure without raising it. Read from a fresh instance.
    if await rebuild_store(hass, entry_id).async_load() != configs:
        raise HomeAssistantError("The history rebuild configuration is not saved")


async def async_restore_rebuild_configs(
    hass: HomeAssistant, entry: ConfigEntry, states: dict[str, HistoryState]
) -> None:
    """Recover settings after interrupted config writes and migrate pending requests."""
    async with async_rebuild_lock(hass):
        store = rebuild_store(hass, entry.entry_id)
        saved = await store.async_load() or {}
        configs = {
            group_id: data
            for group_id, data in saved.items()
            if group_id in entry.subentries
        }
        for group_id, group in entry.subentries.items():
            state = states.get(group_id)
            if (
                group_id not in configs
                and (rebuild_id := group.data.get(CONF_HISTORY_REBUILD_ID)) is not None
                and (state is None or state.get("history_rebuild_id") != rebuild_id)
            ):
                configs[group_id] = dict(group.data) | {
                    CONF_REBUILD_CONFIG_REVISION: group.data.get(
                        CONF_REBUILD_CONFIG_REVISION, 0
                    )
                    + 1
                }

        if configs.keys() - saved.keys():
            try:
                await async_save_rebuild_configs(hass, entry.entry_id, configs)
            except HomeAssistantError as err:
                raise ConfigEntryNotReady(
                    "Could not save pending history rebuilds"
                ) from err
        elif configs != saved:
            await store.async_save(configs)

        for group_id, data in configs.items():
            group = entry.subentries.get(group_id)
            # A restart can load older subentry settings after Recorder has committed.
            if (
                group is not None
                and group.data.get(CONF_REBUILD_CONFIG_REVISION, 0)
                < data[CONF_REBUILD_CONFIG_REVISION]
            ):
                hass.config_entries.async_update_subentry(
                    entry, group, title=data[CONF_NAME], data=data
                )
