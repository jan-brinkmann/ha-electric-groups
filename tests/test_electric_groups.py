"""Exercise group configuration, live readings, and the Recorder handoff."""

from asyncio import timeout
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from types import MappingProxyType
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
from attr import evolve
from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.demo.light import DemoLight
from homeassistant.components.demo.switch import DemoSwitch
from homeassistant.components.frontend import DATA_PANELS
from homeassistant.components.recorder import Recorder
from homeassistant.components.recorder.db_schema import Statistics, StatisticsShortTerm
from homeassistant.components.recorder.history import get_significant_states
from homeassistant.components.recorder.models import (
    StatisticData,
    StatisticMeanType,
    StatisticMetaData,
)
from homeassistant.components.recorder.statistics import statistics_during_period
from homeassistant.components.repairs import DOMAIN as REPAIRS_DOMAIN
from homeassistant.components.repairs import repairs_flow_manager
from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
from homeassistant.components.switch_as_x.const import CONF_TARGET_DOMAIN
from homeassistant.components.switch_as_x.const import DOMAIN as SWITCH_AS_X_DOMAIN
from homeassistant.config_entries import (
    RELOAD_AFTER_UPDATE_DELAY,
    ConfigEntry,
    ConfigEntryState,
    ConfigSubentry,
)
from homeassistant.const import (
    ATTR_DEVICE_CLASS,
    ATTR_ENTITY_ID,
    ATTR_UNIT_OF_MEASUREMENT,
    COMPRESSED_STATE_LAST_UPDATED,
    COMPRESSED_STATE_STATE,
    CONF_ENTITY_ID,
    CONF_NAME,
    EVENT_STATE_CHANGED,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
    EntityCategory,
    Platform,
    UnitOfEnergy,
    UnitOfPower,
)
from homeassistant.core import Context, CoreState, HomeAssistant, split_entity_id
from homeassistant.data_entry_flow import FlowResultType, InvalidData
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.storage import Store
from homeassistant.helpers.translation import (
    async_get_cached_translations,
    async_get_translations,
    async_invalidate_translations,
)
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import (
    MockConfigEntry,
    MockUser,
    async_capture_events,
    async_fire_time_changed,
    async_mock_service,
    setup_test_component_platform,
)
from pytest_homeassistant.components.diagnostics import (
    get_diagnostics_for_config_entry,
    get_diagnostics_for_device,
)
from pytest_homeassistant.components.recorder.common import (
    async_wait_purge_done,
    async_wait_recording_done,
    do_adhoc_statistics,
)
from pytest_homeassistant.typing import (
    ClientSessionGenerator,
    RecorderInstanceGenerator,
    WebSocketGenerator,
)
from sqlalchemy.exc import SQLAlchemyError

from custom_components.electric_groups import (
    ElectricGroupsEntry,
    interpolation,
    name_prefixes,
    sensor,
)
from custom_components.electric_groups.const import (
    ATTR_ACTIVE_DEVICE_COUNTS,
    ATTR_DEVICE_DETECTION_ISSUES,
    CONF_BASE_DEVICE,
    CONF_CONFIGURE_DEVICE_DETECTION,
    CONF_CURRENT_DEVICE,
    CONF_CURRENT_ENERGY_METER,
    CONF_CURRENT_POWER_METER,
    CONF_DEVICES,
    CONF_ENERGY_ENTITIES,
    CONF_HISTORY_REBUILD_ID,
    CONF_IMPORT_HISTORY,
    CONF_METER_HISTORY,
    CONF_NAME_PREFIXES,
    CONF_ON_OFF_ENTITIES,
    CONF_POWER_ENTITIES,
    CONF_POWER_THRESHOLDS,
    CONF_PREVIOUS_DEVICE,
    CONF_PREVIOUS_ENERGY_STATISTIC,
    CONF_PREVIOUS_POWER_STATISTIC,
    CONF_PREVIOUS_STATISTIC,
    CONF_PREVIOUS_STATISTICS,
    CONF_REBUILD_HISTORY,
    CONF_REQUIRE_ALL_ON,
    CONF_SOURCES,
    CONTINUATION,
    DOMAIN,
    GROUP_DIFFERENCE,
    GROUP_SUM,
    ISSUE_PENDING_ENERGY_REPORTS,
    LEGACY_CONTINUATIONS,
    MEMBERS_PANEL_PATH,
)
from custom_components.electric_groups.energy import EnergyGap, EnergyState
from custom_components.electric_groups.history_rebuild import rebuild_store
from custom_components.electric_groups.members import _period_start
from custom_components.electric_groups.sources import SourceWeights
from custom_components.electric_groups.statistics import (
    History,
    deviation_statistics_metadata,
    energy_statistics_metadata,
    import_power_history,
    power_statistics_metadata,
    prepare_history,
    read_period_energy,
    rebuild_history,
    write_history,
)


@pytest.fixture
def hass_config_dir(hass_tmp_config_dir: str) -> str:
    """Expose the workspace integration in Home Assistant's temporary configuration."""
    path = Path(hass_tmp_config_dir)
    (path / "custom_components").symlink_to(
        Path(__file__).resolve().parents[1] / "custom_components",
        target_is_directory=True,
    )
    return str(path)


