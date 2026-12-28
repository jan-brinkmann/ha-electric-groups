"""Expose a group's configured members to its Home Assistant panel."""

from datetime import date, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, TypedDict

import probatio as prob
from homeassistant.components import panel_custom, websocket_api
from homeassistant.components.http import StaticPathConfig
from homeassistant.components.recorder import get_instance
from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.config_entries import ConfigSubentry
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.util import dt as dt_util

from .const import (
    ACTIVE_DEVICES,
    CONF_BASE_DEVICE,
    CONF_NAME_PREFIXES,
    CONF_POWER_THRESHOLDS,
    CONF_SOURCES,
    CONTINUATIONS,
    DEVIATION,
    DOMAIN,
    ENTITY_FIELDS,
    GROUP_DIFFERENCE,
    MEASUREMENTS,
    MEMBERS_PANEL_PATH,
)
from .name_prefixes import (
    DATA_DEFAULT_NAME_PREFIXES,
    SIGNAL_NAME_PREFIXES_CHANGED,
    async_load_default_name_prefixes,
)
from .source_status import source_status_signal
from .sources import SourceWeights, continuation_meters, member_device_ids
from .statistics import async_wait_for_recorder, read_period_energy

if TYPE_CHECKING:
    from . import ElectricGroupsEntry

_MODULE_URL = "/electric_groups_static/members.js"
_GROUP_SYMBOLS_URL = "/electric_groups_static/group-symbols.png"
_PANEL_COMPONENT = "electric-groups-members-panel"
_PREVIOUS_CALENDAR_PERIODS = {
    "yesterday": "today",
    "last_month": "month",
    "last_year": "year",
}
_ROLLING_PERIODS = {
    "last_24_hours": timedelta(hours=24),
    "last_7_days": timedelta(days=7),
    "last_30_days": timedelta(days=30),
    "last_365_days": timedelta(days=365),
}
_UNIT_CONVERSIONS = {
    kind: {
        "unit": target_unit,
        "ratios": {
            unit: converter.get_unit_ratio(unit, target_unit)
            for unit in converter.VALID_UNITS
            if unit is not None
        },
    }
    for kind, (converter, target_unit) in MEASUREMENTS.items()
}

type SensorRole = Literal["base", "add", "subtract", "inactive", "current", "previous"]


class MemberSensor(TypedDict):
    """Describe a configured sensor's device, calculation role, and current issue."""

    entity_id: str
    device_id: str | None
    name: str | None
    registered: bool
    measurement: SensorDeviceClass
    role: SensorRole
    issue: Literal["missing", "pending"] | None


class PreviousMeter(TypedDict):
    """Group historical sensors by device, with a link only for registered devices."""

    device: dict[str, str | None] | None
    sensors: list[MemberSensor]


async def async_register_members_panel(hass: HomeAssistant, _component: str) -> None:
    """Load prefix defaults and register the admin-only panel and commands."""
    await async_load_default_name_prefixes(hass)
    component = Path(__file__).parent
    module = component / "frontend" / "members.js"
    # Give changed JavaScript a new module URL even in an existing browser session.
    content = await hass.async_add_executor_job(module.read_bytes)
    module_url = f"{_MODULE_URL}?v={sha256(content).hexdigest()[:12]}"
    icon = component / "brand" / "icon@2x.png"
    await hass.http.async_register_static_paths(
        [
            StaticPathConfig(_MODULE_URL, str(module), False),
            StaticPathConfig(_GROUP_SYMBOLS_URL, str(icon), False),
        ]
    )
    websocket_api.async_register_command(hass, _async_websocket_members)
    websocket_api.async_register_command(hass, _async_websocket_period_energy)
    await panel_custom.async_register_panel(
        hass,
        frontend_url_path=MEMBERS_PANEL_PATH,
        webcomponent_name=_PANEL_COMPONENT,
        module_url=module_url,
        require_admin=True,
    )


def _device_details(device: dr.AnyDeviceEntry) -> dict[str, str]:
    """Return the target ID and current display name for a device link."""
    return {"id": device.id, "name": device.name_by_user or device.name or device.id}


