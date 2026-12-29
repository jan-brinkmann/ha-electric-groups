"""Configure one Electric Groups integration and its group subentries."""

from abc import abstractmethod
from asyncio import shield
from collections import Counter
from collections.abc import Mapping
from functools import partial
from math import isfinite
from typing import Any, ClassVar, TypedDict
from uuid import uuid4

import probatio as prob
from homeassistant.components.recorder import DOMAIN as RECORDER_DOMAIN
from homeassistant.components.recorder import get_instance, is_entity_recorded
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
from homeassistant.core import callback, split_entity_id
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.selector import (
    BooleanSelector,
    DeviceSelector,
    EntitySelector,
    NumberSelector,
    ObjectSelector,
    SelectOptionDict,
    SelectSelector,
    StatisticSelector,
    TextSelector,
    TextSelectorConfig,
)
from homeassistant.helpers.typing import UNDEFINED
from sqlalchemy.exc import SQLAlchemyError

from .const import (
    CONF_BASE_DEVICE,
    CONF_CHANGED_METERS,
    CONF_CONFIGURE_DEVICE_DETECTION,
    CONF_CURRENT_DEVICE,
    CONF_CURRENT_ENERGY_METER,
    CONF_CURRENT_POWER_METER,
    CONF_DEVICES,
    CONF_HISTORY_REBUILD_ID,
    CONF_IMPORT_HISTORY,
    CONF_METER_HISTORY,
    CONF_NAME_PREFIXES,
    CONF_ON_OFF_ENTITIES,
    CONF_POWER_THRESHOLDS,
    CONF_PREVIOUS_DEVICE,
    CONF_PREVIOUS_ENERGY_STATISTIC,
    CONF_PREVIOUS_POWER_STATISTIC,
    CONF_PREVIOUS_STATISTICS,
    CONF_REBUILD_CONFIG_REVISION,
    CONF_REBUILD_ENERGY_SOURCES,
    CONF_REBUILD_HISTORY,
    CONF_REQUIRE_ALL_ON,
    CONF_REQUIRE_ALL_SOURCES_DEFAULT,
    CONF_SOURCES,
    CONTINUATION,
    DOMAIN,
    ENTITY_FIELDS,
    GROUP_DIFFERENCE,
    GROUP_SUM,
    LEGACY_CONTINUATIONS,
    MEASUREMENTS,
    NAME,
)
from .history_rebuild import (
    async_rebuild_lock,
    async_save_rebuild_configs,
    rebuild_store,
)
from .name_prefixes import async_load_default_name_prefixes, parse_name_prefixes
from .sources import (
    CONTROL_DOMAINS,
    ON_OFF_DOMAINS,
    PowerThreshold,
    SourceWeights,
    continuation_meters,
    device_controls,
    device_sources,
    entity_reference,
    member_device_ids,
    member_power_entities,
    meter_snapshot,
    source_class,
)
from .statistics import async_recorder_job, has_recorded_history

SENSOR_FILTERS = [
    {"domain": "sensor", "device_class": device_class} for device_class in MEASUREMENTS
]
POWER_FILTER = {"domain": "sensor", "device_class": SensorDeviceClass.POWER}
_CONF_CONFIRM_REBUILD = "confirm_rebuild"
_STEP_DEVICE_DETECTION = "device_detection"


class _OnOffSelection(TypedDict):
    """Associate Home Assistant state entities with one group member."""

    device_id: str
    entities: list[str]


class ElectricGroupsConfigFlow(ConfigFlow, domain=DOMAIN):
    """Create the integration entry that owns groups and meter continuations."""

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry: ConfigEntry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        """Offer one continuation flow and keep existing single meters editable."""
        flows: dict[str, type[ConfigSubentryFlow]] = {
            GROUP_SUM: SumGroupFlow,
            GROUP_DIFFERENCE: DifferenceGroupFlow,
            CONTINUATION: ContinuationFlow,
        }
        for kind in LEGACY_CONTINUATIONS:
            if config_entry.get_subentries_of_type(kind):
                flows[kind] = LegacyContinuationFlow
        return flows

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


