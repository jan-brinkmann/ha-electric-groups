"""Accumulate signed meter changes and persist their last usable readings."""

from collections.abc import Iterable
from dataclasses import dataclass, field
from math import fsum, isfinite
from typing import NotRequired, TypedDict

from .sources import Reading, SourceWeights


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


class EnergyPoint(TypedDict):
    """A group reading in kWh and the timestamp at which it is used."""

    timestamp: float
    value: float


class EnergyGap(TypedDict):
    """The measured endpoints of an outage awaiting Recorder interpolation."""

    start: EnergyPoint
    end: EnergyPoint


class EnergyState(TypedDict):
    """Persist totals, meter checkpoints, completed rebuilds, and outage recovery."""

    total: float
    meters: dict[str, MeterCheckpoint]
    history_imported: bool
    history_rebuild_id: NotRequired[str | None]
    published_total: NotRequired[float | None]
    all_sources_available: NotRequired[bool | None]
    pending_reports: NotRequired[list[str]]
    outage: NotRequired[EnergyPoint | None]
    pending_gaps: NotRequired[list[EnergyGap]]


@dataclass
class EnergyAccumulator:
    """Track signed changes, completed rebuilds, and energy outage recovery."""

    total: float = 0.0
    meters: dict[str, MeterCheckpoint] = field(default_factory=dict)
    history_imported: bool = False
    history_rebuild_id: str | None = None
    published_total: float | None = None
    all_sources_available: bool | None = None
    pending_reports: set[str] = field(default_factory=set)
    outage: EnergyPoint | None = None
    pending_gaps: list[EnergyGap] = field(default_factory=list)

    def restore(self, state: EnergyState, weights: SourceWeights) -> None:
        """Restore totals and recovery state for the configured members."""
        self.total = state["total"]
        self.history_imported = state["history_imported"]
        self.history_rebuild_id = state.get("history_rebuild_id")
        # Older groups published every accumulated change immediately.
        self.published_total = state.get(
            "published_total", self.total if state["meters"] else None
        )
        self.all_sources_available = state.get("all_sources_available")
        self.pending_reports = set(state.get("pending_reports", ())) & weights.keys()
        self.outage = state.get("outage")
        self.pending_gaps = state.get("pending_gaps", []).copy()
        self.meters = {
            ref: reading
            for ref, reading in state["meters"].items()
            if weights.get(ref) == reading["weight"]
        }

    def snapshot(self) -> EnergyState:
        """Return a consistent checkpoint suitable for storage."""
        return EnergyState(
            total=self.total,
            meters=self.meters.copy(),
            history_imported=self.history_imported,
            history_rebuild_id=self.history_rebuild_id,
            published_total=self.published_total,
            all_sources_available=self.all_sources_available,
            pending_reports=sorted(self.pending_reports),
            outage=self.outage,
            pending_gaps=self.pending_gaps.copy(),
        )

    def update_availability(
        self,
        weights: SourceWeights,
        unavailable: set[str],
        *,
        require_all: bool,
        confirmed_ref: str | None,
        accept_current_readings: bool = False,
    ) -> bool:
        """Track trusted readings and restart confirmation after a new outage.

        In strict mode, ignore a returning meter until it reports again.
        Once all sources are available, wait for a fresh report from every
        source after that point before exposing a group value.
        A confirmed repair accepts current readings once all sources are available.
        """
        complete = not unavailable
        if not require_all or (complete and accept_current_readings):
            pending = set()
        elif complete and self.all_sources_available is False:
            pending = set(weights)
        else:
            pending = self.pending_reports | unavailable
            if confirmed_ref is not None:
                pending.discard(confirmed_ref)

        changed = (
            self.all_sources_available != complete or self.pending_reports != pending
        )
        self.all_sources_available = complete
        self.pending_reports = pending
        return changed

    def update(self, ref: str, reading: Reading, weight: int, increasing: bool) -> bool:
        """Count signed changes within the same source baseline."""
        new = MeterCheckpoint(
            value=reading.value, last_reset=reading.last_reset, weight=weight
        )
        if reading.history_rebuild_id is not None:
            new["history_rebuild_id"] = reading.history_rebuild_id
        previous = self.meters.get(ref)
        if new == previous:
            return False
        if (
            previous is not None
            and previous.get("history_rebuild_id") == reading.history_rebuild_id
        ):
            reset = (
                reading.last_reset is not None
                and reading.last_reset != previous["last_reset"]
            ) or (increasing and 0 <= reading.value < previous["value"])
            change = reading.value if reset else reading.value - previous["value"]
            self.total = fsum((self.total, weight * change))
        self.meters[ref] = new
        return True
