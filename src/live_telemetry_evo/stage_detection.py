"""Detect the start of a new stage/run from telemetry metadata.

AC Rally shares ACC's graphics block, which carries enough timing and
position state to tell when the player has started a fresh run even
though the car stays the same. The exact semantics of a few fields are
game-specific, so the detector combines several signals and only resets
when the evidence is strong:

* strong — the normalised track position jumped back to the start while
  moving;
* weak — stage time reset near the start, or track/session/session-index
  changed. These usually arrive while the next stage is loading or the
  results screen is up, so they are held as *pending* and only fire once
  the new run is actually active. That keeps the finished stage's
  histogram on screen through the results screen.

Kept free of Qt imports so it can be unit-tested headlessly.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class StageSignals:
    """The subset of graphics/static data the detector needs."""

    current_time_ms: int = 0
    normalized_position: float = 0.0
    session: int = 0
    session_index: int = 0
    completed_laps: int = 0
    track: str = ""
    track_configuration: str = ""
    speed_kmh: float = 0.0


@dataclass(frozen=True)
class StageEvent:
    """Returned exactly once for each detected new run."""

    reason: str


class StageChangeDetector:
    """Debounced multi-signal stage-change detector."""

    def __init__(
        self,
        *,
        min_run_ms: int = 5_000,
        reset_below_ms: int = 1_500,
        time_backstep_ms: int = 5_000,
        position_reset_from: float = 0.50,
        position_reset_to: float = 0.10,
        debounce_s: float = 2.0,
    ) -> None:
        self._min_run_ms = int(min_run_ms)
        self._reset_below_ms = int(reset_below_ms)
        self._time_backstep_ms = int(time_backstep_ms)
        self._position_reset_from = float(position_reset_from)
        self._position_reset_to = float(position_reset_to)
        self._debounce_s = float(debounce_s)
        self._prev: StageSignals | None = None
        self._pending_reason: str | None = None
        self._last_change: float = float("-inf")

    def reset(self) -> None:
        """Drop the baseline, e.g. after a source reconnect."""
        self._prev = None
        self._pending_reason = None
        self._last_change = float("-inf")

    def update(self, signals: StageSignals, now: float) -> StageEvent | None:
        """Feed one graphics sample; return an event when a new run starts."""
        previous = self._prev
        if previous is None:
            self._prev = signals
            return None

        reason = self._strong_reason(previous, signals)
        if reason is None:
            weak = self._weak_reason(previous, signals)
            if weak is not None and self._pending_reason is None:
                self._pending_reason = weak
            if (self._pending_reason is not None
                    and self._at_start(signals)):
                reason = self._pending_reason

        self._prev = signals

        if reason is None:
            return None
        if now - self._last_change < self._debounce_s:
            # Keep the pending flag for a later frame rather than firing
            # twice inside the debounce window.
            return None

        self._last_change = now
        self._pending_reason = None
        return StageEvent(reason)

    def _strong_reason(self, prev: StageSignals,
                       cur: StageSignals) -> str | None:
        # Normalised position sweeping from the end of the course back to
        # the start while the car is moving means a new run.
        if (prev.normalized_position >= self._position_reset_from
                and cur.normalized_position <= self._position_reset_to
                and cur.speed_kmh > 1.0):
            return "stage position reset"

        return None

    def _weak_reason(self, prev: StageSignals,
                     cur: StageSignals) -> str | None:
        # A pure time reset can also be the finish line of a lap/stage.
        # Only treat it as a new-run signal when the position has also
        # moved back toward the start, or when the clock is near zero
        # and the car is waiting at the start.
        time_reset = (
            prev.current_time_ms >= self._min_run_ms
            and cur.current_time_ms <= self._reset_below_ms
        )
        time_backstep = (
            prev.current_time_ms - cur.current_time_ms
            >= self._time_backstep_ms
            and cur.current_time_ms <= self._reset_below_ms
        )
        near_start = (cur.normalized_position <= self._position_reset_to
                      or cur.normalized_position
                      < prev.normalized_position - 0.5)
        if (time_reset or time_backstep) and near_start:
            return "stage time reset"

        if prev.track and cur.track and cur.track != prev.track:
            return "track changed"
        if (prev.track_configuration and cur.track_configuration
                and cur.track_configuration != prev.track_configuration):
            return "track configuration changed"
        # Session changes happen at the results screen too. Require the
        # new session to be near the start before treating it as a run.
        session_near_start = (
            cur.normalized_position <= self._position_reset_to
            or cur.current_time_ms <= self._reset_below_ms
        )
        if session_near_start:
            if prev.session != cur.session:
                return "session changed"
            if prev.session_index != cur.session_index:
                return "session index changed"
        return None

    def _at_start(self, signals: StageSignals) -> bool:
        """True when the new run looks like it is at the start line.

        Position is the strongest signal; the time/speed fallback covers
        builds that don't populate ``normalizedCarPosition``. Crucially,
        a finish-line frame (position near 1, speed high) is not
        considered a start even if its clock has just reset.
        """
        if signals.normalized_position <= self._position_reset_to:
            return True
        return (signals.current_time_ms <= self._reset_below_ms
                and signals.speed_kmh <= 1.0)