@callback
def _async_base_device(
    devices: dr.DeviceRegistry,
    entities: er.EntityRegistry,
    base_id: str | None,
    energy_weights: SourceWeights,
) -> dr.AnyDeviceEntry | None:
    """Resolve a linkable base, following its energy sensor after a registry split."""
    if base_id is None:
        return None
    base = devices.async_get(base_id, include_composite_devices=False)
    if base is not None:
        return base

    for ref, weight in energy_weights.items():
        if (
            weight > 0
            and (entry := entities.async_get(ref)) is not None
            and entry.device_id is not None
        ):
            return devices.async_get(entry.device_id, include_composite_devices=False)
    return None


def _sensor_role(weight: int | None, group_type: str) -> SensorRole:
    """Translate a configured weight into the sensor's role in the group."""
    if weight is None:
        return "inactive"
    if group_type in CONTINUATIONS:
        return "current"
    if group_type != GROUP_DIFFERENCE:
        return "add"
    return "base" if weight > 0 else "subtract"


@callback
def _async_member_sensors(
    entities: er.EntityRegistry, entry: ElectricGroupsEntry, group: ConfigSubentry
) -> list[MemberSensor]:
    """Resolve saved selections and annotate them with live source diagnostics."""
    sensors: list[MemberSensor] = []
    storage = getattr(entry, "runtime_data", None)
    statuses = storage.source_statuses if storage is not None else {}
    for field, kind in ENTITY_FIELDS.items():
        status = statuses.get((group.subentry_id, kind))
        missing = set(status.missing_sources) if status else set()
        pending = set(status.pending_reports) if status else set()
        weights = {
            entity_id: weight
            for ref, weight in group.data[CONF_SOURCES][kind].items()
            if (entity_id := er.async_resolve_entity_id(entities, ref)) is not None
        }
        selected = {
            entity_id
            for ref in group.data.get(field, ())
            if (entity_id := er.async_resolve_entity_id(entities, ref)) is not None
        }
        for entity_id in sorted(weights.keys() | selected):
            entity = entities.async_get(entity_id)
            issue: Literal["missing", "pending"] | None = None
            if entity_id in missing:
                issue = "missing"
            elif entity_id in pending:
                issue = "pending"
            sensors.append(
                MemberSensor(
                    entity_id=entity_id,
                    device_id=entity.device_id if entity else None,
                    name=(entity.name or entity.original_name) if entity else None,
                    registered=entity is not None,
                    measurement=kind,
                    role=_sensor_role(weights.get(entity_id), group.subentry_type),
                    issue=issue,
                )
            )
    return sensors


@callback
def _async_previous_meters(
    hass: HomeAssistant, group: ConfigSubentry
) -> list[PreviousMeter]:
    """Show earlier sources without adding them to the live calculation."""
    devices = dr.async_get(hass)
    entities = er.async_get(hass)
    sections: dict[str | None, PreviousMeter] = {}
    history = continuation_meters(hass, group.data, group.subentry_type)
    for kind, meters in history.items():
        for meter in reversed(meters[:-1]):
            entity_id = meter["entity_id"]
            if not entity_id:
                continue
            device_id = meter["device_id"]
            if device_id not in sections:
                device = (
                    devices.async_get(device_id, include_composite_devices=False)
                    if device_id
                    else None
                )
                details = None
                if device is not None:
                    details = _device_details(device)
                elif meter["device_name"]:
                    details = {"id": None, "name": meter["device_name"]}
                sections[device_id] = PreviousMeter(device=details, sensors=[])
            sensors = sections[device_id]["sensors"]
            if any(sensor["entity_id"] == entity_id for sensor in sensors):
                continue
            registry_id = meter["registry_id"]
            sensors.append(
                MemberSensor(
                    entity_id=entity_id,
                    device_id=device_id,
                    name=meter["name"],
                    registered=bool(registry_id and entities.async_get(registry_id)),
                    measurement=kind,
                    role="previous",
                    issue=None,
                )
            )
    return list(sections.values())


