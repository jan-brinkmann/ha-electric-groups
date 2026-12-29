"""Resolve group selections and normalize meter readings."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from math import isfinite
from typing import Any, TypedDict

from homeassistant.components.sensor import (
    ATTR_LAST_RESET,
    ATTR_STATE_CLASS,
    SensorDeviceClass,
    SensorStateClass,
)
from homeassistant.components.sensor import (
    DOMAIN as SENSOR_DOMAIN,
)
from homeassistant.const import ATTR_DEVICE_CLASS, ATTR_UNIT_OF_MEASUREMENT, Platform
from homeassistant.core import HomeAssistant, State, callback, split_entity_id
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from .const import (
    ATTR_HISTORY_REBUILD_ID,
    CONF_BASE_DEVICE,
    CONF_DEVICES,
    CONF_METER_HISTORY,
    CONF_POWER_ENTITIES,
    CONF_PREVIOUS_STATISTIC,
    CONF_PREVIOUS_STATISTICS,
    CONF_SOURCES,
    CONTINUATIONS,
    DOMAIN,
    ENTITY_FIELDS,
    LEGACY_CONTINUATIONS,
    MEASUREMENTS,
)

CONTROL_DOMAINS = (Platform.SWITCH, Platform.LIGHT)
ON_OFF_DOMAINS = frozenset(
    (
        *CONTROL_DOMAINS,
        Platform.BINARY_SENSOR,
        Platform.FAN,
        Platform.HUMIDIFIER,
        Platform.REMOTE,
        Platform.SIREN,
        Platform.UPDATE,
        "automation",
        "input_boolean",
        "script",
    )
)

type SourceWeights = dict[str, int]


class MeterSnapshot(TypedDict):
    """Keep enough registry information to identify a meter after its removal."""

    registry_id: str | None
    entity_id: str | None
    name: str | None
    device_id: str | None
    device_name: str | None


type MeterHistory = dict[SensorDeviceClass, list[MeterSnapshot]]


@callback
def meter_snapshot(
    hass: HomeAssistant, ref: str, previous: MeterSnapshot | None = None
) -> MeterSnapshot:
    """Resolve the current registry names or retain the last known meter details."""
    registry = er.async_get(hass)
    if (entity := registry.async_get(ref)) is None:
        if previous is not None:
            return previous
        return MeterSnapshot(
            registry_id=None,
            entity_id=er.async_resolve_entity_id(registry, ref),
            name=None,
            device_id=None,
            device_name=None,
        )
    device_id = entity.device_id or (previous["device_id"] if previous else None)
    device_name = previous["device_name"] if previous else None
    if device_id and (
        device := dr.async_get(hass).async_get(
            device_id, include_composite_devices=False
        )
    ):
        device_name = device.name_by_user or device.name
    return MeterSnapshot(
        registry_id=entity.id,
        entity_id=entity.entity_id,
        name=entity.name or entity.original_name,
        device_id=device_id,
        device_name=device_name,
    )


@callback
def continuation_meters(
    hass: HomeAssistant, data: Mapping[str, Any], group_type: str
) -> MeterHistory:
    """Recover missing predecessors and end each list with the current source."""
    stored = data.get(CONF_METER_HISTORY, {})
    statistics = dict(data.get(CONF_PREVIOUS_STATISTICS, {}))
    sources = data.get(CONF_SOURCES, {})
    if statistic := data.get(CONF_PREVIOUS_STATISTIC):
        legacy_kind = LEGACY_CONTINUATIONS.get(group_type)
        if legacy_kind is not None:
            statistics.setdefault(legacy_kind, statistic)
        elif len(active := [kind for kind, weights in sources.items() if weights]) == 1:
            statistics.setdefault(active[0], statistic)
    history = {}
    for kind, weights in sources.items():
        if not weights:
            continue
        meters = [
            meter_snapshot(hass, meter["registry_id"], meter)
            if meter["registry_id"]
            else meter
            for meter in stored.get(kind, ())
        ]
        if not meters:
            meters.append(meter_snapshot(hass, next(iter(weights))))
        if len(meters) == 1 and (statistic := statistics.get(kind)):
            previous = meter_snapshot(hass, statistic)
            if previous["entity_id"] != meters[0]["entity_id"]:
                meters.insert(0, previous)
        history[kind] = meters
    return history


class PowerThreshold(TypedDict):
    """The selected power entity reference and its inclusive threshold in watts."""

    entity_id: str
    watts: float


@dataclass(frozen=True)
class Reading:
    """A normalized meter value with its optional reset and rebuild markers."""

    value: float
    last_reset: float | None = None
    history_rebuild_id: str | None = None


@callback
def source_class(hass: HomeAssistant, entity_id: str) -> SensorDeviceClass | None:
    """Return the supported measurement class, including for offline sensors."""
    if split_entity_id(entity_id)[0] != SENSOR_DOMAIN:
        return None
    state = hass.states.get(entity_id)
    attributes = state.attributes if state is not None else {}
    entry = er.async_get(hass).async_get(entity_id)
    if entry is not None and entry.disabled:
        return None
    device_class = attributes.get(ATTR_DEVICE_CLASS)
    unit = attributes.get(ATTR_UNIT_OF_MEASUREMENT)
    if entry is not None:
        device_class = device_class or entry.device_class or entry.original_device_class
        unit = unit or entry.unit_of_measurement
    if not isinstance(device_class, str) or device_class not in MEASUREMENTS:
        return None
    kind = SensorDeviceClass(device_class)
    if not isinstance(unit, str) or unit not in MEASUREMENTS[kind][0].VALID_UNITS:
        return None
    if kind == SensorDeviceClass.ENERGY and attributes.get(ATTR_STATE_CLASS) not in (
        None,
        SensorStateClass.TOTAL,
        SensorStateClass.TOTAL_INCREASING,
    ):
        return None
    return kind


@callback
def entity_reference(registry: er.EntityRegistry, entity_id: str) -> str:
    """Use a stable registry ID when the entity has one."""
    entry = registry.async_get(entity_id)
    return entry.id if entry is not None else entity_id


@callback
def device_sources(
    hass: HomeAssistant, device_id: str
) -> dict[SensorDeviceClass, set[str]]:
    """Find device meters, excluding continuations of those same readings."""
    registry = er.async_get(hass)
    sources = {device_class: set() for device_class in MEASUREMENTS}
    for entry in er.async_entries_for_device(registry, device_id):
        if (
            entry.platform == DOMAIN
            and entry.config_entry_id is not None
            and entry.config_subentry_id is not None
            and (config := hass.config_entries.async_get_entry(entry.config_entry_id))
            and (group := config.subentries.get(entry.config_subentry_id))
            and group.subentry_type in CONTINUATIONS
        ):
            continue
        if (device_class := source_class(hass, entry.entity_id)) is not None:
            sources[device_class].add(entry.id)
    return sources


@callback
def device_controls(registry: er.EntityRegistry, device_id: str) -> list[str]:
    """Find enabled relays and lights used for regular device operation."""
    return [
        entity.entity_id
        for entity in er.async_entries_for_device(registry, device_id)
        if entity.domain in CONTROL_DOMAINS
        and entity.entity_category is None
        and entity.platform != DOMAIN
    ]


@callback
def member_device_ids(
    hass: HomeAssistant, data: Mapping[str, Any], *, is_difference: bool
) -> set[str]:
    """Resolve registered devices for selected members and exclude the base."""
    registry = er.async_get(hass)
    members: set[str] = set()
    for device_id in data.get(CONF_DEVICES, ()):
        # A saved device ID can refer to multiple devices after a registry split.
        current_ids = {
            entity.device_id
            for entity in er.async_entries_for_device(
                registry, device_id, include_disabled_entities=True
            )
            if entity.device_id is not None
        }
        members.update(current_ids or {device_id})
    bases = {data.get(CONF_BASE_DEVICE)} if is_difference else set()
    for field, kind in ENTITY_FIELDS.items():
        selections = dict.fromkeys(data.get(field, ()), -1) | data[CONF_SOURCES][kind]
        for ref, weight in selections.items():
            if (entity := registry.async_get(ref)) and entity.device_id is not None:
                (bases if is_difference and weight > 0 else members).add(
                    entity.device_id
                )
    devices = dr.async_get(hass)
    return {
        device_id
        for device_id in members - bases
        if devices.async_get(device_id, include_composite_devices=False) is not None
    }


@callback
def member_power_entities(
    hass: HomeAssistant, data: Mapping[str, Any], *, is_difference: bool
) -> set[str]:
    """Find selected power sources assigned to non-base member devices."""
    registry = er.async_get(hass)
    members = member_device_ids(hass, data, is_difference=is_difference)
    power = SensorDeviceClass.POWER
    refs = set(data.get(CONF_POWER_ENTITIES, ())) | data[CONF_SOURCES][power].keys()
    # Whole-device selections also supply power for detection in energy-only groups.
    for device_id in data.get(CONF_DEVICES, ()):
        refs.update(device_sources(hass, device_id)[power])
    return {
        entity.entity_id
        for ref in refs
        if (entity := registry.async_get(ref)) is not None
        and entity.device_id in members
        and source_class(hass, entity.entity_id) == power
    }


def read_measurement(
    state: State | None, device_class: SensorDeviceClass
) -> Reading | None:
    """Convert a usable reading to kWh or W and pass through its rebuild marker."""
    if state is None:
        return None
    converter, target_unit = MEASUREMENTS[device_class]
    unit = state.attributes.get(ATTR_UNIT_OF_MEASUREMENT)
    if not isinstance(unit, str) or unit not in converter.VALID_UNITS:
        return None
    try:
        value = converter.convert(float(state.state), unit, target_unit)
    except ValueError:
        return None
    if not isfinite(value):
        return None

    reset = state.attributes.get(ATTR_LAST_RESET)
    if isinstance(reset, str):
        reset = dt_util.parse_datetime(reset)
    rebuild_id = state.attributes.get(ATTR_HISTORY_REBUILD_ID)
    return Reading(
        value,
        dt_util.as_utc(reset).timestamp() if isinstance(reset, datetime) else None,
        rebuild_id if isinstance(rebuild_id, str) else None,
    )
