"""Accumulate signed meter changes and persist their last usable readings."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from math import fsum, isclose, isfinite
from typing import NotRequired, TypedDict

from .membership import MembershipWindow
from .sources import Reading, SourceWeights

# Match Recorder's reset threshold for total-increasing meters.
_METER_RESET_RATIO = 0.9


def energy_deviation(
    total: float | None, weighted_readings: Iterable[float]
) -> float | None:
    """Compare group energy to a complete set of signed meter readings in kWh."""
    if total is None:
        return None
    try:
        deviation = total - fsum(weighted_readings)
    except OverflowError:
        return None
    return deviation if isfinite(deviation) else None


class MeterCheckpoint(TypedDict):
    """A meter reading with its sign and the source's last history rebuild."""

    value: float
    last_reset: float | None
    weight: int
    history_rebuild_id: NotRequired[str]
    window_start: NotRequired[float]
    window_end: NotRequired[float]
    opening_value: NotRequired[float]


def signed_reading(meter: MeterCheckpoint) -> float:
    """Return the signed reading since the configured start, or the full reading."""
    return meter["weight"] * (meter["value"] - meter.get("opening_value", 0.0))


def _meter_checkpoint(reading: Reading, weight: int) -> MeterCheckpoint:
    """Store a normalized reading in the JSON-compatible checkpoint format."""
    checkpoint = MeterCheckpoint(
        value=reading.value, last_reset=reading.last_reset, weight=weight
    )
    if reading.history_rebuild_id is not None:
        checkpoint["history_rebuild_id"] = reading.history_rebuild_id
    return checkpoint


def _same_meter_reading(checkpoint: MeterCheckpoint, reading: Reading) -> bool:
    """Compare a pending reading, allowing for rounding during unit conversion."""
    return (
        checkpoint["last_reset"] == reading.last_reset
        and checkpoint.get("history_rebuild_id") == reading.history_rebuild_id
        and isclose(checkpoint["value"], reading.value, rel_tol=1e-15)
    )


def _is_counter_rollback(
    previous: MeterCheckpoint, reading: Reading, increasing: bool
) -> bool:
    """Detect a lower reading from a nonnegative, total-increasing meter."""
    return increasing and 0 <= reading.value < previous["value"]


def _has_reset_marker(previous: MeterCheckpoint, reading: Reading) -> bool:
    """Return whether the meter reported a new reset timestamp."""
    return (
        reading.last_reset is not None and reading.last_reset != previous["last_reset"]
    )


class EnergyPoint(TypedDict):
    """A group reading in kWh and the timestamp at which it is used."""

    timestamp: float
    value: float


class EnergyGap(TypedDict):
    """The measured endpoints of an outage awaiting Recorder interpolation."""

    start: EnergyPoint
    end: EnergyPoint


class EnergyState(TypedDict):
    """Persist totals, meter checkpoints, completed history work, and outages."""

    total: float
    meters: dict[str, MeterCheckpoint]
    expired_readings: NotRequired[dict[str, MeterCheckpoint]]
    history_imported: bool
    history_rebuild_id: NotRequired[str | None]
    display_history_id: NotRequired[str]
    display_history_pending: NotRequired[bool]
    published_total: NotRequired[float | None]
    all_sources_available: NotRequired[bool | None]
    pending_reports: NotRequired[list[str]]
    pending_outage_reports: NotRequired[list[str]]
    pending_reset_readings: NotRequired[dict[str, MeterCheckpoint]]
    outage: NotRequired[EnergyPoint | None]
    pending_gaps: NotRequired[list[EnergyGap]]