async def create_integration(hass: HomeAssistant) -> ConfigEntry:
    """Set up Electric Groups through its public config flow and return the entry."""
    form = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert form["type"] is FlowResultType.FORM
    result = await hass.config_entries.flow.async_configure(form["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    return result["result"]


def register_meter_device(hass: HomeAssistant, name: str, *sensors: str) -> str:
    """Register a metering device and its sensor object IDs, then return its ID."""
    source_entry = MockConfigEntry(domain="demo")
    source_entry.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=source_entry.entry_id, identifiers={("demo", name)}, name=name
    )
    registry = er.async_get(hass)
    for object_id in sensors:
        registry.async_get_or_create(
            "sensor",
            "demo",
            object_id,
            device_id=device.id,
            suggested_object_id=object_id,
        )
    return device.id


def register_control(hass: HomeAssistant, device_id: str, entity_id: str) -> str:
    """Register a relay or light on the given device and return its entity ID."""
    domain, object_id = split_entity_id(entity_id)
    entity = er.async_get(hass).async_get_or_create(
        domain, "demo", object_id, device_id=device_id, suggested_object_id=object_id
    )
    return entity.entity_id


async def submit_group(
    hass: HomeAssistant, entry: ConfigEntry, group_type: str, data: dict
):
    """Submit member selections and optional thresholds through the native forms."""
    manager = hass.config_entries.subentries
    form = await manager.async_init(
        (entry.entry_id, group_type), context={"source": "user"}
    )
    assert form["type"] is FlowResultType.FORM
    selection = data.copy()
    thresholds = selection.pop(CONF_POWER_THRESHOLDS, None)
    if thresholds is not None:
        selection[CONF_CONFIGURE_DEVICE_DETECTION] = True
    result = await manager.async_configure(form["flow_id"], selection)
    if thresholds is not None and result.get("step_id") == "device_detection":
        result = await manager.async_configure(
            form["flow_id"], {CONF_POWER_THRESHOLDS: thresholds}
        )
    await hass.async_block_till_done()
    return result


async def start_history_rebuild(
    hass: HomeAssistant, entry: ConfigEntry, group: ConfigSubentry, data: dict
) -> str:
    """Submit selections for a rebuild and return its unconfirmed flow ID."""
    manager = hass.config_entries.subentries
    form = await manager.async_init(
        (entry.entry_id, group.subentry_type),
        context={"source": "reconfigure", "subentry_id": group.subentry_id},
    )
    flow_id = form["flow_id"]
    result = await manager.async_configure(flow_id, data | {CONF_REBUILD_HISTORY: True})
    assert result["step_id"] == "confirm_rebuild"
    return flow_id


def set_energy(
    hass: HomeAssistant,
    entity_id: str,
    value: float | str,
    unit=UnitOfEnergy.KILO_WATT_HOUR,
) -> None:
    """Publish a cumulative energy meter reading in its original unit."""
    hass.states.async_set(
        entity_id,
        str(value),
        {
            ATTR_DEVICE_CLASS: SensorDeviceClass.ENERGY,
            ATTR_UNIT_OF_MEASUREMENT: unit,
            "state_class": SensorStateClass.TOTAL_INCREASING,
        },
    )


def set_power(
    hass: HomeAssistant, entity_id: str, value: float | str, unit=UnitOfPower.WATT
) -> None:
    """Publish an instantaneous power reading in its original unit."""
    hass.states.async_set(
        entity_id,
        str(value),
        {
            ATTR_DEVICE_CLASS: SensorDeviceClass.POWER,
            ATTR_UNIT_OF_MEASUREMENT: unit,
            "state_class": SensorStateClass.MEASUREMENT,
        },
    )


def assert_value(hass: HomeAssistant, entity_id: str, value: float) -> None:
    """Compare an emitted numeric state to its expected value."""
    state = hass.states.get(entity_id)
    assert state is not None
    assert float(state.state) == pytest.approx(value)


def assert_unavailable(hass: HomeAssistant, entity_id: str) -> None:
    """Assert the registered entity publishes the unavailable state."""
    state = hass.states.get(entity_id)
    assert state is not None and state.state == STATE_UNAVAILABLE


def assert_detection_issues(
    hass: HomeAssistant, entity_id: str, expected: dict[str, str]
) -> None:
    """Check the member IDs and reasons published by the group count sensor."""
    state = hass.states.get(entity_id)
    assert state is not None
    assert state.attributes[ATTR_DEVICE_DETECTION_ISSUES] == expected


def assert_active_counts(
    hass: HomeAssistant, entity_id: str, expected: dict[str, int]
) -> None:
    """Check the live contributions and their sum on the group count sensor."""
    assert_value(hass, entity_id, sum(expected.values()))
    state = hass.states.get(entity_id)
    assert state is not None
    assert state.attributes[ATTR_ACTIVE_DEVICE_COUNTS] == expected


async def enable_entity(hass: HomeAssistant, entity_id: str) -> None:
    """Enable an entity in the registry and run Home Assistant's scheduled reload."""
    er.async_get(hass).async_update_entity(entity_id, disabled_by=None)
    async_fire_time_changed(
        hass, dt_util.utcnow() + timedelta(seconds=RELOAD_AFTER_UPDATE_DELAY + 1)
    )
    await hass.async_block_till_done()


async def test_sum_group_device_and_entity_selection(
    recorder_mock: Recorder, hass: HomeAssistant
) -> None:
    """Deduplicate a meter and compare unrounded values after enabling deviation."""
    entry = await create_integration(hass)
    duplicate = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "user"}
    )
    assert duplicate["type"] is FlowResultType.ABORT

    source_entry = MockConfigEntry(domain="demo")
    source_entry.add_to_hass(hass)
    devices = dr.async_get(hass)
    registry = er.async_get(hass)
    device = devices.async_get_or_create(
        config_entry_id=source_entry.entry_id,
        identifiers={("demo", "plug")},
        name="Plug",
    )
    meter = registry.async_get_or_create(
        "sensor",
        "demo",
        "plug_meter",
        device_id=device.id,
        suggested_object_id="plug_meter",
    )
    power = registry.async_get_or_create(
        "sensor",
        "demo",
        "plug_power",
        device_id=device.id,
        suggested_object_id="plug_power",
    )
    set_energy(hass, meter.entity_id, 10000.4, UnitOfEnergy.WATT_HOUR)
    set_energy(hass, "sensor.lamp_energy", 5.0004)
    set_power(hass, power.entity_id, 0.2, UnitOfPower.KILO_WATT)
    set_power(hass, "sensor.lamp_power", 25)

    result = await submit_group(
        hass,
        entry,
        GROUP_SUM,
        {
            CONF_NAME: "Lights",
            CONF_DEVICES: [device.id],
            CONF_ENERGY_ENTITIES: [meter.entity_id, "sensor.lamp_energy"],
            CONF_POWER_ENTITIES: ["sensor.lamp_power"],
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    (subentry,) = entry.subentries.values()
    energy = registry.async_get("sensor.lights_energy")
    group_power = registry.async_get("sensor.lights_power")
    deviation = registry.async_get("sensor.lights_deviation")
    switch = registry.async_get("switch.lights_require_all_entities")
    assert energy is not None and group_power is not None and switch is not None
    assert deviation is not None
    assert deviation.entity_category == EntityCategory.DIAGNOSTIC
    assert deviation.disabled_by == er.RegistryEntryDisabler.INTEGRATION
    assert hass.states.get(deviation.entity_id) is None
    assert (
        energy.device_id is not None
        and energy.device_id == group_power.device_id == switch.device_id
    )
    assert deviation.device_id == energy.device_id
    assert (
        energy.config_subentry_id
        == group_power.config_subentry_id
        == deviation.config_subentry_id
        == switch.config_subentry_id
        == subentry.subentry_id
    )
    assert_value(hass, energy.entity_id, 0)
    assert_value(hass, group_power.entity_id, 225)
    await enable_entity(hass, deviation.entity_id)
    assert_value(hass, deviation.entity_id, -15.0008)
    deviation_state = hass.states.get(deviation.entity_id)
    assert deviation_state is not None
    assert (
        deviation_state.attributes[ATTR_UNIT_OF_MEASUREMENT]
        == UnitOfEnergy.KILO_WATT_HOUR
    )
    switch_state = hass.states.get(switch.entity_id)
    assert switch_state is not None and switch_state.state == STATE_ON
    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": switch.entity_id}, blocking=True
    )

    renamed = registry.async_update_entity(
        meter.entity_id, new_entity_id="sensor.renamed_meter"
    )
    set_energy(hass, renamed.entity_id, 11000.4, UnitOfEnergy.WATT_HOUR)
    set_energy(hass, "sensor.lamp_energy", 6.0004)
    set_power(hass, power.entity_id, STATE_UNAVAILABLE, UnitOfPower.KILO_WATT)
    await hass.async_block_till_done()
    assert_value(hass, energy.entity_id, 2)
    assert_value(hass, group_power.entity_id, 25)
    assert_value(hass, deviation.entity_id, -15.0008)
    set_power(hass, "sensor.lamp_power", STATE_UNAVAILABLE)
    assert_value(hass, group_power.entity_id, 0)
    set_power(hass, power.entity_id, 0.2, UnitOfPower.KILO_WATT)
    assert_value(hass, group_power.entity_id, 200)

    # Removing the group also removes its virtual device and entities.
    assert hass.config_entries.async_remove_subentry(entry, subentry.subentry_id)
    await hass.async_block_till_done()
    assert not registry.async_get(energy.entity_id)
    assert not registry.async_get(deviation.entity_id)
    assert not registry.async_get(switch.entity_id)
    assert not devices.async_get(energy.device_id)


@pytest.mark.parametrize("require_all_on", [False, True])
async def test_sum_group_switch_toggles_relays_and_lights(
    recorder_mock: Recorder, hass: HomeAssistant, require_all_on: bool
) -> None:
    """Toggle a mixed group through Home Assistant and preserve the action context."""
    assert await async_setup_component(hass, "homeassistant", {})
    relay_entity = DemoSwitch("relay", "Relay", True, False)
    config_entity = DemoSwitch("settings", "Settings", False, False)
    light_entity = DemoLight("light", "Lamp", False)
    setup_test_component_platform(
        hass, "switch", [relay_entity, config_entity], from_config_entry=True
    )
    setup_test_component_platform(hass, "light", [light_entity], from_config_entry=True)
    assert await async_setup_component(hass, "test", {})
    control_entry = MockConfigEntry(state=ConfigEntryState.LOADED)
    control_entry.add_to_hass(hass)
    await hass.config_entries.async_forward_entry_setups(
        control_entry, [Platform.SWITCH, Platform.LIGHT]
    )
    await hass.async_block_till_done()

    registry = er.async_get(hass)
    relay, config_switch, light = (
        relay_entity.entity_id,
        config_entity.entity_id,
        light_entity.entity_id,
    )
    light_device_id = registry.entities[light].device_id
    assert light_device_id is not None
    registry.async_update_entity(
        config_switch, device_id=light_device_id, entity_category=EntityCategory.CONFIG
    )
    power = registry.async_get_or_create(
        "sensor", "demo", "relay_power", device_id=registry.entities[relay].device_id
    ).entity_id
    set_power(hass, power, 42)
    entry = await create_integration(hass)
    selections = {
        CONF_NAME: "Room",
        CONF_DEVICES: [light_device_id],
        CONF_POWER_ENTITIES: [power],
    }
    if require_all_on:
        selections[CONF_REQUIRE_ALL_ON] = True
    result = await submit_group(hass, entry, GROUP_SUM, selections)
    assert result["type"] is FlowResultType.CREATE_ENTRY

    switch_id = "switch.room_group_switch"
    switch = registry.entities[switch_id]
    assert switch.device_id == registry.entities["sensor.room_power"].device_id
    assert switch.entity_category is None
    assert switch.disabled_by is er.RegistryEntryDisabler.INTEGRATION
    assert switch.hidden_by is None
    assert hass.states.get(switch_id) is None

    await enable_entity(hass, switch_id)
    assert hass.states.is_state(relay, STATE_ON)
    assert hass.states.is_state(light, STATE_OFF)
    state = hass.states.get(switch_id)
    assert state is not None
    assert state.state == (STATE_OFF if require_all_on else STATE_ON)
    assert state.attributes[ATTR_ENTITY_ID] == sorted([relay, light])

    first_state = STATE_ON if require_all_on else STATE_OFF
    second_state = STATE_OFF if require_all_on else STATE_ON
    for expected in (first_state, second_state):
        context = Context()
        changed = {
            entity_id
            for entity_id in (relay, light, switch_id)
            if not hass.states.is_state(entity_id, expected)
        }
        await hass.services.async_call(
            "switch",
            "toggle",
            {ATTR_ENTITY_ID: switch_id},
            blocking=True,
            context=context,
        )
        for entity_id in (relay, light, switch_id):
            state = hass.states.get(entity_id)
            assert state is not None and state.state == expected
            if entity_id in changed:
                assert state.context.id == context.id
        assert hass.states.is_state(config_switch, STATE_OFF)
        assert hass.states.is_state("switch.room_require_all_entities", STATE_ON)
        assert_value(hass, "sensor.room_power", 42)


async def test_sum_group_switch_refreshes_controls_and_mode(
    recorder_mock: Recorder, hass: HomeAssistant
) -> None:
    """Follow registry edits and apply the saved all-on mode after reconfiguration."""
    entry = await create_integration(hass)
    meter = "sensor.branch_power"
    plug = register_meter_device(hass, "Branch meter", "branch_power")
    set_power(hass, meter, 32)
    selections = {CONF_NAME: "Branch", CONF_POWER_ENTITIES: [meter]}
    result = await submit_group(hass, entry, GROUP_SUM, selections)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    switch_id = "switch.branch_group_switch"
    registry = er.async_get(hass)
    await enable_entity(hass, switch_id)
    assert_unavailable(hass, switch_id)

    relay = register_control(hass, plug, "switch.branch_relay")
    light = register_control(hass, plug, "light.branch_lamp")
    hass.states.async_set(relay, STATE_ON)
    hass.states.async_set(light, STATE_OFF)
    await hass.async_block_till_done()
    assert hass.states.is_state(switch_id, STATE_ON)
    registry.async_update_entity(switch_id, hidden_by=er.RegistryEntryHider.USER)

    (group_id,) = entry.subentries
    manager = hass.config_entries.subentries
    form = await manager.async_init(
        (entry.entry_id, GROUP_SUM),
        context={"source": "reconfigure", "subentry_id": group_id},
    )
    result = await manager.async_configure(
        form["flow_id"], selections | {CONF_REQUIRE_ALL_ON: True}
    )
    assert result["type"] is FlowResultType.ABORT
    await hass.async_block_till_done()
    assert entry.subentries[group_id].data[CONF_REQUIRE_ALL_ON] is True
    assert registry.entities[switch_id].hidden_by is er.RegistryEntryHider.USER
    assert hass.states.is_state(switch_id, STATE_OFF)

    hass.states.async_set(light, STATE_UNKNOWN)
    assert hass.states.is_state(switch_id, STATE_UNKNOWN)
    hass.states.async_set(light, STATE_UNAVAILABLE)
    assert hass.states.is_state(switch_id, STATE_UNKNOWN)
    hass.states.async_set(relay, STATE_UNAVAILABLE)
    assert_unavailable(hass, switch_id)

    registry.async_update_entity(light, disabled_by=er.RegistryEntryDisabler.USER)
    renamed = registry.async_update_entity(relay, new_entity_id="switch.renamed_relay")
    hass.states.async_set(renamed.entity_id, STATE_ON)
    await hass.async_block_till_done()
    state = hass.states.get(switch_id)
    assert state is not None and state.state == STATE_ON
    assert state.attributes[ATTR_ENTITY_ID] == [renamed.entity_id]

    replacement = register_meter_device(hass, "Replacement")
    registry.async_update_entity(meter, device_id=replacement)
    await hass.async_block_till_done()
    assert_unavailable(hass, switch_id)
    registry.async_update_entity(renamed.entity_id, device_id=replacement)
    await hass.async_block_till_done()
    assert hass.states.is_state(switch_id, STATE_ON)


@pytest.mark.parametrize(
    ("previous_visibility", "disable_new_entities"),
    [(None, False), (None, True), (False, False), (True, False)],
)
async def test_existing_sum_group_switch_requires_opt_in(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    previous_visibility: bool | None,
    disable_new_entities: bool,
) -> None:
    """Keep existing groups out of bulk actions regardless of their old default."""
    assert await async_setup_component(hass, "homeassistant", {})
    lamp = register_meter_device(hass, "Desk lamp")
    light = register_control(hass, lamp, "light.desk_lamp")
    hass.states.async_set(light, STATE_ON)
    turn_off = async_mock_service(hass, "light", "turn_off")
    switch_id = "switch.desk_group_switch"
    registry = er.async_get(hass)
    data = {
        CONF_NAME: "Desk",
        CONF_DEVICES: [lamp],
        CONF_SOURCES: {SensorDeviceClass.ENERGY: {}, SensorDeviceClass.POWER: {}},
    }
    if previous_visibility is not None:
        data["group_switch_visible_default"] = previous_visibility
    group = ConfigSubentry(
        subentry_type=GROUP_SUM, title="Desk", unique_id=None, data=data
    )
    entry = MockConfigEntry(
        domain=DOMAIN,
        pref_disable_new_entities=disable_new_entities,
        subentries_data=[group.as_dict()],
    )
    entry.add_to_hass(hass)
    if previous_visibility is not None:
        hidden_by = None if previous_visibility else er.RegistryEntryHider.INTEGRATION
        old_switch = registry.async_get_or_create(
            Platform.SWITCH,
            DOMAIN,
            f"{group.subentry_id}_group_switch",
            config_entry=entry,
            config_subentry_id=group.subentry_id,
            suggested_object_id="desk_group_switch",
            hidden_by=hidden_by,
        )
        assert old_switch.disabled_by is None
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert registry.entities[switch_id].hidden_by is None
    assert (
        registry.entities[switch_id].disabled_by == er.RegistryEntryDisabler.INTEGRATION
    )
    assert hass.states.get(switch_id) is None

    await hass.services.async_call(
        "switch", "turn_off", {ATTR_ENTITY_ID: "all"}, blocking=True
    )
    assert not turn_off

    await enable_entity(hass, switch_id)
    assert registry.entities[switch_id].hidden_by is None
    assert hass.states.is_state(switch_id, STATE_ON)
    await hass.services.async_call(
        "switch", "turn_off", {ATTR_ENTITY_ID: switch_id}, blocking=True
    )
    (call,) = turn_off
    assert call.data[ATTR_ENTITY_ID] == [light]


@pytest.mark.parametrize(
    ("disabled_by", "hidden_by", "expected_hidden_by"),
    [
        (None, er.RegistryEntryHider.INTEGRATION, None),
        (er.RegistryEntryDisabler.INTEGRATION, er.RegistryEntryHider.INTEGRATION, None),
        (None, er.RegistryEntryHider.USER, er.RegistryEntryHider.USER),
    ],
)
async def test_existing_sum_group_switch_corrects_old_visibility_default(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    disabled_by: er.RegistryEntryDisabler | None,
    hidden_by: er.RegistryEntryHider,
    expected_hidden_by: er.RegistryEntryHider | None,
) -> None:
    """Remove the old hidden default and retain the saved setting for activation."""
    entry = await create_integration(hass)
    lamp = register_meter_device(hass, "Desk lamp")
    light = register_control(hass, lamp, "light.desk_lamp")
    hass.states.async_set(light, STATE_ON)
    result = await submit_group(
        hass, entry, GROUP_SUM, {CONF_NAME: "Desk", CONF_DEVICES: [lamp]}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    switch_id = "switch.desk_group_switch"
    registry = er.async_get(hass)
    registry.async_update_entity(
        switch_id, disabled_by=disabled_by, hidden_by=hidden_by
    )
    registry.async_update_entity_options(
        switch_id, DOMAIN, {"group_switch_defaults_initialized": True}
    )
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    switch = registry.entities[switch_id]
    assert switch.hidden_by is expected_hidden_by
    assert switch.disabled_by is disabled_by
    if disabled_by is None:
        assert hass.states.is_state(switch_id, STATE_ON)
    else:
        assert hass.states.get(switch_id) is None


async def test_group_switch_rebinds_controls_on_device_restore(
    recorder_mock: Recorder, hass: HomeAssistant
) -> None:
    """Watch a directly selected switch-only device when its ID comes back."""
    entry = await create_integration(hass)
    source_entry = MockConfigEntry(domain="demo")
    source_entry.add_to_hass(hass)
    devices = dr.async_get(hass)
    device = devices.async_get_or_create(
        config_entry_id=source_entry.entry_id, identifiers={("demo", "Relay")}
    )
    relay = register_control(hass, device.id, "switch.restored_relay")
    hass.states.async_set(relay, STATE_ON)
    result = await submit_group(
        hass, entry, GROUP_SUM, {CONF_NAME: "Desk", CONF_DEVICES: [device.id]}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    switch_id = "switch.desk_group_switch"
    await enable_entity(hass, switch_id)
    assert hass.states.is_state(switch_id, STATE_ON)

    devices.async_remove_device(device.id)
    await hass.async_block_till_done()
    assert_unavailable(hass, switch_id)

    restored = devices.async_get_or_create(
        config_entry_id=source_entry.entry_id, identifiers=device.identifiers
    )
    assert restored.id == device.id
    relay = register_control(hass, restored.id, relay)
    hass.states.async_set(relay, STATE_OFF)
    await hass.async_block_till_done()
    state = hass.states.get(switch_id)
    assert state is not None and state.state == STATE_OFF
    assert state.attributes[ATTR_ENTITY_ID] == [relay]


async def test_group_switch_controls_wrapped_relay_once(
    recorder_mock: Recorder, hass: HomeAssistant
) -> None:
    """Use a native Switch as X light and fall back when the helper is disabled."""
    assert await async_setup_component(hass, "homeassistant", {})
    relay = DemoSwitch("relay", "Relay", False, False)
    setup_test_component_platform(hass, "switch", [relay], from_config_entry=True)
    assert await async_setup_component(hass, "test", {})
    control_entry = MockConfigEntry(state=ConfigEntryState.LOADED)
    control_entry.add_to_hass(hass)
    await hass.config_entries.async_forward_entry_setups(
        control_entry, [Platform.SWITCH]
    )
    await hass.async_block_till_done()

    registry = er.async_get(hass)
    device_id = registry.entities[relay.entity_id].device_id
    assert device_id is not None
    entry = await create_integration(hass)
    result = await submit_group(
        hass, entry, GROUP_SUM, {CONF_NAME: "Desk", CONF_DEVICES: [device_id]}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    switch_id = "switch.desk_group_switch"
    await enable_entity(hass, switch_id)

    form = await hass.config_entries.flow.async_init(
        SWITCH_AS_X_DOMAIN, context={"source": "user"}
    )
    result = await hass.config_entries.flow.async_configure(
        form["flow_id"],
        {CONF_ENTITY_ID: relay.entity_id, CONF_TARGET_DOMAIN: Platform.LIGHT},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    light = registry.async_get_entity_id(
        Platform.LIGHT, SWITCH_AS_X_DOMAIN, result["result"].entry_id
    )
    assert light is not None
    state = hass.states.get(switch_id)
    assert state is not None and state.attributes[ATTR_ENTITY_ID] == [light]

    with patch.object(relay, "async_turn_on", wraps=relay.async_turn_on) as turn_on:
        await hass.services.async_call(
            "switch", "turn_on", {ATTR_ENTITY_ID: switch_id}, blocking=True
        )
        turn_on.assert_awaited_once()
    assert hass.states.is_state(light, STATE_ON)
    assert hass.states.is_state(switch_id, STATE_ON)

    registry.async_update_entity(light, disabled_by=er.RegistryEntryDisabler.USER)
    await hass.async_block_till_done()
    state = hass.states.get(switch_id)
    assert state is not None and state.attributes[ATTR_ENTITY_ID] == [relay.entity_id]


async def test_active_devices_counts_each_switchable_member_once(
    recorder_mock: Recorder, hass: HomeAssistant
) -> None:
    """Track relay and light counts by device through registry changes."""
    entry = await create_integration(hass)
    plug = register_meter_device(hass, "Kitchen plug")
    bulb = register_meter_device(hass, "Kitchen bulb")
    relay = register_control(hass, plug, "switch.plug_relay")
    second_relay = register_control(hass, plug, "switch.plug_second_relay")
    config_switch = register_control(hass, plug, "switch.plug_led")
    light = register_control(hass, bulb, "light.kitchen_bulb")
    registry = er.async_get(hass)
    registry.async_update_entity(config_switch, entity_category=EntityCategory.CONFIG)
    for entity_id in (relay, second_relay, config_switch, light):
        hass.states.async_set(entity_id, STATE_ON)

    result = await submit_group(
        hass, entry, GROUP_SUM, {CONF_NAME: "Kitchen", CONF_DEVICES: [plug, bulb]}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    count = "sensor.kitchen_active_devices"
    assert_active_counts(hass, count, {plug: 1, bulb: 1})
    hass.states.async_set(relay, STATE_OFF)
    assert_active_counts(hass, count, {plug: 1, bulb: 1})
    hass.states.async_set(light, STATE_OFF)
    assert_active_counts(hass, count, {plug: 1})

    registry.async_update_entity(second_relay, device_id=bulb)
    await hass.async_block_till_done()
    assert_active_counts(hass, count, {bulb: 1})
    hass.states.async_set(second_relay, STATE_OFF)
    assert_active_counts(hass, count, {})
    hass.states.async_set(light, STATE_UNAVAILABLE)
    assert_active_counts(hass, count, {})

    new_light = register_control(hass, bulb, "light.second_bulb_channel")
    hass.states.async_set(new_light, STATE_ON)
    await hass.async_block_till_done()
    assert_value(hass, count, 1)
    registry.async_update_entity(new_light, disabled_by=er.RegistryEntryDisabler.USER)
    await hass.async_block_till_done()
    assert_value(hass, count, 0)

    (group_id,) = entry.subentries
    assert hass.config_entries.async_remove_subentry(entry, group_id)
    await hass.async_block_till_done()
    assert registry.async_get(count) is None


async def test_active_devices_counts_each_assigned_entity(
    recorder_mock: Recorder, hass: HomeAssistant
) -> None:
    """Use two separately registered lights to count the loads on one metering plug."""
    entry = await create_integration(hass)
    plug = register_meter_device(hass, "Bedside plug", "bedside_plug_energy")
    lamp = register_meter_device(hass, "Bedside lights")
    relay = register_control(hass, plug, "switch.bedside_plug")
    left = register_control(hass, lamp, "light.bedside_left")
    right = register_control(hass, lamp, "light.bedside_right")
    hass.states.async_set(relay, STATE_ON)
    hass.states.async_set(left, STATE_OFF)
    hass.states.async_set(right, STATE_OFF)
    set_energy(hass, "sensor.bedside_plug_energy", 15)

    data = {CONF_NAME: "Bedside", CONF_DEVICES: [plug]}
    form = await submit_group(
        hass, entry, GROUP_SUM, data | {CONF_CONFIGURE_DEVICE_DETECTION: True}
    )
    assert form["step_id"] == "device_detection"
    assert CONF_POWER_THRESHOLDS not in form["data_schema"].schema
    registry = er.async_get(hass)
    left_ref = registry.async_get(left).id
    right_ref = registry.async_get(right).id
    manager = hass.config_entries.subentries
    result = await manager.async_configure(
        form["flow_id"],
        {
            CONF_ON_OFF_ENTITIES: [
                {"device_id": plug, "entities": [left, right, left_ref]}
            ]
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    (group_id,) = entry.subentries
    assert entry.subentries[group_id].data[CONF_ON_OFF_ENTITIES] == {
        plug: [left_ref, right_ref]
    }
    count = "sensor.bedside_active_devices"
    assert_active_counts(hass, count, {})
    hass.states.async_set(left, STATE_ON)
    assert_active_counts(hass, count, {plug: 1})
    hass.states.async_set(right, STATE_ON)
    assert_active_counts(hass, count, {plug: 2})
    set_energy(hass, "sensor.bedside_plug_energy", 18)
    assert_value(hass, "sensor.bedside_energy", 3)

    renamed = "light.right_nightstand"
    registry.async_update_entity(right, new_entity_id=renamed)
    hass.states.async_set(renamed, STATE_ON)
    await hass.async_block_till_done()
    assert_value(hass, count, 2)
    registry.async_update_entity(renamed, disabled_by=er.RegistryEntryDisabler.USER)
    await hass.async_block_till_done()
    assert_active_counts(hass, count, {plug: 1})
    assert_detection_issues(hass, count, {plug: "unavailable"})
    hass.states.async_set(left, STATE_UNAVAILABLE)
    assert_value(hass, count, 0)
    assert hass.states.get(count).attributes[ATTR_DEVICE_DETECTION_ISSUES] == {
        plug: "unavailable"
    }

    context = {"source": "reconfigure", "subentry_id": group_id}
    form = await manager.async_init((entry.entry_id, GROUP_SUM), context=context)
    result = await manager.async_configure(form["flow_id"], data)
    assert result["reason"] == "reconfigure_successful"
    assert entry.subentries[group_id].data[CONF_ON_OFF_ENTITIES] == {
        plug: [left_ref, right_ref]
    }
    form = await manager.async_init((entry.entry_id, GROUP_SUM), context=context)
    result = await manager.async_configure(
        form["flow_id"], data | {CONF_CONFIGURE_DEVICE_DETECTION: True}
    )
    field = next(
        marker
        for marker in result["data_schema"].schema
        if marker.schema == CONF_ON_OFF_ENTITIES
    )
    assert field.description["suggested_value"] == [
        {"device_id": plug, "entities": [left, renamed]}
    ]
    result = await manager.async_configure(form["flow_id"], {CONF_ON_OFF_ENTITIES: []})
    assert result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    assert_active_counts(hass, count, {plug: 1})


async def test_device_detection_can_mix_modes_on_different_members(
    recorder_mock: Recorder, hass: HomeAssistant
) -> None:
    """Allow a threshold and entity assignments for separate subtracted devices."""
    entry = await create_integration(hass)
    base = register_meter_device(hass, "Base", "base_energy", "base_watts")
    plug = register_meter_device(hass, "Plug", "plug_watts")
    meter = register_meter_device(hass, "Meter", "meter_watts")
    base_relay = register_control(hass, base, "switch.base_relay")
    helper = "input_boolean.lamp_state"
    hass.states.async_set(base_relay, STATE_ON)
    hass.states.async_set(helper, STATE_ON)
    set_energy(hass, "sensor.base_energy", 15)
    set_power(hass, "sensor.base_watts", 50)
    set_power(hass, "sensor.plug_watts", 10)
    set_power(hass, "sensor.meter_watts", 10)

    form = await submit_group(
        hass,
        entry,
        GROUP_DIFFERENCE,
        {
            CONF_NAME: "Remaining",
            CONF_BASE_DEVICE: base,
            CONF_POWER_ENTITIES: ["sensor.plug_watts", "sensor.meter_watts"],
            CONF_CONFIGURE_DEVICE_DETECTION: True,
        },
    )
    assert form["step_id"] == "device_detection"
    selector = form["data_schema"].schema[CONF_ON_OFF_ENTITIES].serialize()
    fields = selector["selector"]["object"]["fields"]
    assert {
        option["value"]
        for option in fields["device_id"]["selector"]["select"]["options"]
    } == {plug, meter}
    entities = fields["entities"]["selector"]["entity"]["include_entities"]
    assert helper in entities
    assert "sensor.plug_watts" not in entities

    flow_id = form["flow_id"]
    manager = hass.config_entries.subentries
    power_ref = er.async_get(hass).async_get("sensor.plug_watts").id
    result = await manager.async_configure(
        flow_id,
        {CONF_ON_OFF_ENTITIES: [{"device_id": plug, "entities": [power_ref]}]},
    )
    assert result["errors"][CONF_ON_OFF_ENTITIES] == "invalid_on_off_entity"
    assignments = {CONF_ON_OFF_ENTITIES: [{"device_id": plug, "entities": [helper]}]}
    result = await manager.async_configure(
        flow_id,
        assignments
        | {CONF_POWER_THRESHOLDS: [{"entity_id": "sensor.plug_watts", "watts": 10}]},
    )
    assert result["errors"] == {CONF_ON_OFF_ENTITIES: "conflicting_device_detection"}
    assert not entry.subentries

    result = await manager.async_configure(
        flow_id,
        assignments
        | {CONF_POWER_THRESHOLDS: [{"entity_id": "sensor.meter_watts", "watts": 10}]},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    count = "sensor.remaining_active_devices"
    assert_active_counts(hass, count, {plug: 1, meter: 1})
    hass.states.async_set(helper, STATE_OFF)
    assert_active_counts(hass, count, {meter: 1})


async def test_active_devices_stops_counting_a_removed_member(
    recorder_mock: Recorder, hass: HomeAssistant
) -> None:
    """Stop counting a removed member's external input, including after reload."""
    entry = await create_integration(hass)
    plug = register_meter_device(hass, "Plug")
    register_control(hass, plug, "switch.plug_relay")
    helper = "input_boolean.plug_load"
    hass.states.async_set(helper, STATE_ON)
    form = await submit_group(
        hass,
        entry,
        GROUP_SUM,
        {
            CONF_NAME: "Load",
            CONF_DEVICES: [plug],
            CONF_CONFIGURE_DEVICE_DETECTION: True,
        },
    )
    result = await hass.config_entries.subentries.async_configure(
        form["flow_id"],
        {CONF_ON_OFF_ENTITIES: [{"device_id": plug, "entities": [helper]}]},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()

    count = "sensor.load_active_devices"
    assert_active_counts(hass, count, {plug: 1})
    dr.async_get(hass).async_remove_device(plug)
    await hass.async_block_till_done()
    assert hass.states.get(helper).state == STATE_ON
    assert_active_counts(hass, count, {})
    assert_detection_issues(hass, count, {})

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert_active_counts(hass, count, {})


async def test_device_detection_offers_only_binary_state_domains(
    recorder_mock: Recorder, hass: HomeAssistant
) -> None:
    """Reject non-binary domains even when their current state is off."""
    entry = await create_integration(hass)
    plug = register_meter_device(hass, "Plug")
    relay = register_control(hass, plug, "switch.plug_relay")
    registry = er.async_get(hass)
    thermostat = registry.async_get_or_create("climate", "demo", "thermostat")
    player = registry.async_get_or_create("media_player", "demo", "speaker")
    offline = registry.async_get_or_create("binary_sensor", "demo", "offline")
    for entity_id in (relay, thermostat.entity_id, player.entity_id):
        hass.states.async_set(entity_id, STATE_OFF)

    form = await submit_group(
        hass,
        entry,
        GROUP_SUM,
        {
            CONF_NAME: "Load",
            CONF_DEVICES: [plug],
            CONF_CONFIGURE_DEVICE_DETECTION: True,
        },
    )
    selector = form["data_schema"].schema[CONF_ON_OFF_ENTITIES].serialize()
    fields = selector["selector"]["object"]["fields"]
    included = fields["entities"]["selector"]["entity"]["include_entities"]
    assert relay in included
    assert offline.entity_id in included
    manager = hass.config_entries.subentries
    for entity in (thermostat, player):
        assert entity.entity_id not in included
        result = await manager.async_configure(
            form["flow_id"],
            {CONF_ON_OFF_ENTITIES: [{"device_id": plug, "entities": [entity.id]}]},
        )
        assert result["errors"] == {CONF_ON_OFF_ENTITIES: "invalid_on_off_entity"}
    assert not entry.subentries

    result = await manager.async_configure(
        form["flow_id"],
        {CONF_ON_OFF_ENTITIES: [{"device_id": plug, "entities": [relay, offline.id]}]},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert_active_counts(hass, "sensor.load_active_devices", {})
    assert_detection_issues(hass, "sensor.load_active_devices", {plug: "unavailable"})


async def test_on_off_device_picker_disambiguates_identical_device_names(
    recorder_mock: Recorder, hass: HomeAssistant
) -> None:
    """Label same-name devices by area and use their IDs for identical areas."""
    entry = await create_integration(hass)
    areas = ar.async_get(hass)
    kitchen = areas.async_create("Kitchen")
    bedroom = areas.async_create("Bedroom")
    office = areas.async_create("Office")
    devices = dr.async_get(hass)
    plugs = []
    for index, area in enumerate((kitchen, bedroom, office, office)):
        plug = register_meter_device(hass, f"Plug {index}")
        register_control(hass, plug, f"switch.plug_{index}")
        devices.async_update_device(plug, name_by_user="Plug", area_id=area.id)
        plugs.append(plug)

    form = await submit_group(
        hass,
        entry,
        GROUP_SUM,
        {
            CONF_NAME: "Plugs",
            CONF_DEVICES: plugs,
            CONF_CONFIGURE_DEVICE_DETECTION: True,
        },
    )
    selector = form["data_schema"].schema[CONF_ON_OFF_ENTITIES].serialize()
    config = selector["selector"]["object"]
    assert config["label_field"] == "device_id"
    options = config["fields"]["device_id"]["selector"]["select"]["options"]
    labels = {option["value"]: option["label"] for option in options}
    assert labels[plugs[0]] == "Plug (Kitchen)"
    assert labels[plugs[1]] == "Plug (Bedroom)"
    assert len(set(labels.values())) == len(plugs)
    for plug in plugs[2:]:
        assert "Office" in labels[plug]
        assert plug in labels[plug]


async def test_active_devices_uses_per_member_power_thresholds(
    recorder_mock: Recorder, hass: HomeAssistant
) -> None:
    """Count power at or above the threshold and exclude the difference base."""
    entry = await create_integration(hass)
    base = register_meter_device(hass, "Base", "base_energy", "base_watts")
    plug = register_meter_device(hass, "Outdoor plug", "outdoor_watts")
    register_meter_device(hass, "Meter", "meter_watts", "meter_other_watts")
    base_relay = register_control(hass, base, "switch.base_relay")
    relay = register_control(hass, plug, "switch.outdoor_relay")
    hass.states.async_set(base_relay, STATE_ON)
    hass.states.async_set(relay, STATE_ON)
    set_energy(hass, "sensor.base_energy", 15)
    set_power(hass, "sensor.base_watts", 50)
    set_power(hass, "sensor.outdoor_watts", 0.009, UnitOfPower.KILO_WATT)
    set_power(hass, "sensor.meter_watts", 8)
    set_power(hass, "sensor.meter_other_watts", 20)

    data = {
        CONF_NAME: "Remaining",
        CONF_BASE_DEVICE: base,
        CONF_DEVICES: [plug],
        CONF_POWER_ENTITIES: ["sensor.outdoor_watts", "sensor.meter_watts"],
    }
    thresholds = [
        {"entity_id": "sensor.outdoor_watts", "watts": 10},
        {"entity_id": "sensor.meter_watts", "watts": 8},
    ]
    registry = er.async_get(hass)
    for invalid_threshold, error in (
        (
            {"entity_id": registry.async_get("sensor.base_watts").id, "watts": 10},
            "threshold_requires_member_power",
        ),
        (
            {
                "entity_id": registry.async_get("sensor.meter_other_watts").id,
                "watts": 10,
            },
            "threshold_requires_member_power",
        ),
        (
            {"entity_id": "sensor.meter_watts", "watts": 10},
            "duplicate_power_threshold",
        ),
    ):
        result = await submit_group(
            hass,
            entry,
            GROUP_DIFFERENCE,
            data | {CONF_POWER_THRESHOLDS: [*thresholds, invalid_threshold]},
        )
        assert result["type"] is FlowResultType.FORM
        assert result["errors"] == {CONF_POWER_THRESHOLDS: error}

    # Counting still works when the base only exposes a compatible energy sensor.
    hass.states.async_remove("sensor.base_watts")
    result = await submit_group(
        hass, entry, GROUP_DIFFERENCE, data | {CONF_POWER_THRESHOLDS: thresholds}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert hass.states.get("sensor.remaining_power") is None
    count = "sensor.remaining_active_devices"
    assert_value(hass, count, 1)
    set_power(hass, "sensor.outdoor_watts", 0.01, UnitOfPower.KILO_WATT)
    assert_value(hass, count, 2)
    set_power(hass, "sensor.meter_watts", STATE_UNAVAILABLE)
    assert_value(hass, count, 1)
    set_power(hass, "sensor.outdoor_watts", STATE_UNAVAILABLE)
    assert_value(hass, count, 0)
    set_power(hass, "sensor.outdoor_watts", 10)
    assert_value(hass, count, 1)

    old_entity = "sensor.outdoor_watts"
    new_entity = "sensor.renamed_outdoor_watts"
    registry.async_update_entity(old_entity, new_entity_id=new_entity)
    set_power(hass, new_entity, 10)
    await hass.async_block_till_done()
    assert_value(hass, count, 1)
    set_power(hass, new_entity, 9.99)
    assert_value(hass, count, 0)
    set_power(hass, new_entity, 10)
    assert_value(hass, count, 1)

    (group_id,) = entry.subentries
    manager = hass.config_entries.subentries
    form = await manager.async_init(
        (entry.entry_id, GROUP_DIFFERENCE),
        context={"source": "reconfigure", "subentry_id": group_id},
    )
    result = await manager.async_configure(
        form["flow_id"],
        data
        | {
            CONF_POWER_ENTITIES: [new_entity, "sensor.meter_watts"],
            CONF_CONFIGURE_DEVICE_DETECTION: True,
        },
    )
    assert result["step_id"] == "device_detection"
    threshold_field = next(
        marker
        for marker in result["data_schema"].schema
        if marker.schema == CONF_POWER_THRESHOLDS
    )
    assert threshold_field.description["suggested_value"] == [
        {"entity_id": new_entity, "watts": 10},
        thresholds[1],
    ]
    set_power(hass, new_entity, 5)
    assert_value(hass, count, 0)
    result = await manager.async_configure(form["flow_id"], {CONF_POWER_THRESHOLDS: []})
    assert result["type"] is FlowResultType.ABORT
    await hass.async_block_till_done()
    assert_value(hass, count, 1)


async def test_power_threshold_form_offers_only_selected_member_entities(
    recorder_mock: Recorder, hass: HomeAssistant
) -> None:
    """Limit the picker to selected sources and reject an unselected sensor on save."""
    entry = await create_integration(hass)
    whole_device = register_meter_device(hass, "Hall meter", "hall_watts")
    register_meter_device(
        hass, "Kitchen meter", "kitchen_energy", "kitchen_watts", "unselected_watts"
    )
    register_meter_device(hass, "Other meter", "other_watts")
    set_energy(hass, "sensor.kitchen_energy", 15)
    for entity_id in (
        "sensor.hall_watts",
        "sensor.kitchen_watts",
        "sensor.unselected_watts",
        "sensor.other_watts",
        "sensor.standalone_power",
    ):
        set_power(hass, entity_id, 8)

    data = {
        CONF_NAME: "Rooms",
        CONF_DEVICES: [whole_device],
        CONF_ENERGY_ENTITIES: ["sensor.kitchen_energy"],
        CONF_POWER_ENTITIES: ["sensor.kitchen_watts", "sensor.standalone_power"],
    }
    form = await submit_group(
        hass, entry, GROUP_SUM, data | {CONF_CONFIGURE_DEVICE_DETECTION: True}
    )
    assert form["step_id"] == "device_detection"
    schema = form["data_schema"].schema
    selector = schema[CONF_POWER_THRESHOLDS].serialize()["selector"]["object"]
    entity_selector = selector["fields"]["entity_id"]["selector"]["entity"]
    assert entity_selector["include_entities"] == [
        "sensor.hall_watts",
        "sensor.kitchen_watts",
    ]
    manager = hass.config_entries.subentries
    with pytest.raises(InvalidData):
        await manager.async_configure(
            form["flow_id"],
            {CONF_POWER_THRESHOLDS: [{"entity_id": "sensor.other_watts", "watts": 8}]},
        )
    assert not entry.subentries

    result = await manager.async_configure(
        form["flow_id"],
        {CONF_POWER_THRESHOLDS: [{"entity_id": "sensor.kitchen_watts", "watts": 8}]},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    count = "sensor.rooms_active_devices"
    assert_value(hass, count, 1)

    (group_id,) = entry.subentries
    for power_entities, expected in (
        (["sensor.kitchen_watts"], 1),
        ([], 0),
    ):
        form = await manager.async_init(
            (entry.entry_id, GROUP_SUM),
            context={"source": "reconfigure", "subentry_id": group_id},
        )
        result = await manager.async_configure(
            form["flow_id"], data | {CONF_POWER_ENTITIES: power_entities}
        )
        assert result["type"] is FlowResultType.ABORT
        await hass.async_block_till_done()
        assert_value(hass, count, expected)


async def test_active_devices_reports_unknown_member_states_without_a_count_change(
    recorder_mock: Recorder, hass: HomeAssistant
) -> None:
    """Distinguish a missing threshold from a temporarily unavailable measurement."""
    entry = await create_integration(hass)
    base = register_meter_device(hass, "Base", "base_energy")
    meter = register_meter_device(
        hass, "Motion light meter", "light_energy", "light_watts"
    )
    light_device = register_meter_device(hass, "Smart light")
    light = register_control(hass, light_device, "light.smart_light")
    set_energy(hass, "sensor.base_energy", 15)
    set_energy(hass, "sensor.light_energy", 5)
    set_power(hass, "sensor.light_watts", 5)
    hass.states.async_set(light, STATE_OFF)

    data = {
        CONF_NAME: "Lighting",
        CONF_BASE_DEVICE: base,
        CONF_DEVICES: [meter, light_device],
    }
    result = await submit_group(hass, entry, GROUP_DIFFERENCE, data)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    count = "sensor.lighting_active_devices"
    assert_value(hass, count, 0)
    assert_detection_issues(hass, count, {meter: "unconfigured"})

    hass.states.async_set(light, STATE_UNAVAILABLE)
    assert_value(hass, count, 0)
    assert_detection_issues(
        hass, count, {meter: "unconfigured", light_device: "unavailable"}
    )
    hass.states.async_set(light, STATE_OFF)
    assert_detection_issues(hass, count, {meter: "unconfigured"})

    (group_id,) = entry.subentries
    manager = hass.config_entries.subentries
    form = await manager.async_init(
        (entry.entry_id, GROUP_DIFFERENCE),
        context={"source": "reconfigure", "subentry_id": group_id},
    )
    result = await manager.async_configure(
        form["flow_id"], data | {CONF_CONFIGURE_DEVICE_DETECTION: True}
    )
    assert result["step_id"] == "device_detection"
    result = await manager.async_configure(
        form["flow_id"],
        {CONF_POWER_THRESHOLDS: [{"entity_id": "sensor.light_watts", "watts": 10}]},
    )
    assert result["type"] is FlowResultType.ABORT
    await hass.async_block_till_done()
    assert_value(hass, count, 0)
    assert_detection_issues(hass, count, {})

    set_power(hass, "sensor.light_watts", STATE_UNAVAILABLE)
    assert_value(hass, count, 0)
    assert_detection_issues(hass, count, {meter: "unavailable"})
    set_power(hass, "sensor.light_watts", 10)
    assert_value(hass, count, 1)
    assert_detection_issues(hass, count, {})


async def test_active_devices_includes_the_exact_converted_power_threshold(
    recorder_mock: Recorder, hass: HomeAssistant
) -> None:
    """Treat equivalent units alike and preserve the comparison below the threshold."""
    entry = await create_integration(hass)
    plug = register_meter_device(hass, "Plug", "plug_watts")
    power = "sensor.plug_watts"
    set_power(hass, power, 0.0429999999999, UnitOfPower.KILO_WATT)
    result = await submit_group(
        hass,
        entry,
        GROUP_SUM,
        {
            CONF_NAME: "Plug group",
            CONF_DEVICES: [plug],
            CONF_POWER_THRESHOLDS: [{"entity_id": power, "watts": 43}],
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    count = "sensor.plug_group_active_devices"
    assert_value(hass, count, 0)
    set_power(hass, power, 0.043, UnitOfPower.KILO_WATT)
    assert_value(hass, count, 1)
    set_power(hass, power, 42.99999999999999)
    assert_value(hass, count, 0)
    set_power(hass, power, 43)
    assert_value(hass, count, 1)


async def test_active_devices_keeps_threshold_after_device_reassignment(
    recorder_mock: Recorder, hass: HomeAssistant
) -> None:
    """Follow the meter to its current member device while excluding the base."""
    entry = await create_integration(hass)
    base = register_meter_device(hass, "Base", "base_energy")
    original = register_meter_device(hass, "Plug", "plug_watts")
    successor = register_meter_device(hass, "Replacement device")
    power = "sensor.plug_watts"
    relay = register_control(hass, original, "switch.plug_relay")
    set_energy(hass, "sensor.base_energy", 15)
    set_power(hass, power, 5)
    hass.states.async_set(relay, STATE_ON)
    result = await submit_group(
        hass,
        entry,
        GROUP_DIFFERENCE,
        {
            CONF_NAME: "Remaining",
            CONF_BASE_DEVICE: base,
            CONF_DEVICES: [original],
            CONF_POWER_ENTITIES: [power],
            CONF_POWER_THRESHOLDS: [{"entity_id": power, "watts": 10}],
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    count = "sensor.remaining_active_devices"
    assert_value(hass, count, 0)

    registry = er.async_get(hass)
    registry.async_update_entity(power, device_id=successor)
    registry.async_update_entity(relay, device_id=successor)
    await hass.async_block_till_done()
    assert_value(hass, count, 0)
    set_power(hass, power, 10)
    assert_value(hass, count, 1)

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert_value(hass, count, 1)
    set_power(hass, power, 5)
    assert_value(hass, count, 0)
    set_power(hass, power, 10)
    assert_value(hass, count, 1)

    registry.async_update_entity(power, device_id=base)
    registry.async_update_entity(relay, device_id=base)
    await hass.async_block_till_done()
    assert_value(hass, count, 0)


async def test_group_members_page(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    hass_ws_client: WebSocketGenerator,
    hass_read_only_access_token: str,
) -> None:
    """Serve the panel assets and expose a difference group's member details."""
    assert await async_setup_component(hass, "websocket_api", {})
    # The panel registers after Frontend starts, without needing its JS bundle here.
    hass.config.components.add("frontend")
    entry = await create_integration(hass)
    devices = dr.async_get(hass)
    base = register_meter_device(hass, "Main meter", "base_meter")
    member = register_meter_device(hass, "Plug", "plug_meter", "plug_watts")
    individual = register_meter_device(hass, "Computer", "computer_meter")
    power_only = register_meter_device(hass, "Display", "display_power")
    devices.async_update_device(member, name_by_user="Desk plug")
    set_energy(hass, "sensor.base_meter", 15)
    set_energy(hass, "sensor.plug_meter", 5)
    set_energy(hass, "sensor.computer_meter", 2)
    set_energy(hass, "sensor.standalone_meter", 1)
    set_power(hass, "sensor.plug_watts", 20)
    set_power(hass, "sensor.display_power", 30)
    set_power(hass, "sensor.standalone_power", 10)
    data = {
        CONF_NAME: "Remaining",
        CONF_BASE_DEVICE: base,
        CONF_DEVICES: [member],
        CONF_ENERGY_ENTITIES: [
            "sensor.plug_meter",
            "sensor.computer_meter",
            "sensor.standalone_meter",
        ],
        CONF_POWER_ENTITIES: ["sensor.display_power", "sensor.standalone_power"],
    }
    result = await submit_group(hass, entry, GROUP_DIFFERENCE, data)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    (group_id,) = entry.subentries
    group_device = devices.async_get_device_by_identifier(
        (DOMAIN, group_id), entry.entry_id
    )
    assert group_device is not None
    link = f"homeassistant://{MEMBERS_PANEL_PATH}/{group_id}"
    assert group_device.configuration_url == link

    panel = hass.data[DATA_PANELS][MEMBERS_PANEL_PATH]
    assert panel.require_admin and panel.sidebar_title is None
    client = await hass_client()
    assert panel.config is not None
    module_url = panel.config["_panel_custom"]["module_url"]
    assert "?v=" in module_url
    asset = await client.get(module_url)
    assert asset.status == 200
    assert "electric-groups-members-panel" in await asset.text()
    logo = await client.get("/electric_groups_static/group-symbols.png")
    assert logo.status == 200 and logo.content_type == "image/png"
    assert (await logo.read()).startswith(b"\x89PNG\r\n\x1a\n")

    ws = await hass_ws_client()
    command = {"type": f"{DOMAIN}/members", "group_id": group_id}
    await ws.send_json_auto_id(command)
    overview = (await ws.receive_json())["result"]
    assert isinstance(overview.pop("name_prefixes"), list)
    sensors = overview.pop("sensors")
    conversions = overview.pop("unit_conversions")
    assert conversions["energy"]["unit"] == "kWh"
    assert conversions["energy"]["ratios"]["Wh"] == 1000
    assert conversions["energy"]["ratios"]["J"] == 3600000
    assert conversions["power"]["unit"] == "W"
    assert conversions["power"]["ratios"]["kW"] == 0.001
    assert conversions["power"]["ratios"]["mW"] == 1000
    assert overview == {
        "group": {"id": group_device.id, "name": "Remaining"},
        "group_type": GROUP_DIFFERENCE,
        "group_entities": {
            "energy": "sensor.remaining_energy",
            "active_devices": "sensor.remaining_active_devices",
        },
        "base": {"id": base, "name": "Main meter"},
        "members": [
            {"id": individual, "name": "Computer"},
            {"id": member, "name": "Desk plug"},
            {"id": power_only, "name": "Display"},
        ],
        "entities": ["sensor.standalone_meter"],
        "inactive_entities": ["sensor.display_power", "sensor.standalone_power"],
    }
    assert [
        (
            source["entity_id"],
            source["device_id"],
            source["measurement"],
            source["role"],
        )
        for source in sensors
    ] == [
        ("sensor.base_meter", base, "energy", "base"),
        ("sensor.computer_meter", individual, "energy", "subtract"),
        ("sensor.plug_meter", member, "energy", "subtract"),
        ("sensor.standalone_meter", None, "energy", "subtract"),
        ("sensor.display_power", power_only, "power", "inactive"),
        ("sensor.standalone_power", None, "power", "inactive"),
    ]
    assert all(source["issue"] is None for source in sensors)

    deviation_id = "sensor.remaining_deviation"
    await enable_entity(hass, deviation_id)
    await ws.send_json_auto_id(command)
    assert (await ws.receive_json())["result"]["group_entities"] == {
        "energy": "sensor.remaining_energy",
        "deviation": deviation_id,
        "active_devices": "sensor.remaining_active_devices",
    }

    readonly_ws = await hass_ws_client(access_token=hass_read_only_access_token)
    await readonly_ws.send_json_auto_id(command)
    assert (await readonly_ws.receive_json())["error"]["code"] == "unauthorized"

    renamed = er.async_get(hass).async_update_entity(
        "sensor.computer_meter", new_entity_id="sensor.renamed_computer_meter"
    )
    set_energy(hass, renamed.entity_id, 3)
    await ws.send_json_auto_id(command)
    overview = (await ws.receive_json())["result"]
    assert overview["members"][0]["id"] == individual
    assert "sensor.renamed_computer_meter" in {
        source["entity_id"] for source in overview["sensors"]
    }

    # Model the registry after Home Assistant splits a multi-entry device.
    old_base_id = "0" * 32
    sibling = register_meter_device(hass, "Other split")
    for split_id in (sibling, base):
        split = devices.async_get(split_id, include_child_devices=False)
        assert split is not None
        devices._devices[split_id] = evolve(split, composite_device_id=old_base_id)
    composite = devices.async_get(old_base_id, include_composite_devices=True)
    assert composite is not None and composite.is_composite_device
    subentry = entry.subentries[group_id]
    assert hass.config_entries.async_update_subentry(
        entry, subentry, data={**subentry.data, CONF_BASE_DEVICE: old_base_id}
    )
    await hass.async_block_till_done()
    await ws.send_json_auto_id(command)
    migrated = (await ws.receive_json())["result"]
    assert migrated["base"] == {"id": base, "name": "Main meter"}
    assert {
        source["device_id"]
        for source in migrated["sensors"]
        if source["role"] == "base"
    } == {base}
    assert {item["id"] for item in migrated["members"]} == {
        individual,
        member,
        power_only,
    }

    assert hass.config_entries.async_remove_subentry(entry, group_id)
    await hass.async_block_till_done()
    await ws.send_json_auto_id(command)
    assert (await ws.receive_json())["error"]["code"] == "not_found"


@pytest.mark.parametrize(
    ("period", "expected"),
    [
        ("today", "2026-03-28T23:00:00+00:00"),
        ("yesterday", "2026-03-27T23:00:00+00:00"),
        ("week", "2026-03-22T23:00:00+00:00"),
        ("month", "2026-02-28T23:00:00+00:00"),
        ("year", "2025-12-31T23:00:00+00:00"),
        ("last_24_hours", "2026-03-28T20:17:00+00:00"),
        ("last_7_days", "2026-03-22T20:17:00+00:00"),
        ("last_30_days", "2026-02-27T20:17:00+00:00"),
        ("last_365_days", "2025-03-29T20:17:00+00:00"),
    ],
)
def test_members_period_start(period: str, expected: str) -> None:
    """Use local calendar starts and elapsed rolling durations across a DST change."""
    now = datetime(2026, 3, 29, 20, 17, tzinfo=UTC)
    with patch.object(dt_util, "DEFAULT_TIME_ZONE", ZoneInfo("Europe/Berlin")):
        assert _period_start(period, now) == datetime.fromisoformat(expected)


async def test_group_members_period_energy(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    hass_read_only_access_token: str,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Read energy for preset and custom periods from the displayed meter snapshot."""
    assert await async_setup_component(hass, "websocket_api", {})
    hass.config.components.add("frontend")
    entry = await create_integration(hass)
    ws = await hass_ws_client()
    readonly_ws = await hass_ws_client(access_token=hass_read_only_access_token)
    now = datetime(2026, 3, 29, 20, 17, tzinfo=UTC)
    freezer.move_to(now)
    base = register_meter_device(hass, "Main", "base_meter")
    member = register_meter_device(hass, "Plug", "plug_meter")
    set_energy(hass, "sensor.base_meter", 100)
    set_energy(hass, "sensor.plug_meter", 1000, UnitOfEnergy.WATT_HOUR)
    set_energy(hass, "sensor.stale_meter", 10)
    set_energy(hass, "sensor.truncated_meter", 1510)
    result = await submit_group(
        hass,
        entry,
        GROUP_DIFFERENCE,
        {
            CONF_NAME: "Remaining",
            CONF_BASE_DEVICE: base,
            CONF_DEVICES: [member],
            CONF_ENERGY_ENTITIES: ["sensor.stale_meter", "sensor.truncated_meter"],
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    (group_id,) = entry.subentries

    hour = now.replace(minute=0)
    midnight = datetime(2026, 3, 28, 23, tzinfo=UTC)
    next_midnight = midnight + timedelta(hours=23)
    old_hour = hour - timedelta(days=365)
    closing_hour = hour - timedelta(hours=1)
    last_sample = hour + timedelta(minutes=10)
    rolling_start = hour + timedelta(minutes=15) - timedelta(days=1)
    incomplete_sample = hour + timedelta(minutes=15)
    for entity_id, unit, samples in (
        (
            "sensor.remaining_energy",
            UnitOfEnergy.KILO_WATT_HOUR,
            [
                (Statistics, old_hour, 2, 2),
                (Statistics, midnight - timedelta(hours=1), 10, 10),
                (Statistics, closing_hour, 8, 8),
                (StatisticsShortTerm, rolling_start, 5, 5),
                (StatisticsShortTerm, midnight - timedelta(minutes=5), 11, 11),
                (StatisticsShortTerm, last_sample, 9, 9),
                (StatisticsShortTerm, incomplete_sample, 99, 99),
            ],
        ),
        (
            "sensor.plug_meter",
            UnitOfEnergy.WATT_HOUR,
            [
                (Statistics, old_hour, 14000, 1200),
                (Statistics, midnight - timedelta(hours=1), 15000, 3500),
                (Statistics, closing_hour, 600, 4600),
                (StatisticsShortTerm, rolling_start, 14600, 3100),
                (StatisticsShortTerm, last_sample, 1000, 5000),
            ],
        ),
        (
            "sensor.base_meter",
            UnitOfEnergy.KILO_WATT_HOUR,
            [
                (Statistics, old_hour, 100, 30),
                (StatisticsShortTerm, rolling_start, 100, 30),
                (StatisticsShortTerm, midnight - timedelta(minutes=5), 100, 30),
                (StatisticsShortTerm, hour - timedelta(minutes=5), 100, 30),
                (StatisticsShortTerm, last_sample, 100, 30),
            ],
        ),
        (
            "sensor.stale_meter",
            UnitOfEnergy.KILO_WATT_HOUR,
            [(Statistics, old_hour, 10, 3)],
        ),
        (
            "sensor.truncated_meter",
            UnitOfEnergy.KILO_WATT_HOUR,
            [
                (Statistics, midnight - timedelta(hours=3), 1490, 990),
                (StatisticsShortTerm, midnight + timedelta(minutes=5), 1500, 1000),
                (StatisticsShortTerm, last_sample, 1510, 1010),
            ],
        ),
        (
            "sensor.retired_meter",
            UnitOfEnergy.KILO_WATT_HOUR,
            [
                (StatisticsShortTerm, midnight - timedelta(days=1, minutes=5), 940, 20),
                (StatisticsShortTerm, midnight - timedelta(minutes=5), 950, 30),
                (StatisticsShortTerm, last_sample, 954, 34),
                (StatisticsShortTerm, next_midnight - timedelta(minutes=5), 955, 35),
                (StatisticsShortTerm, next_midnight, 959, 39),
            ],
        ),
    ):
        metadata = energy_statistics_metadata(entity_id)
        metadata["unit_of_measurement"] = unit
        for table in (Statistics, StatisticsShortTerm):
            if rows := [
                StatisticData(start=start, state=state, sum=total)
                for kind, start, state, total in samples
                if kind is table
            ]:
                recorder_mock.async_import_statistics(metadata, rows, table)
    await async_wait_recording_done(hass)

    command = {
        "type": f"{DOMAIN}/period_energy",
        "group_id": group_id,
        "entity_ids": [
            "sensor.remaining_energy",
            "sensor.plug_meter",
            "sensor.base_meter",
            "sensor.stale_meter",
            "sensor.truncated_meter",
        ],
    }
    with (
        patch.object(dt_util, "DEFAULT_TIME_ZONE", ZoneInfo("Europe/Berlin")),
        patch.object(
            recorder_mock,
            "async_add_executor_job",
            wraps=recorder_mock.async_add_executor_job,
        ) as executor,
    ):
        for period, group_total, plug_total, truncated_total in (
            ("today", -2, 1.5, 10),
            ("last_24_hours", 4, 1.9, 10),
            ("last_365_days", 6, 3.4, 20),
        ):
            await ws.send_json_auto_id(command | {"period": period})
            readings = (await ws.receive_json())["result"]
            assert readings == pytest.approx(
                {
                    "sensor.remaining_energy": group_total,
                    "sensor.plug_meter": plug_total,
                    "sensor.base_meter": 0,
                    "sensor.truncated_meter": truncated_total,
                }
            )
            assert executor.call_args.args[0] is read_period_energy

        # A paused panel can still display meters removed from the current group.
        retired_meter = command | {"entity_ids": ["sensor.retired_meter"]}
        await ws.send_json_auto_id(retired_meter | {"period": "today"})
        assert (await ws.receive_json())["result"] == {"sensor.retired_meter": 4}

        # April starts locally while the UTC date is still March 31.
        freezer.move_to(datetime(2026, 3, 31, 22, 30, tzinfo=UTC))
        for period, start_date, end_date, start, end, readings in (
            (
                "last_month",
                "2026-03-01",
                "2026-03-31",
                datetime(2026, 2, 28, 23, tzinfo=UTC),
                datetime(2026, 3, 31, 22, tzinfo=UTC),
                {"sensor.retired_meter": 19},
            ),
            (
                "last_year",
                "2025-01-01",
                "2025-12-31",
                datetime(2024, 12, 31, 23, tzinfo=UTC),
                datetime(2025, 12, 31, 23, tzinfo=UTC),
                {},
            ),
        ):
            await ws.send_json_auto_id(
                retired_meter | {"period": period, "include_dates": True}
            )
            assert (await ws.receive_json())["result"] == {
                "readings": readings,
                "start_date": start_date,
                "end_date": end_date,
            }
            assert executor.call_args.args[3:] == (start, end, False)

        # March 29 is a 23-hour local day after the change to summer time.
        freezer.move_to(now + timedelta(days=1))
        await ws.send_json_auto_id(
            retired_meter | {"period": "yesterday", "include_dates": True}
        )
        assert (await ws.receive_json())["result"] == {
            "readings": {"sensor.retired_meter": 5},
            "start_date": "2026-03-29",
            "end_date": "2026-03-29",
        }
        assert executor.call_args.args[3:5] == (midnight, next_midnight)

        custom = retired_meter | {"period": "custom", "end_date": "2026-03-29"}
        for start_date, total in (("2026-03-29", 5), ("2026-03-28", 15)):
            await ws.send_json_auto_id(custom | {"start_date": start_date})
            assert (await ws.receive_json())["result"] == {
                "sensor.retired_meter": total
            }

        await ws.send_json_auto_id(
            custom
            | {
                "start_date": "2026-03-29",
                "end_date": "2026-03-30",
                "include_dates": True,
            }
        )
        assert (await ws.receive_json())["result"] == {
            "readings": {"sensor.retired_meter": 9},
            "start_date": "2026-03-29",
            "end_date": "2026-03-30",
        }
        assert executor.call_args.args[4] == now + timedelta(days=1)

        await ws.send_json_auto_id(
            custom | {"start_date": "2026-04-01", "end_date": "2026-04-01"}
        )
        assert (await ws.receive_json())["result"] == {}

        for dates in ({}, {"start_date": "2026-03-30"}, {"start_date": "2026-02-30"}):
            await ws.send_json_auto_id(custom | dates)
            assert (await ws.receive_json())["error"]["code"] == "invalid_format"

    with patch.object(dt_util, "DEFAULT_TIME_ZONE", ZoneInfo("Factory")):
        await ws.send_json_auto_id(
            retired_meter | {"period": "today", "include_dates": True}
        )
        assert (await ws.receive_json())["result"] == {
            "readings": {},
            "start_date": "2026-03-30",
            "end_date": "2026-03-30",
        }

    await ws.send_json_auto_id(command | {"period": "invalid"})
    assert (await ws.receive_json())["error"]["code"] == "invalid_format"
    await ws.send_json_auto_id(command | {"period": "today", "group_id": "missing"})
    assert (await ws.receive_json())["error"]["code"] == "not_found"

    await readonly_ws.send_json_auto_id(command | {"period": "today"})
    assert (await readonly_ws.receive_json())["error"]["code"] == "unauthorized"


@pytest.mark.parametrize("days", [30, 365])
async def test_rolling_period_uses_whole_hours_without_short_term_baseline(
    recorder_mock: Recorder, hass: HomeAssistant, days: int
) -> None:
    """Use hour boundaries inside the requested window when its start is archived."""
    end = datetime(2026, 3, 29, 10, 50, tzinfo=UTC)
    start = end - timedelta(days=days)
    first_hour = start.replace(minute=0)
    last_hour = end.replace(minute=0) - timedelta(hours=1)
    entity_id = "sensor.archived_meter"
    metadata = energy_statistics_metadata(entity_id)
    recorder_mock.async_import_statistics(
        metadata,
        [
            StatisticData(start=first_hour - timedelta(hours=1), sum=100, state=100),
            StatisticData(start=first_hour, sum=120, state=120),
            StatisticData(start=last_hour, sum=158, state=158),
        ],
        Statistics,
    )
    recorder_mock.async_import_statistics(
        metadata,
        [StatisticData(start=end - timedelta(minutes=5), sum=170, state=170)],
        StatisticsShortTerm,
    )
    await async_wait_recording_done(hass)

    assert await recorder_mock.async_add_executor_job(
        read_period_energy, recorder_mock, {entity_id}, start, end, True
    ) == {entity_id: 38}


async def test_yearly_lookback_uses_first_statistics_for_a_new_meter(
    recorder_mock: Recorder, hass: HomeAssistant
) -> None:
    """Read a new meter from its first hourly sum to its latest completed sum."""
    end = datetime(2026, 3, 29, 10, 50, tzinfo=UTC)
    hour = end.replace(minute=0)
    meter = "sensor.new_meter"
    metadata = energy_statistics_metadata(meter)
    metadata["unit_of_measurement"] = UnitOfEnergy.WATT_HOUR
    recorder_mock.async_import_statistics(
        metadata,
        [
            StatisticData(start=hour - timedelta(days=29), sum=12000, state=90000),
            StatisticData(start=hour - timedelta(hours=1), sum=13000, state=91000),
        ],
        Statistics,
    )
    last_sample = end - timedelta(minutes=5)
    recorder_mock.async_import_statistics(
        metadata,
        [
            StatisticData(start=last_sample, sum=15500, state=93500),
            StatisticData(start=end, sum=16000, state=94000),
        ],
        StatisticsShortTerm,
    )
    single_sample = "sensor.single_sample"
    recorder_mock.async_import_statistics(
        energy_statistics_metadata(single_sample),
        [StatisticData(start=last_sample, sum=15, state=90)],
        StatisticsShortTerm,
    )
    await async_wait_recording_done(hass)

    assert await recorder_mock.async_add_executor_job(
        read_period_energy,
        recorder_mock,
        {meter, single_sample},
        end - timedelta(days=365),
        end,
        True,
    ) == {meter: 3.5, single_sample: None}


async def test_period_energy_counts_distinct_observations_with_hourly_rollups(
    recorder_mock: Recorder, hass: HomeAssistant
) -> None:
    """Count hourly copies once and return zero for distinct flat readings."""
    start = datetime(2026, 3, 29, 10, tzinfo=UTC)
    end = start + timedelta(hours=1)
    single_sample = "sensor.single_sample"
    flat_meter = "sensor.flat_meter"
    for entity_id, minutes in ((single_sample, (5,)), (flat_meter, (5, 15))):
        recorder_mock.async_import_statistics(
            energy_statistics_metadata(entity_id),
            [
                StatisticData(start=start + timedelta(minutes=minute), sum=12, state=90)
                for minute in minutes
            ],
            StatisticsShortTerm,
        )
    await async_wait_recording_done(hass)
    do_adhoc_statistics(hass, start=end - timedelta(minutes=5))
    await async_wait_recording_done(hass)

    entity_ids = {single_sample, flat_meter}
    hourly = await recorder_mock.async_add_executor_job(
        statistics_during_period, hass, start, end, entity_ids, "hour", None, {"sum"}
    )
    assert {meter: [row["sum"] for row in rows] for meter, rows in hourly.items()} == {
        single_sample: [12],
        flat_meter: [12],
    }
    for rolling in (False, True):
        assert await recorder_mock.async_add_executor_job(
            read_period_energy, recorder_mock, entity_ids, start, end, rolling
        ) == {single_sample: None, flat_meter: 0}


async def test_period_energy_ignores_rollups_straddling_local_midnight(
    recorder_mock: Recorder, hass: HomeAssistant
) -> None:
    """Require readings inside a local day when midnight splits a UTC hour."""
    end = datetime(2026, 3, 29, 20, 17, tzinfo=UTC)
    with patch.object(dt_util, "DEFAULT_TIME_ZONE", ZoneInfo("Asia/Kolkata")):
        start = _period_start("today", end)
    straddling_hour = start.replace(minute=0)
    for entity_id, hourly, short_term in (
        (
            "sensor.offline_meter",
            [(straddling_hour - timedelta(hours=1), 10), (straddling_hour, 12)],
            [(start - timedelta(minutes=15), 12)],
        ),
        (
            "sensor.current_meter",
            [(straddling_hour, 55)],
            [(start - timedelta(minutes=5), 50), (start + timedelta(minutes=10), 55)],
        ),
        (
            "sensor.hourly_meter",
            [(straddling_hour, 25), (straddling_hour + timedelta(hours=1), 30)],
            [],
        ),
    ):
        metadata = energy_statistics_metadata(entity_id)
        for table, rows in ((Statistics, hourly), (StatisticsShortTerm, short_term)):
            if rows:
                recorder_mock.async_import_statistics(
                    metadata,
                    [
                        StatisticData(start=ts, sum=total, state=total)
                        for ts, total in rows
                    ],
                    table,
                )
    await async_wait_recording_done(hass)

    assert await recorder_mock.async_add_executor_job(
        read_period_energy,
        recorder_mock,
        {"sensor.offline_meter", "sensor.current_meter", "sensor.hourly_meter"},
        start,
        end,
    ) == {"sensor.current_meter": 5, "sensor.hourly_meter": 5}


@pytest.mark.parametrize(
    ("file_text", "defaults"),
    [
        ("Shelly\n TRÅDFRI \nSHELLY\n", ["Shelly", "TRÅDFRI"]),
        ("", []),
        (None, []),
    ],
    ids=["populated-file", "empty-file", "missing-file"],
)
async def test_group_members_name_prefix_options(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    file_text: str | None,
    defaults: list[str],
) -> None:
    """Publish shared prefix defaults and edits to loaded groups without a reload."""
    prefix_file = tmp_path / "name_prefixes.txt"
    if file_text is not None:
        await hass.async_add_executor_job(prefix_file.write_text, file_text, "utf-8")
    monkeypatch.setattr(name_prefixes, "_DEFAULT_PREFIXES_FILE", prefix_file)
    assert await async_setup_component(hass, "websocket_api", {})
    hass.config.components.add("frontend")
    entry = await create_integration(hass)
    set_energy(hass, "sensor.meter", 1)
    for name in ("Floor", "House"):
        result = await submit_group(
            hass,
            entry,
            GROUP_SUM,
            {CONF_NAME: name, CONF_ENERGY_ENTITIES: ["sensor.meter"]},
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY
    runtime_data = entry.runtime_data
    ws = await hass_ws_client()
    subscriptions: set[int] = set()
    for group_id in entry.subentries:
        await ws.send_json_auto_id(
            {"type": f"{DOMAIN}/members", "group_id": group_id, "subscribe": True}
        )
        result = await ws.receive_json()
        assert result["success"]
        subscriptions.add(result["id"])
        initial = await ws.receive_json()
        assert initial["id"] == result["id"] and initial["type"] == "event"
        assert initial["event"]["name_prefixes"] == defaults

    async def assert_prefix_updates(expected: list[str]) -> None:
        """Check that each open overview receives the new shared prefixes."""
        updated_subscriptions = set()
        for _ in subscriptions:
            update = await ws.receive_json()
            assert update["type"] == "event"
            assert update["event"]["name_prefixes"] == expected
            updated_subscriptions.add(update["id"])
        assert updated_subscriptions == subscriptions

    async def assert_shared_prefixes(expected: list[str]) -> None:
        """Check every group's overview for the current integration setting."""
        for group_id in entry.subentries:
            await ws.send_json_auto_id(
                {"type": f"{DOMAIN}/members", "group_id": group_id}
            )
            assert (await ws.receive_json())["result"]["name_prefixes"] == expected

    manager = hass.config_entries.options
    form = await manager.async_init(entry.entry_id)
    assert form["type"] is FlowResultType.FORM
    (field,) = form["data_schema"].schema
    assert field.description["suggested_value"] == "\n".join(defaults)
    await assert_shared_prefixes(defaults)
    updated = await manager.async_configure(
        form["flow_id"],
        {CONF_NAME_PREFIXES: " Eigener   Zähler, MQTT\nmqtt\nAußen, AUSSEN, AUẞEN\n\n"},
    )
    assert updated["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.runtime_data is runtime_data
    expected = ["Eigener Zähler", "MQTT", "Außen"]
    await assert_prefix_updates(expected)
    await assert_shared_prefixes(expected)

    form = await manager.async_init(entry.entry_id)
    (field,) = form["data_schema"].schema
    assert field.description["suggested_value"] == "\n".join(expected)
    cleared = await manager.async_configure(form["flow_id"], {})
    assert cleared["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.runtime_data is runtime_data
    assert entry.options[CONF_NAME_PREFIXES] == []
    await assert_prefix_updates([])
    await assert_shared_prefixes([])

    form = await manager.async_init(entry.entry_id)
    (field,) = form["data_schema"].schema
    assert field.description["suggested_value"] == ""


async def test_group_members_live_source_issues(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    hass_read_only_access_token: str,
) -> None:
    """Expose the sum group's type, measurements, and live source issues."""
    assert await async_setup_component(hass, "websocket_api", {})
    hass.config.components.add("frontend")
    entry = await create_integration(hass)
    energy_id = "sensor.source_energy"
    power_id = "sensor.source_power"
    device_id = register_meter_device(hass, "Source", "source_energy", "source_power")
    set_energy(hass, energy_id, 15)
    set_power(hass, power_id, 30)
    result = await submit_group(
        hass, entry, GROUP_SUM, {CONF_NAME: "Total", CONF_DEVICES: [device_id]}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    (group_id,) = entry.subentries
    command = {"type": f"{DOMAIN}/members", "group_id": group_id, "subscribe": True}
    readonly_ws = await hass_ws_client(access_token=hass_read_only_access_token)
    await readonly_ws.send_json_auto_id(command)
    assert (await readonly_ws.receive_json())["error"]["code"] == "unauthorized"

    ws = await hass_ws_client()
    await ws.send_json_auto_id(command)
    result = await ws.receive_json()
    assert result["success"]
    subscription = result["id"]

    async def read_sources() -> dict[str, dict]:
        """Return the sensors from the next update for this subscription."""
        message = await ws.receive_json()
        assert message["type"] == "event" and message["id"] == subscription
        assert message["event"]["group_type"] == GROUP_SUM
        assert message["event"]["group_entities"] == {
            "energy": "sensor.total_energy",
            "power": "sensor.total_power",
            "active_devices": "sensor.total_active_devices",
        }
        return {source["entity_id"]: source for source in message["event"]["sensors"]}

    initial = await read_sources()
    assert initial[energy_id]["role"] == initial[power_id]["role"] == "add"
    assert initial[energy_id]["issue"] is initial[power_id]["issue"] is None

    set_power(hass, power_id, STATE_UNAVAILABLE)
    assert (await read_sources())[power_id]["issue"] == "missing"
    set_energy(hass, energy_id, STATE_UNAVAILABLE)
    assert (await read_sources())[energy_id]["issue"] == "missing"
    set_energy(hass, energy_id, 16)
    assert (await read_sources())[energy_id]["issue"] == "pending"
    set_energy(hass, energy_id, 16)
    assert (await read_sources())[energy_id]["issue"] is None

    await ws.send_json_auto_id(
        {"type": "unsubscribe_events", "subscription": subscription}
    )
    assert (await ws.receive_json())["success"]
    set_power(hass, power_id, 30)
    await ws.send_json_auto_id({"type": "ping"})
    assert (await ws.receive_json())["type"] == "pong"


async def test_group_members_refreshes_renamed_count_entity(
    recorder_mock: Recorder, hass: HomeAssistant, hass_ws_client: WebSocketGenerator
) -> None:
    """Update a switch-only group's subscribed overview on each count rename."""
    assert await async_setup_component(hass, "websocket_api", {})
    hass.config.components.add("frontend")
    entry = await create_integration(hass)
    plug = register_meter_device(hass, "Plug")
    relay = register_control(hass, plug, "switch.plug_relay")
    hass.states.async_set(relay, STATE_ON)
    result = await submit_group(
        hass, entry, GROUP_SUM, {CONF_NAME: "Plug group", CONF_DEVICES: [plug]}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    (group_id,) = entry.subentries
    ws = await hass_ws_client()
    await ws.send_json_auto_id(
        {"type": f"{DOMAIN}/members", "group_id": group_id, "subscribe": True}
    )
    response = await ws.receive_json()
    assert response["success"]
    subscription = response["id"]
    count = "sensor.plug_group_active_devices"
    initial = (await ws.receive_json())["event"]
    assert initial["group_entities"]["active_devices"] == count

    registry = er.async_get(hass)
    for new_entity_id in ("sensor.renamed_count", "sensor.new_count"):
        registry.async_update_entity(count, new_entity_id=new_entity_id)
        await hass.async_block_till_done()
        async with timeout(5):
            message = await ws.receive_json()
        assert message["type"] == "event" and message["id"] == subscription
        assert message["event"]["group_entities"]["active_devices"] == new_entity_id
        count = new_entity_id

    await ws.send_json_auto_id(
        {"type": "unsubscribe_events", "subscription": subscription}
    )
    assert (await ws.receive_json())["success"]
    registry.async_update_entity(count, new_entity_id="sensor.unsubscribed_count")
    await hass.async_block_till_done()
    await ws.send_json_auto_id({"type": "ping"})
    assert (await ws.receive_json())["type"] == "pong"


async def test_group_members_refreshes_after_meter_device_change(
    recorder_mock: Recorder, hass: HomeAssistant, hass_ws_client: WebSocketGenerator
) -> None:
    """Follow a selected threshold meter without a source status or total change."""
    assert await async_setup_component(hass, "websocket_api", {})
    hass.config.components.add("frontend")
    entry = await create_integration(hass)
    base = register_meter_device(hass, "Base", "base_energy")
    original = register_meter_device(hass, "Plug", "plug_watts")
    successor = register_meter_device(hass, "Replacement")
    power = "sensor.plug_watts"
    set_energy(hass, "sensor.base_energy", 15)
    set_power(hass, power, 10)
    result = await submit_group(
        hass,
        entry,
        GROUP_DIFFERENCE,
        {
            CONF_NAME: "Remaining",
            CONF_BASE_DEVICE: base,
            CONF_POWER_ENTITIES: [power],
            CONF_POWER_THRESHOLDS: [{"entity_id": power, "watts": 10}],
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    count = "sensor.remaining_active_devices"
    assert_active_counts(hass, count, {original: 1})

    (group_id,) = entry.subentries
    ws = await hass_ws_client()
    await ws.send_json_auto_id(
        {"type": f"{DOMAIN}/members", "group_id": group_id, "subscribe": True}
    )
    response = await ws.receive_json()
    assert response["success"]
    subscription = response["id"]
    initial = (await ws.receive_json())["event"]
    assert initial["members"] == [{"id": original, "name": "Plug"}]

    registry = er.async_get(hass)
    registry.async_update_entity(power, device_id=successor)
    await hass.async_block_till_done()
    async with timeout(5):
        message = await ws.receive_json()
    assert message["type"] == "event" and message["id"] == subscription
    overview = message["event"]
    assert overview["members"] == [{"id": successor, "name": "Replacement"}]
    assert (
        next(
            item["device_id"]
            for item in overview["sensors"]
            if item["entity_id"] == power
        )
        == successor
    )
    assert_active_counts(hass, count, {successor: 1})

    dr.async_get(hass).async_remove_device(successor)
    await hass.async_block_till_done()
    async with timeout(5):
        message = await ws.receive_json()
    assert message["type"] == "event" and message["id"] == subscription
    assert message["event"]["members"] == []
    assert_active_counts(hass, count, {})


async def test_existing_sum_group_gets_availability_switch(
    recorder_mock: Recorder, hass: HomeAssistant
) -> None:
    """Restore legacy group sensors and wait for fresh readings in strict mode."""
    entry = await create_integration(hass)
    light_device = register_meter_device(hass, "Light", "light_energy", "light_power")
    light = register_control(hass, light_device, "light.legacy_light")
    hass.states.async_set(light, STATE_ON)
    set_energy(hass, "sensor.light_energy", 10)
    set_energy(hass, "sensor.plug_energy", 5)
    set_power(hass, "sensor.light_power", 100)
    set_power(hass, "sensor.plug_power", 50)
    legacy_group = ConfigSubentry(
        subentry_type=GROUP_SUM,
        title="Kitchen",
        unique_id=None,
        data={
            CONF_NAME: "Kitchen",
            CONF_IMPORT_HISTORY: False,
            CONF_SOURCES: {
                SensorDeviceClass.ENERGY: {
                    "sensor.light_energy": 1,
                    "sensor.plug_energy": 1,
                },
                SensorDeviceClass.POWER: {
                    "sensor.light_power": 1,
                    "sensor.plug_power": 1,
                },
            },
        },
    )
    with patch("custom_components.electric_groups.switch.async_setup_entry"):
        assert hass.config_entries.async_add_subentry(entry, legacy_group)
        await hass.async_block_till_done()
    switch_id = "switch.kitchen_require_all_entities"
    energy_id, power_id = "sensor.kitchen_energy", "sensor.kitchen_power"
    deviation_id = "sensor.kitchen_deviation"
    assert hass.states.get(switch_id) is None
    await enable_entity(hass, deviation_id)
    state = hass.states.get(switch_id)
    assert state is not None and state.state == STATE_OFF
    registry = er.async_get(hass)
    assert registry.entities["switch.kitchen_group_switch"].hidden_by is None
    assert registry.entities["switch.kitchen_group_switch"].disabled
    assert hass.states.get("switch.kitchen_group_switch") is None
    assert_value(hass, deviation_id, -15)
    assert_value(hass, "sensor.kitchen_active_devices", 1)

    set_power(hass, "sensor.plug_power", STATE_UNAVAILABLE)
    assert_value(hass, power_id, 100)
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": switch_id}, blocking=True
    )
    assert_unavailable(hass, power_id)
    assert_value(hass, energy_id, 0)

    set_energy(hass, "sensor.plug_energy", STATE_UNAVAILABLE)
    set_energy(hass, "sensor.light_energy", 12)
    set_power(hass, "sensor.plug_power", 40)
    assert_value(hass, power_id, 140)
    assert_unavailable(hass, energy_id)
    # A cached lower reading on reconnection must not count as a meter reset.
    set_energy(hass, "sensor.plug_energy", 4)
    assert_unavailable(hass, energy_id)
    assert_unavailable(hass, deviation_id)
    set_energy(hass, "sensor.light_energy", 12)
    assert_unavailable(hass, energy_id)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert_unavailable(hass, energy_id)
    set_energy(hass, "sensor.plug_energy", 6)
    assert_value(hass, energy_id, 3)
    assert_value(hass, deviation_id, -15)

    set_energy(hass, "sensor.plug_energy", STATE_UNAVAILABLE)
    set_energy(hass, "sensor.plug_energy", 5.999)
    set_energy(hass, "sensor.light_energy", 12)
    assert_unavailable(hass, energy_id)
    set_energy(hass, "sensor.plug_energy", 5.999)
    assert_value(hass, energy_id, 3)
    assert_value(hass, deviation_id, -15)

    set_energy(hass, "sensor.plug_energy", STATE_UNAVAILABLE)
    set_power(hass, "sensor.plug_power", STATE_UNAVAILABLE)
    set_energy(hass, "sensor.light_energy", 13)
    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": switch_id}, blocking=True
    )
    assert_value(hass, energy_id, 4)
    assert_value(hass, power_id, 100)
    assert_unavailable(hass, deviation_id)


@pytest.mark.parametrize("group_type", [GROUP_SUM, GROUP_DIFFERENCE])
@pytest.mark.parametrize(
    "meter_reset", [False, True], ids=["stale-report", "meter-reset"]
)
async def test_partial_group_checks_apparent_meter_reset_on_reconnect(
    recorder_mock: Recorder, hass: HomeAssistant, group_type: str, meter_reset: bool
) -> None:
    """Keep accumulating energy while a returning meter needs confirmation."""
    entry = await create_integration(hass)
    base = "sensor.main_energy"
    member = "sensor.garden_energy"
    base_device = register_meter_device(hass, "Main", "main_energy")
    set_energy(hass, base, 1200)
    set_energy(hass, member, 450)
    selection = {CONF_NAME: "Home", CONF_ENERGY_ENTITIES: [member]}
    if group_type == GROUP_DIFFERENCE:
        selection[CONF_BASE_DEVICE] = base_device
    else:
        selection[CONF_ENERGY_ENTITIES] = [base, member]
    result = await submit_group(hass, entry, group_type, selection)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.services.async_call(
        "switch",
        "turn_off",
        {"entity_id": "switch.home_require_all_entities"},
        blocking=True,
    )
    energy_id = "sensor.home_energy"
    deviation_id = "sensor.home_deviation"
    status_id = "sensor.home_energy_source_status"
    await enable_entity(hass, deviation_id)
    weight = 1 if group_type == GROUP_SUM else -1
    deviation = -(1200 + weight * 450)
    assert_value(hass, deviation_id, deviation)

    set_energy(hass, member, STATE_UNAVAILABLE)
    set_energy(hass, base, 1202)
    assert_value(hass, energy_id, 2)
    assert_unavailable(hass, deviation_id)

    unconfirmed_reading = 0 if meter_reset else 449.0006
    set_energy(hass, member, unconfirmed_reading)
    assert_unavailable(hass, deviation_id)
    assert_value(hass, energy_id, 2)
    status = hass.states.get(status_id)
    assert status is not None and status.state == "partial"
    assert status.attributes["available_sources"] == 1
    assert status.attributes["pending_reports"] == [member]

    if meter_reset:
        set_energy(hass, member, unconfirmed_reading)
    else:
        set_energy(hass, member, 449000.6, UnitOfEnergy.WATT_HOUR)
    set_energy(hass, base, 1203)
    assert_value(hass, energy_id, 3)
    assert_unavailable(hass, deviation_id)
    if meter_reset:
        assert await hass.config_entries.async_unload(entry.entry_id)
        set_energy(hass, member, 1)
        assert await hass.config_entries.async_setup(entry.entry_id)
    else:
        assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    if not meter_reset:
        assert_value(hass, energy_id, 3)
        assert_unavailable(hass, deviation_id)
        set_energy(hass, member, 451)
        set_energy(hass, base, 1203)
    assert_value(hass, energy_id, 3 + weight)
    assert_value(hass, deviation_id, deviation + (weight * 450 if meter_reset else 0))
    status = hass.states.get(status_id)
    assert status is not None and status.state == "complete"
    assert "pending_reports" not in status.attributes


@pytest.mark.parametrize("group_type", [GROUP_SUM, GROUP_DIFFERENCE])
@pytest.mark.parametrize("require_all", [False, True], ids=["partial", "strict"])
@pytest.mark.parametrize(
    "lower_readings", [(4.4994, 4.4995), (0.25, 0, 0)], ids=["small-dip", "zero"]
)
async def test_group_ignores_delayed_energy_dip_after_reconnect(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    group_type: str,
    require_all: bool,
    lower_readings: tuple[float, ...],
) -> None:
    """Keep the original counter baseline when a recovered meter dips later."""
    entry = await create_integration(hass)
    base, member = "sensor.main_energy", "sensor.garden_energy"
    base_device = register_meter_device(hass, "Main", "main_energy")
    set_energy(hass, base, 12)
    set_energy(hass, member, 4.5)
    selection = {CONF_NAME: "Home", CONF_ENERGY_ENTITIES: [member]}
    if group_type == GROUP_DIFFERENCE:
        selection[CONF_BASE_DEVICE] = base_device
    else:
        selection[CONF_ENERGY_ENTITIES] = [base, member]
    result = await submit_group(hass, entry, group_type, selection)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    if not require_all:
        await hass.services.async_call(
            "switch",
            "turn_off",
            {"entity_id": "switch.home_require_all_entities"},
            blocking=True,
        )
    energy_id, deviation_id = "sensor.home_energy", "sensor.home_deviation"
    await enable_entity(hass, deviation_id)
    weight = 1 if group_type == GROUP_SUM else -1
    deviation = -(12 + weight * 4.5)

    offline_at = dt_util.utcnow()
    set_energy(hass, member, STATE_UNAVAILABLE)
    assert_unavailable(hass, deviation_id)
    freezer.move_to(offline_at + timedelta(seconds=12))
    set_energy(hass, member, 4.5)
    set_energy(hass, member, 4.5)
    set_energy(hass, base, 12)
    assert_value(hass, energy_id, 0)
    assert_value(hass, deviation_id, deviation)

    freezer.move_to(offline_at + timedelta(seconds=97))
    for lower_reading in lower_readings:
        set_energy(hass, member, lower_reading)
    set_energy(hass, base, 12.5)
    if lower_readings[-1] == 0:
        assert_unavailable(hass, deviation_id)
        if require_all:
            assert_unavailable(hass, energy_id)
        else:
            assert_value(hass, energy_id, 0.5)
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        assert_unavailable(hass, deviation_id)
    else:
        assert_value(hass, energy_id, 0.5)
        assert_value(hass, deviation_id, deviation)

    set_energy(hass, member, 4.625)
    set_energy(hass, base, 12.5)
    assert_value(hass, energy_id, 0.5 + weight * 0.125)
    assert_value(hass, deviation_id, deviation)


@pytest.mark.parametrize(
    ("was_offline", "legacy_checkpoint"),
    [(False, False), (False, True), (True, False)],
    ids=["online", "legacy-checkpoint", "after-outage"],
)
async def test_strict_group_recognizes_meter_reset_reported_while_unloaded(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    was_offline: bool,
    legacy_checkpoint: bool,
) -> None:
    """Restore a confirmed reset and honor any outstanding outage reports."""
    entry = await create_sum_group_with_meter(hass)
    meter = "sensor.meter_energy"
    energy_id, deviation_id = "sensor.office_energy", "sensor.office_deviation"
    await enable_entity(hass, deviation_id)

    if was_offline:
        set_energy(hass, meter, STATE_UNAVAILABLE)
    set_energy(hass, meter, 0)
    assert_unavailable(hass, energy_id)
    assert_unavailable(hass, deviation_id)
    storage = entry.runtime_data
    assert await hass.config_entries.async_unload(entry.entry_id)
    if legacy_checkpoint:
        (checkpoint,) = storage.states.values()
        checkpoint.pop("pending_outage_reports", None)
        await storage.async_save()
    set_energy(hass, meter, 1)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    if was_offline:
        assert_unavailable(hass, energy_id)
        assert_unavailable(hass, deviation_id)
        set_energy(hass, meter, 1)
    assert_value(hass, energy_id, 1)
    assert_value(hass, deviation_id, 0)


@pytest.mark.parametrize("legacy_checkpoint", [False, True], ids=["live", "legacy"])
async def test_partial_group_clears_suspected_reset_after_rebound(
    recorder_mock: Recorder, hass: HomeAssistant, legacy_checkpoint: bool
) -> None:
    """Restore source coverage when a meter rebounds within the dip tolerance."""
    entry = await create_sum_group_with_meter(hass)
    await hass.services.async_call(
        "switch",
        "turn_off",
        {"entity_id": "switch.office_require_all_entities"},
        blocking=True,
    )
    meter = "sensor.meter_energy"
    energy_id, deviation_id = "sensor.office_energy", "sensor.office_deviation"
    await enable_entity(hass, deviation_id)

    set_energy(hass, meter, 0)
    assert_unavailable(hass, deviation_id)
    if legacy_checkpoint:
        storage = entry.runtime_data
        assert await hass.config_entries.async_unload(entry.entry_id)
        (checkpoint,) = storage.states.values()
        checkpoint.pop("pending_outage_reports", None)
        # Older code kept the rebound in the checkpoint as a pending reset.
        (candidate,) = checkpoint["pending_reset_readings"].values()
        candidate["value"] = 99
        await storage.async_save()
        set_energy(hass, meter, 99)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert_value(hass, deviation_id, -100)
    for reading in (99, 99.5):
        set_energy(hass, meter, reading)
        assert_value(hass, energy_id, 0)
        assert_value(hass, deviation_id, -100)

    status = hass.states.get("sensor.office_energy_source_status")
    assert status is not None and status.state == "complete"
    assert status.attributes["available_sources"] == 1
    assert "pending_reports" not in status.attributes
    set_energy(hass, meter, 101)
    assert_value(hass, energy_id, 1)
    assert_value(hass, deviation_id, -100)


async def test_partial_group_reports_no_readings_when_sole_meter_is_pending(
    recorder_mock: Recorder, hass: HomeAssistant
) -> None:
    """Show zero usable readings while the only meter awaits confirmation."""
    await create_sum_group_with_meter(hass)
    await hass.services.async_call(
        "switch",
        "turn_off",
        {"entity_id": "switch.office_require_all_entities"},
        blocking=True,
    )
    meter = "sensor.meter_energy"
    set_energy(hass, meter, STATE_UNAVAILABLE)
    set_energy(hass, meter, 0)
    assert_value(hass, "sensor.office_energy", 0)
    status = hass.states.get("sensor.office_energy_source_status")
    assert status is not None and status.state == "no_readings"
    assert status.attributes["available_sources"] == 0
    assert status.attributes["pending_reports"] == [meter]


@pytest.mark.parametrize(
    ("group_type", "total"), [(GROUP_SUM, 4), (GROUP_DIFFERENCE, 2)]
)
async def test_pending_energy_reports_repair(
    recorder_mock: Recorder, hass: HomeAssistant, group_type: str, total: float
) -> None:
    """Confirm energy recovery without publishing an incomplete power reading."""
    assert await async_setup_component(hass, REPAIRS_DOMAIN, {})
    entry = await create_integration(hass)
    base, member = "sensor.main_energy", "sensor.load_energy"
    base_power, member_power = "sensor.main_power", "sensor.load_power"
    idle = "sensor.idle_energy"
    load_device = register_meter_device(hass, "load", "load_energy")
    er.async_get(hass).async_update_entity(member, name="Meter [Office]")
    data = {
        CONF_NAME: "Office",
        CONF_POWER_ENTITIES: [member_power],
        CONF_ENERGY_ENTITIES: [member, idle, base]
        if group_type == GROUP_SUM
        else [member, idle],
    }
    if group_type == GROUP_DIFFERENCE:
        data[CONF_BASE_DEVICE] = register_meter_device(
            hass, "base", "main_energy", "main_power"
        )
        set_power(hass, base_power, 100)
    set_energy(hass, base, 100)
    set_energy(hass, member, 40)
    set_energy(hass, idle, 7)
    set_power(hass, member_power, 30)
    result = await submit_group(hass, entry, group_type, data)
    assert result["type"] is FlowResultType.CREATE_ENTRY

    (group_id,) = entry.subentries
    issue_id = f"{ISSUE_PENDING_ENERGY_REPORTS}_{group_id}"
    issues = ir.async_get(hass)
    energy_id = "sensor.office_energy"
    energy_status_id = "sensor.office_energy_source_status"
    power_id = "sensor.office_power"
    switch_id = "switch.office_require_all_entities"
    assert_value(hass, power_id, 30 if group_type == GROUP_SUM else 70)
    set_power(hass, member_power, STATE_UNAVAILABLE)
    assert_unavailable(hass, power_id)

    set_energy(hass, member, STATE_UNAVAILABLE)
    set_energy(hass, base, 103)
    assert_unavailable(hass, energy_id)
    status = hass.states.get(energy_status_id)
    assert status is not None and status.state == "missing_sources"
    assert status.attributes["missing_sources"] == [member]
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=61))
    assert issues.async_get_issue(DOMAIN, issue_id) is None

    set_energy(hass, member, 41)
    assert_unavailable(hass, energy_id)
    status = hass.states.get(energy_status_id)
    assert status is not None and status.state == "waiting_for_reports"
    assert status.attributes["available_sources"] == 3
    assert status.attributes["pending_reports"] == [idle, member, base]
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=58))
    assert issues.async_get_issue(DOMAIN, issue_id) is None
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=61))
    issue = issues.async_get_issue(DOMAIN, issue_id)
    assert issue is not None and issue.is_fixable
    assert issue.translation_placeholders == {
        "group": "Office",
        "entities": f"{idle}, {member}, {base}",
    }

    set_energy(hass, base, 103)
    status = hass.states.get(energy_status_id)
    assert status is not None and status.state == "waiting_for_reports"
    assert status.attributes["pending_reports"] == [idle, member]
    updated_issue = issues.async_get_issue(DOMAIN, issue_id)
    assert updated_issue is not None and updated_issue.created == issue.created
    assert updated_issue.translation_placeholders == {
        "group": "Office",
        "entities": f"{idle}, {member}",
    }

    events = async_capture_events(hass, EVENT_STATE_CHANGED)
    manager = repairs_flow_manager(hass)
    assert manager is not None
    result = await manager.async_init(DOMAIN, context={"issue_id": issue_id})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "confirm"
    entity_links = (
        f"- `{idle}`\n"
        f"- [Meter \\[Office\\] (`{member}`)](/config/devices/device/{load_device})"
    )
    placeholders = {
        "group": "Office",
        "group_name": "Office",
        "entities": entity_links,
    }
    assert result["description_placeholders"] == placeholders
    flow_key = f"component.{DOMAIN}.issues.{updated_issue.translation_key}.fix_flow"
    prefix = f"{flow_key}.step.{result['step_id']}"
    for language, button in (("de", "Reparieren"), ("en", "Repair")):
        translations = await async_get_translations(hass, language, "issues", [DOMAIN])
        assert "Office" in translations[f"{prefix}.title"].format_map(placeholders)
        description = translations[f"{prefix}.description"].format_map(placeholders)
        assert entity_links in description
        assert "Office" in description
        assert translations[f"{prefix}.submit"] == button
    assert_unavailable(hass, energy_id)

    manager.async_abort(result["flow_id"])
    assert issues.async_get_issue(DOMAIN, issue_id) == updated_issue
    assert_unavailable(hass, energy_id)
    assert all(event.data["entity_id"] != switch_id for event in events)

    result = await manager.async_init(DOMAIN, context={"issue_id": issue_id})
    assert result["type"] is FlowResultType.FORM
    result = await manager.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["description_placeholders"] == {"group_name": "Office"}
    for language, expected in (
        ("de", "Die Energie-Entität der Gruppe Office ist wieder verfügbar."),
        ("en", "The energy entity for the Office group is available again."),
    ):
        translations = await async_get_translations(hass, language, "issues", [DOMAIN])
        message = translations[f"{flow_key}.create_entry.default"].format_map(
            result["description_placeholders"]
        )
        assert message == expected
    assert issues.async_get_issue(DOMAIN, issue_id) is None
    assert_value(hass, energy_id, total)
    status = hass.states.get(energy_status_id)
    assert status is not None and status.state == "complete"
    assert "pending_reports" not in status.attributes
    assert_unavailable(hass, power_id)
    assert all(event.data["entity_id"] not in {power_id, switch_id} for event in events)

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert_value(hass, energy_id, total)
    assert_unavailable(hass, power_id)
    switch = hass.states.get(switch_id)
    assert switch is not None and switch.state == STATE_ON
    set_energy(hass, member, STATE_UNAVAILABLE)
    assert_unavailable(hass, energy_id)


async def test_source_status_diagnostics(
    recorder_mock: Recorder, hass: HomeAssistant, hass_client: ClientSessionGenerator
) -> None:
    """Show partial and missing readings and export status for the entry and device."""
    entry = await create_integration(hass)
    first, second = "sensor.first_power", "sensor.second_power"
    register_meter_device(hass, "second", "second_power")
    set_power(hass, first, 30)
    set_power(hass, second, STATE_UNAVAILABLE)
    result = await submit_group(
        hass,
        entry,
        GROUP_SUM,
        {CONF_NAME: "Kitchen", CONF_POWER_ENTITIES: [first, second]},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY

    power = "sensor.kitchen_power"
    status_id = "sensor.kitchen_power_source_status"
    registry = er.async_get(hass)
    status_entry = registry.async_get(status_id)
    assert status_entry is not None
    assert status_entry.entity_category is EntityCategory.DIAGNOSTIC
    (group_id,) = entry.subentries
    assert status_entry.config_subentry_id == group_id
    assert status_entry.device_id is not None
    device = dr.async_get(hass).async_get(status_entry.device_id)
    assert device is not None and (DOMAIN, group_id) in device.identifiers

    assert_unavailable(hass, power)
    status = hass.states.get(status_id)
    assert status is not None and status.state == "missing_sources"
    assert status.attributes["missing_sources"] == [second]

    await hass.services.async_call(
        "switch",
        "turn_off",
        {"entity_id": "switch.kitchen_require_all_entities"},
        blocking=True,
    )
    assert_value(hass, power, 30)
    status = hass.states.get(status_id)
    assert status is not None and status.state == "partial"
    assert status.attributes["available_sources"] == 1
    assert status.attributes["total_sources"] == 2

    group_diagnostics = {
        "group_type": GROUP_SUM,
        "require_all_sources": False,
        "power": {
            "status": "partial",
            "available_sources": 1,
            "total_sources": 2,
            "missing_sources": ["source_1"],
        },
        "energy": {"status": "no_sources", "available_sources": 0, "total_sources": 0},
    }
    assert await get_diagnostics_for_config_entry(hass, hass_client, entry) == {
        "groups": [group_diagnostics]
    }
    assert await get_diagnostics_for_device(hass, hass_client, entry, device) == (
        group_diagnostics
    )

    registry.async_remove(second)
    set_power(hass, first, STATE_UNAVAILABLE)
    assert_value(hass, power, 0)
    status = hass.states.get(status_id)
    assert status is not None and status.state == "no_readings"
    assert status.attributes["available_sources"] == 0
    assert status.attributes["missing_sources"] == [first]
    assert status.attributes["unresolved_sources"] == 1


async def test_reload_refreshes_cached_repair_translations(
    recorder_mock: Recorder, hass: HomeAssistant
) -> None:
    """After a reload, serve repair texts added since the cache was populated."""
    entry = await create_integration(hass)
    async_invalidate_translations(hass, {DOMAIN})
    with patch(
        "homeassistant.helpers.translation._load_translations_files_by_language",
        return_value={},
    ):
        assert await async_get_translations(hass, "de", "issues", [DOMAIN]) == {}

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    translations = await async_get_translations(hass, "de", "issues", [DOMAIN])
    prefix = f"component.{DOMAIN}.issues.{ISSUE_PENDING_ENERGY_REPORTS}.fix_flow.step"
    assert "{entities}" in translations[f"{prefix}.confirm.description"]
    assert translations[f"{prefix}.confirm.submit"] == "Reparieren"


async def test_pending_energy_repair_waits_for_home_assistant_startup(
    recorder_mock: Recorder, hass: HomeAssistant
) -> None:
    """Restore a waiting group and publish its repair after startup."""
    assert await async_setup_component(hass, REPAIRS_DOMAIN, {})
    entry = await create_integration(hass)
    meter = "sensor.load_energy"
    set_energy(hass, meter, 10)
    result = await submit_group(
        hass, entry, GROUP_SUM, {CONF_NAME: "Office", CONF_ENERGY_ENTITIES: [meter]}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    (group_id,) = entry.subentries
    issue_id = f"{ISSUE_PENDING_ENERGY_REPORTS}_{group_id}"
    issues = ir.async_get(hass)

    set_energy(hass, meter, STATE_UNAVAILABLE)
    set_energy(hass, meter, 10)
    hass.set_state(CoreState.starting)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    prefix = f"component.{DOMAIN}.issues.{ISSUE_PENDING_ENERGY_REPORTS}.fix_flow.step"
    cached = async_get_cached_translations(hass, hass.config.language, "issues", DOMAIN)
    assert f"{prefix}.confirm.description" in cached

    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=61))
    assert_unavailable(hass, "sensor.office_energy")
    assert issues.async_get_issue(DOMAIN, issue_id) is None

    await hass.async_start()
    assert issues.async_get_issue(DOMAIN, issue_id) is None
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=61))
    assert issues.async_get_issue(DOMAIN, issue_id) is not None

    manager = repairs_flow_manager(hass)
    assert manager is not None
    form = await manager.async_init(DOMAIN, context={"issue_id": issue_id})
    assert form["type"] is FlowResultType.FORM
    resources = await async_get_translations(hass, "de", "issues")
    description = resources[f"{prefix}.{form['step_id']}.description"].format_map(
        form["description_placeholders"]
    )
    assert meter in description
    assert "Office" in description
    manager.async_abort(form["flow_id"])


async def test_pending_energy_reports_repair_cleanup(
    recorder_mock: Recorder, hass: HomeAssistant
) -> None:
    """Clear resolved issues and reject confirmation of a superseded outage."""
    assert await async_setup_component(hass, REPAIRS_DOMAIN, {})
    manager = repairs_flow_manager(hass)
    assert manager is not None
    entry = await create_integration(hass)
    member = "sensor.load_energy"
    set_energy(hass, member, 10)
    result = await submit_group(
        hass, entry, GROUP_SUM, {CONF_NAME: "Office", CONF_ENERGY_ENTITIES: [member]}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    (group_id,) = entry.subentries
    issue_id = f"{ISSUE_PENDING_ENERGY_REPORTS}_{group_id}"
    issues = ir.async_get(hass)

    set_energy(hass, member, STATE_UNAVAILABLE)
    set_energy(hass, member, 10)
    set_energy(hass, member, 10)
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=61))
    assert issues.async_get_issue(DOMAIN, issue_id) is None

    set_energy(hass, member, STATE_UNAVAILABLE)
    set_energy(hass, member, 10)
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=61))
    assert issues.async_get_issue(DOMAIN, issue_id) is not None
    set_energy(hass, member, 10)
    assert issues.async_get_issue(DOMAIN, issue_id) is None
    assert_value(hass, "sensor.office_energy", 0)

    set_energy(hass, member, STATE_UNAVAILABLE)
    set_energy(hass, member, 10)
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=61))
    assert issues.async_get_issue(DOMAIN, issue_id) is not None
    form = await manager.async_init(DOMAIN, context={"issue_id": issue_id})
    assert form["type"] is FlowResultType.FORM
    set_energy(hass, member, STATE_UNAVAILABLE)
    assert issues.async_get_issue(DOMAIN, issue_id) is None

    set_energy(hass, member, 10)
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=61))
    assert issues.async_get_issue(DOMAIN, issue_id) is not None
    stale_result = await manager.async_configure(form["flow_id"], {})
    assert stale_result["type"] is FlowResultType.ABORT
    assert stale_result["reason"] == "no_longer_applicable"
    assert issues.async_get_issue(DOMAIN, issue_id) is not None
    assert_unavailable(hass, "sensor.office_energy")
    assert hass.config_entries.async_remove_subentry(entry, group_id)
    await hass.async_block_till_done()
    assert issues.async_get_issue(DOMAIN, issue_id) is None


async def test_difference_power_requires_available_base_reading(
    recorder_mock: Recorder, hass: HomeAssistant
) -> None:
    """Skip missing readings and resume power when a base sensor returns."""
    entry = await create_integration(hass)
    base = register_meter_device(
        hass, "base", "base_energy", "base_main_power", "base_aux_power"
    )
    main, auxiliary = "sensor.base_main_power", "sensor.base_aux_power"
    set_energy(hass, "sensor.base_energy", 10)
    set_power(hass, main, 180)
    set_power(hass, auxiliary, 20)
    set_power(hass, "sensor.downstream_power", 40)
    set_power(hass, "sensor.other_power", 10)
    result = await submit_group(
        hass,
        entry,
        GROUP_DIFFERENCE,
        {
            CONF_NAME: "Remaining",
            CONF_BASE_DEVICE: base,
            CONF_POWER_ENTITIES: ["sensor.downstream_power", "sensor.other_power"],
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.services.async_call(
        "switch",
        "turn_off",
        {"entity_id": "switch.remaining_require_all_entities"},
        blocking=True,
    )

    entity_id = "sensor.remaining_power"
    assert_value(hass, entity_id, 150)
    set_power(hass, "sensor.downstream_power", STATE_UNAVAILABLE)
    assert_value(hass, entity_id, 190)
    set_power(hass, auxiliary, STATE_UNAVAILABLE)
    assert_value(hass, entity_id, 170)
    set_power(hass, main, STATE_UNAVAILABLE)
    set_power(hass, "sensor.downstream_power", 40)
    state = hass.states.get(entity_id)
    assert state is not None and state.state == STATE_UNAVAILABLE
    status = hass.states.get("sensor.remaining_power_source_status")
    assert status is not None and status.state == "missing_base"
    assert status.attributes["missing_sources"] == [auxiliary, main]
    set_power(hass, main, 180)
    assert_value(hass, entity_id, 130)


async def test_difference_rejects_base_devices_with_zero_or_multiple_energy_sensors(
    recorder_mock: Recorder, hass: HomeAssistant
) -> None:
    """Require one compatible energy sensor on the selected base device."""
    entry = await create_integration(hass)
    power_only = register_meter_device(hass, "power_only", "base_power")
    two_meters = register_meter_device(hass, "two_meters", "base_a", "base_b")
    set_power(hass, "sensor.base_power", 50)
    set_energy(hass, "sensor.base_a", 10)
    set_energy(hass, "sensor.base_b", 10)
    set_energy(hass, "sensor.member_energy", 3)

    for base_device in (power_only, two_meters):
        result = await submit_group(
            hass,
            entry,
            GROUP_DIFFERENCE,
            {
                CONF_NAME: "Remaining",
                CONF_BASE_DEVICE: base_device,
                CONF_ENERGY_ENTITIES: ["sensor.member_energy"],
            },
        )
        assert result["type"] is FlowResultType.FORM
        assert result["errors"] == {
            CONF_BASE_DEVICE: "base_device_requires_one_energy_sensor"
        }
    assert not entry.subentries


async def test_difference_requires_members_with_usable_inputs(
    recorder_mock: Recorder, hass: HomeAssistant
) -> None:
    """Reject discarded power as the sole input and allow a count-only member."""
    entry = await create_integration(hass)
    base = register_meter_device(hass, "Base", "base_energy")
    power_only = register_meter_device(hass, "Meter", "meter_watts")
    light_device = register_meter_device(hass, "Light")
    light = register_control(hass, light_device, "light.member_light")
    hass.states.async_set(light, STATE_ON)
    set_energy(hass, "sensor.base_energy", 10)
    set_power(hass, "sensor.standalone_power", 43)
    set_power(hass, "sensor.meter_watts", 10)

    data = {CONF_NAME: "Remaining", CONF_BASE_DEVICE: base}
    for selection in (
        {CONF_POWER_ENTITIES: ["sensor.standalone_power"]},
        {CONF_DEVICES: [power_only]},
    ):
        result = await submit_group(hass, entry, GROUP_DIFFERENCE, data | selection)
        assert result["type"] is FlowResultType.FORM
        assert result["errors"] == {"base": "select_members"}
    assert not entry.subentries

    result = await submit_group(
        hass, entry, GROUP_DIFFERENCE, data | {CONF_DEVICES: [light_device]}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    count = "sensor.remaining_active_devices"
    assert_value(hass, count, 1)
    assert er.async_get(hass).async_get("switch.remaining_group_switch") is None

    (group_id,) = entry.subentries
    manager = hass.config_entries.subentries
    form = await manager.async_init(
        (entry.entry_id, GROUP_DIFFERENCE),
        context={"source": "reconfigure", "subentry_id": group_id},
    )
    assert CONF_REQUIRE_ALL_ON not in form["data_schema"].schema
    result = await manager.async_configure(
        form["flow_id"], data | {CONF_POWER_ENTITIES: ["sensor.standalone_power"]}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "select_members"}
    assert_value(hass, count, 1)


async def test_difference_power_sensor_follows_base_device(
    recorder_mock: Recorder, hass: HomeAssistant
) -> None:
    """Create and remove the power entity as the base gains or loses power support."""
    entry = await create_integration(hass)
    energy_only = register_meter_device(hass, "energy_only", "base_energy")
    with_power = register_meter_device(hass, "with_power", "upstream", "upstream_power")
    member = register_meter_device(hass, "member", "member_energy", "member_power")
    set_energy(hass, "sensor.base_energy", 10)
    set_energy(hass, "sensor.upstream", 15)
    set_energy(hass, "sensor.member_energy", 3)
    set_power(hass, "sensor.upstream_power", 90)
    set_power(hass, "sensor.member_power", 25)

    data = {
        CONF_NAME: "Remaining",
        CONF_BASE_DEVICE: energy_only,
        CONF_DEVICES: [member],
    }
    result = await submit_group(hass, entry, GROUP_DIFFERENCE, data)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    (subentry_id,) = entry.subentries
    manager = hass.config_entries.subentries
    registry = er.async_get(hass)
    power_id = "sensor.remaining_power"
    energy_id = "sensor.remaining_energy"
    assert registry.async_get(power_id) is None
    assert hass.states.get(power_id) is None
    set_energy(hass, "sensor.member_energy", 4)
    set_energy(hass, "sensor.base_energy", 13)
    assert_value(hass, energy_id, 2)

    for base_device in (with_power, energy_only):
        form = await manager.async_init(
            (entry.entry_id, GROUP_DIFFERENCE),
            context={"source": "reconfigure", "subentry_id": subentry_id},
        )
        result = await manager.async_configure(
            form["flow_id"], data | {CONF_BASE_DEVICE: base_device}
        )
        assert result["type"] is FlowResultType.ABORT
        await hass.async_block_till_done()
        assert_value(hass, energy_id, 2)
        if base_device == with_power:
            assert_value(hass, power_id, 65)
        else:
            assert registry.async_get(power_id) is None
            assert hass.states.get(power_id) is None


async def test_difference_outage_reload_and_reconfigure(
    recorder_mock: Recorder, hass: HomeAssistant
) -> None:
    """Compare live member readings with group energy published at the base's pace."""
    entry = await create_integration(hass)
    base = register_meter_device(hass, "base", "upstream", "upstream_power")
    set_energy(hass, "sensor.upstream", 10)
    set_energy(hass, "sensor.downstream", 4)
    set_energy(hass, "sensor.another", 30)
    set_power(hass, "sensor.upstream_power", 200)
    set_power(hass, "sensor.downstream_power", 50)
    manager = hass.config_entries.subentries
    form = await manager.async_init(
        (entry.entry_id, GROUP_DIFFERENCE), context={"source": "user"}
    )
    valid = {
        CONF_NAME: "Strip",
        CONF_BASE_DEVICE: base,
        CONF_ENERGY_ENTITIES: ["sensor.downstream"],
        CONF_POWER_ENTITIES: ["sensor.downstream_power"],
    }
    with pytest.raises(InvalidData):
        await manager.async_configure(
            form["flow_id"],
            {key: value for key, value in valid.items() if key != CONF_BASE_DEVICE},
        )
    result = await manager.async_configure(form["flow_id"], valid)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    deviation_id = "sensor.strip_deviation"
    await enable_entity(hass, deviation_id)
    switch_id = "switch.strip_require_all_entities"
    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": switch_id}, blocking=True
    )

    entity_id = "sensor.strip_energy"
    assert_value(hass, "sensor.strip_power", 150)
    assert_value(hass, deviation_id, -6)
    initial = hass.states.get(entity_id)
    assert initial is not None
    last_reported = initial.last_reported
    set_energy(hass, "sensor.downstream", 5)
    assert_value(hass, entity_id, 0)
    assert_value(hass, deviation_id, -5)
    assert initial.last_reported == last_reported
    set_energy(hass, "sensor.upstream", 10)
    assert_value(hass, entity_id, -1)
    assert_value(hass, deviation_id, -6)
    set_energy(hass, "sensor.upstream", STATE_UNAVAILABLE)
    set_energy(hass, "sensor.downstream", 6)
    set_energy(hass, "sensor.downstream", STATE_UNAVAILABLE)
    assert_value(hass, entity_id, -2)
    assert_unavailable(hass, deviation_id)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert_value(hass, entity_id, -2)
    set_energy(hass, "sensor.upstream", 13)
    assert_value(hass, entity_id, 1)
    assert_unavailable(hass, deviation_id)
    set_energy(hass, "sensor.downstream", 6)
    assert_value(hass, deviation_id, -6)
    set_power(hass, "sensor.downstream_power", 80)
    assert_value(hass, "sensor.strip_power", 120)

    (subentry_id,) = entry.subentries
    # Simulate the saved checkpoint of a group created by the previous code.
    entry.runtime_data.states[subentry_id].pop("published_total")
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert_value(hass, entity_id, 1)
    set_energy(hass, "sensor.downstream", 7)
    assert_value(hass, entity_id, 1)
    set_energy(hass, "sensor.upstream", 14)
    assert_value(hass, entity_id, 1)

    form = await manager.async_init(
        (entry.entry_id, GROUP_DIFFERENCE),
        context={"source": "reconfigure", "subentry_id": subentry_id},
    )
    cycle = await manager.async_configure(
        form["flow_id"],
        valid
        | {
            CONF_ENERGY_ENTITIES: [entity_id],
        },
    )
    assert cycle["errors"] == {"base": "cyclic_group"}
    result = await manager.async_configure(
        form["flow_id"],
        valid
        | {
            CONF_ENERGY_ENTITIES: ["sensor.downstream", "sensor.another"],
        },
    )
    assert result["type"] is FlowResultType.ABORT
    await hass.async_block_till_done()
    switch_state = hass.states.get(switch_id)
    assert switch_state is not None and switch_state.state == STATE_OFF
    assert_value(hass, entity_id, 1)
    assert_value(hass, deviation_id, 24)

    # Keep the increment before the reset and the confirmed reading after it.
    set_energy(hass, "sensor.another", 31)
    set_energy(hass, "sensor.another", 0)
    assert_value(hass, entity_id, 1)
    assert_unavailable(hass, deviation_id)
    set_energy(hass, "sensor.another", 2)
    set_energy(hass, "sensor.upstream", 14)
    assert_value(hass, entity_id, -2)


async def test_difference_availability_switch(
    recorder_mock: Recorder, hass: HomeAssistant
) -> None:
    """Start new switches on and retain each group's setting across reloads."""
    entry = await create_integration(hass)
    base_device = register_meter_device(hass, "base", "main_energy", "main_power")
    base, member = "sensor.main_energy", "sensor.load_energy"
    set_energy(hass, base, 100)
    set_energy(hass, member, 40)
    set_power(hass, "sensor.main_power", 100)
    set_power(hass, "sensor.load_power", 50)
    result = await submit_group(
        hass,
        entry,
        GROUP_DIFFERENCE,
        {
            CONF_NAME: "Office",
            CONF_BASE_DEVICE: base_device,
            CONF_ENERGY_ENTITIES: [member],
            CONF_POWER_ENTITIES: ["sensor.load_power"],
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY

    energy_id = "sensor.office_energy"
    power_id = "sensor.office_power"
    switch_id = "switch.office_require_all_energy_sources"
    registry = er.async_get(hass)
    energy = registry.async_get(energy_id)
    switch = registry.async_get("switch.office_require_all_entities")
    assert energy is not None and switch is not None
    assert energy.device_id == switch.device_id
    (group_id,) = entry.subentries
    assert switch.unique_id == f"{group_id}_require_all_energy_sources"
    registry.async_update_entity(switch.entity_id, new_entity_id=switch_id)
    await hass.async_block_till_done()
    state = hass.states.get(switch_id)
    assert state is not None and state.state == STATE_ON
    assert state.name == "Office Require all entities"

    set_energy(hass, member, STATE_UNAVAILABLE)
    assert_unavailable(hass, energy_id)
    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": switch_id}, blocking=True
    )
    result = await submit_group(
        hass, entry, GROUP_SUM, {CONF_NAME: "Meter total", CONF_ENERGY_ENTITIES: [base]}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    state = hass.states.get(switch_id)
    assert state is not None and state.state == STATE_OFF
    other_switch = hass.states.get("switch.meter_total_require_all_entities")
    assert other_switch is not None and other_switch.state == STATE_ON

    set_energy(hass, base, 105)
    assert_value(hass, energy_id, 5)
    set_energy(hass, member, 43)
    assert_value(hass, energy_id, 2)

    set_power(hass, "sensor.load_power", STATE_UNAVAILABLE)
    assert_value(hass, power_id, 100)
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": switch_id}, blocking=True
    )
    assert_unavailable(hass, power_id)
    assert_value(hass, energy_id, 2)
    set_energy(hass, base, STATE_UNAVAILABLE)
    set_energy(hass, member, 44)
    assert_unavailable(hass, energy_id)

    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": switch_id}, blocking=True
    )
    assert_value(hass, energy_id, 1)
    assert_value(hass, power_id, 100)
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": switch_id}, blocking=True
    )
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    state = hass.states.get(switch_id)
    assert state is not None and state.state == STATE_ON
    assert_unavailable(hass, energy_id)
    assert_unavailable(hass, power_id)
    set_power(hass, "sensor.load_power", 35)
    assert_value(hass, power_id, 65)
    assert_unavailable(hass, energy_id)

    set_energy(hass, member, STATE_UNAVAILABLE)
    set_energy(hass, base, 110)
    assert_unavailable(hass, energy_id)
    set_energy(hass, member, 45)
    assert_unavailable(hass, energy_id)
    set_energy(hass, base, 110)
    assert_unavailable(hass, energy_id)

    set_energy(hass, member, STATE_UNAVAILABLE)
    set_energy(hass, member, 45)
    set_energy(hass, member, 45)
    assert_unavailable(hass, energy_id)
    set_energy(hass, base, 110)
    assert_value(hass, energy_id, 5)
    set_energy(hass, member, 46)
    assert_value(hass, energy_id, 5)
    set_energy(hass, base, 110)
    assert_value(hass, energy_id, 4)

    set_power(hass, "sensor.main_power", STATE_UNAVAILABLE)
    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": switch_id}, blocking=True
    )
    assert_unavailable(hass, power_id)
    set_power(hass, "sensor.main_power", 100)
    assert_value(hass, power_id, 65)


async def test_continuation_device_and_members_page(
    recorder_mock: Recorder, hass: HomeAssistant, hass_ws_client: WebSocketGenerator
) -> None:
    """Keep live displays on a separate device and link the actual history sensors."""
    assert await async_setup_component(hass, "websocket_api", {})
    hass.config.components.add("frontend")
    await hass.async_start()
    start = dt_util.utcnow().replace(minute=0, second=0, microsecond=0)
    start -= timedelta(hours=1)
    recorder_mock.async_import_statistics(
        energy_statistics_metadata("sensor.retired_energy"),
        [StatisticData(start=start, state=100, sum=20)],
        Statistics,
    )
    recorder_mock.async_import_statistics(
        power_statistics_metadata("sensor.retired_power"),
        [StatisticData(start=start, mean=50, min=20, max=60)],
        Statistics,
    )
    await async_wait_recording_done(hass)
    meter = register_meter_device(hass, "Plug", "plug_energy", "plug_power")
    set_energy(hass, "sensor.plug_energy", 100)
    set_power(hass, "sensor.plug_power", 80)
    entry = await create_integration(hass)
    result = await submit_group(
        hass,
        entry,
        CONTINUATION,
        {
            CONF_NAME: "Laundry",
            CONF_PREVIOUS_ENERGY_STATISTIC: "sensor.retired_energy",
            CONF_PREVIOUS_POWER_STATISTIC: "sensor.retired_power",
            CONF_CURRENT_DEVICE: meter,
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    (group_id,) = entry.subentries
    devices = dr.async_get(hass)
    registry = er.async_get(hass)
    device = devices.async_get_device_by_identifier((DOMAIN, group_id), entry.entry_id)
    assert device is not None
    assert device.entry_type == dr.DeviceEntryType.SERVICE
    assert (
        device.configuration_url == f"homeassistant://{MEMBERS_PANEL_PATH}/{group_id}"
    )
    assert device.name == "Laundry"
    assert device.id != meter
    displays = {}
    for kind, value in (("energy", 20), ("power", 80)):
        output = registry.async_get(f"sensor.laundry_{kind}")
        assert output.device_id == meter
        display = registry.async_get_entity_id(
            "sensor", DOMAIN, f"{group_id}_{kind}_display"
        )
        displays[kind] = display
        assert registry.async_get(display).device_id == device.id
        assert_value(hass, display, value)
        attributes = hass.states.get(display).attributes
        assert "state_class" not in attributes
        assert ATTR_DEVICE_CLASS not in attributes
        status = registry.async_get_entity_id(
            "sensor", DOMAIN, f"{group_id}_{kind}_source_status"
        )
        assert registry.async_get(status).device_id == device.id
        assert hass.states.get(status).state == "complete"
    ws = await hass_ws_client()
    await ws.send_json_auto_id(
        {"type": f"{DOMAIN}/members", "group_id": group_id, "subscribe": True}
    )
    assert (await ws.receive_json())["success"]
    overview = (await ws.receive_json())["event"]
    assert overview["group"] == {"id": device.id, "name": "Laundry"}
    assert overview["continuation"]
    assert overview["group_entities"] == {
        "energy": "sensor.laundry_energy",
        "power": "sensor.laundry_power",
    }
    assert overview["members"] == [{"id": meter, "name": "Plug"}]
    (archive,) = overview["previous_meters"]
    assert archive["device"] is None
    assert [
        (s["entity_id"], s["registered"], s["role"]) for s in archive["sensors"]
    ] == [
        ("sensor.retired_energy", False, "previous"),
        ("sensor.retired_power", False, "previous"),
    ]
    assert [(s["entity_id"], s["role"]) for s in overview["sensors"]] == [
        ("sensor.plug_energy", "current"),
        ("sensor.plug_power", "current"),
    ]
    await ws.send_json_auto_id(
        {
            "type": f"{DOMAIN}/period_energy",
            "group_id": group_id,
            "entity_ids": ["sensor.laundry_energy", "sensor.plug_energy"],
            "period": "last_24_hours",
        }
    )
    assert (await ws.receive_json())["success"]
    registry.async_update_entity("sensor.laundry_energy", new_entity_id="sensor.washer")
    await hass.async_block_till_done()
    async with timeout(5):
        overview = (await ws.receive_json())["event"]
    assert overview["group_entities"]["energy"] == "sensor.washer"
    devices.async_update_device(device.id, name_by_user="Washer overview")
    # Renaming the sensor also publishes status changes during its reload.
    async with timeout(5):
        while overview["group"]["name"] != "Washer overview":
            overview = (await ws.receive_json())["event"]
    set_energy(hass, "sensor.plug_energy", 103)
    set_power(hass, "sensor.plug_power", STATE_UNAVAILABLE)
    await hass.async_block_till_done()
    assert_value(hass, displays["energy"], 23)
    assert_unavailable(hass, displays["power"])
    set_power(hass, "sensor.plug_power", 0)
    await hass.async_block_till_done()
    assert_value(hass, displays["power"], 0)
    assert hass.config_entries.async_remove_subentry(entry, group_id)
    await hass.async_block_till_done()
    assert devices.async_get(device.id) is None
    assert devices.async_get(meter) is not None
    assert all(registry.async_get(display) is None for display in displays.values())


async def test_continuation_keeps_original_meters_read_only(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    hass_ws_client: WebSocketGenerator,
) -> None:
    """Compare every source before and after import, replacement, and removal."""
    assert await async_setup_component(hass, "websocket_api", {})
    hass.config.components.add("frontend")
    ws = await hass_ws_client()
    now = dt_util.utcnow().replace(minute=0, second=0, microsecond=0)
    start = now - timedelta(hours=1)
    freezer.move_to(start)
    await hass.async_start()
    registry = er.async_get(hass)
    devices = dr.async_get(hass)
    names = ("before", "current", "next_meter")
    sources = [
        f"sensor.{name}_{kind}" for name in names for kind in ("energy", "power")
    ]
    device_ids = [
        register_meter_device(hass, name, f"{name}_energy", f"{name}_power")
        for name in names
    ]
    freezer.move_to(start + timedelta(minutes=1))
    for index, name in enumerate(names):
        energy, power = f"sensor.{name}_energy", f"sensor.{name}_power"
        set_energy(hass, energy, 10 + index)
        set_power(hass, power, 10 + index)
        for table in (Statistics, StatisticsShortTerm):
            recorder_mock.async_import_statistics(
                energy_statistics_metadata(energy),
                [StatisticData(start=start, state=10 + index, sum=5 + index)],
                table,
            )
            recorder_mock.async_import_statistics(
                power_statistics_metadata(power),
                [StatisticData(start=start, mean=10 + index, min=5, max=20)],
                table,
            )
    await async_wait_recording_done(hass)
    freezer.move_to(now + timedelta(minutes=1))
    do_adhoc_statistics(hass, start=now - timedelta(minutes=5))
    entry = await create_integration(hass)

    async def source_snapshot() -> tuple:
        """Capture device ownership, registry entries, states and statistics."""
        await async_wait_recording_done(hass)
        history = await hass.async_add_executor_job(
            get_significant_states, hass, start, now, sources
        )
        statistics = [
            await hass.async_add_executor_job(
                statistics_during_period,
                hass,
                start,
                now,
                set(sources),
                period,
                None,
                {"state", "sum", "mean", "min", "max"},
            )
            for period in ("hour", "5minute")
        ]
        return (
            [devices.async_get(device_id) for device_id in device_ids],
            [registry.async_get(source) for source in sources],
            [hass.states.get(source) for source in sources],
            {key: [state.as_dict() for state in rows] for key, rows in history.items()},
            statistics,
        )

    original = await source_snapshot()
    result = await submit_group(
        hass,
        entry,
        CONTINUATION,
        {
            CONF_NAME: "Before",
            CONF_PREVIOUS_DEVICE: device_ids[0],
            CONF_CURRENT_DEVICE: device_ids[1],
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY, result.get("errors")
    (group,) = entry.subentries.values()
    outputs = ("sensor.before_energy_2", "sensor.before_power_2")
    for output in outputs:
        assert registry.async_get(output).device_id == device_ids[1]
    assert_value(hass, outputs[0], 11)
    assert_value(hass, outputs[1], 11)
    assert await source_snapshot() == original
    command = {"type": f"{DOMAIN}/members", "group_id": group.subentry_id}
    await ws.send_json_auto_id(command)
    overview = (await ws.receive_json())["result"]
    (old,) = overview["previous_meters"]
    assert old["device"] == {"id": device_ids[0], "name": "before"}
    assert [s["entity_id"] for s in old["sensors"]] == sources[:2]
    assert all(s["registered"] for s in old["sensors"])

    manager = hass.config_entries.subentries
    form = await manager.async_init(
        (entry.entry_id, CONTINUATION),
        context={"source": "reconfigure", "subentry_id": group.subentry_id},
    )
    result = await manager.async_configure(
        form["flow_id"],
        {
            CONF_NAME: group.title,
            CONF_CURRENT_ENERGY_METER: sources[4],
            CONF_CURRENT_POWER_METER: sources[5],
        },
    )
    assert result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    for output in outputs:
        assert registry.async_get(output).device_id == device_ids[2]
    assert await source_snapshot() == original
    await ws.send_json_auto_id(command)
    overview = (await ws.receive_json())["result"]
    assert overview["members"] == [{"id": device_ids[2], "name": "next_meter"}]
    previous, first = overview["previous_meters"]
    assert first == old
    assert previous["device"] == {"id": device_ids[1], "name": "current"}
    assert [s["entity_id"] for s in previous["sensors"]] == sources[2:4]
    assert [s["entity_id"] for s in overview["sensors"]] == sources[4:]
    assert hass.config_entries.async_remove_subentry(entry, group.subentry_id)
    await hass.async_block_till_done()
    assert all(registry.async_get(output) is None for output in outputs)
    assert await source_snapshot() == original


@pytest.mark.parametrize("old_config", ["original", "incomplete", "replaced"])
async def test_existing_continuation_overview(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    hass_ws_client: WebSocketGenerator,
    old_config: str,
) -> None:
    """Recover old sources with or without a saved list and keep the import intact."""
    assert await async_setup_component(hass, "websocket_api", {})
    hass.config.components.add("frontend")
    await hass.async_start()
    start = dt_util.utcnow().replace(minute=0, second=0, microsecond=0)
    start -= timedelta(hours=1)
    old = register_meter_device(hass, "Old plug", "old_energy", "old_power")
    current = register_meter_device(hass, "Plug", "plug_energy", "plug_power")
    set_energy(hass, "sensor.old_energy", 100)
    set_power(hass, "sensor.old_power", 30)
    set_energy(hass, "sensor.plug_energy", 20)
    set_power(hass, "sensor.plug_power", 60)
    recorder_mock.async_import_statistics(
        energy_statistics_metadata("sensor.old_energy"),
        [StatisticData(start=start, state=100, sum=20)],
        Statistics,
    )
    recorder_mock.async_import_statistics(
        power_statistics_metadata("sensor.old_power"),
        [StatisticData(start=start, mean=30, min=20, max=40)],
        Statistics,
    )
    await async_wait_recording_done(hass)
    entry = await create_integration(hass)
    registry = er.async_get(hass)
    group = ConfigSubentry(
        subentry_type=CONTINUATION,
        title="Laundry",
        unique_id=None,
        data=MappingProxyType(
            {
                CONF_NAME: "Laundry",
                CONF_IMPORT_HISTORY: True,
                CONF_PREVIOUS_STATISTICS: {
                    "energy": "sensor.old_energy",
                    "power": "sensor.old_power",
                },
                CONF_SOURCES: {
                    "energy": {registry.async_get("sensor.plug_energy").id: 1},
                    "power": {registry.async_get("sensor.plug_power").id: 1},
                },
            }
        ),
    )
    hass.config_entries.async_add_subentry(entry, group)
    await hass.async_block_till_done()
    assert_value(hass, "sensor.laundry_energy", 20)
    set_energy(hass, "sensor.plug_energy", 22)
    await hass.async_block_till_done()
    ws = await hass_ws_client()
    command = {"type": f"{DOMAIN}/members", "group_id": group.subentry_id}
    if old_config != "original":
        saved = dict(group.data)
        history = saved.pop(CONF_METER_HISTORY)
        if old_config == "incomplete":
            saved[CONF_METER_HISTORY] = {
                kind: meters[-1:] for kind, meters in history.items()
            }
        else:
            saved[CONF_PREVIOUS_STATISTICS] = {}
        hass.config_entries.async_update_subentry(entry, group, data=saved)
        await hass.async_block_till_done()
    if old_config == "replaced":
        await ws.send_json_auto_id(command)
        assert (await ws.receive_json())["result"]["previous_meters"] == []
        manager = hass.config_entries.subentries
        form = await manager.async_init(
            (entry.entry_id, CONTINUATION),
            context={"source": "reconfigure", "subentry_id": group.subentry_id},
        )
        assert CONF_PREVIOUS_DEVICE in form["data_schema"].schema
        result = await manager.async_configure(
            form["flow_id"],
            {
                CONF_NAME: "Laundry",
                CONF_PREVIOUS_DEVICE: old,
                CONF_CURRENT_ENERGY_METER: "sensor.plug_energy",
                CONF_CURRENT_POWER_METER: "sensor.plug_power",
            },
        )
        assert result["reason"] == "reconfigure_successful"
        await hass.async_block_till_done()
        assert group.data[CONF_PREVIOUS_STATISTICS] == {}
        assert CONF_HISTORY_REBUILD_ID not in group.data
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    await ws.send_json_auto_id(command)
    overview = (await ws.receive_json())["result"]
    assert overview["members"] == [{"id": current, "name": "Plug"}]
    (previous,) = overview["previous_meters"]
    assert previous["device"] == {"id": old, "name": "Old plug"}
    assert [s["entity_id"] for s in previous["sensors"]] == [
        "sensor.old_energy",
        "sensor.old_power",
    ]
    assert_value(hass, "sensor.laundry_energy", 22)
    assert_value(hass, "sensor.laundry_power", 60)
    set_energy(hass, "sensor.old_energy", 140)
    assert_value(hass, "sensor.laundry_energy", 22)
    set_energy(hass, "sensor.plug_energy", 23)
    assert_value(hass, "sensor.laundry_energy", 23)


async def test_continuation_previous_meter_removed(
    recorder_mock: Recorder, hass: HomeAssistant, hass_ws_client: WebSocketGenerator
) -> None:
    """Keep archived sensor details and drop obsolete links on a live overview."""
    assert await async_setup_component(hass, "websocket_api", {})
    hass.config.components.add("frontend")
    await hass.async_start()
    start = dt_util.utcnow().replace(minute=0, second=0, microsecond=0)
    start -= timedelta(hours=2)
    old = register_meter_device(hass, "First plug", "old_energy")
    current = register_meter_device(hass, "New plug", "new_energy")
    set_energy(hass, "sensor.old_energy", 100)
    set_energy(hass, "sensor.new_energy", 20)
    recorder_mock.async_import_statistics(
        energy_statistics_metadata("sensor.old_energy"),
        [
            StatisticData(start=start, state=95, sum=15),
            StatisticData(start=start + timedelta(hours=1), state=100, sum=20),
        ],
        Statistics,
    )
    await async_wait_recording_done(hass)
    entry = await create_integration(hass)
    result = await submit_group(
        hass,
        entry,
        CONTINUATION,
        {CONF_NAME: "Laundry", CONF_PREVIOUS_DEVICE: old, CONF_CURRENT_DEVICE: current},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    (group_id,) = entry.subentries
    ws = await hass_ws_client()
    command = {"type": f"{DOMAIN}/members", "group_id": group_id}
    await ws.send_json_auto_id(command | {"subscribe": True})
    assert (await ws.receive_json())["success"]
    overview = (await ws.receive_json())["event"]
    assert overview["previous_meters"][0]["device"] == {"id": old, "name": "First plug"}
    registry = er.async_get(hass)
    registry.async_remove("sensor.old_energy")
    dr.async_get(hass).async_remove_device(old)
    await hass.async_block_till_done()
    async with timeout(5):
        while overview["previous_meters"][0]["device"]["id"] is not None:
            overview = (await ws.receive_json())["event"]
    (archived,) = overview["previous_meters"]
    assert archived["device"] == {"id": None, "name": "First plug"}
    assert not archived["sensors"][0]["registered"]
    assert archived["sensors"][0]["entity_id"] == "sensor.old_energy"
    assert_value(hass, "sensor.laundry_energy", 20)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    await ws.send_json_auto_id(command)
    async with timeout(5):
        response = await ws.receive_json()
        while response["type"] == "event":
            response = await ws.receive_json()
    assert response["result"]["previous_meters"] == [archived]
    await ws.send_json_auto_id(
        {
            "type": f"{DOMAIN}/period_energy",
            "group_id": group_id,
            "entity_ids": ["sensor.old_energy"],
            "period": "last_24_hours",
        }
    )
    assert (await ws.receive_json())["result"] == {"sensor.old_energy": 5}


@pytest.mark.parametrize(
    ("paired", "interrupt"),
    [(False, None), (True, None), (True, "before_commit"), (True, "after_commit")],
)
async def test_rebuild_continuation_energy_history(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    paired: bool,
    interrupt: str | None,
) -> None:
    """Rebuild from the original sums and retain only the current live baseline."""
    now = dt_util.utcnow().replace(minute=0, second=0, microsecond=0)
    start = now - timedelta(hours=3)
    stale = start - timedelta(hours=1)
    freezer.move_to(now + timedelta(minutes=1))
    await hass.async_start()
    do_adhoc_statistics(hass, start=now - timedelta(minutes=5))
    old, first, second = "sensor.retired", "sensor.first", "sensor.second"
    target, power = "sensor.laundry_energy", "sensor.laundry_power"
    register_meter_device(hass, "First", "first", "first_power")
    set_energy(hass, first, 101)
    set_power(hass, "sensor.first_power", 80)
    for source, offset, state, total in (
        (old, 0, None, 20),
        (first, 1, 100, 3),
        (second, 2, 40, 5),
    ):
        for table in (Statistics, StatisticsShortTerm):
            interval = start + timedelta(hours=offset)
            if table is StatisticsShortTerm:
                interval += timedelta(minutes=55)
            recorder_mock.async_import_statistics(
                energy_statistics_metadata(source),
                [StatisticData(start=interval, state=state, sum=total)],
                table,
            )
    recorder_mock.async_import_statistics(
        power_statistics_metadata("sensor.retired_power"),
        [StatisticData(start=start, mean=50, min=20, max=60)],
        Statistics,
    )
    await async_wait_recording_done(hass)
    entry = await create_integration(hass)
    current = {CONF_NAME: "Laundry", CONF_CURRENT_ENERGY_METER: first}
    selection = current | {CONF_PREVIOUS_ENERGY_STATISTIC: old}
    if paired:
        selection.update(
            {
                CONF_PREVIOUS_POWER_STATISTIC: "sensor.retired_power",
                CONF_CURRENT_POWER_METER: "sensor.first_power",
            }
        )
    result = await submit_group(hass, entry, CONTINUATION, selection)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    (group,) = entry.subentries.values()
    manager = hass.config_entries.subentries
    assert_value(hass, target, 24)
    if paired:
        register_meter_device(hass, "Second", "second", "second_power")
        set_energy(hass, second, 42)
        set_power(hass, "sensor.second_power", 65)
        current.update(
            {
                CONF_CURRENT_ENERGY_METER: second,
                CONF_CURRENT_POWER_METER: "sensor.second_power",
            }
        )
        form = await manager.async_init(
            (entry.entry_id, CONTINUATION),
            context={"source": "reconfigure", "subentry_id": group.subentry_id},
        )
        result = await manager.async_configure(form["flow_id"], current)
        assert result["reason"] == "reconfigure_successful"
        await hass.async_block_till_done()
        er.async_get(hass).async_remove(first)
        await hass.async_block_till_done()
        assert_value(hass, power, 65)
    for table in (Statistics, StatisticsShortTerm):
        recorder_mock.async_import_statistics(
            energy_statistics_metadata(target),
            [StatisticData(start=stale, state=99, sum=99)],
            table,
        )
    await async_wait_recording_done(hass)
    freezer.move_to(now + timedelta(minutes=2))
    original = group.data
    original_value = hass.states.get(target).state
    tracked = {target, old, first, second, power}

    async def statistics(period: str) -> dict:
        """Read all the original meters, the continued energy and the power series."""
        return await hass.async_add_executor_job(
            statistics_during_period,
            hass,
            stale,
            None,
            tracked,
            period,
            None,
            {"sum", "state", "mean", "min", "max"},
        )

    before = {period: await statistics(period) for period in ("hour", "5minute")}
    flow_id = await start_history_rebuild(hass, entry, group, current)
    declined = await manager.async_configure(flow_id, {"confirm_rebuild": False})
    assert declined["errors"] == {"base": "confirm_history_rebuild"}
    assert group.data is original
    assert hass.states.get(target).state == original_value
    assert await statistics("hour") == before["hour"]

    def interrupt_write(recorder: Recorder, *args, **kwargs) -> None:
        """Simulate a failed transaction or a restart after its commit."""
        if interrupt == "before_commit":
            with patch.object(
                StatisticsShortTerm, "from_stats", side_effect=SQLAlchemyError
            ):
                write_history(recorder, *args, **kwargs)
        else:
            write_history(recorder, *args, **kwargs)
            raise HomeAssistantError("Interrupted after the energy rebuild")

    with patch.object(
        sensor, "write_history", interrupt_write if interrupt else write_history
    ):
        result = await manager.async_configure(flow_id, {"confirm_rebuild": True})
        assert result["reason"] == "history_rebuild_scheduled"
        await hass.async_block_till_done()
    if paired:
        assert_value(hass, power, 65)
    if interrupt:
        assert_unavailable(hass, target)
        if interrupt == "before_commit":
            assert await statistics("hour") == before["hour"]
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
    expected = [20, 23, 28] if paired else [20, 23]
    for period in ("hour", "5minute"):
        rows = await statistics(period)
        rebuilt = rows.pop(target)
        sums = [row["sum"] for row in rebuilt]
        assert sums == (expected if period == "hour" else [*expected, expected[-1]])
        starts = [row["start"] for row in rebuilt]
        assert starts == sorted(set(starts))
        assert rows == {
            key: values for key, values in before[period].items() if key != target
        }
    states = await hass.async_add_executor_job(
        get_significant_states, hass, stale, now, [target]
    )
    assert [float(state.state) for state in states[target]] == expected
    live = 30 if paired else 24
    assert_value(hass, target, live)
    set_energy(hass, old, 400)
    if paired:
        set_energy(hass, first, 500)
    assert_value(hass, target, live)
    set_energy(hass, second if paired else first, 43 if paired else 102)
    assert_value(hass, target, live + 1)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert_value(hass, target, live + 1)
    if paired:
        assert_value(hass, power, 65)


async def test_continuation_rejects_source_as_output(
    recorder_mock: Recorder, hass: HomeAssistant
) -> None:
    """Reject collisions even on retry or when a replacement can rewrite history."""
    await hass.async_start()
    source = "sensor.meter"
    for previous, current, replacement in [
        (source, "sensor.other", False),
        (None, source, True),
    ]:
        with pytest.raises(HomeAssistantError, match="source and an output"):
            await hass.async_add_executor_job(
                partial(
                    prepare_history,
                    recorder_mock,
                    source,
                    {"current": current},
                    {"current": 1},
                    None,
                    previous_statistic=previous,
                    replacement=replacement,
                )
            )
        with pytest.raises(HomeAssistantError, match="distinct sources"):
            await hass.async_add_executor_job(
                partial(
                    import_power_history,
                    recorder_mock,
                    source,
                    previous,
                    current,
                    retry=True,
                    replacement=replacement,
                )
            )


@pytest.mark.parametrize("interrupt", [None, "before_commit", "after_commit"])
async def test_power_continuation_across_replacements(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    interrupt: str | None,
) -> None:
    """Preserve archived power, prefer the new meter, and reuse the sensor ID."""
    now = dt_util.utcnow().replace(minute=0, second=0, microsecond=0) + timedelta(
        hours=1
    )
    start = now - timedelta(hours=2)
    old, meter, target = "sensor.old_power", "sensor.plug_power", "sensor.laundry_power"
    registry = er.async_get(hass)
    devices = dr.async_get(hass)
    old_device = register_meter_device(hass, "Old", "old_power")
    current_device = register_meter_device(hass, "Plug", "plug_power", "plug_energy")
    register_control(hass, current_device, "switch.plug")
    freezer.move_to(start + timedelta(minutes=1))
    await hass.async_start()
    freezer.move_to(start + timedelta(minutes=2))
    set_power(hass, old, 0.12, UnitOfPower.KILO_WATT)
    await async_wait_recording_done(hass)
    freezer.move_to(start + timedelta(hours=1, minutes=1))
    set_power(hass, old, 0.18, UnitOfPower.KILO_WATT)
    await async_wait_recording_done(hass)
    freezer.move_to(start + timedelta(hours=1, minutes=2))
    set_power(hass, meter, 25)
    await async_wait_recording_done(hass)
    freezer.move_to(now + timedelta(minutes=1))
    do_adhoc_statistics(hass, start=now - timedelta(minutes=5))
    await async_wait_recording_done(hass)

    for source, offset, mean in [
        (old, 0, 0.12),
        (old, 1, 0.18),
        (meter, 1, 25),
    ]:
        metadata = power_statistics_metadata(source)
        if source == old:
            metadata["unit_of_measurement"] = UnitOfPower.KILO_WATT
        point = StatisticData(
            start=start + timedelta(hours=offset),
            mean=mean,
            min=mean / 2,
            max=mean * 2,
        )
        for table in (Statistics, StatisticsShortTerm):
            recorder_mock.async_import_statistics(metadata, [point], table)
    recorder_mock.async_import_statistics(
        energy_statistics_metadata("sensor.old_energy"),
        [StatisticData(start=start, state=20, sum=10)],
        Statistics,
    )
    await async_wait_recording_done(hass)
    registry.async_remove(old)
    devices.async_remove_device(old_device)
    hass.states.async_remove(old)
    set_power(hass, meter, 0.2, UnitOfPower.KILO_WATT)
    set_energy(hass, "sensor.plug_energy", 50)
    entry = await create_integration(hass)

    def interrupt_import(recorder: Recorder, *args, **kwargs) -> None:
        """Interrupt the shared transaction before or after its commit."""
        if interrupt == "after_commit":
            write_history(recorder, *args, **kwargs)
        else:
            insert = Statistics.from_stats

            def fail_power(metadata_id: int, row: StatisticData) -> Statistics:
                """Fail while adding watts after the energy series was staged."""
                if "mean" in row:
                    raise SQLAlchemyError("Interrupted power import")
                return insert(metadata_id, row)

            with patch.object(Statistics, "from_stats", side_effect=fail_power):
                write_history(recorder, *args, **kwargs)
        raise HomeAssistantError("Interrupted power import")

    with patch.object(
        sensor,
        "write_history",
        interrupt_import if interrupt else write_history,
    ):
        result = await submit_group(
            hass,
            entry,
            CONTINUATION,
            {
                CONF_NAME: "Laundry",
                CONF_PREVIOUS_ENERGY_STATISTIC: "sensor.old_energy",
                CONF_PREVIOUS_POWER_STATISTIC: old,
                CONF_CURRENT_ENERGY_METER: "sensor.plug_energy",
                CONF_CURRENT_POWER_METER: meter,
            },
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    if interrupt:
        assert_unavailable(hass, target)
        assert_unavailable(hass, "sensor.laundry_energy")
        if interrupt == "before_commit":
            rows = await hass.async_add_executor_job(
                statistics_during_period,
                hass,
                start,
                now,
                {target, "sensor.laundry_energy"},
                "hour",
                None,
                {"mean", "sum"},
            )
            assert not rows
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
    (group,) = entry.subentries.values()
    assert registry.async_get(target).device_id == current_device
    (overview,) = dr.async_entries_for_config_entry(devices, entry.entry_id)
    assert overview.identifiers == {(DOMAIN, group.subentry_id)}
    assert_value(hass, target, 200)
    assert_value(hass, "sensor.laundry_energy", 10)
    state = hass.states.get(target)
    assert state.attributes[ATTR_DEVICE_CLASS] == SensorDeviceClass.POWER
    assert state.attributes[ATTR_UNIT_OF_MEASUREMENT] == UnitOfPower.WATT
    assert state.attributes["state_class"] == SensorStateClass.MEASUREMENT
    set_power(hass, old, 500)
    assert_value(hass, target, 200)
    set_power(hass, meter, STATE_UNAVAILABLE)
    assert_unavailable(hass, target)
    set_power(hass, meter, 0)
    assert_value(hass, target, 0)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert registry.async_get(target).device_id == current_device
    set_power(hass, meter, 300)
    assert_value(hass, target, 300)
    await submit_group(
        hass, entry, GROUP_SUM, {CONF_NAME: "Room", CONF_DEVICES: [current_device]}
    )
    assert_value(hass, "sensor.room_power", 300)

    registry.async_remove(meter)
    registry.async_remove("sensor.plug_energy")
    devices.async_remove_device(current_device)
    await hass.async_block_till_done()
    assert registry.async_get(target).device_id is None
    assert_unavailable(hass, target)
    third_device = register_meter_device(hass, "Third", "third_power", "third_energy")
    set_power(hass, "sensor.third_power", 80)
    set_energy(hass, "sensor.third_energy", 70)
    manager = hass.config_entries.subentries
    form = await manager.async_init(
        (entry.entry_id, CONTINUATION),
        context={"source": "reconfigure", "subentry_id": group.subentry_id},
    )
    result = await manager.async_configure(
        form["flow_id"],
        {
            CONF_NAME: group.title,
            CONF_CURRENT_ENERGY_METER: "sensor.third_energy",
            CONF_CURRENT_POWER_METER: "sensor.third_power",
        },
    )
    assert result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    assert registry.async_get(target).device_id == third_device
    assert_value(hass, target, 80)
    assert_value(hass, "sensor.laundry_energy", 10)
    assert registry.async_get("sensor.laundry_energy").device_id == third_device
    await async_wait_recording_done(hass)
    for period in ("hour", "5minute"):
        rows = await hass.async_add_executor_job(
            statistics_during_period,
            hass,
            start,
            now - timedelta(minutes=5),
            {target},
            period,
            None,
            {"mean", "min", "max", "sum"},
        )
        assert [(row["mean"], row["min"], row["max"]) for row in rows[target]] == [
            (120, 60, 240),
            (25, 12.5, 50),
        ]
        assert all(row.get("sum") is None for row in rows[target])
    states = await hass.async_add_executor_job(
        get_significant_states, hass, start, now, [target]
    )
    assert [float(state.state) for state in states[target]] == [120, 180, 25]
    assert all(
        state.attributes[ATTR_DEVICE_CLASS] == SensorDeviceClass.POWER
        for state in states[target]
    )
    freezer.move_to(now + timedelta(minutes=6))
    do_adhoc_statistics(hass, start=now)
    await async_wait_recording_done(hass)
    rows = await hass.async_add_executor_job(
        statistics_during_period, hass, now, None, {target}, "5minute", None, {"max"}
    )
    assert rows[target][-1]["max"] == 80


async def test_continuation_dialog(
    recorder_mock: Recorder, hass: HomeAssistant, hass_client: ClientSessionGenerator
) -> None:
    """Open the continuation through the same HTTP endpoint as the frontend."""
    assert await async_setup_component(hass, "config", {})
    entry = await create_integration(hass)
    client = await hass_client()
    url = "/api/config/config_entries/subentries/flow"
    response = await client.post(url, json={"handler": [entry.entry_id, CONTINUATION]})
    assert response.status == 200, await response.text()
    step = await response.json()
    assert step["type"] == "form"
    assert step["step_id"] == "user"
    assert [field["name"] for field in step["data_schema"]] == [
        CONF_NAME,
        CONF_PREVIOUS_DEVICE,
        CONF_CURRENT_DEVICE,
        CONF_PREVIOUS_ENERGY_STATISTIC,
        CONF_PREVIOUS_POWER_STATISTIC,
        CONF_CURRENT_ENERGY_METER,
        CONF_CURRENT_POWER_METER,
    ]
    assert [field["name"] for field in step["data_schema"] if field["required"]] == [
        CONF_NAME
    ]
    for field in step["data_schema"][1:3]:
        assert "device" in field["selector"]
    # Home Assistant's form initializer requires an explicit value for statistics.
    for field in step["data_schema"][3:5]:
        assert "statistic" in field["selector"]
        assert field["description"]["suggested_value"] == ""
    await client.delete(f"{url}/{step['flow_id']}")


@pytest.mark.parametrize("kind", [SensorDeviceClass.ENERGY, SensorDeviceClass.POWER])
@pytest.mark.parametrize("extra", [None, "old", "new", "removed"])
async def test_single_measurement_continuation(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    kind: SensorDeviceClass,
    extra: str | None,
) -> None:
    """Continue just the shared measurement and retain its ID on another change."""
    await hass.async_start()
    start = dt_util.utcnow().replace(minute=0, second=0, microsecond=0)
    start -= timedelta(hours=1)
    energy = kind == SensorDeviceClass.ENERGY
    other = SensorDeviceClass.POWER if energy else SensorDeviceClass.ENERGY
    selection = {CONF_NAME: "Laundry"}
    for name in ("old", "new", "next"):
        if name == "old" and extra == "removed":
            continue
        sensors = [f"{name}_{kind}"]
        if name == extra:
            sensors.append(f"{name}_{other}")
        device_id = register_meter_device(hass, name, *sensors)
        for object_id in sensors:
            if object_id.endswith("_energy"):
                set_energy(hass, f"sensor.{object_id}", 100)
            else:
                set_power(hass, f"sensor.{object_id}", 80)
        if name == "old":
            selection[CONF_PREVIOUS_DEVICE] = device_id
        elif name == "new":
            selection[CONF_CURRENT_DEVICE] = device_id
        else:
            next_device = device_id
    old = f"sensor.old_{kind}"
    if extra == "removed":
        field = (
            CONF_PREVIOUS_ENERGY_STATISTIC if energy else CONF_PREVIOUS_POWER_STATISTIC
        )
        selection[field] = old
    recorder_mock.async_import_statistics(
        energy_statistics_metadata(old) if energy else power_statistics_metadata(old),
        [
            StatisticData(start=start, state=100, sum=20)
            if energy
            else StatisticData(start=start, mean=50, min=20, max=60)
        ],
        Statistics,
    )
    await async_wait_recording_done(hass)
    entry = await create_integration(hass)
    result = await submit_group(hass, entry, CONTINUATION, selection)
    assert result["type"] is FlowResultType.CREATE_ENTRY, result
    (group,) = entry.subentries.values()
    registry = er.async_get(hass)
    target = f"sensor.laundry_{kind}"
    original = registry.async_get(target)
    assert original.device_id == selection[CONF_CURRENT_DEVICE]
    assert registry.async_get(f"sensor.laundry_{other}") is None
    assert group.data[CONF_SOURCES][other] == {}
    assert_value(hass, target, 20 if energy else 80)
    device = dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, group.subentry_id), entry.entry_id
    )
    assert device is not None
    assert {
        item.unique_id for item in er.async_entries_for_device(registry, device.id)
    } == {
        f"{group.subentry_id}_{kind}_display",
        f"{group.subentry_id}_{kind}_source_status",
    }
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    if energy:
        set_energy(hass, "sensor.new_energy", 102)
        assert_value(hass, target, 22)
    else:
        set_power(hass, "sensor.new_power", 65)
        assert_value(hass, target, 65)
    manager = hass.config_entries.subentries
    form = await manager.async_init(
        (entry.entry_id, CONTINUATION),
        context={"source": "reconfigure", "subentry_id": group.subentry_id},
    )
    assert (CONF_REBUILD_HISTORY in form["data_schema"].schema) == energy
    field = CONF_CURRENT_ENERGY_METER if energy else CONF_CURRENT_POWER_METER
    result = await manager.async_configure(
        form["flow_id"], {CONF_NAME: "Laundry", field: f"sensor.next_{kind}"}
    )
    assert result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    assert registry.async_get(target).id == original.id
    assert registry.async_get(target).device_id == next_device
    assert_value(hass, target, 22 if energy else 80)
    display = registry.async_get_entity_id(
        "sensor", DOMAIN, f"{group.subentry_id}_{kind}_display"
    )
    assert registry.async_get(display).device_id == device.id
    assert_value(hass, display, 22 if energy else 80)
    await async_wait_recording_done(hass)
    rows = await hass.async_add_executor_job(
        statistics_during_period,
        hass,
        start,
        None,
        {target},
        "hour",
        None,
        {"sum", "mean"},
    )
    assert rows[target][0]["sum" if energy else "mean"] == (20 if energy else 50)
    if energy and extra is None:
        # The intermediate meter never had statistics. Its live consumption
        # cannot safely be discarded by rebuilding from the other sources.
        original_data = group.data
        form = await manager.async_init(
            (entry.entry_id, CONTINUATION),
            context={"source": "reconfigure", "subentry_id": group.subentry_id},
        )
        result = await manager.async_configure(
            form["flow_id"],
            {
                CONF_NAME: "Laundry",
                CONF_CURRENT_ENERGY_METER: "sensor.next_energy",
                CONF_REBUILD_HISTORY: True,
            },
        )
        assert result["errors"] == {CONF_REBUILD_HISTORY: "rebuild_missing_statistics"}
        assert group.data is original_data
        assert_value(hass, target, 22)


async def test_continuation_device_selection(
    recorder_mock: Recorder, hass: HomeAssistant
) -> None:
    """Require a common measurement and explicit choices for ambiguous channels."""
    await hass.async_start()
    start = dt_util.utcnow().replace(minute=0, second=0, microsecond=0)
    start -= timedelta(hours=1)
    old = register_meter_device(hass, "Old", "old_total", "old_channel")
    new = register_meter_device(hass, "New", "new_total", "new_channel")
    other = register_meter_device(hass, "Other", "other_power")
    set_power(hass, "sensor.other_power", 50)
    for entity_id in (
        "sensor.old_total",
        "sensor.old_channel",
        "sensor.new_total",
        "sensor.new_channel",
    ):
        set_energy(hass, entity_id, 100)
    recorder_mock.async_import_statistics(
        energy_statistics_metadata("sensor.old_total"),
        [StatisticData(start=start, state=100, sum=20)],
        Statistics,
    )
    await async_wait_recording_done(hass)
    entry = await create_integration(hass)
    data = {CONF_NAME: "Laundry", CONF_PREVIOUS_DEVICE: old, CONF_CURRENT_DEVICE: new}
    result = await submit_group(
        hass, entry, CONTINUATION, data | {CONF_CURRENT_DEVICE: other}
    )
    assert result["errors"] == {"base": "no_matching_meters"}
    result = await submit_group(hass, entry, CONTINUATION, data)
    assert result["errors"] == {
        CONF_PREVIOUS_ENERGY_STATISTIC: "multiple_meters",
        CONF_CURRENT_ENERGY_METER: "multiple_meters",
    }
    selectors = {
        field.schema: selector
        for field, selector in result["data_schema"].schema.items()
    }
    assert selectors[CONF_PREVIOUS_ENERGY_STATISTIC].config["include_entities"] == [
        "sensor.old_channel",
        "sensor.old_total",
    ]
    assert selectors[CONF_CURRENT_ENERGY_METER].config["include_entities"] == [
        "sensor.new_channel",
        "sensor.new_total",
    ]
    manager = hass.config_entries.subentries
    assert not entry.subentries
    data[CONF_CURRENT_ENERGY_METER] = "sensor.new_total"
    data[CONF_PREVIOUS_ENERGY_STATISTIC] = "sensor.old_total"
    result = await manager.async_configure(result["flow_id"], data)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    set_energy(hass, "sensor.new_channel", 120)
    assert_value(hass, "sensor.laundry_energy", 20)
    set_energy(hass, "sensor.new_total", 102)
    assert_value(hass, "sensor.laundry_energy", 22)


@pytest.mark.parametrize("rebuild", [False, True])
async def test_continuation_validates_pair(
    recorder_mock: Recorder, hass: HomeAssistant, rebuild: bool
) -> None:
    """Validate sources and optionally rebuild energy while switching power."""
    await hass.async_start()
    start = dt_util.utcnow().replace(minute=0, second=0, microsecond=0)
    start -= timedelta(hours=1)
    recorder_mock.async_import_statistics(
        energy_statistics_metadata("sensor.energy"),
        [StatisticData(start=start, state=900, sum=30)],
        Statistics,
    )
    recorder_mock.async_import_statistics(
        power_statistics_metadata("sensor.retired"),
        [StatisticData(start=start, min=20, max=40, mean=30)],
        Statistics,
    )
    await async_wait_recording_done(hass)
    register_meter_device(hass, "Plug", "meter", "live_energy", "other_channel")
    set_power(hass, "sensor.meter", 70)
    set_power(hass, "sensor.other_channel", 45)
    set_power(hass, "sensor.unlinked", 60)
    register_meter_device(hass, "Other", "other_power")
    set_power(hass, "sensor.other_power", 30)
    set_energy(hass, "sensor.live_energy", 900)
    entry = await create_integration(hass)
    assert set(entry.supported_subentry_types) == {
        GROUP_SUM,
        GROUP_DIFFERENCE,
        CONTINUATION,
    }
    data = {
        CONF_NAME: "Load",
        CONF_PREVIOUS_ENERGY_STATISTIC: "sensor.energy",
        CONF_PREVIOUS_POWER_STATISTIC: "sensor.retired",
        CONF_CURRENT_ENERGY_METER: "sensor.live_energy",
        CONF_CURRENT_POWER_METER: "sensor.meter",
    }
    for changes, error in [
        ({CONF_PREVIOUS_POWER_STATISTIC: "sensor.energy"}, "invalid_statistic"),
        ({CONF_PREVIOUS_POWER_STATISTIC: "sensor.meter"}, "same_meter"),
        ({CONF_CURRENT_POWER_METER: "sensor.energy"}, "invalid_meter"),
        ({CONF_CURRENT_POWER_METER: "sensor.unlinked"}, "invalid_meter"),
    ]:
        result = await submit_group(hass, entry, CONTINUATION, data | changes)
        assert result["errors"] == {next(iter(changes)): error}
    result = await submit_group(
        hass,
        entry,
        CONTINUATION,
        data | {CONF_CURRENT_POWER_METER: "sensor.other_power"},
    )
    assert result["errors"] == {"base": "different_devices"}
    assert not entry.subentries
    result = await submit_group(hass, entry, CONTINUATION, data)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert_value(hass, "sensor.load_power", 70)
    assert_value(hass, "sensor.load_energy", 30)
    (group,) = entry.subentries.values()
    manager = hass.config_entries.subentries
    form = await manager.async_init(
        (entry.entry_id, CONTINUATION),
        context={"source": "reconfigure", "subentry_id": group.subentry_id},
    )
    result = await manager.async_configure(
        form["flow_id"],
        {
            CONF_NAME: group.title,
            CONF_CURRENT_ENERGY_METER: "sensor.live_energy",
            CONF_CURRENT_POWER_METER: "sensor.load_power",
        },
    )
    assert result["errors"] == {"base": "cyclic_group"}
    set_energy(hass, "sensor.live_energy", 902)
    result = await manager.async_configure(
        form["flow_id"],
        {
            CONF_NAME: group.title,
            CONF_CURRENT_ENERGY_METER: "sensor.live_energy",
            CONF_CURRENT_POWER_METER: "sensor.other_channel",
            CONF_REBUILD_HISTORY: rebuild,
        },
    )
    if rebuild:
        assert result["step_id"] == "confirm_rebuild"
        result = await manager.async_configure(
            form["flow_id"], {"confirm_rebuild": True}
        )
        assert result["reason"] == "history_rebuild_scheduled"
    else:
        assert result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    assert_value(hass, "sensor.load_power", 45)
    baseline = 30 if rebuild else 32
    assert_value(hass, "sensor.load_energy", baseline)
    set_energy(hass, "sensor.live_energy", 903)
    assert_value(hass, "sensor.load_energy", baseline + 1)


@pytest.mark.parametrize("legacy_type", LEGACY_CONTINUATIONS)
async def test_legacy_continuation_adds_missing_measurement(
    recorder_mock: Recorder, hass: HomeAssistant, legacy_type: str
) -> None:
    """Keep the original sensor and import only the missing measurement on edit."""
    await hass.async_start()
    start = dt_util.utcnow().replace(minute=0, second=0, microsecond=0)
    start -= timedelta(hours=1)
    recorder_mock.async_import_statistics(
        energy_statistics_metadata("sensor.old_energy"),
        [StatisticData(start=start, state=900, sum=20)],
        Statistics,
    )
    recorder_mock.async_import_statistics(
        power_statistics_metadata("sensor.old_power"),
        [StatisticData(start=start, mean=50, min=20, max=60)],
        Statistics,
    )
    await async_wait_recording_done(hass)
    device = register_meter_device(hass, "Plug", "plug_energy", "plug_power")
    set_energy(hass, "sensor.plug_energy", 150)
    set_power(hass, "sensor.plug_power", 80)
    entry = await create_integration(hass)
    registry = er.async_get(hass)
    kind = LEGACY_CONTINUATIONS[legacy_type]
    ref = registry.async_get(f"sensor.plug_{kind}").id
    group = ConfigSubentry(
        subentry_type=legacy_type,
        title="Laundry",
        unique_id=None,
        data=MappingProxyType(
            {
                CONF_NAME: "Laundry",
                CONF_IMPORT_HISTORY: True,
                CONF_PREVIOUS_STATISTIC: f"sensor.old_{kind}",
                CONF_SOURCES: {
                    measurement: {ref: 1} if measurement == kind else {}
                    for measurement in (
                        SensorDeviceClass.ENERGY,
                        SensorDeviceClass.POWER,
                    )
                },
            }
        ),
    )
    hass.config_entries.async_add_subentry(entry, group)
    await hass.async_block_till_done()
    original = registry.async_get("sensor.laundry")
    assert original.device_id == device
    set_energy(hass, "sensor.plug_energy", 152)
    manager = hass.config_entries.subentries
    form = await manager.async_init(
        (entry.entry_id, legacy_type),
        context={"source": "reconfigure", "subentry_id": group.subentry_id},
    )
    missing = (
        {CONF_PREVIOUS_POWER_STATISTIC: "sensor.old_power"}
        if kind == SensorDeviceClass.ENERGY
        else {CONF_PREVIOUS_ENERGY_STATISTIC: "sensor.old_energy"}
    )
    result = await manager.async_configure(
        form["flow_id"],
        {
            CONF_NAME: "Laundry",
            CONF_CURRENT_ENERGY_METER: "sensor.plug_energy",
            CONF_CURRENT_POWER_METER: "sensor.plug_power",
            **missing,
        },
    )
    assert result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    assert registry.async_get("sensor.laundry").id == original.id
    energy = (
        "sensor.laundry"
        if kind == SensorDeviceClass.ENERGY
        else "sensor.laundry_energy"
    )
    power = (
        "sensor.laundry" if kind == SensorDeviceClass.POWER else "sensor.laundry_power"
    )
    assert_value(hass, energy, 22 if kind == SensorDeviceClass.ENERGY else 20)
    assert_value(hass, power, 80)
    assert (
        registry.async_get(energy).device_id
        == registry.async_get(power).device_id
        == device
    )
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    set_energy(hass, "sensor.plug_energy", 153)
    assert_value(hass, energy, 23 if kind == SensorDeviceClass.ENERGY else 21)


@pytest.mark.parametrize("interrupt", [None, "before_commit", "after_commit"])
async def test_energy_continuation_across_replacements(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    interrupt: str | None,
) -> None:
    """Keep archived consumption and the same sensor across deleted devices."""
    now = dt_util.utcnow().replace(minute=0, second=0, microsecond=0) + timedelta(
        hours=1
    )
    start = now - timedelta(hours=2)
    freezer.move_to(now + timedelta(minutes=1))
    await hass.async_start()
    do_adhoc_statistics(hass, start=now - timedelta(minutes=5))
    await async_wait_recording_done(hass)
    first, second, third = "sensor.old", "sensor.second", "sensor.third"
    target = "sensor.washing_machine_energy"
    registry = er.async_get(hass)
    devices = dr.async_get(hass)
    old_device = register_meter_device(hass, "Old", "old")
    second_device = register_meter_device(hass, "Second", "second", "second_power")
    register_control(hass, second_device, "switch.second")
    third_device = register_meter_device(hass, "Third", "third", "third_power")
    for entity_id, hour, value, total in [
        (first, 0, None, 12000),
        (second, 1, 20000, 3000),
        (third, 1, 40000, 5000),
    ]:
        metadata = energy_statistics_metadata(entity_id)
        metadata["unit_of_measurement"] = UnitOfEnergy.WATT_HOUR
        recorder_mock.async_import_statistics(
            metadata,
            [
                StatisticData(
                    start=start + timedelta(hours=hour), state=value, sum=total
                )
            ],
            Statistics,
        )
    metadata = energy_statistics_metadata(first)
    metadata["unit_of_measurement"] = UnitOfEnergy.WATT_HOUR
    recorder_mock.async_import_statistics(
        metadata,
        [StatisticData(start=start + timedelta(minutes=55), state=50000, sum=12000)],
        StatisticsShortTerm,
    )
    recorder_mock.async_import_statistics(
        power_statistics_metadata("sensor.old_power"),
        [StatisticData(start=start, mean=30, min=10, max=50)],
        Statistics,
    )
    await async_wait_recording_done(hass)
    registry.async_remove(first)
    devices.async_remove_device(old_device)
    set_energy(hass, second, 21)
    set_energy(hass, third, 42)
    set_power(hass, "sensor.second_power", 10)
    set_power(hass, "sensor.third_power", 30)
    entry = await create_integration(hass)
    result = await submit_group(
        hass,
        entry,
        CONTINUATION,
        {
            CONF_NAME: "Washing machine",
            CONF_PREVIOUS_ENERGY_STATISTIC: first,
            CONF_CURRENT_ENERGY_METER: second,
            CONF_PREVIOUS_POWER_STATISTIC: "sensor.old_power",
            CONF_CURRENT_POWER_METER: "sensor.second_power",
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    (group,) = entry.subentries.values()
    assert registry.async_get(target).device_id == second_device
    assert registry.async_get(target).config_subentry_id == group.subentry_id
    (overview,) = dr.async_entries_for_config_entry(devices, entry.entry_id)
    assert overview.identifiers == {(DOMAIN, group.subentry_id)}
    assert_value(hass, target, 16)
    set_energy(hass, first, 999)
    assert_value(hass, target, 16)
    set_energy(hass, second, 22)
    assert_value(hass, target, 17)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert_value(hass, target, 17)
    assert registry.async_get(target).device_id == second_device
    result = await submit_group(
        hass, entry, GROUP_SUM, {CONF_NAME: "Room", CONF_DEVICES: [second_device]}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    set_energy(hass, second, 24)
    assert_value(hass, target, 19)
    assert_value(hass, "sensor.room_energy", 2)

    registry.async_remove(second)
    registry.async_remove("sensor.second_power")
    devices.async_remove_device(second_device)
    await hass.async_block_till_done()
    assert registry.async_get(target).device_id is None
    manager = hass.config_entries.subentries
    form = await manager.async_init(
        (entry.entry_id, CONTINUATION),
        context={"source": "reconfigure", "subentry_id": group.subentry_id},
    )

    def interrupt_replacement(
        recorder: Recorder, entity_id: str, history: History, *, replace: bool, **kwargs
    ) -> None:
        """Stop the replacement on either side of the Recorder transaction."""
        if interrupt == "after_commit":
            write_history(recorder, entity_id, history, replace=replace, **kwargs)
        raise HomeAssistantError("Interrupted replacement")

    with patch.object(
        sensor, "write_history", interrupt_replacement if interrupt else write_history
    ):
        result = await manager.async_configure(
            form["flow_id"],
            {
                CONF_NAME: group.title,
                CONF_CURRENT_ENERGY_METER: third,
                CONF_CURRENT_POWER_METER: "sensor.third_power",
            },
        )
        await hass.async_block_till_done()
    assert result["reason"] == "reconfigure_successful"
    if interrupt:
        assert_unavailable(hass, target)
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
    assert registry.async_get(target).device_id == third_device
    assert devices.async_get(overview.id).configuration_url == (
        f"homeassistant://{MEMBERS_PANEL_PATH}/{group.subentry_id}"
    )
    assert_value(hass, target, 26)
    assert_value(hass, "sensor.washing_machine_power", 30)
    set_energy(hass, third, 43)
    assert_value(hass, target, 27)
    await async_wait_recording_done(hass)
    freezer.move_to(now + timedelta(minutes=6))
    do_adhoc_statistics(hass, start=now)
    await async_wait_recording_done(hass)
    for period, expected in [("hour", [12, 20]), ("5minute", [12, 20, 27])]:
        rows = await hass.async_add_executor_job(
            statistics_during_period,
            hass,
            start,
            None,
            {target},
            period,
            None,
            {"sum"},
        )
        assert [row["sum"] for row in rows[target]] == expected

    states = await hass.async_add_executor_job(
        get_significant_states, hass, start, now, [target]
    )
    assert [float(state.state) for state in states[target]] == [12, 20]


async def test_energy_continuation_without_new_statistics(
    recorder_mock: Recorder, hass: HomeAssistant
) -> None:
    """Use the first live reading as a baseline and follow device reassignment."""
    await hass.async_start()
    start = dt_util.utcnow().replace(minute=0, second=0, microsecond=0)
    start -= timedelta(hours=1)
    old, meter, target = (
        "sensor.laundry_energy",
        "sensor.meter",
        "sensor.laundry_energy_2",
    )
    recorder_mock.async_import_statistics(
        energy_statistics_metadata(old),
        [StatisticData(start=start, state=900, sum=30)],
        Statistics,
    )
    recorder_mock.async_import_statistics(
        power_statistics_metadata("sensor.old_power"),
        [StatisticData(start=start, mean=20, min=5, max=60)],
        Statistics,
    )
    await async_wait_recording_done(hass)
    register_meter_device(hass, "Plug", "meter", "meter_power")
    set_power(hass, "sensor.meter_power", 40)
    set_energy(hass, meter, 123)
    entry = await create_integration(hass)
    data = {
        CONF_NAME: "Laundry",
        CONF_PREVIOUS_ENERGY_STATISTIC: old,
        CONF_CURRENT_ENERGY_METER: meter,
        CONF_PREVIOUS_POWER_STATISTIC: "sensor.old_power",
        CONF_CURRENT_POWER_METER: "sensor.meter_power",
    }
    for changes, error in [
        ({CONF_PREVIOUS_ENERGY_STATISTIC: "sensor.missing"}, "invalid_statistic"),
        ({CONF_PREVIOUS_ENERGY_STATISTIC: meter}, "same_meter"),
        ({CONF_CURRENT_ENERGY_METER: old}, "invalid_meter"),
    ]:
        result = await submit_group(hass, entry, CONTINUATION, data | changes)
        assert result["errors"] == {next(iter(changes)): error}
    result = await submit_group(hass, entry, CONTINUATION, data)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert_value(hass, target, 30)
    assert hass.states.get(old) is None
    set_energy(hass, meter, 125)
    assert_value(hass, target, 32)
    registry = er.async_get(hass)
    new_device = register_meter_device(hass, "Moved")
    registry.async_update_entity(
        meter, new_entity_id="sensor.moved", device_id=new_device
    )
    await hass.async_block_till_done()
    assert registry.async_get(target).device_id is None
    registry.async_update_entity("sensor.meter_power", device_id=new_device)
    await hass.async_block_till_done()
    assert registry.async_get(target).device_id == new_device
    assert registry.async_get("sensor.laundry_power").device_id == new_device
    set_energy(hass, "sensor.moved", 126)
    assert_value(hass, target, 33)

    (group,) = entry.subentries.values()
    manager = hass.config_entries.subentries
    for next_meter, error in [(target, "cyclic_group"), ("sensor.fresh", None)]:
        if error is None:
            register_meter_device(hass, "Fresh", "fresh", "fresh_power")
            set_energy(hass, next_meter, 100)
            set_power(hass, "sensor.fresh_power", 60)
        form = await manager.async_init(
            (entry.entry_id, CONTINUATION),
            context={"source": "reconfigure", "subentry_id": group.subentry_id},
        )
        result = await manager.async_configure(
            form["flow_id"],
            {
                CONF_NAME: group.title,
                CONF_CURRENT_ENERGY_METER: next_meter,
                CONF_CURRENT_POWER_METER: "sensor.fresh_power"
                if not error
                else "sensor.meter_power",
            },
        )
        if error:
            assert result["errors"] == {"base": error}
        else:
            assert result["reason"] == "reconfigure_successful"
        await hass.async_block_till_done()
        assert_value(hass, target, 33)
    set_energy(hass, "sensor.fresh", 102)
    assert_value(hass, target, 35)


@pytest.mark.parametrize(
    ("group_type", "historical", "live", "later", "interruption"),
    [
        (GROUP_SUM, [15, 17], 20, 21, None),
        (GROUP_DIFFERENCE, [5, 7], 6, 5, None),
        (GROUP_SUM, [15, 17], 20, 21, "before_commit"),
        (GROUP_DIFFERENCE, [5, 7], 6, 5, "after_commit"),
    ],
)
async def test_history_and_recorder_continuation(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    group_type: str,
    historical: list[float],
    live: float,
    later: float,
    interruption: str | None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Backfill both series across partial intervals and interrupted imports."""
    now = dt_util.utcnow().replace(minute=0, second=0, microsecond=0) + timedelta(
        hours=1
    )
    start = now - timedelta(hours=2)
    oldest = start - timedelta(days=recorder_mock.keep_days + 1)
    freezer.move_to(now + timedelta(minutes=1))
    await hass.async_start()
    do_adhoc_statistics(hass, start=now - timedelta(minutes=5))
    await async_wait_recording_done(hass)

    # The first hour ends with a five-minute reading from A and only an hourly
    # reading from B. The energy series uses both, but the deviation has a gap.
    for entity_id, unit, hourly, short in [
        (
            "sensor.a",
            UnitOfEnergy.WATT_HOUR,
            [(0, 100000, 10000), (60, 2000, 12000)],
            [
                (55, 100000, 10000),
                (60, 1000, 11000),
                (65, 1000, 11000),
                (115, 2000, 12000),
            ],
        ),
        (
            "sensor.b",
            UnitOfEnergy.KILO_WATT_HOUR,
            [(0, 20, 5)],
            [(65, 20, 5), (115, 21, 6)],
        ),
    ]:
        metadata = StatisticMetaData(
            statistic_id=entity_id,
            source="recorder",
            name=None,
            unit_of_measurement=unit,
            unit_class="energy",
            has_sum=True,
            mean_type=StatisticMeanType.NONE,
        )
        for table, rows in [(Statistics, hourly), (StatisticsShortTerm, short)]:
            points = [
                StatisticData(
                    start=start + timedelta(minutes=minute), state=value, sum=total
                )
                for minute, value, total in rows
            ]
            if table is Statistics:
                _, first_value, first_total = hourly[0]
                points.insert(
                    0, StatisticData(start=oldest, state=first_value, sum=first_total)
                )
            recorder_mock.async_import_statistics(metadata, points, table)
    await async_wait_recording_done(hass)

    data = {CONF_NAME: "History", CONF_IMPORT_HISTORY: True}
    if group_type == GROUP_DIFFERENCE:
        data[CONF_BASE_DEVICE] = register_meter_device(hass, "base", "a")
        data[CONF_ENERGY_ENTITIES] = ["sensor.b"]
        set_energy(hass, "sensor.a", STATE_UNAVAILABLE, UnitOfEnergy.WATT_HOUR)
        set_energy(hass, "sensor.b", 22)
    else:
        data[CONF_ENERGY_ENTITIES] = ["sensor.a", "sensor.b"]
        set_energy(hass, "sensor.a", 3000, UnitOfEnergy.WATT_HOUR)
        set_energy(hass, "sensor.b", STATE_UNAVAILABLE)
    entry = await create_integration(hass)

    def interrupt_import(
        recorder: Recorder,
        entity_id: str,
        history: History,
        *,
        deviation_entity_id: str | None,
    ) -> None:
        """Interrupt the import during deviation insertion or after commit."""
        save = partial(
            write_history,
            recorder,
            entity_id,
            history,
            deviation_entity_id=deviation_entity_id,
        )
        if interruption == "before_commit":
            from_stats = StatisticsShortTerm.from_stats

            def insert(metadata_id: int, row: StatisticData) -> StatisticsShortTerm:
                """Fail after energy has already been inserted in the transaction."""
                if "mean" in row:
                    raise SQLAlchemyError("Interrupted during deviation insertion")
                return from_stats(metadata_id, row)

            with patch.object(StatisticsShortTerm, "from_stats", side_effect=insert):
                save()
        else:
            save()
            raise HomeAssistantError("Interrupted after the Recorder commit")

    with monkeypatch.context() as attempt:
        if interruption is not None:
            attempt.setattr(sensor, "write_history", interrupt_import)
        result = await submit_group(hass, entry, group_type, data)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.services.async_call(
        "switch",
        "turn_off",
        {"entity_id": "switch.history_require_all_entities"},
        blocking=True,
    )

    entity_id, deviation_id = "sensor.history_energy", "sensor.history_deviation"

    async def deviations(period: str) -> dict[float, float]:
        """Read the deviation as a signed measurement for each retained interval."""
        rows = await hass.async_add_executor_job(
            statistics_during_period,
            hass,
            oldest,
            None,
            {deviation_id},
            period,
            None,
            {"mean", "sum"},
        )
        values = rows.get(deviation_id, [])
        assert all(row.get("sum") is None for row in values)
        return {row["start"]: row["mean"] for row in values}

    if interruption is not None:
        state = hass.states.get(entity_id)
        assert state is not None and state.state == STATE_UNAVAILABLE
        status = hass.states.get("sensor.history_energy_source_status")
        assert status is not None and status.state == "importing_history"
        if interruption == "before_commit":
            assert not await hass.async_add_executor_job(
                statistics_during_period,
                hass,
                start,
                None,
                {entity_id},
                "hour",
                None,
                {"sum"},
            )
            assert not await deviations("hour")
            assert not await deviations("5minute")
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()

    if group_type == GROUP_DIFFERENCE:
        # The member's live change is published while the base meter is offline.
        assert_value(hass, entity_id, live - 1)
        set_energy(hass, "sensor.a", 3000, UnitOfEnergy.WATT_HOUR)
    else:
        assert_value(hass, entity_id, live - 1)
        set_energy(hass, "sensor.b", 22)
    assert_value(hass, entity_id, live)
    await async_wait_recording_done(hass)
    first_deviation, latest_deviation = (
        (-105, -5) if group_type == GROUP_SUM else (-75, 25)
    )
    assert hass.states.get(deviation_id) is None
    assert await deviations("hour") == {
        oldest.timestamp(): first_deviation,
        start.timestamp(): first_deviation,
    }
    imported_deviations = {
        (start + timedelta(minutes=65)).timestamp(): latest_deviation,
        (now - timedelta(minutes=5)).timestamp(): latest_deviation,
    }
    assert await deviations("5minute") == imported_deviations
    states = await hass.async_add_executor_job(
        partial(get_significant_states, include_start_time_state=False),
        hass,
        oldest,
        now,
        [deviation_id],
    )
    assert [state.state for state in states[deviation_id]] == [
        str(float(latest_deviation)),
        STATE_UNAVAILABLE,
        str(float(latest_deviation)),
        STATE_UNAVAILABLE,
    ]
    assert states[deviation_id][0].last_updated > start
    await enable_entity(hass, deviation_id)
    assert_value(hass, deviation_id, latest_deviation)

    freezer.move_to(now + timedelta(minutes=6))
    do_adhoc_statistics(hass, start=now)
    await async_wait_recording_done(hass)

    hourly_rows = await hass.async_add_executor_job(
        statistics_during_period, hass, start, None, {entity_id}, "hour", None, {"sum"}
    )
    assert [row["sum"] for row in hourly_rows[entity_id]] == historical
    short_rows = await hass.async_add_executor_job(
        statistics_during_period,
        hass,
        start,
        None,
        {entity_id},
        "5minute",
        None,
        {"sum"},
    )
    assert [row["sum"] for row in short_rows[entity_id]] == [
        historical[0],
        16 if group_type == GROUP_SUM else 6,
        16 if group_type == GROUP_SUM else 6,
        18 if group_type == GROUP_SUM else 6,
        live,
    ]
    assert await deviations("5minute") == imported_deviations | {
        now.timestamp(): latest_deviation
    }

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert_value(hass, entity_id, live)
    set_energy(hass, "sensor.b", 23)
    if group_type == GROUP_DIFFERENCE:
        assert_value(hass, entity_id, live)
        set_energy(hass, "sensor.a", 3000, UnitOfEnergy.WATT_HOUR)
    assert_value(hass, entity_id, later)
    await async_wait_recording_done(hass)
    freezer.move_to(now + timedelta(minutes=11))
    do_adhoc_statistics(hass, start=now + timedelta(minutes=5))
    await async_wait_recording_done(hass)
    short_rows = await hass.async_add_executor_job(
        statistics_during_period, hass, now, None, {entity_id}, "5minute", None, {"sum"}
    )
    assert [row["sum"] for row in short_rows[entity_id]] == [live, later]


async def test_history_deviation_stays_unavailable_in_first_live_interval(
    recorder_mock: Recorder, hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """Keep the last historical deviation out of an interval without live readings."""
    boundary = dt_util.utcnow().replace(minute=0, second=0, microsecond=0) + timedelta(
        hours=1
    )
    last_period = boundary - timedelta(minutes=5)
    freezer.move_to(boundary + timedelta(minutes=1))
    await hass.async_start()
    do_adhoc_statistics(hass, start=last_period)
    meter = "sensor.offline_meter"
    deviation_id = "sensor.offline_deviation"
    set_energy(hass, meter, STATE_UNAVAILABLE)
    recorder_mock.async_import_statistics(
        energy_statistics_metadata(meter),
        [StatisticData(start=last_period, state=42, sum=20)],
        StatisticsShortTerm,
    )
    await async_wait_recording_done(hass)
    entry = await create_integration(hass)
    result = await submit_group(
        hass,
        entry,
        GROUP_SUM,
        {
            CONF_NAME: "Offline",
            CONF_IMPORT_HISTORY: True,
            CONF_ENERGY_ENTITIES: [meter],
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await enable_entity(hass, deviation_id)
    assert_unavailable(hass, deviation_id)
    await async_wait_recording_done(hass)

    freezer.move_to(boundary + timedelta(minutes=6))
    do_adhoc_statistics(hass, start=boundary)
    await async_wait_recording_done(hass)
    rows = await hass.async_add_executor_job(
        statistics_during_period,
        hass,
        last_period,
        None,
        {deviation_id},
        "5minute",
        None,
        {"mean"},
    )
    assert [(row["start"], row["mean"]) for row in rows[deviation_id]] == [
        (last_period.timestamp(), -22)
    ]


@pytest.mark.parametrize("old_statistics", [False, True], ids=["states", "statistics"])
async def test_reused_deviation_history_requires_a_confirmed_rebuild(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    monkeypatch: pytest.MonkeyPatch,
    old_statistics: bool,
) -> None:
    """Import energy around prior deviation data and clear it even when excluded."""
    now = dt_util.utcnow().replace(minute=0, second=0, microsecond=0) + timedelta(
        hours=1
    )
    start = now - timedelta(hours=1)
    last_period = now - timedelta(minutes=5)
    energy_id, deviation_id = "sensor.reused_energy", "sensor.reused_deviation"
    freezer.move_to(last_period - timedelta(minutes=1))
    await hass.async_start()
    if not old_statistics:
        hass.states.async_set(deviation_id, "99")
        await async_wait_recording_done(hass)
        hass.states.async_remove(deviation_id)

    freezer.move_to(now + timedelta(minutes=1))
    do_adhoc_statistics(hass, start=last_period)
    meter = "sensor.reused_meter"
    set_energy(hass, meter, 43)
    for table, period_start in (
        (Statistics, start),
        (StatisticsShortTerm, last_period),
    ):
        recorder_mock.async_import_statistics(
            energy_statistics_metadata(meter),
            [StatisticData(start=period_start, state=42, sum=17)],
            table,
        )
        if old_statistics:
            recorder_mock.async_import_statistics(
                deviation_statistics_metadata(deviation_id),
                [StatisticData(start=period_start, mean=99)],
                table,
            )
    await async_wait_recording_done(hass)

    async def earlier_deviations() -> list[str]:
        """Return the raw deviation states recorded before the group was created."""
        states = await hass.async_add_executor_job(
            partial(get_significant_states, include_start_time_state=False),
            hass,
            start,
            now,
            [deviation_id],
        )
        return [state.state for state in states.get(deviation_id, [])]

    async def statistics(period: str) -> tuple[list[float], list[float]]:
        """Return the imported group consumption and diagnostic means."""
        rows = await hass.async_add_executor_job(
            statistics_during_period,
            hass,
            start,
            None,
            {energy_id, deviation_id},
            period,
            None,
            {"sum", "mean"},
        )
        return (
            [row["sum"] for row in rows.get(energy_id, [])],
            [row["mean"] for row in rows.get(deviation_id, [])],
        )

    original_states = await earlier_deviations()
    if old_statistics:
        assert not original_states
    else:
        assert "99" in original_states
    entry = await create_integration(hass)
    data = {CONF_NAME: "Reused", CONF_ENERGY_ENTITIES: [meter]}
    result = await submit_group(
        hass, entry, GROUP_SUM, data | {CONF_IMPORT_HISTORY: True}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert_value(hass, energy_id, 18)
    assert await earlier_deviations() == original_states
    original_means = [99] if old_statistics else []
    for period in ("hour", "5minute"):
        assert await statistics(period) == ([17], original_means)

    with monkeypatch.context() as settings:
        settings.setattr(
            recorder_mock, "entity_filter", lambda ref: ref != deviation_id
        )
        (group,) = entry.subentries.values()
        flow_id = await start_history_rebuild(hass, entry, group, data)
        result = await hass.config_entries.subentries.async_configure(
            flow_id, {"confirm_rebuild": True}
        )
        assert result["reason"] == "history_rebuild_scheduled"
        await hass.async_block_till_done()
        await async_wait_recording_done(hass)

    assert_value(hass, energy_id, 18)
    assert not await earlier_deviations()
    for period in ("hour", "5minute"):
        assert await statistics(period) == ([17], [])


@pytest.mark.parametrize(
    ("group_type", "change_members", "interruption", "expected", "initial_deviation"),
    [
        (GROUP_SUM, False, None, [40, 60], 3),
        (GROUP_SUM, True, "before_commit", [33, 45], 4),
        (GROUP_DIFFERENCE, True, "after_commit", [27, 35], -2),
    ],
)
async def test_rebuild_existing_energy_history(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    group_type: str,
    change_members: bool,
    interruption: str | None,
    expected: list[float],
    initial_deviation: float,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Replace the confirmed group's energy and deviation and continue live values."""
    now = dt_util.utcnow().replace(minute=0, second=0, microsecond=0) + timedelta(
        hours=1
    )
    start = now - timedelta(hours=2)
    stale = start - timedelta(hours=1)
    freezer.move_to(now + timedelta(minutes=1))
    await hass.async_start()
    do_adhoc_statistics(hass, start=now - timedelta(minutes=5))
    await async_wait_recording_done(hass)
    base, old_member, new_member = ("sensor.feed", "sensor.old", "sensor.new")
    data = {CONF_NAME: "Rebuilt", CONF_ENERGY_ENTITIES: [base, old_member]}
    old_total = 0
    if group_type == GROUP_DIFFERENCE:
        data[CONF_BASE_DEVICE] = register_meter_device(hass, "base", "feed")
        data[CONF_ENERGY_ENTITIES] = [old_member]
        data[CONF_IMPORT_HISTORY] = True
        old_total = 20
    for source, first, last, offset in (
        (base, 30, 40, 1),
        (old_member, 10, 20, 2),
        (new_member, 3, 5, 3),
    ):
        set_energy(hass, source, last)
        metadata = energy_statistics_metadata(source)
        recorder_mock.async_import_statistics(
            metadata,
            [
                StatisticData(start=start, state=first - offset, sum=first),
                StatisticData(start=start + timedelta(hours=1), state=last, sum=last),
            ],
            Statistics,
        )
        recorder_mock.async_import_statistics(
            metadata,
            [StatisticData(start=now - timedelta(minutes=5), state=last, sum=last)],
            StatisticsShortTerm,
        )
    await async_wait_recording_done(hass)

    entry = await create_integration(hass)
    result = await submit_group(hass, entry, group_type, data)
    assert result["type"] is FlowResultType.CREATE_ENTRY, result
    (group_id,) = entry.subentries
    previous = entry.subentries[group_id].data
    entity_id, deviation_id = "sensor.rebuilt_energy", "sensor.rebuilt_deviation"
    await enable_entity(hass, deviation_id)
    assert_value(hass, entity_id, old_total)

    # Include stale rows outside the available sources' time range in both tables.
    for table in (Statistics, StatisticsShortTerm):
        recorder_mock.async_import_statistics(
            energy_statistics_metadata(entity_id),
            [StatisticData(start=stale, state=99, sum=99)],
            table,
        )
        recorder_mock.async_import_statistics(
            deviation_statistics_metadata(deviation_id),
            [StatisticData(start=stale, mean=99, min=99, max=99)],
            table,
        )
    await async_wait_recording_done(hass)
    freezer.move_to(now + timedelta(minutes=2))

    async def statistics(period: str) -> dict[str, list[float]]:
        """Return sums for the group and the member sensors."""
        rows = await hass.async_add_executor_job(
            statistics_during_period,
            hass,
            stale,
            None,
            {entity_id, base, old_member, new_member},
            period,
            None,
            {"sum"},
        )
        return {key: [row["sum"] for row in values] for key, values in rows.items()}

    async def deviations(period: str) -> list[float]:
        """Return historical deviation measurements including any stale entries."""
        rows = await hass.async_add_executor_job(
            statistics_during_period,
            hass,
            stale,
            None,
            {deviation_id},
            period,
            None,
            {"mean"},
        )
        return [row["mean"] for row in rows.get(deviation_id, [])]

    async def earlier_states(target: str = entity_id) -> list[float]:
        """Read the recorded values from before the rebuild was requested."""
        states = await hass.async_add_executor_job(
            partial(get_significant_states, include_start_time_state=False),
            hass,
            stale,
            now + timedelta(minutes=1, seconds=30),
            [target],
        )
        return [
            float(state.state)
            for state in states.get(target, [])
            if state.state != STATE_UNAVAILABLE
        ]

    original_rows = {period: await statistics(period) for period in ("hour", "5minute")}
    original_deviations = {
        period: await deviations(period) for period in ("hour", "5minute")
    }
    original_states = await earlier_states()
    assert original_states and all(value == old_total for value in original_states)

    manager = hass.config_entries.subentries
    context = {"source": "reconfigure", "subentry_id": group_id}
    handler = (entry.entry_id, group_type)
    edited = {
        CONF_NAME: data[CONF_NAME],
        CONF_ENERGY_ENTITIES: [
            new_member if ref == old_member and change_members else ref
            for ref in data[CONF_ENERGY_ENTITIES]
        ],
        CONF_REBUILD_HISTORY: True,
    }
    if group_type == GROUP_DIFFERENCE:
        edited[CONF_BASE_DEVICE] = data[CONF_BASE_DEVICE]
    form = await manager.async_init(handler, context=context)
    confirm = await manager.async_configure(form["flow_id"], edited)
    assert confirm["step_id"] == "confirm_rebuild"
    declined = await manager.async_configure(
        form["flow_id"], {"confirm_rebuild": False}
    )
    assert declined["errors"] == {"base": "confirm_history_rebuild"}
    manager.async_abort(form["flow_id"])
    assert entry.subentries[group_id].data is previous
    assert await statistics("hour") == original_rows["hour"]
    assert await deviations("hour") == original_deviations["hour"]
    assert await earlier_states() == original_states

    def interrupt_rebuild(
        recorder: Recorder,
        entity_id: str,
        source_ids: dict[str, str],
        weights: SourceWeights,
        *,
        deviation_entity_id: str | None,
    ) -> EnergyState:
        """Simulate a Recorder failure during or just after the transaction."""
        rebuild = partial(
            rebuild_history,
            recorder,
            entity_id,
            source_ids,
            weights,
            deviation_entity_id=deviation_entity_id,
        )
        if interruption == "before_commit":
            with patch.object(
                StatisticsShortTerm, "from_stats", side_effect=SQLAlchemyError
            ):
                return rebuild()
        rebuild()
        raise HomeAssistantError("Interrupted after the Recorder commit")

    form = await manager.async_init(handler, context=context)
    await manager.async_configure(form["flow_id"], edited)
    with monkeypatch.context() as attempt:
        if interruption is not None:
            attempt.setattr(sensor, "rebuild_history", interrupt_rebuild)
        result = await manager.async_configure(
            form["flow_id"], {"confirm_rebuild": True}
        )
        assert result["reason"] == "history_rebuild_scheduled"
        await hass.async_block_till_done()

    if interruption is not None:
        assert_unavailable(hass, entity_id)
        if interruption == "before_commit":
            assert await earlier_states() == original_states
            for period, original in original_rows.items():
                assert await statistics(period) == original
                assert await deviations(period) == original_deviations[period]
        else:
            assert await earlier_states() == expected
            set_energy(hass, new_member, STATE_UNAVAILABLE)
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()

    for period in ("hour", "5minute"):
        rows = await statistics(period)
        assert rows.pop(entity_id) == (expected if period == "hour" else expected[-1:])
        assert rows == {
            key: values
            for key, values in original_rows[period].items()
            if key != entity_id
        }
    assert await earlier_states() == expected
    assert await earlier_states(deviation_id) == [initial_deviation, 0]
    assert await deviations("hour") == [initial_deviation, 0]
    assert await deviations("5minute") == [0]
    if interruption == "after_commit":
        assert_unavailable(hass, entity_id)
        await async_wait_recording_done(hass)
        states = await hass.async_add_executor_job(
            partial(get_significant_states, include_start_time_state=False),
            hass,
            now + timedelta(minutes=1, seconds=30),
            now + timedelta(minutes=3),
            [entity_id],
        )
        assert states[entity_id][-1].state == STATE_UNAVAILABLE
        set_energy(hass, new_member, 5)
        set_energy(hass, base, 40)
        set_energy(hass, new_member, 5)
    assert_value(hass, entity_id, expected[-1])

    if change_members:
        set_energy(hass, old_member, 70)
    active_member = new_member if change_members else old_member
    set_energy(hass, active_member, 6 if change_members else 21)
    set_energy(hass, base, 42)
    live = expected[-1] + (1 if group_type == GROUP_DIFFERENCE else 3)
    assert_value(hass, entity_id, live)
    assert_value(hass, deviation_id, 0)
    await async_wait_recording_done(hass)
    freezer.move_to(now + timedelta(minutes=6))
    do_adhoc_statistics(hass, start=now)
    await async_wait_recording_done(hass)
    assert (await statistics("5minute"))[entity_id] == [expected[-1], live]
    assert await deviations("5minute") == [0, 0]

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert (await statistics("5minute"))[entity_id] == [expected[-1], live]
    assert_value(hass, entity_id, live)


async def test_rebuild_energy_history_without_member_statistics(
    recorder_mock: Recorder, hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """Clear obsolete energy and deviation and start over without source statistics."""
    now = dt_util.utcnow().replace(minute=0, second=0, microsecond=0) + timedelta(
        hours=1
    )
    start = now - timedelta(hours=1)
    freezer.move_to(now + timedelta(minutes=1))
    await hass.async_start()
    source_id = "sensor.fresh_meter"
    entity_id = "sensor.fresh_energy"
    deviation_id = "sensor.fresh_deviation"
    set_energy(hass, source_id, 100)
    entry = await create_integration(hass)
    data = {CONF_NAME: "Fresh", CONF_ENERGY_ENTITIES: [source_id]}
    result = await submit_group(hass, entry, GROUP_SUM, data)
    assert result["type"] is FlowResultType.CREATE_ENTRY, result
    set_energy(hass, source_id, 105)
    assert_value(hass, entity_id, 5)

    for table in (Statistics, StatisticsShortTerm):
        recorder_mock.async_import_statistics(
            energy_statistics_metadata(entity_id),
            [StatisticData(start=start, state=70, sum=70)],
            table,
        )
        recorder_mock.async_import_statistics(
            deviation_statistics_metadata(deviation_id),
            [StatisticData(start=start, mean=70)],
            table,
        )
    await async_wait_recording_done(hass)
    freezer.move_to(now + timedelta(minutes=2))

    (group_id,) = entry.subentries
    manager = hass.config_entries.subentries
    form = await manager.async_init(
        (entry.entry_id, GROUP_SUM),
        context={"source": "reconfigure", "subentry_id": group_id},
    )
    await manager.async_configure(form["flow_id"], data | {CONF_REBUILD_HISTORY: True})
    result = await manager.async_configure(form["flow_id"], {"confirm_rebuild": True})
    assert result["reason"] == "history_rebuild_scheduled"
    await hass.async_block_till_done()
    await async_wait_recording_done(hass)
    assert_value(hass, entity_id, 0)
    for period in ("hour", "5minute"):
        assert not await hass.async_add_executor_job(
            statistics_during_period,
            hass,
            start,
            None,
            {entity_id, deviation_id},
            period,
            None,
            {"sum", "mean"},
        )
    states = await hass.async_add_executor_job(
        partial(get_significant_states, include_start_time_state=False),
        hass,
        start,
        now + timedelta(minutes=1, seconds=30),
        [entity_id],
    )
    assert not states.get(entity_id)
    freezer.move_to(now + timedelta(minutes=6))
    do_adhoc_statistics(hass, start=now)
    await async_wait_recording_done(hass)
    set_energy(hass, source_id, 107)
    assert_value(hass, entity_id, 2)
    freezer.move_to(now + timedelta(minutes=11))
    do_adhoc_statistics(hass, start=now + timedelta(minutes=5))
    await async_wait_recording_done(hass)
    rows = await hass.async_add_executor_job(
        statistics_during_period, hass, now, None, {entity_id}, "5minute", None, {"sum"}
    )
    assert [row["sum"] for row in rows[entity_id]] == [0, 2]


async def test_rebuild_preserves_recorder_compilation_and_history_lookup(
    recorder_mock: Recorder, hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """Carry the latest rebuilt reading into an interval Recorder still has to run."""
    boundary = dt_util.utcnow().replace(minute=0, second=0, microsecond=0) + timedelta(
        hours=1
    )
    last_run = boundary - timedelta(minutes=5)
    oldest = boundary - timedelta(days=2)
    freezer.move_to(boundary + timedelta(seconds=10))
    await hass.async_start()
    do_adhoc_statistics(hass, start=last_run)
    await async_wait_recording_done(hass)
    entry = await create_integration(hass)

    source = "sensor.compiled_meter"
    offline = "sensor.offline_meter"
    unrelated = "sensor.unrelated_meter"
    target = "sensor.boundary_energy"
    set_energy(hass, source, 22)
    set_energy(hass, offline, STATE_UNAVAILABLE)
    set_energy(hass, unrelated, 200)
    data = {CONF_NAME: "Boundary", CONF_ENERGY_ENTITIES: [source, offline]}
    assert (await submit_group(hass, entry, GROUP_SUM, data))[
        "type"
    ] is FlowResultType.CREATE_ENTRY
    recorder_mock.async_import_statistics(
        energy_statistics_metadata(source),
        [
            StatisticData(start=start, state=value, sum=value)
            for start, value in (
                (oldest, 5),
                (last_run - timedelta(minutes=5), 12),
                (last_run, 22),
            )
        ],
        StatisticsShortTerm,
    )
    await async_wait_recording_done(hass)
    freezer.move_to(boundary + timedelta(minutes=5, seconds=1))
    (group,) = entry.subentries.values()
    flow_id = await start_history_rebuild(hass, entry, group, data)
    await hass.config_entries.subentries.async_configure(
        flow_id, {"confirm_rebuild": True}
    )
    await hass.async_block_till_done()
    await async_wait_recording_done(hass)
    assert_unavailable(hass, target)

    history = await hass.async_add_executor_job(
        get_significant_states,
        hass,
        oldest + timedelta(minutes=10),
        oldest + timedelta(minutes=15),
        [target],
    )
    assert [float(state.state) for state in history[target]] == [5]
    query = partial(
        statistics_during_period,
        hass,
        last_run,
        None,
        {target, unrelated},
        "5minute",
        None,
        {"state", "sum"},
    )
    before = await hass.async_add_executor_job(query)
    assert [row["start"] for row in before[target]] == [last_run.timestamp()]

    do_adhoc_statistics(hass, start=boundary)
    await async_wait_recording_done(hass)
    after = await hass.async_add_executor_job(query)
    assert [(row["start"], row["sum"]) for row in after[target]] == [
        (last_run.timestamp(), 22),
        (boundary.timestamp(), 22),
    ]
    assert [row["state"] for row in after[unrelated]] == [200]


async def test_rebuild_waits_for_saved_selection(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    hass_storage: dict,
) -> None:
    """Keep live readings after a failed write and rebuild only after a saved retry."""
    await hass.async_start()
    original = "sensor.original_meter"
    confirmed = "sensor.confirmed_meter"
    target = "sensor.durable_energy"
    set_energy(hass, original, 10)
    set_energy(hass, confirmed, 10)
    entry = await create_integration(hass)
    data = {CONF_NAME: "Durable", CONF_ENERGY_ENTITIES: [original]}
    result = await submit_group(hass, entry, GROUP_SUM, data)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    (group,) = entry.subentries.values()
    previous = group.data
    set_energy(hass, original, 17)
    assert_value(hass, target, 7)
    manager = hass.config_entries.subentries
    storage_key = rebuild_store(hass, entry.entry_id).key
    async_save = Store.async_save

    async def save_without_rebuild(store: Store, data: dict) -> None:
        """Simulate Store logging a failed write and returning normally."""
        if store.key != storage_key:
            await async_save(store, data)

    flow_id = await start_history_rebuild(
        hass, entry, group, data | {CONF_ENERGY_ENTITIES: [confirmed]}
    )
    with (
        patch.object(Store, "async_save", save_without_rebuild),
        patch.object(sensor, "rebuild_history", wraps=rebuild_history) as job,
    ):
        result = await manager.async_configure(flow_id, {"confirm_rebuild": True})
        assert result["step_id"] == "confirm_rebuild"
        assert result["errors"] == {"base": "rebuild_config_not_saved"}
        await hass.async_block_till_done()
        job.assert_not_called()
        assert group.data is previous
        assert storage_key not in hass_storage
        assert_value(hass, target, 7)

    def rebuild_with_saved_config(
        recorder: Recorder,
        entity_id: str,
        source_ids: dict[str, str],
        weights: SourceWeights,
        *,
        deviation_entity_id: str | None,
    ) -> EnergyState:
        """Check the persisted flow result when Recorder starts the rebuild."""
        saved = hass_storage[storage_key]["data"][group.subentry_id]
        assert saved == group.data
        assert saved[CONF_HISTORY_REBUILD_ID]
        assert saved[CONF_ENERGY_ENTITIES] == [confirmed]
        assert weights == {confirmed: 1}
        return rebuild_history(
            recorder,
            entity_id,
            source_ids,
            weights,
            deviation_entity_id=deviation_entity_id,
        )

    with patch.object(
        sensor, "rebuild_history", side_effect=rebuild_with_saved_config
    ) as job:
        result = await manager.async_configure(flow_id, {"confirm_rebuild": True})
        assert result["reason"] == "history_rebuild_scheduled"
        await hass.async_block_till_done()
        job.assert_called_once()
        assert_value(hass, target, 0)


@pytest.mark.parametrize("rebuild_state", ["pending", "completed", "cancelled"])
async def test_rebuild_recovers_settings_when_core_write_lags(
    recorder_mock: Recorder, hass: HomeAssistant, rebuild_state: str
) -> None:
    """Recover the latest saved selection even if Core reloads the pre-rebuild data."""
    await hass.async_start()
    original = "sensor.original_meter"
    confirmed = "sensor.confirmed_meter"
    replacement = "sensor.replacement_meter"
    target = "sensor.durable_energy"
    for entity_id in (original, confirmed, replacement):
        set_energy(hass, entity_id, 10)
    entry = await create_integration(hass)
    data = {CONF_NAME: "Durable", CONF_ENERGY_ENTITIES: [original]}
    result = await submit_group(hass, entry, GROUP_SUM, data)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    (group,) = entry.subentries.values()
    previous = group.data
    set_energy(hass, original, 17)
    assert_value(hass, target, 7)

    manager = hass.config_entries.subentries
    flow_id = await start_history_rebuild(
        hass, entry, group, data | {CONF_ENERGY_ENTITIES: [confirmed]}
    )
    interruption = (
        None if rebuild_state == "completed" else HomeAssistantError("Recorder failed")
    )
    with patch.object(
        sensor, "rebuild_history", wraps=rebuild_history, side_effect=interruption
    ) as job:
        result = await manager.async_configure(flow_id, {"confirm_rebuild": True})
        assert result["reason"] == "history_rebuild_scheduled"
        await hass.async_block_till_done()
        job.assert_called_once()

    if rebuild_state == "cancelled":
        form = await manager.async_init(
            (entry.entry_id, GROUP_SUM),
            context={"source": "reconfigure", "subentry_id": group.subentry_id},
        )
        result = await manager.async_configure(
            form["flow_id"], data | {CONF_ENERGY_ENTITIES: [replacement]}
        )
        assert result["reason"] == "reconfigure_successful"
        await hass.async_block_till_done()
        assert CONF_HISTORY_REBUILD_ID not in group.data
        assert_value(hass, target, 7)
    elif rebuild_state == "completed":
        set_energy(hass, confirmed, 12)
        assert_value(hass, target, 2)
    else:
        assert_unavailable(hass, target)
    expected = group.data

    assert await hass.config_entries.async_unload(entry.entry_id)
    assert hass.config_entries.async_update_subentry(entry, group, data=previous)
    with patch.object(sensor, "rebuild_history", wraps=rebuild_history) as job:
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert group.data == expected
        if rebuild_state == "pending":
            job.assert_called_once()
            assert_value(hass, target, 0)
        else:
            job.assert_not_called()
            assert_value(hass, target, 7 if rebuild_state == "cancelled" else 2)


async def test_rebuild_migrates_pending_request(
    recorder_mock: Recorder, hass: HomeAssistant, hass_storage: dict
) -> None:
    """Move a pending pre-upgrade request to integration storage before rebuilding."""
    await hass.async_start()
    meter = "sensor.legacy_meter"
    set_energy(hass, meter, 10)
    entry = await create_integration(hass)
    result = await submit_group(
        hass, entry, GROUP_SUM, {CONF_NAME: "Legacy", CONF_ENERGY_ENTITIES: [meter]}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    (group,) = entry.subentries.values()
    set_energy(hass, meter, 17)
    assert_value(hass, "sensor.legacy_energy", 7)
    storage_key = rebuild_store(hass, entry.entry_id).key
    assert storage_key not in hass_storage

    assert hass.config_entries.async_update_subentry(
        entry, group, data=dict(group.data) | {CONF_HISTORY_REBUILD_ID: "legacy"}
    )
    with patch.object(sensor, "rebuild_history", wraps=rebuild_history) as job:
        await hass.async_block_till_done()
        job.assert_called_once()
        assert_value(hass, "sensor.legacy_energy", 0)
    assert hass_storage[storage_key]["data"][group.subentry_id] == group.data
    assert group.data[CONF_HISTORY_REBUILD_ID] == "legacy"


async def test_rebuild_with_power_thresholds_requires_separate_confirmation(
    recorder_mock: Recorder, hass: HomeAssistant
) -> None:
    """Require rebuild confirmation even when thresholds are edited together."""
    entry = await create_integration(hass)
    device_id = register_meter_device(hass, "Meter", "meter_energy", "meter_watts")
    set_energy(hass, "sensor.meter_energy", 15)
    set_power(hass, "sensor.meter_watts", 10)
    data = {CONF_NAME: "Measured light", CONF_DEVICES: [device_id]}
    result = await submit_group(hass, entry, GROUP_SUM, data)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    (group_id,) = entry.subentries
    previous = entry.subentries[group_id].data

    manager = hass.config_entries.subentries
    form = await manager.async_init(
        (entry.entry_id, GROUP_SUM),
        context={"source": "reconfigure", "subentry_id": group_id},
    )
    flow_id = form["flow_id"]
    thresholds = await manager.async_configure(
        flow_id,
        data | {CONF_REBUILD_HISTORY: True, CONF_CONFIGURE_DEVICE_DETECTION: True},
    )
    assert thresholds["step_id"] == "device_detection"
    result = await manager.async_configure(
        flow_id,
        {CONF_POWER_THRESHOLDS: [{"entity_id": "sensor.meter_watts", "watts": 10}]},
    )
    assert result["step_id"] == "confirm_rebuild"
    assert entry.subentries[group_id].data is previous

    result = await manager.async_configure(flow_id, {"confirm_rebuild": False})
    assert result["errors"] == {"base": "confirm_history_rebuild"}
    assert entry.subentries[group_id].data is previous

    result = await manager.async_configure(flow_id, {"confirm_rebuild": True})
    assert result["reason"] == "history_rebuild_scheduled"
    saved = entry.subentries[group_id].data
    assert saved[CONF_HISTORY_REBUILD_ID]
    assert saved[CONF_POWER_THRESHOLDS][device_id]["watts"] == 10
    await hass.async_block_till_done()


async def test_rebuild_rechecks_dependency_cycle_at_confirmation(
    recorder_mock: Recorder, hass: HomeAssistant
) -> None:
    """Reject a new dependency cycle introduced while the confirmation is open."""
    entry = await create_integration(hass)
    meter = "sensor.cycle_meter"
    set_energy(hass, meter, 1)
    for name in ("First", "Second"):
        result = await submit_group(
            hass, entry, GROUP_SUM, {CONF_NAME: name, CONF_ENERGY_ENTITIES: [meter]}
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY
    first, second = entry.subentries.values()
    previous = first.data
    flow_id = await start_history_rebuild(
        hass,
        entry,
        first,
        {CONF_NAME: "First", CONF_ENERGY_ENTITIES: ["sensor.second_energy"]},
    )
    manager = hass.config_entries.subentries
    form = await manager.async_init(
        (entry.entry_id, GROUP_SUM),
        context={"source": "reconfigure", "subentry_id": second.subentry_id},
    )
    result = await manager.async_configure(
        form["flow_id"],
        {CONF_NAME: "Second", CONF_ENERGY_ENTITIES: ["sensor.first_energy"]},
    )
    assert result["reason"] == "reconfigure_successful"
    result = await manager.async_configure(flow_id, {"confirm_rebuild": True})
    assert result["errors"] == {"base": "cyclic_group"}
    assert first.data is previous
    manager.async_abort(flow_id)
    await hass.async_block_till_done()


@pytest.mark.parametrize(
    ("group_type", "sign"), [(GROUP_SUM, 1), (GROUP_DIFFERENCE, -1)]
)
async def test_rebuild_rebases_dependent_group_energy(
    recorder_mock: Recorder, hass: HomeAssistant, group_type: str, sign: int
) -> None:
    """Keep the dependent total through a source rebuild and collect later deltas."""
    await hass.async_start()
    entry = await create_integration(hass)
    meter = "sensor.upstream_meter"
    set_energy(hass, meter, 100)
    upstream = "sensor.upstream_energy"
    dependent = "sensor.dependent_energy"
    upstream_data = {CONF_NAME: "Upstream", CONF_ENERGY_ENTITIES: [meter]}
    result = await submit_group(hass, entry, GROUP_SUM, upstream_data)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    (group,) = entry.subentries.values()
    dependent_data = {CONF_NAME: "Dependent", CONF_ENERGY_ENTITIES: [upstream]}
    base = "sensor.dependent_base"
    if group_type == GROUP_DIFFERENCE:
        dependent_data[CONF_BASE_DEVICE] = register_meter_device(
            hass, "base", "dependent_base"
        )
        set_energy(hass, base, 100)
    result = await submit_group(hass, entry, group_type, dependent_data)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.services.async_call(
        "switch",
        "turn_off",
        {"entity_id": "switch.dependent_require_all_entities"},
        blocking=True,
    )
    set_energy(hass, meter, 110)
    if group_type == GROUP_DIFFERENCE:
        set_energy(hass, base, 100)
    assert_value(hass, upstream, 10)
    assert_value(hass, dependent, sign * 10)

    flow_id = await start_history_rebuild(hass, entry, group, upstream_data)
    await hass.config_entries.subentries.async_configure(
        flow_id, {"confirm_rebuild": True}
    )
    await hass.async_block_till_done()
    assert_value(hass, upstream, 0)
    assert_value(hass, dependent, sign * 10)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    set_energy(hass, meter, 112)
    if group_type == GROUP_DIFFERENCE:
        set_energy(hass, base, 100)
    assert_value(hass, dependent, sign * 12)


@pytest.mark.parametrize("interruption", [None, "before_commit", "after_commit"])
async def test_energy_outage_interpolates_history_and_dashboard(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    monkeypatch: pytest.MonkeyPatch,
    interruption: str | None,
) -> None:
    """Backfill a rising outage across hours and recover from interrupted writes."""
    hour = dt_util.utcnow().replace(minute=0, second=0, microsecond=0) + timedelta(
        hours=1
    )
    initial_period = hour - timedelta(minutes=5)
    freezer.move_to(initial_period + timedelta(minutes=1))
    await hass.async_start()
    set_energy(hass, "sensor.meter_energy", 100)
    set_power(hass, "sensor.meter_power", 100)
    entry = await create_integration(hass)
    await submit_group(
        hass,
        entry,
        GROUP_SUM,
        {
            CONF_NAME: "Office",
            CONF_ENERGY_ENTITIES: ["sensor.meter_energy"],
            CONF_POWER_ENTITIES: ["sensor.meter_power"],
        },
    )
    energy_id = "sensor.office_energy"
    power_id = "sensor.office_power"
    freezer.move_to(hour + timedelta(seconds=1))
    do_adhoc_statistics(hass, start=initial_period)
    await async_wait_recording_done(hass)

    freezer.move_to(hour + timedelta(minutes=10))
    set_energy(hass, "sensor.meter_energy", STATE_UNAVAILABLE)
    set_power(hass, "sensor.meter_power", STATE_UNAVAILABLE)
    assert_unavailable(hass, energy_id)
    freezer.move_to(hour + timedelta(minutes=61))
    for minute in (0, 5, 10, 55):
        do_adhoc_statistics(hass, start=hour + timedelta(minutes=minute))
    await async_wait_recording_done(hass)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert_unavailable(hass, energy_id)

    def interrupt_fill(recorder: Recorder, entity_id: str, gap: EnergyGap) -> None:
        """Simulate a failed transaction or a lost confirmation after commit."""
        if interruption == "before_commit":
            with patch.object(
                interpolation, "_write_statistics", side_effect=SQLAlchemyError
            ):
                interpolation.fill_energy_gap(recorder, entity_id, gap)
        else:
            interpolation.fill_energy_gap(recorder, entity_id, gap)
            raise HomeAssistantError("Interrupted after the Recorder commit")

    with monkeypatch.context() as attempt:
        if interruption is not None:
            attempt.setattr(sensor, "fill_energy_gap", interrupt_fill)
        freezer.move_to(hour + timedelta(minutes=110))
        set_energy(hass, "sensor.meter_energy", 110)
        assert_unavailable(hass, energy_id)
        set_energy(hass, "sensor.meter_energy", 110)
        set_power(hass, "sensor.meter_power", 100)
        assert_value(hass, energy_id, 10)
        await async_wait_recording_done(hass)

    if interruption is not None:
        freezer.move_to(hour + timedelta(minutes=112))
        async_fire_time_changed(hass, dt_util.utcnow())
        await async_wait_recording_done(hass)

    freezer.move_to(hour + timedelta(minutes=116))
    set_energy(hass, "sensor.meter_energy", 112)
    assert_value(hass, energy_id, 12)
    freezer.move_to(hour + timedelta(minutes=121))
    for minute in (60, 65, 105, 110, 115):
        do_adhoc_statistics(hass, start=hour + timedelta(minutes=minute))
    await async_wait_recording_done(hass)

    states = await hass.async_add_executor_job(
        get_significant_states,
        hass,
        initial_period,
        dt_util.utcnow(),
        [energy_id, power_id],
    )
    assert all(state.state != STATE_UNAVAILABLE for state in states[energy_id])
    assert any(state.state == STATE_UNAVAILABLE for state in states[power_id])
    values = [float(state.state) for state in states[energy_id]]
    assert values == sorted(values)
    assert {0, 0.5, 5, 5.5, 10, 12} <= set(values)
    assert values.count(0.5) == 1

    short_rows = await hass.async_add_executor_job(
        statistics_during_period,
        hass,
        hour,
        None,
        {energy_id},
        "5minute",
        None,
        {"sum", "state"},
    )
    by_minute = {
        (row["start"] - hour.timestamp()) / 60: row for row in short_rows[energy_id]
    }
    for minute, value in [(10, 0.5), (55, 5), (60, 5.5), (105, 10), (115, 12)]:
        assert by_minute[minute]["state"] == pytest.approx(value)
        assert by_minute[minute]["sum"] == pytest.approx(value)

    hourly = await hass.async_add_executor_job(
        statistics_during_period,
        hass,
        hour,
        None,
        {energy_id},
        "hour",
        None,
        {"change"},
    )
    assert [row["change"] for row in hourly[energy_id]] == pytest.approx([5, 7])


@pytest.mark.parametrize("subtrahend", [20, 30])
async def test_energy_outage_interpolates_flat_and_falling_totals(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    subtrahend: int,
) -> None:
    """Fill a flat or falling group total in history and dashboard statistics."""
    hour = dt_util.utcnow().replace(minute=0, second=0, microsecond=0) + timedelta(
        hours=1
    )
    initial_period = hour - timedelta(minutes=5)
    freezer.move_to(initial_period + timedelta(minutes=1))
    await hass.async_start()
    base = register_meter_device(hass, "base", "base_energy")
    set_energy(hass, "sensor.base_energy", 100)
    set_energy(hass, "sensor.sub_energy", 20)
    entry = await create_integration(hass)
    await submit_group(
        hass,
        entry,
        GROUP_DIFFERENCE,
        {
            CONF_NAME: "Office",
            CONF_BASE_DEVICE: base,
            CONF_ENERGY_ENTITIES: ["sensor.sub_energy"],
        },
    )
    energy_id = "sensor.office_energy"
    assert_value(hass, energy_id, 0)
    freezer.move_to(hour + timedelta(seconds=1))
    do_adhoc_statistics(hass, start=initial_period)
    await async_wait_recording_done(hass)

    freezer.move_to(hour + timedelta(minutes=10))
    set_energy(hass, "sensor.base_energy", STATE_UNAVAILABLE)
    assert_unavailable(hass, energy_id)
    freezer.move_to(hour + timedelta(minutes=61))
    for minute in (10, 55):
        do_adhoc_statistics(hass, start=hour + timedelta(minutes=minute))
    await async_wait_recording_done(hass)

    freezer.move_to(hour + timedelta(minutes=110))
    set_energy(hass, "sensor.base_energy", 100)
    set_energy(hass, "sensor.base_energy", 100)
    set_energy(hass, "sensor.sub_energy", subtrahend)
    delta = 20 - subtrahend
    assert_value(hass, energy_id, delta)
    await async_wait_recording_done(hass)

    freezer.move_to(hour + timedelta(minutes=121))
    for minute in (60, 115):
        do_adhoc_statistics(hass, start=hour + timedelta(minutes=minute))
    await async_wait_recording_done(hass)

    states = await hass.async_add_executor_job(
        get_significant_states,
        hass,
        initial_period,
        dt_util.utcnow(),
        [energy_id],
    )
    midpoint = hour + timedelta(hours=1, microseconds=-1)
    midpoint_values = [
        float(state.state)
        for state in states[energy_id]
        if state.last_updated == midpoint
    ]
    assert all(state.state != STATE_UNAVAILABLE for state in states[energy_id])
    assert midpoint_values == pytest.approx([delta / 2])

    short_rows = await hass.async_add_executor_job(
        statistics_during_period,
        hass,
        hour,
        None,
        {energy_id},
        "5minute",
        None,
        {"state", "sum"},
    )
    expected_starts = [*range(10, 65, 5), 115]
    assert [
        (row["start"] - hour.timestamp()) / 60 for row in short_rows[energy_id]
    ] == expected_starts
    expected_values = [delta * minutes / 100 for minutes in range(5, 60, 5)] + [delta]
    for field in ("state", "sum"):
        assert [row[field] for row in short_rows[energy_id]] == pytest.approx(
            expected_values
        )

    hourly = await hass.async_add_executor_job(
        statistics_during_period,
        hass,
        hour,
        None,
        {energy_id},
        "hour",
        None,
        {"change"},
    )
    assert [row["change"] for row in hourly[energy_id]] == pytest.approx(
        [delta / 2] * 2
    )


async def create_sum_group_with_meter(hass: HomeAssistant) -> ElectricGroupsEntry:
    """Create the Office group with a single energy meter starting at 100 kWh."""
    set_energy(hass, "sensor.meter_energy", 100)
    entry = await create_integration(hass)
    result = await submit_group(
        hass,
        entry,
        GROUP_SUM,
        {CONF_NAME: "Office", CONF_ENERGY_ENTITIES: ["sensor.meter_energy"]},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    return entry


@pytest.mark.parametrize("enable_missing_statistics", [True])
async def test_energy_gap_waits_for_recorder_startup(
    async_setup_recorder_instance: RecorderInstanceGenerator,
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Start Home Assistant with a closed gap and backfill after Recorder catch-up."""
    hass.set_state(CoreState.starting)
    recorder_mock = await async_setup_recorder_instance(hass)
    hour = dt_util.utcnow().replace(minute=0, second=0, microsecond=0) + timedelta(
        hours=1
    )
    initial_period = hour - timedelta(minutes=5)
    freezer.move_to(initial_period + timedelta(minutes=1))
    await create_sum_group_with_meter(hass)
    energy_id = "sensor.office_energy"
    freezer.move_to(hour + timedelta(seconds=1))
    do_adhoc_statistics(hass, start=initial_period)
    freezer.move_to(hour + timedelta(minutes=10))
    set_energy(hass, "sensor.meter_energy", STATE_UNAVAILABLE)
    assert_unavailable(hass, energy_id)
    freezer.move_to(hour + timedelta(minutes=110))
    set_energy(hass, "sensor.meter_energy", 110)
    set_energy(hass, "sensor.meter_energy", 110)
    assert_value(hass, energy_id, 10)

    def fill_after_catchup(recorder: Recorder, entity_id: str, gap: EnergyGap) -> None:
        """Verify Recorder created the hour's statistics before backfilling it."""
        hourly = statistics_during_period(
            hass, hour, hour + timedelta(hours=1), {entity_id}, "hour", None, {"sum"}
        )
        assert hourly[entity_id][0]["sum"] == pytest.approx(0)
        interpolation.fill_energy_gap(recorder, entity_id, gap)

    assert not recorder_mock.async_recorder_ready.is_set()
    with patch.object(sensor, "fill_energy_gap", side_effect=fill_after_catchup):
        async with timeout(10):
            await hass.async_block_till_done()
            await hass.async_start()
            await hass.async_block_till_done(wait_background_tasks=True)
    hourly = await hass.async_add_executor_job(
        statistics_during_period,
        hass,
        hour,
        hour + timedelta(hours=1),
        {energy_id},
        "hour",
        None,
        {"sum"},
    )
    assert [row["sum"] for row in hourly[energy_id]] == pytest.approx([5])


async def test_energy_gap_uses_recovery_recorded_before_crash(
    recorder_mock: Recorder, hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """Recover the original measured endpoint from Recorder after a lost save."""
    hour = dt_util.utcnow().replace(minute=0, second=0, microsecond=0) + timedelta(
        hours=1
    )
    freezer.move_to(hour - timedelta(minutes=4))
    await hass.async_start()
    entry = await create_sum_group_with_meter(hass)
    energy_id = "sensor.office_energy"
    freezer.move_to(hour + timedelta(seconds=1))
    do_adhoc_statistics(hass, start=hour - timedelta(minutes=5))
    await async_wait_recording_done(hass)

    freezer.move_to(hour + timedelta(minutes=10))
    set_energy(hass, "sensor.meter_energy", STATE_UNAVAILABLE)
    assert_unavailable(hass, energy_id)
    saved = entry.runtime_data.states.copy()
    freezer.move_to(hour + timedelta(minutes=61))
    do_adhoc_statistics(hass, start=hour + timedelta(minutes=55))
    await async_wait_recording_done(hass)

    recovery = hour + timedelta(minutes=90)
    freezer.move_to(recovery)
    with patch.object(sensor, "fill_energy_gap", side_effect=SQLAlchemyError):
        set_energy(hass, "sensor.meter_energy", 110)
        set_energy(hass, "sensor.meter_energy", 110)
        assert_value(hass, energy_id, 10)
        await hass.async_block_till_done(wait_background_tasks=True)

    # Simulate the checkpoint surviving only up to the start of the outage.
    entry.runtime_data.states.update(saved)
    freezer.move_to(hour + timedelta(minutes=110))
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    set_energy(hass, "sensor.meter_energy", 112)
    assert_value(hass, energy_id, 12)
    await hass.async_block_till_done(wait_background_tasks=True)

    states = await hass.async_add_executor_job(
        get_significant_states, hass, hour, recovery + timedelta(seconds=1), [energy_id]
    )
    assert all(state.state != STATE_UNAVAILABLE for state in states[energy_id])
    assert float(states[energy_id][-1].state) == pytest.approx(10)
    hourly = await hass.async_add_executor_job(
        statistics_during_period,
        hass,
        hour,
        hour + timedelta(hours=1),
        {energy_id},
        "hour",
        None,
        {"sum"},
    )
    assert [row["sum"] for row in hourly[energy_id]] == pytest.approx([6.25])


async def test_energy_gap_fills_hours_after_raw_history_is_purged(
    recorder_mock: Recorder, hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """Persist hourly values for an expired gap even without recovery history."""
    recorder_mock.keep_days = 1
    hour = dt_util.utcnow().replace(minute=0, second=0, microsecond=0) + timedelta(
        hours=1
    )
    freezer.move_to(hour - timedelta(minutes=4))
    await hass.async_start()
    entry = await create_sum_group_with_meter(hass)
    energy_id = "sensor.office_energy"
    freezer.move_to(hour + timedelta(seconds=1))
    do_adhoc_statistics(hass, start=hour - timedelta(minutes=5))
    await async_wait_recording_done(hass)

    freezer.move_to(hour + timedelta(minutes=10))
    set_energy(hass, "sensor.meter_energy", STATE_UNAVAILABLE)
    assert_unavailable(hass, energy_id)
    freezer.move_to(hour + timedelta(minutes=110))
    with patch.object(sensor, "fill_energy_gap", side_effect=SQLAlchemyError):
        set_energy(hass, "sensor.meter_energy", 110)
        set_energy(hass, "sensor.meter_energy", 110)
        assert_value(hass, energy_id, 10)
        await hass.async_block_till_done(wait_background_tasks=True)
    group_id = next(iter(entry.subentries))
    assert entry.runtime_data.states[group_id]["pending_gaps"]

    freezer.move_to(hour + timedelta(days=2))
    await hass.services.async_call("recorder", "purge", {}, blocking=True)
    await async_wait_purge_done(hass)
    history = partial(get_significant_states, include_start_time_state=False)
    assert not await hass.async_add_executor_job(
        history, hass, hour, hour + timedelta(hours=2), [energy_id]
    )
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)

    assert not entry.runtime_data.states[group_id]["pending_gaps"]
    hourly = await hass.async_add_executor_job(
        statistics_during_period,
        hass,
        hour,
        hour + timedelta(hours=1),
        {energy_id},
        "hour",
        None,
        {"sum"},
    )
    assert [row["sum"] for row in hourly[energy_id]] == pytest.approx([5])
    assert not await hass.async_add_executor_job(
        history, hass, hour, hour + timedelta(hours=2), [energy_id]
    )


async def test_history_panel_backfills_preexisting_energy_gaps(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    hass_admin_user: MockUser,
    hass_ws_client: WebSocketGenerator,
) -> None:
    """Reopen History for a closed outage recorded before tracking was enabled."""
    hour = dt_util.utcnow().replace(minute=0, second=0, microsecond=0) + timedelta(
        hours=1
    )
    initial_period = hour - timedelta(minutes=5)
    freezer.move_to(initial_period + timedelta(minutes=1))
    await hass.async_start()
    assert await async_setup_component(hass, "history", {})
    energy_id = "sensor.office_energy"
    recovery = hour + timedelta(minutes=110)

    with patch.object(sensor.GroupEnergySensor, "_async_start_gap_fill"):
        entry = await create_sum_group_with_meter(hass)
        freezer.move_to(hour + timedelta(seconds=1))
        do_adhoc_statistics(hass, start=initial_period)
        await async_wait_recording_done(hass)
        freezer.move_to(hour + timedelta(minutes=10))
        set_energy(hass, "sensor.meter_energy", STATE_UNAVAILABLE)
        freezer.move_to(hour + timedelta(minutes=61))
        do_adhoc_statistics(hass, start=hour + timedelta(minutes=55))
        await async_wait_recording_done(hass)
        freezer.move_to(recovery)
        set_energy(hass, "sensor.meter_energy", 110)
        set_energy(hass, "sensor.meter_energy", 110)
        assert_value(hass, energy_id, 10)
        freezer.move_to(hour + timedelta(minutes=116))
        set_energy(hass, "sensor.meter_energy", STATE_UNAVAILABLE)
        await async_wait_recording_done(hass)

    state = next(iter(entry.runtime_data.states.values()))
    state.pop("outage")
    state.pop("pending_gaps")
    freezer.move_to(hour + timedelta(minutes=121))
    (refresh_token,) = hass_admin_user.refresh_tokens.values()

    async def read_history(end: datetime) -> list[dict]:
        """Request the same compressed state history as the History panel."""
        token = hass.auth.async_create_access_token(refresh_token)
        async with await hass_ws_client(access_token=token) as client:
            await client.send_json_auto_id(
                {
                    "type": "history/stream",
                    "entity_ids": [energy_id],
                    "start_time": initial_period.isoformat(),
                    "end_time": end.isoformat(),
                    "minimal_response": True,
                    "no_attributes": True,
                }
            )
            assert (await client.receive_json())["success"]
            response = await client.receive_json()
        return response["event"]["states"][energy_id]

    view_end = hour + timedelta(hours=2)
    before = await read_history(view_end)
    states_before = [row[COMPRESSED_STATE_STATE] for row in before]
    assert states_before.count(STATE_UNAVAILABLE) == 2
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)

    after = await read_history(view_end)
    assert after[-1][COMPRESSED_STATE_STATE] == STATE_UNAVAILABLE
    assert_unavailable(hass, energy_id)

    freezer.move_to(hour + timedelta(minutes=125))
    set_energy(hass, "sensor.meter_energy", 112)
    set_energy(hass, "sensor.meter_energy", 112)
    await hass.async_block_till_done(wait_background_tasks=True)
    freezer.move_to(hour + timedelta(minutes=126))
    resumed = await read_history(dt_util.utcnow())
    assert all(row[COMPRESSED_STATE_STATE] != STATE_UNAVAILABLE for row in resumed)
    assert float(resumed[-1][COMPRESSED_STATE_STATE]) == pytest.approx(12)
    closed_outage = [
        row
        for row in after
        if row[COMPRESSED_STATE_LAST_UPDATED] <= recovery.timestamp()
    ]
    values = [float(row[COMPRESSED_STATE_STATE]) for row in closed_outage]
    assert {0, 0.5, 5, 10} <= set(values)
    assert values == sorted(values)

    hourly = await hass.async_add_executor_job(
        statistics_during_period,
        hass,
        hour,
        hour + timedelta(hours=1),
        {energy_id},
        "hour",
        None,
        {"change"},
    )
    assert [row["change"] for row in hourly[energy_id]] == pytest.approx([5])
