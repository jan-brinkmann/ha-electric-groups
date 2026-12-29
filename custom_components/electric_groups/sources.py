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
    BASE_DISPLAY_KEYS,
    CONF_BASE_DEVICE,
    CONF_BASE_SOURCES,
    CONF_DEVICES,
    CONF_POWER_ENTITIES,
    CONF_SOURCES,
    DOMAIN,
    ENTITY_FIELDS,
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
    """Identify compatible meters, including offline ones, excluding displays."""
    if split_entity_id(entity_id)[0] != SENSOR_DOMAIN:
        return None
    state = hass.states.get(entity_id)
    attributes = state.attributes if state is not None else {}
    entry = er.async_get(hass).async_get(entity_id)
    if entry is not None and (
        entry.disabled
        or (
            entry.platform == DOMAIN
            and entry.translation_key in BASE_DISPLAY_KEYS.values()
        )
    ):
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
    """Find all enabled energy and power sensors on a device."""
    registry = er.async_get(hass)
    sources = {device_class: set() for device_class in MEASUREMENTS}
    for entry in er.async_entries_for_device(registry, device_id):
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
def base_source_refs(data: Mapping[str, Any], *, is_difference: bool) -> set[str]:
    """Use saved references for sum bases and positive weights for differences."""
    if not is_difference:
        return set(data.get(CONF_BASE_SOURCES, ()))
    return {
        ref
        for weights in data[CONF_SOURCES].values()
        for ref, weight in weights.items()
        if weight > 0
    }


@callback
def async_base_device(
    hass: HomeAssistant, data: Mapping[str, Any], *, is_difference: bool
) -> dr.AnyDeviceEntry | None:
    """Resolve the base device, following its meters after a registry split."""
    if not (base_id := data.get(CONF_BASE_DEVICE)):
        return None
    devices = dr.async_get(hass)
    if base := devices.async_get(base_id, include_composite_devices=False):
        return base

    registry = er.async_get(hass)
    refs = base_source_refs(data, is_difference=is_difference)
    for kind in MEASUREMENTS:
        for ref in data[CONF_SOURCES][kind]:
            if ref not in refs or (entity := registry.async_get(ref)) is None:
                continue
            if entity.device_id and (
                base := devices.async_get(
                    entity.device_id, include_composite_devices=False
                )
            ):
                return base
    return None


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
    bases = {data.get(CONF_BASE_DEVICE)}
    base_refs = base_source_refs(data, is_difference=is_difference)
    for field, kind in ENTITY_FIELDS.items():
        selections = set(data.get(field, ())) | data[CONF_SOURCES][kind].keys()
        for ref in selections:
            if (entity := registry.async_get(ref)) and entity.device_id is not None:
                (bases if ref in base_refs else members).add(entity.device_id)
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
