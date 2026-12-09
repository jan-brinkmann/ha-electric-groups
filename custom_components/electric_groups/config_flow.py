"""Configure one Electric Groups integration and its group subentries."""

from collections.abc import Mapping
from math import isfinite
from typing import Any, ClassVar
from uuid import uuid4

import probatio as prob
from homeassistant.components.recorder import DOMAIN as RECORDER_DOMAIN
from homeassistant.components.recorder import is_entity_recorded
from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.config_entries import (
    SOURCE_RECONFIGURE,
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentry,
    ConfigSubentryFlow,
    OptionsFlow,
    SubentryFlowResult,
)
from homeassistant.const import CONF_NAME, UnitOfPower
from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.selector import (
    BooleanSelector,
    DeviceSelector,
    EntitySelector,
    NumberSelector,
    ObjectSelector,
    TextSelector,
    TextSelectorConfig,
)

from .const import (
    CONF_BASE_DEVICE,
    CONF_CONFIGURE_POWER_THRESHOLDS,
    CONF_DEVICES,
    CONF_HISTORY_REBUILD_ID,
    CONF_IMPORT_HISTORY,
    CONF_NAME_PREFIXES,
    CONF_POWER_THRESHOLDS,
    CONF_REBUILD_HISTORY,
    CONF_REQUIRE_ALL_SOURCES_DEFAULT,
    CONF_SOURCES,
    DOMAIN,
    ENTITY_FIELDS,
    GROUP_DIFFERENCE,
    GROUP_SUM,
    MEASUREMENTS,
    NAME,
)
from .name_prefixes import async_load_default_name_prefixes, parse_name_prefixes
from .sources import (
    CONTROL_DOMAINS,
    PowerThreshold,
    SourceWeights,
    device_controls,
    device_sources,
    entity_reference,
    member_device_ids,
    member_power_entities,
    source_class,
)

SENSOR_FILTERS = [
    {"domain": "sensor", "device_class": device_class} for device_class in MEASUREMENTS
]
POWER_FILTER = {"domain": "sensor", "device_class": SensorDeviceClass.POWER}
_CONF_CONFIRM_REBUILD = "confirm_rebuild"


class ElectricGroupsConfigFlow(ConfigFlow, domain=DOMAIN):
    """Create the integration entry that owns all virtual devices."""

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry: ConfigEntry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        """Expose a creation button for each group type."""
        return {GROUP_SUM: SumGroupFlow, GROUP_DIFFERENCE: DifferenceGroupFlow}

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Open the shared members overview settings."""
        return ElectricGroupsOptionsFlow()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm setup of the integration."""
        if user_input is not None:
            return self.async_create_entry(title=NAME, data={})
        return self.async_show_form(step_id="user")


class ElectricGroupsOptionsFlow(OptionsFlow):
    """Configure the name prefixes available to every group."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Edit and save the shared list, accepting lines or comma-separated values."""
        options = self.config_entry.options
        if user_input is not None:
            prefixes = parse_name_prefixes(user_input.get(CONF_NAME_PREFIXES, ""))
            return self.async_create_entry(
                title="",
                data={**options, CONF_NAME_PREFIXES: prefixes},
            )

        prefixes = options.get(CONF_NAME_PREFIXES)
        if prefixes is None:
            prefixes = await async_load_default_name_prefixes(self.hass)
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                prob.Schema(
                    {
                        prob.Optional(CONF_NAME_PREFIXES): TextSelector(
                            TextSelectorConfig(multiline=True)
                        )
                    }
                ),
                {CONF_NAME_PREFIXES: "\n".join(prefixes)},
            ),
        )


