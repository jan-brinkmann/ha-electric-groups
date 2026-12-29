"""Resolve device membership into local calendar boundaries for each source."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from math import inf, isfinite
from typing import Any, TypedDict

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_track_point_in_utc_time
from homeassistant.util import dt as dt_util

from .const import CONF_BASE_DEVICE, CONF_MEMBER_WINDOWS
from .sources import SourceWeights, base_source_refs


class MembershipDates(TypedDict, total=False):
    """Optional local dates and minute-precision times stored as ISO strings."""

    start_date: str
    start_time: str
    end_date: str
    end_time: str


def _local_boundary(day: date, clock: str | None) -> float:
    """Convert a local date and optional time to UTC, rejecting skipped wall times."""
    local = dt_util.start_of_local_day(day)
    if clock:
        local = datetime.combine(day, time.fromisoformat(clock), local.tzinfo)
        if dt_util.as_local(dt_util.as_utc(local)) != local:
            raise ValueError("Nonexistent local time")
    return local.timestamp()


@dataclass(frozen=True)
class MembershipWindow:
    """A half-open range of UTC timestamps with optional local clock times."""

    start: float = -inf
    end: float = inf

    @classmethod
    def from_dates(cls, dates: MembershipDates) -> MembershipWindow:
        """Include the entire final day unless an exact end time is specified."""
        start = (
            date.fromisoformat(dates["start_date"]) if "start_date" in dates else None
        )
        end = date.fromisoformat(dates["end_date"]) if "end_date" in dates else None
        opening = _local_boundary(start, dates.get("start_time")) if start else -inf
        closing = inf
        if end and "end_time" in dates:
            closing = _local_boundary(end, dates["end_time"])
        elif end and end != date.max:
            closing = _local_boundary(end + timedelta(days=1), None)
        return cls(opening, closing)

    def contains(self, timestamp: float) -> bool:
        """Check whether the device contributes at this instant."""
        return self.start <= timestamp < self.end

    def covers_interval(self, start: float, end: float) -> bool:
        """Include a Recorder interval ending exactly at the exclusive boundary."""
        return self.start <= start and end <= self.end


UNRESTRICTED = MembershipWindow()


def device_windows(data: Mapping[str, Any]) -> dict[str, MembershipWindow]:
    """Resolve local dates for members, ignoring stale windows on the base."""
    return {
        device_id: MembershipWindow.from_dates(bounds)
        for device_id, bounds in data.get(CONF_MEMBER_WINDOWS, {}).items()
        if device_id != data.get(CONF_BASE_DEVICE)
    }


@callback
def async_track_membership(
    hass: HomeAssistant,
    windows: Mapping[str, MembershipWindow],
    on_change: Callable[[datetime], None],
    boundary_time: datetime | None = None,
) -> tuple[set[str], Callable[[], None] | None]:
    """Return inactive IDs and a cancellation callback for the next boundary.

    The caller re-evaluates all windows at each boundary, including simultaneous
    changes and any boundaries missed while Home Assistant was suspended.
    """
    if not windows:
        return set(), None
    now = dt_util.utcnow().timestamp()
    if boundary_time is not None:
        now = max(now, boundary_time.timestamp())
    inactive = {key for key, window in windows.items() if not window.contains(now)}
    boundary = min(
        (
            value
            for window in windows.values()
            for value in (window.start, window.end)
            if value > now
        ),
        default=inf,
    )
    if not isfinite(boundary):
        return inactive, None
    return inactive, async_track_point_in_utc_time(
        hass, on_change, dt_util.utc_from_timestamp(boundary)
    )


def source_windows(
    registry: er.EntityRegistry,
    data: Mapping[str, Any],
    weights: SourceWeights,
    *,
    is_difference: bool,
) -> dict[str, MembershipWindow]:
    """Apply device dates to selected sensors, excluding both kinds of base."""
    windows = device_windows(data)
    if not windows:
        return {}
    base_refs = base_source_refs(data, is_difference=is_difference)
    return {
        ref: windows[entity.device_id]
        for ref in weights
        if ref not in base_refs
        and (entity := registry.async_get(ref)) is not None
        and entity.device_id in windows
    }
