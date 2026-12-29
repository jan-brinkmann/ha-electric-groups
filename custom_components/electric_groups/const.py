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
ISSUE_PENDING_ENERGY_REPORTS = "pending_energy_reports"

CONF_DEVICES = "devices"
CONF_ENERGY_ENTITIES = "energy_entities"
CONF_POWER_ENTITIES = "power_entities"
CONF_CONFIGURE_DEVICE_DETECTION = "configure_device_detection"
CONF_CONFIGURE_MEMBERSHIP = "configure_membership"
CONF_MEMBER_WINDOWS = "member_windows"
CONF_ON_OFF_ENTITIES = "on_off_entities"
CONF_POWER_THRESHOLDS = "power_thresholds"
CONF_BASE_DEVICE = "base_device"
CONF_BASE_SOURCES = "base_sources"
CONF_SHOW_ON_BASE_DEVICE = "show_on_base_device"
CONF_IMPORT_HISTORY = "import_history"
CONF_REBUILD_HISTORY = "rebuild_history"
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

BASE_DISPLAY_KEYS = {kind: f"base_{kind}" for kind in MEASUREMENTS}