@dataclass
class EnergyAccumulator:
    """Track signed changes, completed rebuilds, and meter recovery."""

    total: float = 0.0
    meters: dict[str, MeterCheckpoint] = field(default_factory=dict)
    expired_readings: dict[str, MeterCheckpoint] = field(default_factory=dict)
    history_imported: bool = False
    history_rebuild_id: str | None = None
    display_history_id: str | None = None
    display_history_pending: bool = False
    published_total: float | None = None
    all_sources_available: bool | None = None
    pending_outage_reports: set[str] = field(default_factory=set)
    pending_reset_readings: dict[str, MeterCheckpoint] = field(default_factory=dict)
    outage: EnergyPoint | None = None
    pending_gaps: list[EnergyGap] = field(default_factory=list)

    def restore(self, state: EnergyState, weights: SourceWeights) -> None:
        """Restore totals and recovery waits, including earlier checkpoint formats."""
        self.total = state["total"]
        self.history_imported = state["history_imported"]
        self.history_rebuild_id = state.get("history_rebuild_id")
        self.display_history_id = state.get("display_history_id")
        self.display_history_pending = state.get("display_history_pending", False)
        # Older groups published every accumulated change immediately.
        self.published_total = state.get(
            "published_total", self.total if state["meters"] else None
        )
        self.all_sources_available = state.get("all_sources_available")
        self.outage = state.get("outage")
        self.pending_gaps = state.get("pending_gaps", []).copy()
        self.meters = {
            ref: reading
            for ref, reading in state["meters"].items()
            if weights.get(ref) == reading["weight"]
        }
        self.expired_readings = {
            ref: meter
            for ref, meter in state.get("expired_readings", {}).items()
            if weights.get(ref) == meter["weight"]
        }
        stored_resets = state.get("pending_reset_readings", {})
        self.pending_reset_readings = {
            ref: reading
            for ref, reading in stored_resets.items()
            if ref in self.meters
            and 0 <= reading["value"] < self.meters[ref]["value"] * _METER_RESET_RATIO
        }
        if "pending_outage_reports" in state:
            self.pending_outage_reports = set(state["pending_outage_reports"])
        else:
            # Older checkpoints combined outage waits with pending resets.
            self.pending_outage_reports = set(state.get("pending_reports", ()))
            self.pending_outage_reports.difference_update(stored_resets)
        self.pending_outage_reports &= weights.keys()

    @property
    def pending_reports(self) -> set[str]:
        """Return source references awaiting outage recovery or reset confirmation."""
        return self.pending_outage_reports | self.pending_reset_readings.keys()

    def snapshot(self) -> EnergyState:
        """Return a consistent checkpoint suitable for storage."""
        state = EnergyState(
            total=self.total,
            meters=self.meters.copy(),
            expired_readings=self.expired_readings.copy(),
            history_imported=self.history_imported,
            history_rebuild_id=self.history_rebuild_id,
            published_total=self.published_total,
            all_sources_available=self.all_sources_available,
            # Retain the combined list for older readers.
            pending_reports=sorted(self.pending_reports),
            pending_outage_reports=sorted(self.pending_outage_reports),
            pending_reset_readings=self.pending_reset_readings.copy(),
            outage=self.outage,
            pending_gaps=self.pending_gaps.copy(),
        )
        if self.display_history_id is not None:
            state["display_history_id"] = self.display_history_id
            if self.display_history_pending:
                state["display_history_pending"] = True
        return state

    def retain_sources(
        self, weights: SourceWeights, windows: Mapping[str, MembershipWindow]
    ) -> bool:
        """Freeze final comparisons and drop inactive meters and recovery waits."""
        stale = {
            ref
            for ref, meter in self.expired_readings.items()
            if ref in weights
            or ref not in windows
            or meter.get("window_end") != windows[ref].end
            or meter.get("window_start", float("-inf")) != windows[ref].start
        }
        for ref in stale:
            del self.expired_readings[ref]
        retired = (self.meters.keys() | self.pending_reports) - weights.keys()
        if not retired:
            return bool(stale)
        for ref in retired:
            if (
                (meter := self.meters.pop(ref, None)) is not None
                and ref in windows
                and meter.get("window_end") == windows[ref].end
            ):
                self.expired_readings[ref] = meter
            self.pending_reset_readings.pop(ref, None)
        self.pending_outage_reports.difference_update(retired)
        if not self.pending_outage_reports:
            # Leaving the group is not an outage recovery for the other meters.
            self.all_sources_available = True
        return True

    def update_availability(
        self,
        weights: SourceWeights,
        readings: Mapping[str, tuple[Reading, bool]],
        *,
        require_all: bool,
        confirmed_ref: str | None,
        accept_current_readings: bool = False,
    ) -> bool:
        """Track outage recovery and inferred reset confirmation independently.

        The bool paired with each reading indicates a total-increasing meter.
        An increase below the reset threshold confirms an inferred reset, even
        when that increase arrives while the integration is unloaded.
        In strict mode, wait for each returning meter to report again, then
        for all sources to report again once they are all available.
        A confirmed repair bypasses these waits once all sources are available.
        """
        unavailable = weights.keys() - readings.keys()
        complete = not unavailable
        accept_current_readings = complete and accept_current_readings
        if not require_all:
            pending_outage_reports = unavailable
        elif accept_current_readings:
            pending_outage_reports = set()
        elif complete and self.all_sources_available is False:
            pending_outage_reports = set(weights)
        else:
            pending_outage_reports = self.pending_outage_reports | unavailable
            if confirmed_ref is not None:
                pending_outage_reports.discard(confirmed_ref)

        pending_reset_readings = (
            {}
            if accept_current_readings
            else self._pending_resets(
                readings, pending_outage_reports, require_all=require_all
            )
        )
        changed = (
            self.all_sources_available != complete
            or self.pending_outage_reports != pending_outage_reports
            or self.pending_reset_readings != pending_reset_readings
        )
        self.all_sources_available = complete
        self.pending_outage_reports = pending_outage_reports
        self.pending_reset_readings = pending_reset_readings
        return changed

    def _pending_resets(
        self,
        readings: Mapping[str, tuple[Reading, bool]],
        pending_outage_reports: set[str],
        *,
        require_all: bool,
    ) -> dict[str, MeterCheckpoint]:
        """Retain suspected resets and defer small dips on returning sources.

        In partial mode, keep an outage wait when a returning meter reports a
        dip within tolerance. An online meter can resume from its trusted
        reading once the reported value returns within tolerance.
        """
        resets: dict[str, MeterCheckpoint] = {}
        for ref, (reading, increasing) in readings.items():
            previous = self.meters.get(ref)
            if (
                previous is None
                or previous.get("history_rebuild_id") != reading.history_rebuild_id
                or _has_reset_marker(previous, reading)
                or not _is_counter_rollback(previous, reading, increasing)
            ):
                continue
            if reading.value >= previous["value"] * _METER_RESET_RATIO:
                if not require_all and ref in self.pending_outage_reports:
                    pending_outage_reports.add(ref)
                continue
            candidate = self.pending_reset_readings.get(ref)
            if candidate is not None and _same_meter_reading(candidate, reading):
                resets[ref] = candidate
            elif candidate is None or reading.value <= candidate["value"]:
                resets[ref] = _meter_checkpoint(reading, previous["weight"])
            elif ref in pending_outage_reports:
                resets[ref] = candidate
        return resets

    def update(
        self,
        ref: str,
        reading: Reading,
        weight: int,
        increasing: bool,
        window: MembershipWindow | None = None,
    ) -> bool:
        """Count signed changes and keep the opening reading for a bounded start."""
        new = _meter_checkpoint(reading, weight)
        previous = self.meters.get(ref)
        if window is not None and isfinite(window.end):
            new["window_end"] = window.end
        if window is not None and isfinite(window.start):
            new["window_start"] = window.start
            new["opening_value"] = reading.value
            if previous is not None and previous.get("window_start") == window.start:
                new["opening_value"] = previous["opening_value"]
            else:
                # A changed start must not bridge readings from the old window.
                previous = None
        if new == previous:
            return False
        if (
            previous is not None
            and previous.get("history_rebuild_id") == reading.history_rebuild_id
        ):
            reset = _has_reset_marker(previous, reading)
            rollback = _is_counter_rollback(previous, reading, increasing)
            if (
                rollback
                and not reset
                and reading.value >= previous["value"] * _METER_RESET_RATIO
            ):
                return False
            if reset or rollback:
                change = reading.value
                if "opening_value" in new:
                    new["opening_value"] = 0.0
            else:
                change = reading.value - previous["value"]
            self.total = fsum((self.total, weight * change))
        self.meters[ref] = new
        return True