class MeterFlow(ConfigSubentryFlow):
    """Share dependency checks and durable history requests across meter types."""

    group_type: ClassVar[str]
    _rebuild_data: dict[str, Any]
    _rebuild_previous_data: Mapping[str, Any]

    async def _async_update_group(
        self,
        subentry: ConfigSubentry,
        previous: Mapping[str, Any],
        data: dict[str, Any],
        *,
        rebuild: bool,
    ) -> SubentryFlowResult:
        """Persist history requests before publishing the subentry update to Core."""
        entry = self._get_entry()
        group_id = subentry.subentry_id
        async with async_rebuild_lock(self.hass):
            if (
                entry.subentries.get(group_id) is not subentry
                or subentry.data is not previous
            ):
                return self.async_abort(reason="rebuild_group_changed")
            sources = data[CONF_SOURCES]
            if rebuild and (previous_meters := data.get(CONF_REBUILD_ENERGY_SOURCES)):
                # Check historical inputs too, including a continuation that
                # acquired a dependency on this group while the dialog was open.
                energy = SensorDeviceClass.ENERGY
                sources = sources | {
                    energy: sources[energy] | dict.fromkeys(previous_meters, 1)
                }
            if self._async_has_cycle(subentry, sources):
                return self._async_group_save_error(data, rebuild, "cyclic_group")

            try:
                configs = (
                    await rebuild_store(self.hass, entry.entry_id).async_load() or {}
                )
                latest = previous
                revision = previous.get(CONF_REBUILD_CONFIG_REVISION, 0)
                if (saved := configs.get(group_id)) is not None and (
                    saved[CONF_REBUILD_CONFIG_REVISION] > revision
                ):
                    latest = saved
                    revision = saved[CONF_REBUILD_CONFIG_REVISION]
                if (
                    not rebuild
                    and (rebuild_id := latest.get(CONF_HISTORY_REBUILD_ID)) is not None
                    and data[CONF_SOURCES] == latest.get(CONF_SOURCES)
                ):
                    data[CONF_HISTORY_REBUILD_ID] = rebuild_id
                if revision:
                    data[CONF_REBUILD_CONFIG_REVISION] = revision
                # Meter changes also carry a durable request, even without a
                # separate confirmation to replace the entire energy history.
                if (data.get(CONF_HISTORY_REBUILD_ID) or revision) and data != latest:
                    # Save later edits so recovery cannot restore a cancelled request.
                    data[CONF_REBUILD_CONFIG_REVISION] = revision + 1
                    await async_save_rebuild_configs(
                        self.hass, entry.entry_id, configs | {group_id: data}
                    )
            except HomeAssistantError:
                return self._async_group_save_error(
                    data, rebuild, "rebuild_config_not_saved"
                )

            if (
                self.hass.config_entries.async_get_entry(entry.entry_id) is not entry
                or entry.subentries.get(group_id) is not subentry
                or subentry.data is not previous
            ):
                return self.async_abort(reason="rebuild_group_changed")
            return self.async_update_and_abort(
                entry,
                subentry,
                title=data[CONF_NAME],
                data=data,
                reason="history_rebuild_scheduled" if rebuild else UNDEFINED,
            )

    async def async_step_confirm_rebuild(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Save the new selections and queue a rebuild after explicit consent."""
        if user_input is not None and user_input[_CONF_CONFIRM_REBUILD]:
            data = self._rebuild_data | {CONF_HISTORY_REBUILD_ID: uuid4().hex}
            return await shield(
                self.hass.async_create_task(
                    self._async_update_group(
                        self._get_reconfigure_subentry(),
                        self._rebuild_previous_data,
                        data,
                        rebuild=True,
                    ),
                    "save Electric Groups rebuild request",
                )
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

    @abstractmethod
    def _async_schema(self, existing: Mapping[str, Any], creating: bool) -> prob.Schema:
        """Build the form with the current selections."""

    @callback
    def _async_group_save_error(
        self, data: dict[str, Any], rebuild: bool, error: str
    ) -> SubentryFlowResult:
        """Return to the active step when a save can be retried."""
        if rebuild:
            return self._async_show_rebuild_confirmation({"base": error})
        return self.async_show_form(
            step_id=SOURCE_RECONFIGURE,
            data_schema=self._async_schema(data, creating=False),
            errors={"base": error},
        )

    @callback
    def _async_can_record(self, group_id: str, kind: SensorDeviceClass) -> bool:
        """Check Recorder filters and the enabled status of the output sensor."""
        registry = er.async_get(self.hass)
        entity_id = registry.async_get_entity_id("sensor", DOMAIN, f"{group_id}_{kind}")
        if entity_id is None:
            return True
        return not registry.entities[entity_id].disabled and is_entity_recorded(
            self.hass, entity_id
        )

    @callback
    def _async_has_cycle(
        self, subentry: ConfigSubentry, sources: dict[SensorDeviceClass, SourceWeights]
    ) -> bool:
        """Check each measurement's graph for a path back to the edited subentry."""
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


class GroupFlow(MeterFlow):
    """Configure members, meter sources, switching, and on/off detection."""

    _detection_draft: dict[str, Any]
    _detection_rebuild_from: Mapping[str, Any] | None

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Create a group with its initial settings and optional history import."""
        return await self._async_form("user", user_input)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Edit group selections, switch settings, detection, or energy history."""
        return await self._async_form(
            "reconfigure", user_input, self._get_reconfigure_subentry()
        )

    async def async_step_device_detection(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Validate per-device detection before saving or confirming a rebuild."""
        data = self._detection_draft.copy()
        subentry = (
            self._get_reconfigure_subentry()
            if self.source == SOURCE_RECONFIGURE
            else None
        )
        rebuild = self._detection_rebuild_from is not None
        if rebuild and (
            subentry is None or subentry.data is not self._detection_rebuild_from
        ):
            return self.async_abort(reason="rebuild_group_changed")
        errors = self._async_validate_selections(data, subentry, rebuild=rebuild)
        is_difference = self.group_type == GROUP_DIFFERENCE
        members = member_device_ids(self.hass, data, is_difference=is_difference)
        if not members and not errors:
            errors[CONF_CONFIGURE_DEVICE_DETECTION] = "no_detection_members"
        if errors:
            return self.async_show_form(
                step_id="user" if subentry is None else SOURCE_RECONFIGURE,
                data_schema=self._async_schema(
                    data
                    | {
                        CONF_CONFIGURE_DEVICE_DETECTION: True,
                        CONF_REBUILD_HISTORY: rebuild,
                    },
                    subentry is None,
                ),
                errors=errors,
            )

        power_entities = member_power_entities(
            self.hass, data, is_difference=is_difference
        )
        on_off_entities = self._async_on_off_entity_ids()
        if user_input is not None:
            data[CONF_POWER_THRESHOLDS] = self._async_power_thresholds(
                power_entities, user_input.get(CONF_POWER_THRESHOLDS, []), errors
            )
            data[CONF_ON_OFF_ENTITIES] = self._async_on_off_assignments(
                members,
                on_off_entities,
                user_input.get(CONF_ON_OFF_ENTITIES, []),
                errors,
            )
            if data[CONF_POWER_THRESHOLDS].keys() & data[CONF_ON_OFF_ENTITIES].keys():
                errors[CONF_ON_OFF_ENTITIES] = "conflicting_device_detection"
            if not self._async_has_usable_members(data):
                errors.setdefault("base", "select_members")
            if not errors:
                return await self._async_save_group(data, subentry, rebuild=rebuild)
        return self._async_detection_form(
            members, power_entities, on_off_entities, errors, user_input=user_input
        )

    async def _async_form(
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
            if self.group_type == GROUP_SUM:
                data[CONF_REQUIRE_ALL_ON] = user_input.get(
                    CONF_REQUIRE_ALL_ON, previous.get(CONF_REQUIRE_ALL_ON, False)
                )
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
            data[CONF_ON_OFF_ENTITIES] = {}
            configure_detection = user_input.get(CONF_CONFIGURE_DEVICE_DETECTION, False)
            if not errors:
                is_difference = self.group_type == GROUP_DIFFERENCE
                members = member_device_ids(
                    self.hass, data, is_difference=is_difference
                )
                saved_on_off = previous.get(CONF_ON_OFF_ENTITIES, {})
                data[CONF_ON_OFF_ENTITIES] = {
                    device_id: entities
                    for device_id, entities in saved_on_off.items()
                    if device_id in members and entities
                }
                saved_thresholds = previous.get(CONF_POWER_THRESHOLDS, {})
                if saved_thresholds or configure_detection:
                    power_entities = member_power_entities(
                        self.hass, data, is_difference=is_difference
                    )
                    retained = self._async_retain_thresholds(
                        saved_thresholds, power_entities
                    )
                    data[CONF_POWER_THRESHOLDS] = {
                        device_id: threshold
                        for device_id, threshold in retained.items()
                        if device_id not in data[CONF_ON_OFF_ENTITIES]
                    }
                    if configure_detection and members:
                        self._detection_draft = data
                        self._detection_rebuild_from = previous if rebuild else None
                        return self._async_detection_form(
                            members,
                            power_entities,
                            self._async_on_off_entity_ids(),
                            errors,
                        )
                    if configure_detection:
                        errors[CONF_CONFIGURE_DEVICE_DETECTION] = "no_detection_members"
            if not self._async_has_usable_members(data):
                errors.setdefault("base", "select_members")
            if not errors:
                return await self._async_save_group(data, subentry, rebuild=rebuild)

        return self.async_show_form(
            step_id=step,
            data_schema=self._async_schema(
                user_input if user_input is not None else previous, subentry is None
            ),
            errors=errors,
        )

    @callback
    def _async_schema(self, existing: Mapping[str, Any], creating: bool) -> prob.Schema:
        """Render the member, switch, history, and detection options."""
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
        if self.group_type == GROUP_SUM:
            schema[
                prob.Optional(
                    CONF_REQUIRE_ALL_ON,
                    default=existing.get(CONF_REQUIRE_ALL_ON, False),
                )
            ] = BooleanSelector()
        history_field = CONF_IMPORT_HISTORY if creating else CONF_REBUILD_HISTORY
        schema[prob.Optional(history_field, default=False)] = BooleanSelector()
        schema[prob.Optional(CONF_CONFIGURE_DEVICE_DETECTION, default=False)] = (
            BooleanSelector()
        )
        return self.add_suggested_values_to_schema(
            prob.Schema(schema),
            {key: value for key, value in suggested.items() if value is not None},
        )

    @callback
    def _async_member_options(self, members: set[str]) -> list[SelectOptionDict]:
        """Disambiguate matching device names by effective area and registry ID."""
        devices = dr.async_get(self.hass)
        areas = ar.async_get(self.hass)
        entries = [
            device
            for device_id in sorted(members)
            if (device := devices.async_get(device_id, include_composite_devices=False))
            is not None
        ]
        labels = {
            device.id: device.name_by_user or device.name or device.id
            for device in entries
        }
        name_counts = Counter(label.casefold() for label in labels.values())
        for device in entries:
            name = labels[device.id]
            if (
                name_counts[name.casefold()] > 1
                and (area_id := dr.async_get_effective_area_id(self.hass, device))
                is not None
                and (area := areas.async_get_area(area_id)) is not None
            ):
                labels[device.id] = f"{name} ({area.name})"

        label_counts = Counter(label.casefold() for label in labels.values())
        options: list[SelectOptionDict] = []
        for device_id, label in labels.items():
            if label_counts[label.casefold()] > 1:
                suffix = f" [{device_id}]"
                while label.casefold() in label_counts:
                    label += suffix
            options.append({"value": device_id, "label": label})
        return options

    @callback
    def _async_detection_form(
        self,
        members: set[str],
        power_entities: set[str],
        on_off_entities: set[str],
        errors: dict[str, str],
        *,
        user_input: dict[str, Any] | None = None,
    ) -> SubentryFlowResult:
        """Offer threshold sensors and on/off assignments for current members."""
        registry = er.async_get(self.hass)
        if user_input is None:
            draft = self._detection_draft
            user_input = {
                CONF_POWER_THRESHOLDS: list(draft[CONF_POWER_THRESHOLDS].values()),
                CONF_ON_OFF_ENTITIES: [
                    {"device_id": device_id, "entities": refs}
                    for device_id, refs in draft[CONF_ON_OFF_ENTITIES].items()
                ],
            }
        schema = {
            prob.Optional(CONF_ON_OFF_ENTITIES): ObjectSelector(
                {
                    "multiple": True,
                    "translation_key": CONF_ON_OFF_ENTITIES,
                    "label_field": "device_id",
                    "description_field": "entities",
                    "fields": {
                        "device_id": {
                            "required": True,
                            "selector": SelectSelector(
                                {
                                    "mode": "dropdown",
                                    "sort": True,
                                    "options": self._async_member_options(members),
                                }
                            ),
                        },
                        "entities": {
                            "required": True,
                            "selector": EntitySelector(
                                {
                                    "multiple": True,
                                    "filter": {"domain": sorted(ON_OFF_DOMAINS)},
                                    "include_entities": sorted(on_off_entities),
                                }
                            ),
                        },
                    },
                }
            )
        }
        suggestions = {
            CONF_ON_OFF_ENTITIES: [
                {
                    **choice,
                    "entities": [
                        er.async_resolve_entity_id(registry, ref) or ref
                        for ref in choice["entities"]
                    ],
                }
                for choice in user_input.get(CONF_ON_OFF_ENTITIES, [])
            ],
            CONF_POWER_THRESHOLDS: [
                {**choice, "entity_id": entity.entity_id}
                for choice in user_input.get(CONF_POWER_THRESHOLDS, [])
                if (entity := registry.async_get(choice["entity_id"])) is not None
                and entity.entity_id in power_entities
            ],
        }
        if power_entities:
            schema[prob.Optional(CONF_POWER_THRESHOLDS)] = self._threshold_selector(
                power_entities
            )
        return self.async_show_form(
            step_id=_STEP_DEVICE_DETECTION,
            data_schema=self.add_suggested_values_to_schema(
                prob.Schema(schema), suggestions
            ),
            errors=errors,
            last_step=self._detection_rebuild_from is None,
        )

    @staticmethod
    def _threshold_selector(power_entities: set[str]) -> ObjectSelector:
        """Limit each threshold to a selected member's power sensor."""
        return ObjectSelector(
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
            elif subentry is not None and not self._async_can_record(
                subentry.subentry_id, SensorDeviceClass.ENERGY
            ):
                errors[field] = "history_requires_recorded_sensor"
        if (
            not errors
            and subentry is not None
            and self._async_has_cycle(subentry, sources)
        ):
            errors["base"] = "cyclic_group"
        return errors

    async def _async_save_group(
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
        return await shield(
            self.hass.async_create_task(
                self._async_update_group(subentry, previous, data, rebuild=False),
                "save Electric Groups settings",
            )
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
    def _async_on_off_entity_ids(self) -> set[str]:
        """Resolve existing binary entities and keep offline selections editable."""
        registry = er.async_get(self.hass)
        eligible = set(self.hass.states.async_entity_ids(ON_OFF_DOMAINS))
        for entity in registry.entities.values():
            if entity.domain in ON_OFF_DOMAINS:
                if entity.disabled:
                    eligible.discard(entity.entity_id)
                else:
                    eligible.add(entity.entity_id)
        eligible.update(
            entity_id or ref
            for refs in self._detection_draft[CONF_ON_OFF_ENTITIES].values()
            for ref in refs
            if (entity_id := er.async_resolve_entity_id(registry, ref)) is None
            or split_entity_id(entity_id)[0] in ON_OFF_DOMAINS
        )
        return eligible

    @callback
    def _async_on_off_assignments(
        self,
        members: set[str],
        on_off_entities: set[str],
        choices: list[_OnOffSelection],
        errors: dict[str, str],
    ) -> dict[str, list[str]]:
        """Validate member assignments and store each entity by its stable reference."""
        registry = er.async_get(self.hass)
        assignments: dict[str, dict[str, None]] = {}
        for choice in choices:
            device_id = choice["device_id"]
            if device_id not in members:
                errors[CONF_ON_OFF_ENTITIES] = "select_detection_member"
                return {}
            for ref in choice["entities"]:
                entity_id = er.async_resolve_entity_id(registry, ref) or ref
                if entity_id not in on_off_entities:
                    errors[CONF_ON_OFF_ENTITIES] = "invalid_on_off_entity"
                    return {}
                assignments.setdefault(device_id, {})[
                    entity_reference(registry, entity_id)
                ] = None
        return {device_id: list(refs) for device_id, refs in assignments.items()}

    @callback
    def _async_has_usable_members(self, data: Mapping[str, Any]) -> bool:
        """Require a member that contributes a group reading or an on state."""
        is_difference = self.group_type == GROUP_DIFFERENCE
        member_weight = -1 if is_difference else 1
        if (
            data[CONF_POWER_THRESHOLDS]
            or data[CONF_ON_OFF_ENTITIES]
            or any(
                member_weight in weights.values()
                for weights in data[CONF_SOURCES].values()
            )
        ):
            return True
        registry = er.async_get(self.hass)
        return any(
            device_controls(registry, device_id)
            for device_id in member_device_ids(
                self.hass, data, is_difference=is_difference
            )
        )


class SumGroupFlow(GroupFlow):
    """Configure a group that adds its inputs."""

    group_type = GROUP_SUM


class DifferenceGroupFlow(GroupFlow):
    """Configure a group that subtracts members from a base."""

    group_type = GROUP_DIFFERENCE


class ContinuationFlow(MeterFlow):
    """Continue the available measurements together on a replacement device."""

    group_type = CONTINUATION
    _meter_fields: ClassVar = {
        SensorDeviceClass.ENERGY: CONF_CURRENT_ENERGY_METER,
        SensorDeviceClass.POWER: CONF_CURRENT_POWER_METER,
    }
    _statistic_fields: ClassVar = {
        SensorDeviceClass.ENERGY: CONF_PREVIOUS_ENERGY_STATISTIC,
        SensorDeviceClass.POWER: CONF_PREVIOUS_POWER_STATISTIC,
    }

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Select devices or specify the previous statistics and current sensors."""
        return await self._async_form(user_input, None)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Keep the output IDs while changing meters or rebuilding energy."""
        return await self._async_form(user_input, self._get_reconfigure_subentry())

    @callback
    def _async_schema(self, existing: Mapping[str, Any], creating: bool) -> prob.Schema:
        """Offer device discovery and manual selection for each measurement."""
        schema = {prob.Required(CONF_NAME): TextSelector()}
        suggested = dict(existing)
        registry = er.async_get(self.hass)
        sources = existing.get(CONF_SOURCES, {})
        history = existing.get(CONF_METER_HISTORY, {})
        if creating or any(len(meters) == 1 for meters in history.values()):
            schema[prob.Optional(CONF_PREVIOUS_DEVICE)] = DeviceSelector(
                {"entity": SENSOR_FILTERS}
            )
        if creating:
            schema[prob.Optional(CONF_CURRENT_DEVICE)] = DeviceSelector(
                {"entity": SENSOR_FILTERS}
            )
        old_meters = self._async_device_meters(existing.get(CONF_PREVIOUS_DEVICE))
        current_meters = self._async_device_meters(existing.get(CONF_CURRENT_DEVICE))
        for kind, field in self._statistic_fields.items():
            if sources.get(kind) and len(history.get(kind, ())) != 1:
                continue
            if len(old_meters.get(kind, ())) > 1:
                schema[prob.Optional(field)] = EntitySelector(
                    {"include_entities": sorted(old_meters[kind])}
                )
            else:
                schema[prob.Optional(field)] = StatisticSelector()
                # The frontend needs an explicit initial value for statistics.
                suggested.setdefault(field, "")
        for kind, field in self._meter_fields.items():
            marker = prob.Required if sources.get(kind) else prob.Optional
            if len(current_meters.get(kind, ())) > 1:
                schema[marker(field)] = EntitySelector(
                    {"include_entities": sorted(current_meters[kind])}
                )
            else:
                schema[marker(field)] = EntitySelector(
                    {"filter": {"domain": "sensor", "device_class": kind}}
                )
            if field not in suggested and (refs := sources.get(kind)):
                suggested[field] = er.async_resolve_entity_id(
                    registry, next(iter(refs))
                )
        if not creating and sources.get(SensorDeviceClass.ENERGY):
            schema[prob.Optional(CONF_REBUILD_HISTORY, default=False)] = (
                BooleanSelector()
            )
        return self.add_suggested_values_to_schema(prob.Schema(schema), suggested)

    async def _async_form(
        self, user_input: dict[str, Any] | None, subentry: ConfigSubentry | None
    ) -> SubentryFlowResult:
        """Validate all selected measurements before creating or moving them."""
        previous = subentry.data if subentry is not None else {}
        errors: dict[str, str] = {}
        if user_input is not None:
            data, errors = await self._async_selection(user_input, previous)
            if not errors:
                if subentry is None:
                    return self.async_create_entry(title=data[CONF_NAME], data=data)
                rebuild = user_input.get(CONF_REBUILD_HISTORY, False)
                if error := self._async_edit_error(
                    subentry, data[CONF_SOURCES], rebuild
                ):
                    errors["base"] = error
                elif rebuild:
                    if error := await self._async_prepare_rebuild(data, previous):
                        errors[CONF_REBUILD_HISTORY] = error
                    else:
                        self._rebuild_data = data
                        self._rebuild_previous_data = previous
                        return self._async_show_rebuild_confirmation({})
                else:
                    return await shield(
                        self.hass.async_create_task(
                            self._async_update_group(
                                subentry, previous, data, rebuild=False
                            ),
                            "save Electric Groups continuation",
                        )
                    )
        return self.async_show_form(
            step_id="user" if subentry is None else SOURCE_RECONFIGURE,
            data_schema=self._async_schema(
                previous | (user_input or {}), subentry is None
            ),
            errors=errors,
        )

    @callback
    def _async_edit_error(
        self,
        subentry: ConfigSubentry,
        sources: dict[SensorDeviceClass, SourceWeights],
        rebuild: bool,
    ) -> str | None:
        """Check Recorder filters and the status of the previous import."""
        previous = subentry.data[CONF_SOURCES]
        if not all(
            self._async_can_record(subentry.subentry_id, kind)
            for kind, weights in sources.items()
            if weights
            and (
                not rebuild
                or kind == SensorDeviceClass.ENERGY
                or weights != previous[kind]
            )
        ):
            return "history_requires_recorded_sensor"
        if rebuild or sources != previous:
            state = self._get_entry().runtime_data.states.get(subentry.subentry_id)
            if (
                state is None
                or not state["history_imported"]
                or state.get("history_rebuild_id")
                != subentry.data.get(CONF_HISTORY_REBUILD_ID)
            ):
                return "history_pending"
        return None

    async def _async_prepare_rebuild(
        self, data: dict[str, Any], previous: Mapping[str, Any]
    ) -> str | None:
        """Freeze the former energy statistic IDs for a confirmed rebuild."""
        energy = SensorDeviceClass.ENERGY
        history = continuation_meters(self.hass, data, self.group_type)
        meters = history.get(energy, ())
        # A newly selected meter extends the list, but cannot fill a gap
        # left by an older configuration that lost its original predecessor.
        changing_energy = data[CONF_SOURCES][energy] != previous[CONF_SOURCES][energy]
        if len(meters) < 2 or (changing_energy and len(meters) == 2):
            return "rebuild_requires_previous_meter"
        # A returning meter may already be part of the list. Count it once.
        statistics = dict.fromkeys(meter["entity_id"] for meter in meters[:-1])
        statistics.pop(meters[-1]["entity_id"], None)
        if not statistics or None in statistics:
            return "rebuild_requires_previous_meter"
        for statistic in statistics:
            if not await self._async_has_history(statistic, energy):
                return "rebuild_missing_statistics"
        data[CONF_METER_HISTORY] = history
        data[CONF_REBUILD_ENERGY_SOURCES] = list(statistics)
        data[CONF_CHANGED_METERS] = [
            kind
            for kind in MEASUREMENTS
            if kind == energy
            or data[CONF_SOURCES][kind] != previous[CONF_SOURCES][kind]
        ]
        return None

    @callback
    def _async_device_meters(
        self, device_id: str | None
    ) -> dict[SensorDeviceClass, set[str]]:
        """Resolve eligible physical meters to the entity IDs used by Recorder."""
        if not device_id or dr.async_get(self.hass).async_get(device_id) is None:
            return {}
        registry = er.async_get(self.hass)
        return {
            kind: {
                entity_id
                for ref in refs
                if (entity_id := er.async_resolve_entity_id(registry, ref)) is not None
            }
            for kind, refs in device_sources(self.hass, device_id).items()
            if refs
        }

    @staticmethod
    def _select_meter(
        user_input: Mapping[str, Any],
        field: str,
        candidates: set[str],
        errors: dict[str, str],
    ) -> str | None:
        """Use an explicit selection or the sole candidate, never guess a channel."""
        if selected := user_input.get(field, "").strip():
            return selected
        if len(candidates) == 1:
            return next(iter(candidates))
        errors[field] = "multiple_meters" if candidates else "missing_meter"
        return None

    async def _async_selection(
        self, user_input: dict[str, Any], previous: Mapping[str, Any]
    ) -> tuple[dict[str, Any], dict[str, str]]:
        """Match available measurements and validate their live and archived sources."""
        errors: dict[str, str] = {}
        name = user_input[CONF_NAME].strip()
        if not name:
            errors[CONF_NAME] = "empty_name"
        registry = er.async_get(self.hass)
        sources: dict[SensorDeviceClass, SourceWeights] = {
            kind: {} for kind in MEASUREMENTS
        }
        devices: set[str] = set()
        statistics: dict[str, str] = {}
        recovered: dict[SensorDeviceClass, str] = {}
        old_sources = previous.get(CONF_SOURCES, {})
        history = continuation_meters(self.hass, previous, self.group_type)
        old_device = user_input.get(CONF_PREVIOUS_DEVICE)
        current_device = user_input.get(CONF_CURRENT_DEVICE)
        old_meters = self._async_device_meters(old_device)
        current_meters = self._async_device_meters(current_device)
        if old_device and not old_meters:
            errors[CONF_PREVIOUS_DEVICE] = "invalid_device"
        if current_device and not current_meters:
            errors[CONF_CURRENT_DEVICE] = "invalid_device"
        if errors:
            return {}, errors
        for kind, field in self._meter_fields.items():
            statistic_field = self._statistic_fields[kind]
            if not (
                old_sources.get(kind)
                or user_input.get(field)
                or user_input.get(statistic_field)
                or (kind in old_meters and kind in current_meters)
            ):
                continue
            statistic = None
            missing_predecessor = len(history.get(kind, ())) == 1
            if not old_sources.get(kind) or (
                missing_predecessor
                and (kind in old_meters or user_input.get(statistic_field))
            ):
                statistic = self._select_meter(
                    user_input, statistic_field, old_meters.get(kind, set()), errors
                )
            meter_id = self._select_meter(
                user_input, field, current_meters.get(kind, set()), errors
            )
            if meter_id is None:
                continue
            meter = registry.async_get(meter_id)
            if (
                meter is None
                or meter.device_id is None
                or (current_device and meter.device_id != current_device)
                or source_class(self.hass, meter.entity_id) != kind
            ):
                errors[field] = "invalid_meter"
                continue
            devices.add(meter.device_id)
            sources[kind] = {meter.id: 1}
            if statistic is not None:
                if statistic == meter.entity_id:
                    errors[statistic_field] = "same_meter"
                elif old_device and statistic not in old_meters.get(kind, set()):
                    errors[statistic_field] = "invalid_statistic"
                elif old_sources.get(kind):
                    recovered[kind] = statistic
                else:
                    statistics[kind] = statistic

        if not errors and not devices:
            errors["base"] = "no_matching_meters"
        if len(devices) > 1:
            errors["base"] = "different_devices"
        if RECORDER_DOMAIN not in self.hass.config.components:
            errors["base"] = "history_requires_recorder"
        if errors:
            return {}, errors
        # A registered device can still identify former sensors after Recorder
        # has purged their statistics. Explicit statistic IDs must be verified.
        to_check = statistics if old_device else statistics | recovered
        for kind, statistic in to_check.items():
            if not await self._async_has_history(statistic, kind):
                errors[self._statistic_fields[kind]] = "invalid_statistic"
        if errors:
            return {}, errors

        changed = [
            kind for kind in MEASUREMENTS if sources[kind] != old_sources.get(kind, {})
        ]
        # A missing predecessor is display metadata only. Never feed it into a
        # new import or replace a previously completed history request.
        for kind, statistic in recovered.items():
            history[kind].insert(0, meter_snapshot(self.hass, statistic))
        if not changed:
            data = dict(previous) | {CONF_NAME: name}
            if recovered:
                data[CONF_METER_HISTORY] = history
            return data, errors

        # Import inputs are per request. Keep the meter list for the overview
        # independently so a replacement can use the output as its own baseline.
        for kind in changed:
            if kind in statistics:
                history[kind] = [meter_snapshot(self.hass, statistics[kind])]
            history[kind].append(meter_snapshot(self.hass, next(iter(sources[kind]))))
        data = {
            CONF_NAME: name,
            CONF_SOURCES: sources,
            CONF_IMPORT_HISTORY: True,
            CONF_PREVIOUS_STATISTICS: statistics,
            CONF_METER_HISTORY: history,
        }
        if previous:
            data[CONF_CHANGED_METERS] = changed
            data[CONF_HISTORY_REBUILD_ID] = uuid4().hex
        return data, errors

    async def _async_has_history(self, statistic: str, kind: SensorDeviceClass) -> bool:
        """Check the recorded series independently of the source entity registry."""
        try:
            return await async_recorder_job(
                get_instance(self.hass),
                partial(has_recorded_history, statistic=statistic, kind=kind),
            )
        except HomeAssistantError, SQLAlchemyError, ValueError:
            return False


class LegacyContinuationFlow(ContinuationFlow):
    """Upgrade an existing single-meter entry when the user edits its sources."""

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Use the unified flow for new continuations."""
        return self.async_abort(reason="use_paired_continuation")