@callback
def _async_members(
    hass: HomeAssistant,
    entry: ElectricGroupsEntry,
    group: ConfigSubentry,
    device: dr.DeviceEntry,
) -> dict[str, Any]:
    """Return the group members, enabled readings, and shared name prefixes."""
    devices = dr.async_get(hass)
    entities = er.async_get(hass)
    base_id = group.data.get(CONF_BASE_DEVICE)
    base = _async_base_device(
        devices, entities, base_id, group.data[CONF_SOURCES][SensorDeviceClass.ENERGY]
    )
    sensors = _async_member_sensors(entities, entry, group)
    member_ids = member_device_ids(
        hass, group.data, is_difference=group.subentry_type == GROUP_DIFFERENCE
    )
    members = [
        _device_details(member)
        for device_id in member_ids - {device.id}
        if (member := devices.async_get(device_id, include_composite_devices=False))
        is not None
    ]
    continuation = group.subentry_type in CONTINUATIONS
    return {
        "group": _device_details(device),
        "group_type": group.subentry_type,
        **(
            {
                "continuation": True,
                "previous_meters": _async_previous_meters(hass, group),
            }
            if continuation
            else {}
        ),
        "unit_conversions": _UNIT_CONVERSIONS,
        "name_prefixes": entry.options.get(
            CONF_NAME_PREFIXES, hass.data[DATA_DEFAULT_NAME_PREFIXES]
        ),
        "group_entities": {
            kind: entity_id
            for kind in (*MEASUREMENTS, DEVIATION, ACTIVE_DEVICES)
            if not continuation or group.data[CONF_SOURCES].get(kind)
            if (
                entity_id := entities.async_get_entity_id(
                    "sensor", DOMAIN, f"{group.subentry_id}_{kind}"
                )
            )
            is not None
            and (
                kind not in (DEVIATION, ACTIVE_DEVICES)
                or not entities.entities[entity_id].disabled
            )
        },
        "base": _device_details(base) if base is not None else None,
        "members": sorted(
            members, key=lambda member: (member["name"].casefold(), member["id"])
        ),
        "entities": sorted(
            {
                sensor["entity_id"]
                for sensor in sensors
                if sensor["device_id"] is None
                and sensor["role"] in ("add", "subtract", "current")
            }
        ),
        "inactive_entities": sorted(
            {sensor["entity_id"] for sensor in sensors if sensor["role"] == "inactive"}
        ),
        "sensors": sensors,
    }


