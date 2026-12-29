"""Configure one Electric Groups integration and its group subentries."""

from asyncio import shield
from collections import Counter
from collections.abc import Mapping
from math import isfinite
from typing import Any, ClassVar, TypedDict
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
from homeassistant.core import callback, split_entity_id
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.selector import (
    BooleanSelector,
    DateSelector,
    DeviceSelector,
    EntitySelector,
    NumberSelector,
    ObjectSelector,
    SelectOptionDict,
    SelectSelector,
    TextSelector,
    TextSelectorConfig,
    TimeSelector,
)
from homeassistant.helpers.typing import UNDEFINED

from .const import (
    CONF_BASE_DEVICE,
    CONF_BASE_SOURCES,
    CONF_CONFIGURE_DEVICE_DETECTION,
    CONF_CONFIGURE_MEMBERSHIP,
    CONF_DEVICES,
    CONF_HISTORY_REBUILD_ID,
    CONF_IMPORT_HISTORY,
    CONF_MEMBER_WINDOWS,
    CONF_NAME_PREFIXES,
    CONF_ON_OFF_ENTITIES,
    CONF_POWER_THRESHOLDS,
    CONF_REBUILD_CONFIG_REVISION,
    CONF_REBUILD_HISTORY,
    CONF_REQUIRE_ALL_ON,
    CONF_REQUIRE_ALL_SOURCES_DEFAULT,
    CONF_SHOW_ON_BASE_DEVICE,
    CONF_SOURCES,
    DOMAIN,
    ENTITY_FIELDS,
    GROUP_DIFFERENCE,
    GROUP_SUM,
    MEASUREMENTS,
    NAME,
)
from .history_rebuild import (
    async_rebuild_lock,
    async_save_rebuild_configs,
    rebuild_store,
)
from .membership import MembershipDates, MembershipWindow
from .name_prefixes import async_load_default_name_prefixes, parse_name_prefixes
from .sources import (
    CONTROL_DOMAINS,
    ON_OFF_DOMAINS,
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
_STEP_DEVICE_DETECTION = "device_detection"


class _OnOffSelection(TypedDict):
    """Associate Home Assistant state entities with one group member."""

    device_id: str
    entities: list[str]


class _MinuteTimeSelector(TimeSelector):
    """Use the native time picker with minute precision."""

    def serialize(self) -> dict[str, dict[str, Any]]:
        """Pass the frontend option that Core 2026.11 omits from its schema."""
        return {"selector": {"time": {"no_second": True}}}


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
    """Configure members, meter sources, switching, and on/off detection."""

    group_type: ClassVar[str]
    _draft: dict[str, Any]
    _draft_previous: Mapping[str, Any] | None
    _rebuild: bool
    _configure_membership: bool
    _rebuild_data: dict[str, Any]
    _rebuild_previous_data: Mapping[str, Any]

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
        """Validate per-device detection before continuing the group setup."""
        return await self._async_followup(_STEP_DEVICE_DETECTION, user_input)

    async def async_step_membership(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Edit optional membership dates before saving or confirming a rebuild."""
        return await self._async_followup("membership", user_input)

    async def _async_followup(
        self, step: str, user_input: dict[str, Any] | None
    ) -> SubentryFlowResult:
        """Recheck the draft and member roster for each optional step."""
        data = self._draft.copy()
        subentry = (
            self._get_reconfigure_subentry()
            if self.source == SOURCE_RECONFIGURE
            else None
        )
        if subentry is not None and subentry.data is not self._draft_previous:
            return self.async_abort(reason="rebuild_group_changed")
        errors = self._async_validate_selections(data, subentry, rebuild=self._rebuild)
        is_difference = self.group_type == GROUP_DIFFERENCE
        members = member_device_ids(self.hass, data, is_difference=is_difference)
        if not members and not errors:
            errors["base"] = "no_detection_members"
        if errors:
            return self.async_show_form(
                step_id="user" if subentry is None else SOURCE_RECONFIGURE,
                data_schema=self._async_schema(
                    data
                    | {
                        CONF_CONFIGURE_DEVICE_DETECTION: step == _STEP_DEVICE_DETECTION,
                        CONF_CONFIGURE_MEMBERSHIP: self._configure_membership,
                        CONF_REBUILD_HISTORY: self._rebuild,
                    },
                    subentry is None,
                ),
                errors=errors,
            )

        if step == "membership":
            if user_input is not None:
                data[CONF_MEMBER_WINDOWS] = self._member_windows(
                    members, user_input.get(CONF_MEMBER_WINDOWS, []), errors
                )
                if not errors:
                    return await self._async_save_group(
                        data, subentry, rebuild=self._rebuild
                    )
            return self._async_membership_form(members, errors, user_input)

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
                if self._configure_membership:
                    self._draft = data
                    return self._async_membership_form(members, {}, None)
                return await self._async_save_group(
                    data, subentry, rebuild=self._rebuild
                )
        return self._async_detection_form(
            members, power_entities, on_off_entities, errors, user_input=user_input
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
            self._configure_membership = user_input.get(
                CONF_CONFIGURE_MEMBERSHIP, False
            )
            if not errors:
                is_difference = self.group_type == GROUP_DIFFERENCE
                members = member_device_ids(
                    self.hass, data, is_difference=is_difference
                )
                self._draft = data
                self._draft_previous = previous
                self._rebuild = rebuild
                saved_windows = previous.get(CONF_MEMBER_WINDOWS, {})
                data[CONF_MEMBER_WINDOWS] = {
                    device_id: dates
                    for device_id, dates in saved_windows.items()
                    if device_id in members
                }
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
                        return self._async_detection_form(
                            members,
                            power_entities,
                            self._async_on_off_entity_ids(),
                            errors,
                        )
                    if configure_detection:
                        errors[CONF_CONFIGURE_DEVICE_DETECTION] = "no_detection_members"
                if self._configure_membership and not members:
                    errors[CONF_CONFIGURE_MEMBERSHIP] = "no_detection_members"
            if not self._async_has_usable_members(data):
                errors.setdefault("base", "select_members")
            if not errors:
                if self._configure_membership:
                    return self._async_membership_form(members, {}, None)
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
        """Render member, switch, history, membership, and detection options."""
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
        else:
            schema[prob.Optional(CONF_BASE_DEVICE)] = DeviceSelector(
                {"entity": SENSOR_FILTERS}
            )
        schema[
            prob.Optional(
                CONF_SHOW_ON_BASE_DEVICE,
                default=existing.get(CONF_SHOW_ON_BASE_DEVICE, False),
            )
        ] = BooleanSelector()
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
        schema[prob.Optional(CONF_CONFIGURE_MEMBERSHIP, default=False)] = (
            BooleanSelector()
        )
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
    def _async_membership_form(
        self,
        members: set[str],
        errors: dict[str, str],
        user_input: dict[str, Any] | None,
    ) -> SubentryFlowResult:
        """Offer optional local dates and times for selected non-base devices."""
        selector = ObjectSelector(
            {
                "multiple": True,
                "translation_key": CONF_MEMBER_WINDOWS,
                "label_field": "device_id",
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
                    "start_date": {"selector": DateSelector()},
                    "start_time": {"selector": _MinuteTimeSelector()},
                    "end_date": {"selector": DateSelector()},
                    "end_time": {"selector": _MinuteTimeSelector()},
                },
            }
        )
        if user_input is None:
            user_input = {
                CONF_MEMBER_WINDOWS: [
                    {"device_id": device_id, **dates}
                    for device_id, dates in self._draft[CONF_MEMBER_WINDOWS].items()
                ]
            }
        return self.async_show_form(
            step_id="membership",
            data_schema=self.add_suggested_values_to_schema(
                prob.Schema({prob.Optional(CONF_MEMBER_WINDOWS): selector}), user_input
            ),
            errors=errors,
            last_step=not self._rebuild,
        )

    @staticmethod
    def _member_windows(
        members: set[str], choices: list[dict[str, str]], errors: dict[str, str]
    ) -> dict[str, MembershipDates]:
        """Validate unique devices and minute-precision boundaries."""
        windows: dict[str, MembershipDates] = {}
        seen: set[str] = set()
        for choice in choices:
            device_id = choice["device_id"]
            if device_id not in members:
                errors[CONF_MEMBER_WINDOWS] = "select_membership_member"
                break
            if device_id in seen:
                errors[CONF_MEMBER_WINDOWS] = "duplicate_member_window"
                break
            seen.add(device_id)
            dates = MembershipDates()
            for side in ("start", "end"):
                day = choice.get(f"{side}_date")
                clock = choice.get(f"{side}_time")
                if clock and not day:
                    errors[CONF_MEMBER_WINDOWS] = "member_time_requires_date"
                    return {}
                if day:
                    dates[f"{side}_date"] = cv.date(day).isoformat()
                if clock:
                    value = cv.time(clock).replace(second=0, microsecond=0)
                    dates[f"{side}_time"] = value.isoformat()
            try:
                window = MembershipWindow.from_dates(dates)
            except ValueError, OverflowError:
                errors[CONF_MEMBER_WINDOWS] = "invalid_member_time"
                break
            if window.start >= window.end:
                errors[CONF_MEMBER_WINDOWS] = "reversed_member_window"
                break
            if dates:
                windows[device_id] = dates
        return windows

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
            draft = self._draft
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
            last_step=not self._rebuild and not self._configure_membership,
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

    async def _async_save_group(
        self, data: dict[str, Any], subentry: ConfigSubentry | None, *, rebuild: bool
    ) -> SubentryFlowResult:
        """Save the validated settings or ask for confirmation of a rebuild."""
        if not data[CONF_MEMBER_WINDOWS]:
            data.pop(CONF_MEMBER_WINDOWS)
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

    async def _async_update_group(
        self,
        subentry: ConfigSubentry,
        previous: Mapping[str, Any],
        data: dict[str, Any],
        *,
        rebuild: bool,
    ) -> SubentryFlowResult:
        """Persist the rebuild settings before publishing the group update to Core."""
        entry = self._get_entry()
        group_id = subentry.subentry_id
        async with async_rebuild_lock(self.hass):
            if (
                entry.subentries.get(group_id) is not subentry
                or subentry.data is not previous
            ):
                return self.async_abort(reason="rebuild_group_changed")
            if self._async_has_cycle(subentry, data[CONF_SOURCES]):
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
                    and data.get(CONF_MEMBER_WINDOWS) == latest.get(CONF_MEMBER_WINDOWS)
                ):
                    data[CONF_HISTORY_REBUILD_ID] = rebuild_id
                if revision:
                    data[CONF_REBUILD_CONFIG_REVISION] = revision
                if (rebuild or revision) and data != latest:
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
            reason = UNDEFINED
            if rebuild:
                reason = "history_rebuild_scheduled"
            elif data[CONF_SOURCES][SensorDeviceClass.ENERGY] and data.get(
                CONF_MEMBER_WINDOWS, {}
            ) != previous.get(CONF_MEMBER_WINDOWS, {}):
                reason = "membership_updated"
            return self.async_update_and_abort(
                entry,
                subentry,
                title=data[CONF_NAME],
                data=data,
                reason=reason,
            )

    @callback
    def _async_group_save_error(
        self, data: dict[str, Any], rebuild: bool, error: str
    ) -> SubentryFlowResult:
        """Return to the confirmation or selection form when a save can be retried."""
        errors = {"base": error}
        if rebuild:
            return self._async_show_rebuild_confirmation(errors)
        return self.async_show_form(
            step_id=SOURCE_RECONFIGURE,
            data_schema=self._async_schema(data, creating=False),
            errors=errors,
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
        if base_id := user_input.get(CONF_BASE_DEVICE):
            data[CONF_BASE_DEVICE] = base_id
        if user_input.get(CONF_SHOW_ON_BASE_DEVICE):
            data[CONF_SHOW_ON_BASE_DEVICE] = True
        return data

    @callback
    def _async_build_sources(
        self, data: dict[str, Any], errors: dict[str, str]
    ) -> dict[SensorDeviceClass, SourceWeights]:
        """Add a sum base once or subtract members from a single energy meter."""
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
        base_id = data.get(CONF_BASE_DEVICE)
        if base_id:
            base = device_sources(self.hass, base_id)
        elif data.get(CONF_SHOW_ON_BASE_DEVICE):
            errors[CONF_BASE_DEVICE] = "display_requires_base"

        member_weight = 1
        if self.group_type == GROUP_DIFFERENCE:
            member_weight = -1
            if len(base[SensorDeviceClass.ENERGY]) != 1:
                errors[CONF_BASE_DEVICE] = "base_device_requires_one_energy_sensor"
            if not base[SensorDeviceClass.POWER]:
                members[SensorDeviceClass.POWER].clear()
            if any(members[kind] & base[kind] for kind in MEASUREMENTS):
                errors["base"] = "overlapping_base"
        elif base_id:
            if not any(base.values()):
                errors[CONF_BASE_DEVICE] = "base_device_without_sensors"
            # Sum weights alone cannot distinguish the base after a device split.
            data[CONF_BASE_SOURCES] = sorted(set().union(*base.values()))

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
            for refs in self._draft[CONF_ON_OFF_ENTITIES].values()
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