class GroupFlow(ConfigSubentryFlow):
    """Select devices, meter sources, and optional per-device power thresholds."""

    group_type: ClassVar[str]
    _threshold_draft: dict[str, Any]
    _threshold_rebuild_from: Mapping[str, Any] | None
    _rebuild_data: dict[str, Any]
    _rebuild_previous_data: Mapping[str, Any]

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Create a group that requires all sources and can import history once."""
        return self._async_form("user", user_input)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Edit a group's selections, thresholds, or recorded energy history."""
        return self._async_form(
            "reconfigure", user_input, self._get_reconfigure_subentry()
        )

    async def async_step_power_thresholds(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Validate the thresholds and advance to any requested rebuild confirmation."""
        data = self._threshold_draft.copy()
        subentry = (
            self._get_reconfigure_subentry()
            if self.source == SOURCE_RECONFIGURE
            else None
        )
        rebuild = self._threshold_rebuild_from is not None
        if rebuild and (
            subentry is None or subentry.data is not self._threshold_rebuild_from
        ):
            return self.async_abort(reason="rebuild_group_changed")
        errors = self._async_validate_selections(data, subentry, rebuild=rebuild)
        power_entities = member_power_entities(
            self.hass, data, is_difference=self.group_type == GROUP_DIFFERENCE
        )
        if not power_entities and not errors:
            errors[CONF_CONFIGURE_POWER_THRESHOLDS] = "no_threshold_sources"
        if errors:
            return self.async_show_form(
                step_id="user" if subentry is None else SOURCE_RECONFIGURE,
                data_schema=self._async_schema(
                    data
                    | {
                        CONF_CONFIGURE_POWER_THRESHOLDS: True,
                        CONF_REBUILD_HISTORY: rebuild,
                    },
                    subentry is None,
                ),
                errors=errors,
            )

        if user_input is None:
            choices = list(data[CONF_POWER_THRESHOLDS].values())
        else:
            choices = user_input.get(CONF_POWER_THRESHOLDS, [])
            data[CONF_POWER_THRESHOLDS] = self._async_power_thresholds(
                power_entities, choices, errors
            )
            if not self._async_has_usable_members(data):
                errors.setdefault("base", "select_members")
            if not errors:
                return self._async_save_group(data, subentry, rebuild=rebuild)
        return self._async_threshold_form(power_entities, choices, errors)

    async def async_step_confirm_rebuild(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Save the new selections and queue a rebuild after explicit consent."""
        if user_input is not None and user_input[_CONF_CONFIRM_REBUILD]:
            subentry = self._get_reconfigure_subentry()
            if subentry.data is not self._rebuild_previous_data:
                return self.async_abort(reason="rebuild_group_changed")
            if self._async_has_cycle(subentry, self._rebuild_data[CONF_SOURCES]):
                return self._async_show_rebuild_confirmation({"base": "cyclic_group"})
            data = self._rebuild_data | {CONF_HISTORY_REBUILD_ID: uuid4().hex}
            return self.async_update_and_abort(
                self._get_entry(),
                subentry,
                title=data[CONF_NAME],
                data=data,
                reason="history_rebuild_scheduled",
            )
        return self._async_show_rebuild_confirmation(
            {"base": "confirm_history_rebuild"} if user_input is not None else {}
        )

    @callback
    def _async_show_rebuild_confirmation(
        self, errors: dict[str, str]
    ) -> SubentryFlowResult:
        """Warn about deleted data and require a separate confirmation."""
        return self.async_show_form(
            step_id="confirm_rebuild",
            data_schema=prob.Schema(
                {prob.Required(_CONF_CONFIRM_REBUILD, default=False): BooleanSelector()}
            ),
            errors=errors,
            description_placeholders={"group": self._rebuild_data[CONF_NAME]},
        )

    @callback
    def _async_form(
        self,
        step: str,
        user_input: dict[str, Any] | None,
        subentry: ConfigSubentry | None = None,
    ) -> SubentryFlowResult:
        """Validate selections before opening any requested follow-up steps."""
        errors: dict[str, str] = {}
        previous = subentry.data if subentry is not None else {}
        if user_input is not None:
            data = self._async_normalize_selection(user_input)
            data[CONF_NAME] = user_input[CONF_NAME].strip()
            data[CONF_IMPORT_HISTORY] = (
                user_input.get(CONF_IMPORT_HISTORY, False)
                if subentry is None
                else previous.get(CONF_IMPORT_HISTORY, False)
            )
            rebuild = subentry is not None and user_input.get(
                CONF_REBUILD_HISTORY, False
            )
            errors = self._async_validate_selections(data, subentry, rebuild=rebuild)
            data[CONF_POWER_THRESHOLDS] = {}
            saved_thresholds = previous.get(CONF_POWER_THRESHOLDS, {})
            configure_thresholds = user_input.get(
                CONF_CONFIGURE_POWER_THRESHOLDS, False
            )
            if not errors and (configure_thresholds or saved_thresholds):
                power_entities = member_power_entities(
                    self.hass, data, is_difference=self.group_type == GROUP_DIFFERENCE
                )
                data[CONF_POWER_THRESHOLDS] = self._async_retain_thresholds(
                    saved_thresholds, power_entities
                )
                if configure_thresholds:
                    if power_entities:
                        self._threshold_draft = data
                        self._threshold_rebuild_from = previous if rebuild else None
                        return self._async_threshold_form(
                            power_entities,
                            list(data[CONF_POWER_THRESHOLDS].values()),
                            errors,
                        )
                    errors[CONF_CONFIGURE_POWER_THRESHOLDS] = "no_threshold_sources"
            if not self._async_has_usable_members(data):
                errors.setdefault("base", "select_members")
            if not errors:
                return self._async_save_group(data, subentry, rebuild=rebuild)

        return self.async_show_form(
            step_id=step,
            data_schema=self._async_schema(
                user_input if user_input is not None else previous, subentry is None
            ),
            errors=errors,
        )

    @callback
    def _async_schema(self, existing: Mapping[str, Any], creating: bool) -> prob.Schema:
        """Render current member pickers and the history and threshold options."""
        registry = er.async_get(self.hass)
        suggested = dict(existing)
        for key in ENTITY_FIELDS:
            if key in suggested:
                suggested[key] = [
                    resolved
                    for ref in suggested[key]
                    if (resolved := er.async_resolve_entity_id(registry, ref))
                    is not None
                ]
        schema = {prob.Required(CONF_NAME): TextSelector()}
        if self.group_type == GROUP_DIFFERENCE:
            schema[prob.Required(CONF_BASE_DEVICE)] = DeviceSelector(
                {
                    "entity": {
                        "domain": "sensor",
                        "device_class": SensorDeviceClass.ENERGY,
                    }
                }
            )
        schema[prob.Optional(CONF_DEVICES)] = DeviceSelector(
            {
                "entity": [*SENSOR_FILTERS, {"domain": list(CONTROL_DOMAINS)}],
                "multiple": True,
            }
        )
        for key, device_class in ENTITY_FIELDS.items():
            schema[prob.Optional(key)] = EntitySelector(
                {
                    "filter": {"domain": "sensor", "device_class": device_class},
                    "multiple": True,
                }
            )
        history_field = CONF_IMPORT_HISTORY if creating else CONF_REBUILD_HISTORY
        schema[prob.Optional(history_field, default=False)] = BooleanSelector()
        schema[prob.Optional(CONF_CONFIGURE_POWER_THRESHOLDS, default=False)] = (
            BooleanSelector()
        )
        return self.add_suggested_values_to_schema(
            prob.Schema(schema),
            {key: value for key, value in suggested.items() if value is not None},
        )

    @callback
    def _async_threshold_form(
        self,
        power_entities: set[str],
        choices: list[PowerThreshold],
        errors: dict[str, str],
    ) -> SubentryFlowResult:
        """Show threshold controls with a picker limited to selected member entities."""
        registry = er.async_get(self.hass)
        suggestions = [
            {**choice, "entity_id": entity.entity_id}
            for choice in choices
            if (entity := registry.async_get(choice["entity_id"])) is not None
            and entity.entity_id in power_entities
        ]
        selector = ObjectSelector(
            {
                "multiple": True,
                "translation_key": CONF_POWER_THRESHOLDS,
                "label_field": "entity_id",
                "description_field": "watts",
                "fields": {
                    "entity_id": {
                        "required": True,
                        "selector": EntitySelector(
                            {
                                "filter": POWER_FILTER,
                                "include_entities": sorted(power_entities),
                            }
                        ),
                    },
                    "watts": {
                        "required": True,
                        "selector": NumberSelector(
                            {"step": "any", "unit_of_measurement": UnitOfPower.WATT}
                        ),
                    },
                },
            }
        )
        return self.async_show_form(
            step_id=CONF_POWER_THRESHOLDS,
            data_schema=self.add_suggested_values_to_schema(
                prob.Schema({prob.Optional(CONF_POWER_THRESHOLDS): selector}),
                {CONF_POWER_THRESHOLDS: suggestions},
            ),
            errors=errors,
            last_step=self._threshold_rebuild_from is None,
        )

    @callback
    def _async_retain_thresholds(
        self, thresholds: Mapping[str, PowerThreshold], power_entities: set[str]
    ) -> dict[str, PowerThreshold]:
        """Keep the saved thresholds for still-selected power sources."""
        registry = er.async_get(self.hass)
        retained: dict[str, PowerThreshold] = {}
        for saved_device_id, threshold in thresholds.items():
            entity = registry.async_get(threshold["entity_id"])
            if (
                entity is None
                or (device_id := entity.device_id) is None
                or entity.entity_id not in power_entities
            ):
                continue
            if device_id == saved_device_id or device_id not in retained:
                retained[device_id] = threshold
        return retained

    @callback
    def _async_validate_selections(
        self, data: dict[str, Any], subentry: ConfigSubentry | None, *, rebuild: bool
    ) -> dict[str, str]:
        """Resolve the current sources and check naming, history, and cycles."""
        errors: dict[str, str] = {}
        if not data[CONF_NAME]:
            errors[CONF_NAME] = "empty_name"
        sources = self._async_build_sources(data, errors)
        data[CONF_SOURCES] = sources
        if rebuild or (subentry is None and data[CONF_IMPORT_HISTORY]):
            field = CONF_REBUILD_HISTORY if rebuild else CONF_IMPORT_HISTORY
            if not sources[SensorDeviceClass.ENERGY]:
                errors[field] = "history_requires_energy"
            elif RECORDER_DOMAIN not in self.hass.config.components:
                errors[field] = "history_requires_recorder"
            elif subentry is not None and not self._async_can_record_energy(
                subentry.subentry_id
            ):
                errors[field] = "history_requires_recorded_sensor"
        if (
            not errors
            and subentry is not None
            and self._async_has_cycle(subentry, sources)
        ):
            errors["base"] = "cyclic_group"
        return errors

    @callback
    def _async_save_group(
        self, data: dict[str, Any], subentry: ConfigSubentry | None, *, rebuild: bool
    ) -> SubentryFlowResult:
        """Save the validated settings or ask for confirmation of a rebuild."""
        if subentry is None:
            data[CONF_REQUIRE_ALL_SOURCES_DEFAULT] = True
            return self.async_create_entry(title=data[CONF_NAME], data=data)
        previous = subentry.data
        data[CONF_REQUIRE_ALL_SOURCES_DEFAULT] = previous.get(
            CONF_REQUIRE_ALL_SOURCES_DEFAULT, False
        )
        if rebuild:
            self._rebuild_data = data
            self._rebuild_previous_data = previous
            return self._async_show_rebuild_confirmation({})
        if CONF_HISTORY_REBUILD_ID in previous and data[CONF_SOURCES] == previous.get(
            CONF_SOURCES
        ):
            data[CONF_HISTORY_REBUILD_ID] = previous[CONF_HISTORY_REBUILD_ID]
        return self.async_update_and_abort(
            self._get_entry(), subentry, title=data[CONF_NAME], data=data
        )

    @callback
    def _async_can_record_energy(self, group_id: str) -> bool:
        """Check Recorder filters and the enabled status of the group's sensor."""
        registry = er.async_get(self.hass)
        entity_id = registry.async_get_entity_id(
            "sensor", DOMAIN, f"{group_id}_{SensorDeviceClass.ENERGY}"
        )
        if entity_id is None:
            return True
        return not registry.entities[entity_id].disabled and is_entity_recorded(
            self.hass, entity_id
        )

    @callback
    def _async_normalize_selection(self, user_input: dict[str, Any]) -> dict[str, Any]:
        """Save entity selections by registry ID so they survive entity renames."""
        registry = er.async_get(self.hass)
        data = {CONF_DEVICES: list(dict.fromkeys(user_input.get(CONF_DEVICES, [])))}
        for key in ENTITY_FIELDS:
            data[key] = list(
                dict.fromkeys(
                    entity_reference(
                        registry, er.async_resolve_entity_id(registry, ref) or ref
                    )
                    for ref in user_input.get(key, [])
                )
            )
        if self.group_type == GROUP_DIFFERENCE:
            data[CONF_BASE_DEVICE] = user_input[CONF_BASE_DEVICE]
        return data

    @callback
    def _async_build_sources(
        self, data: dict[str, Any], errors: dict[str, str]
    ) -> dict[SensorDeviceClass, SourceWeights]:
        """Resolve group sources and require exactly one energy sensor at the base."""
        registry = er.async_get(self.hass)
        members = {device_class: set() for device_class in MEASUREMENTS}
        base = {device_class: set() for device_class in MEASUREMENTS}
        for device_id in data[CONF_DEVICES]:
            resolved = device_sources(self.hass, device_id)
            if not any(resolved.values()) and not device_controls(registry, device_id):
                errors[CONF_DEVICES] = "device_without_sensors"
            for device_class, refs in resolved.items():
                members[device_class].update(refs)
        for key, device_class in ENTITY_FIELDS.items():
            for ref in data[key]:
                entity_id = er.async_resolve_entity_id(registry, ref)
                if (
                    entity_id is None
                    or source_class(self.hass, entity_id) != device_class
                ):
                    errors[key] = "invalid_sensor"
                else:
                    members[device_class].add(ref)
        member_weight = 1
        if self.group_type == GROUP_DIFFERENCE:
            member_weight = -1
            base = device_sources(self.hass, data[CONF_BASE_DEVICE])
            if len(base[SensorDeviceClass.ENERGY]) != 1:
                errors[CONF_BASE_DEVICE] = "base_device_requires_one_energy_sensor"
            if not base[SensorDeviceClass.POWER]:
                members[SensorDeviceClass.POWER].clear()
            if any(members[kind] & base[kind] for kind in MEASUREMENTS):
                errors["base"] = "overlapping_base"

        return {
            kind: dict.fromkeys(sorted(base[kind]), 1)
            | dict.fromkeys(sorted(members[kind]), member_weight)
            for kind in MEASUREMENTS
        }

    @callback
    def _async_power_thresholds(
        self,
        power_entities: set[str],
        choices: list[PowerThreshold],
        errors: dict[str, str],
    ) -> dict[str, PowerThreshold]:
        """Validate membership and keep one finite threshold per selected device."""
        registry = er.async_get(self.hass)
        thresholds: dict[str, PowerThreshold] = {}
        for choice in choices:
            entity = registry.async_get(choice["entity_id"])
            watts = float(choice["watts"])
            if (
                entity is None
                or (device_id := entity.device_id) is None
                or entity.entity_id not in power_entities
            ):
                errors[CONF_POWER_THRESHOLDS] = "threshold_requires_member_power"
                break
            if device_id in thresholds:
                errors[CONF_POWER_THRESHOLDS] = "duplicate_power_threshold"
                break
            if not isfinite(watts):
                errors[CONF_POWER_THRESHOLDS] = "invalid_power_threshold"
                break
            thresholds[device_id] = {"entity_id": entity.id, "watts": watts}
        return thresholds

    @callback
    def _async_has_usable_members(self, data: Mapping[str, Any]) -> bool:
        """Require a member that contributes a group reading or an on state."""
        is_difference = self.group_type == GROUP_DIFFERENCE
        member_weight = -1 if is_difference else 1
        if data[CONF_POWER_THRESHOLDS] or any(
            member_weight in weights.values() for weights in data[CONF_SOURCES].values()
        ):
            return True
        registry = er.async_get(self.hass)
        return any(
            device_controls(registry, device_id)
            for device_id in member_device_ids(
                registry, data, is_difference=is_difference
            )
        )

    @callback
    def _async_has_cycle(
        self, subentry: ConfigSubentry, sources: dict[SensorDeviceClass, SourceWeights]
    ) -> bool:
        """Check each measurement's graph for a path back to the edited group."""
        registry = er.async_get(self.hass)
        subentries = self._get_entry().subentries
        for kind, weights in sources.items():
            remaining = list(weights)
            visited: set[str] = set()
            while remaining:
                ref = remaining.pop()
                entity_id = er.async_resolve_entity_id(registry, ref)
                entity = (
                    registry.async_get(entity_id) if entity_id is not None else None
                )
                if entity is None or entity.platform != DOMAIN:
                    continue
                group_id = entity.config_subentry_id
                if group_id == subentry.subentry_id:
                    return True
                if (
                    group_id is not None
                    and group_id in subentries
                    and group_id not in visited
                ):
                    visited.add(group_id)
                    remaining.extend(subentries[group_id].data[CONF_SOURCES][kind])
        return False


class SumGroupFlow(GroupFlow):
    """Configure a group that adds its inputs."""

    group_type = GROUP_SUM


class DifferenceGroupFlow(GroupFlow):
    """Configure a group that subtracts members from a base."""

    group_type = GROUP_DIFFERENCE