@callback
def _async_subscribe_members(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg_id: int,
    entry: ElectricGroupsEntry,
    group: ConfigSubentry,
) -> None:
    """Publish roster, source status, count link, and prefix changes."""
    group_id = group.subentry_id
    devices = dr.async_get(hass)
    entities = er.async_get(hass)
    count_unique_id = f"{group_id}_{ACTIVE_DEVICES}"
    displayed_devices: set[str] = set()
    previous_entities: set[str] = set()

    @callback
    def send_members(_event: Event | None = None) -> None:
        """Publish the current overview or signal that the group was removed."""
        current = entry.subentries.get(group_id)
        current_device = devices.async_get_device_by_identifier(
            (DOMAIN, group_id), entry.entry_id
        )
        overview = (
            _async_members(hass, entry, current, current_device)
            if current and current_device
            else None
        )
        displayed_devices.clear()
        previous_entities.clear()
        if overview is not None:
            displayed_devices.add(overview["group"]["id"])
            displayed_devices.update(member["id"] for member in overview["members"])
            if (base := overview["base"]) is not None:
                displayed_devices.add(base["id"])
            for section in overview.get("previous_meters", ()):
                if (device := section["device"]) and device["id"]:
                    displayed_devices.add(device["id"])
                previous_entities.update(
                    sensor["entity_id"] for sensor in section["sensors"]
                )
        connection.send_event(msg_id, overview)

    @callback
    def entity_updated(data: er.EventEntityRegistryUpdatedData) -> bool:
        """Track renamed continuation outputs and reassigned member meters."""
        entity_id = data["entity_id"]
        if data["action"] != "update":
            return entity_id in previous_entities
        old_entity_id = data.get("old_entity_id")
        changes = data["changes"]
        if (old_entity_id or entity_id) in previous_entities:
            return (
                old_entity_id is not None or "device_id" in changes or "name" in changes
            )
        if (
            old_entity_id is not None or "disabled_by" in changes
        ) and entity_id == entities.async_get_entity_id(
            "sensor", DOMAIN, count_unique_id
        ):
            return True
        current = entry.subentries.get(group_id)
        if current is None:
            return False
        entity = entities.async_get(entity_id)
        renamed_meter = (
            old_entity_id is not None and current.subentry_type in CONTINUATIONS
        )
        if (
            renamed_meter
            and entity is not None
            and entity.config_subentry_id == group_id
        ):
            return True
        if "device_id" not in changes and not renamed_meter:
            return False

        refs = {entity_id}
        if old_entity_id is not None:
            refs.add(old_entity_id)
        if entity is not None:
            refs.add(entity.id)
        return any(
            not refs.isdisjoint(current.data[CONF_SOURCES][kind])
            or not refs.isdisjoint(current.data.get(field, ()))
            for field, kind in ENTITY_FIELDS.items()
        ) or any(
            threshold["entity_id"] in refs
            for threshold in current.data.get(CONF_POWER_THRESHOLDS, {}).values()
        )

    @callback
    def device_changed(data: dr.EventDeviceRegistryUpdatedData) -> bool:
        """Refresh links after a displayed device is renamed or removed."""
        return data["device_id"] in displayed_devices and (
            data["action"] == "remove"
            or (
                data["action"] == "update"
                and ("name" in data["changes"] or "name_by_user" in data["changes"])
            )
        )

    disconnect = [
        async_dispatcher_connect(
            hass, source_status_signal(group_id, kind), send_members
        )
        for kind in MEASUREMENTS
    ]
    disconnect.append(
        hass.bus.async_listen(
            er.EVENT_ENTITY_REGISTRY_UPDATED,
            send_members,
            event_filter=entity_updated,
        )
    )
    disconnect.append(
        hass.bus.async_listen(
            dr.EVENT_DEVICE_REGISTRY_UPDATED,
            send_members,
            event_filter=device_changed,
        )
    )
    disconnect.append(
        async_dispatcher_connect(hass, SIGNAL_NAME_PREFIXES_CHANGED, send_members)
    )

    @callback
    def unsubscribe() -> None:
        """Disconnect the overview listeners for this WebSocket subscription."""
        for cancel in disconnect:
            cancel()

    connection.subscriptions[msg_id] = unsubscribe
    connection.send_result(msg_id)
    send_members()


@callback
def _async_find_group(
    hass: HomeAssistant, group_id: str
) -> tuple[ElectricGroupsEntry, ConfigSubentry, dr.DeviceEntry] | None:
    """Find the configuration and device for a group the panel can display."""
    devices = dr.async_get(hass)
    for entry in hass.config_entries.async_entries(DOMAIN):
        group = entry.subentries.get(group_id)
        if group is None:
            continue
        device = devices.async_get_device_by_identifier(
            (DOMAIN, group_id), entry.entry_id
        )
        if device is not None:
            return entry, group, device
        break
    return None


