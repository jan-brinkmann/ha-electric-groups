"""Constants shared by the Electric Groups integration."""

from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.const import UnitOfEnergy, UnitOfPower
from homeassistant.util.unit_conversion import EnergyConverter, PowerConverter

DOMAIN = "electric_groups"
NAME = "Electric Groups"
MEMBERS_PANEL_PATH = "electric-groups-members"
ACTIVE_DEVICES = "active_devices"
ATTR_ACTIVE_DEVICE_COUNTS = "active_device_counts"
ATTR_DEVICE_DETECTION_ISSUES = "device_detection_issues"
DEVIATION = "deviation"
ATTR_HISTORY_REBUILD_ID = f"{DOMAIN}_history_rebuild_id"

GROUP_SUM = "sum"
GROUP_DIFFERENCE = "difference"
CONTINUATION = "continuation"
LEGACY_CONTINUATIONS = {
    "energy_continuation": SensorDeviceClass.ENERGY,
    "power_continuation": SensorDeviceClass.POWER,
}
CONTINUATIONS = {CONTINUATION, *LEGACY_CONTINUATIONS}
ISSUE_PENDING_ENERGY_REPORTS = "pending_energy_reports"

CONF_DEVICES = "devices"
CONF_ENERGY_ENTITIES = "energy_entities"
CONF_POWER_ENTITIES = "power_entities"
CONF_CONFIGURE_DEVICE_DETECTION = "configure_device_detection"
CONF_ON_OFF_ENTITIES = "on_off_entities"
CONF_POWER_THRESHOLDS = "power_thresholds"
CONF_BASE_DEVICE = "base_device"
CONF_IMPORT_HISTORY = "import_history"
CONF_PREVIOUS_STATISTIC = "previous_statistic"
CONF_PREVIOUS_STATISTICS = "previous_statistics"
CONF_METER_HISTORY = "meter_history"
CONF_CHANGED_METERS = "changed_meters"
CONF_PREVIOUS_DEVICE = "previous_device"
CONF_CURRENT_DEVICE = "current_device"
CONF_PREVIOUS_ENERGY_STATISTIC = "previous_energy_statistic"
CONF_PREVIOUS_POWER_STATISTIC = "previous_power_statistic"
CONF_CURRENT_ENERGY_METER = "current_energy_meter"
CONF_CURRENT_POWER_METER = "current_power_meter"
CONF_REBUILD_HISTORY = "rebuild_history"
CONF_REBUILD_ENERGY_SOURCES = "rebuild_energy_sources"
CONF_HISTORY_REBUILD_ID = "history_rebuild_id"
CONF_REBUILD_CONFIG_REVISION = "rebuild_config_revision"
CONF_NAME_PREFIXES = "name_prefixes"
CONF_REQUIRE_ALL_ON = "require_all_on"
CONF_REQUIRE_ALL_SOURCES_DEFAULT = "require_all_sources_default"
CONF_SOURCES = "sources"

ENTITY_FIELDS = {
    CONF_ENERGY_ENTITIES: SensorDeviceClass.ENERGY,
    CONF_POWER_ENTITIES: SensorDeviceClass.POWER,
}

MEASUREMENTS = {
    SensorDeviceClass.ENERGY: (EnergyConverter, UnitOfEnergy.KILO_WATT_HOUR),
    SensorDeviceClass.POWER: (PowerConverter, UnitOfPower.WATT),
}