@websocket_api.require_admin
@websocket_api.websocket_command(
    {
        "type": f"{DOMAIN}/members",
        prob.Required("group_id"): str,
        prob.Optional("subscribe", default=False): bool,
    }
)
@callback
def _async_websocket_members(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Return the members overview once or subscribe to its updates."""
    if (configured := _async_find_group(hass, msg["group_id"])) is None:
        connection.send_error(msg["id"], websocket_api.ERR_NOT_FOUND, "Group not found")
        return
    entry, group, device = configured
    if msg["subscribe"]:
        _async_subscribe_members(hass, connection, msg["id"], entry, group)
    else:
        connection.send_result(msg["id"], _async_members(hass, entry, group, device))


def _period_start(period: str, now: datetime) -> datetime:
    """Use Home Assistant's calendar or a fixed lookback from the UTC instant."""
    if (duration := _ROLLING_PERIODS.get(period)) is not None:
        return now - duration

    day = dt_util.as_local(now).date()
    if period == "yesterday":
        day -= timedelta(days=1)
    elif period == "week":
        day -= timedelta(days=day.weekday())
    elif period == "month":
        day = day.replace(day=1)
    elif period == "last_month":
        last_day = day.replace(day=1) - timedelta(days=1)
        day = last_day.replace(day=1)
    elif period == "year":
        day = day.replace(month=1, day=1)
    elif period == "last_year":
        day = date(day.year - 1, 1, 1)
    return dt_util.as_utc(dt_util.start_of_local_day(day))


def _period_bounds(
    period: str, now: datetime, start_date: date | None, end_date: date | None
) -> tuple[datetime, datetime]:
    """Resolve UTC boundaries for preset and custom periods.

    End a completed calendar period at the start of the corresponding current
    period. Include the final day of a custom range up to the current instant.
    Raise ValueError for missing or reversed custom dates.
    """
    if period != "custom":
        current_period = _PREVIOUS_CALENDAR_PERIODS.get(period)
        end = _period_start(current_period, now) if current_period is not None else now
        return _period_start(period, now), end

    if start_date is None or end_date is None or start_date > end_date:
        raise ValueError("Provide a start date and an end date on or after it")
    start = dt_util.as_utc(dt_util.start_of_local_day(start_date))
    if end_date >= dt_util.as_local(now).date():
        return start, now
    end = dt_util.start_of_local_day(end_date + timedelta(days=1))
    return start, dt_util.as_utc(end)


@websocket_api.require_admin
@websocket_api.websocket_command(
    {
        "type": f"{DOMAIN}/period_energy",
        prob.Required("group_id"): str,
        prob.Required("entity_ids"): prob.All([cv.strict_entity_id], prob.Coerce(set)),
        prob.Required("period"): prob.Any(
            "today",
            "week",
            "month",
            "year",
            *_PREVIOUS_CALENDAR_PERIODS,
            *_ROLLING_PERIODS,
            "custom",
        ),
        prob.Optional("start_date"): cv.date,
        prob.Optional("end_date"): cv.date,
        prob.Optional("include_dates", default=False): bool,
    }
)
@websocket_api.async_response
async def _async_websocket_period_energy(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Read kWh changes, optionally returning their inclusive local dates."""
    if _async_find_group(hass, msg["group_id"]) is None:
        connection.send_error(msg["id"], websocket_api.ERR_NOT_FOUND, "Group not found")
        return
    period = msg["period"]
    try:
        start, end = _period_bounds(
            period, dt_util.utcnow(), msg.get("start_date"), msg.get("end_date")
        )
    except (ValueError, OverflowError) as err:
        connection.send_error(msg["id"], websocket_api.ERR_INVALID_FORMAT, str(err))
        return

    dates = None
    if msg["include_dates"]:
        if period == "custom":
            start_day, end_day = msg["start_date"], msg["end_date"]
        else:
            start_day = dt_util.as_local(start).date()
            end_day = dt_util.as_local(end).date()
            if period == "yesterday":
                end_day = start_day
            elif period in _PREVIOUS_CALENDAR_PERIODS:
                end_day -= timedelta(days=1)
        dates = {"start_date": start_day.isoformat(), "end_date": end_day.isoformat()}

    readings: dict[str, float | None] = {}
    if start < end:
        recorder = get_instance(hass)
        await async_wait_for_recorder(recorder)
        readings = await recorder.async_add_executor_job(
            read_period_energy,
            recorder,
            msg["entity_ids"],
            start,
            end,
            period in _ROLLING_PERIODS,
        )
    connection.send_result(
        msg["id"], readings if dates is None else {**dates, "readings": readings}
    )
