"""Detect the start of a new stage/run from telemetry metadata.

AC Rally shares ACC's graphics block, which carries enough timing and
position state to tell when the player has started a fresh run even
though the car stays the same. The exact semantics of a few fields are
game-specific, so the detector combines several signals:

* a normalised-position sweep back toward the start while moving is a
  strong signal and fires immediately;
* stage-time resets, lap-counter resets, track/session changes and a
  transition to the live session state are held as *pending* until the
  car has stopped once and then started the new run. That keeps the
  finished stage's histogram visible through the results screen, while
  still catching a session restart where the car is stationary at the
  start line before the next launch.

Kept free of Qt imports so it can be unit-tested headlessly.
"""
from __future__ import annotations

from dataclasses import dataclass


# AC_STATUS.LIVE in the shared-memory graphics block.
_LIVE_STATUS = 2


@dataclass(frozen=True)
class StageSignals:
    """The subset of graphics/static data the detector needs."""

    current_time_ms: int = 0
    normalized_position: float = 0.0
    session: int = 0
    session_index: int = 0
    completed_laps: int = 0
    status: int = 0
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
        self._pending_requires_stop = False
        self._stopped_since_boundary = False
        self._last_change: float = float("-inf")

    @property
    def pending_reason(self) -> str | None:
        """Candidate boundary waiting for the new run to start, if any."""
        return self._pending_reason

    def reset(self) -> None:
        """Drop the baseline, e.g. after a source reconnect."""
        self._prev = None
        self._pending_reason = None
        self._pending_requires_stop = False
        self._stopped_since_boundary = False
        self._last_change = float("-inf")

    def update(self, signals: StageSignals, now: float) -> StageEvent | None:
        """Feed one graphics sample; return an event when a new run starts."""
        # pylint: disable=too-many-return-statements
        previous = self._prev
        if previous is None:
            self._prev = signals
            return None

        # Track whether the car has stopped since the boundary was seen.
        if signals.speed_kmh <= 1.0:
            self._stopped_since_boundary = True

        candidate = self._boundary_reason(previous, signals)
        if candidate is not None:
            reason, requires_stop = candidate
            self._pending_reason = reason
            self._pending_requires_stop = requires_stop
            if signals.speed_kmh <= 1.0:
                self._stopped_since_boundary = True

        self._prev = signals

        if self._pending_reason is None:
            return None
        if now - self._last_change < self._debounce_s:
            return None
        if not self._run_active(signals):
            return None
        if self._pending_requires_stop and not self._stopped_since_boundary:
            return None
        # A pending time/lap/track/session boundary should only fire once
        # the new run is actually at the start, not while the results
        # screen is still showing the previous run.
        if self._pending_requires_stop and not self._at_start(signals):
            return None

        reason = self._pending_reason
        self._last_change = now
        self._pending_reason = None
        self._pending_requires_stop = False
        self._stopped_since_boundary = False
        return StageEvent(reason)

    def _boundary_reason(self, prev: StageSignals,
                         cur: StageSignals) -> tuple[str, bool] | None:
        """Return ``(reason, requires_stop)`` for a detected boundary."""
        # pylint: disable=too-many-return-statements
        # Position swept from the end of the course back to the start
        # while moving: a new run/restart, fire immediately.
        if (prev.normalized_position >= self._position_reset_from
                and cur.normalized_position <= self._position_reset_to
                and cur.speed_kmh > 1.0):
            return "stage position reset", False

        # Stage/lap clock reset. A finish-line reset can look identical,
        # so require a stop before accepting it as the next run.
        if (prev.current_time_ms >= self._min_run_ms
                and cur.current_time_ms <= self._reset_below_ms):
            return "stage time reset", True
        if (prev.current_time_ms - cur.current_time_ms
                >= self._time_backstep_ms
                and cur.current_time_ms <= self._reset_below_ms):
            return "stage time reset", True

        if cur.completed_laps < prev.completed_laps:
            return "lap counter reset", True

        # Session went live after loading/pause with a near-zero clock:
        # a restart or a new stage. Require a stop to avoid treating a
        # mid-stage unpause as a new run.
        if (prev.status != _LIVE_STATUS and cur.status == _LIVE_STATUS
                and cur.current_time_ms <= self._reset_below_ms):
            return "session went live", True

        if prev.track and cur.track and cur.track != prev.track:
            return "track changed", True
        if (prev.track_configuration and cur.track_configuration
                and cur.track_configuration != prev.track_configuration):
            return "track configuration changed", True
        if prev.session != cur.session:
            return "session changed", True
        if prev.session_index != cur.session_index:
            return "session index changed", True
        return None

    def _run_active(self, signals: StageSignals) -> bool:
        """True once the new run is actually running, not just loading."""
        return signals.current_time_ms >= 2_000 or signals.speed_kmh >= 1.0

    def _at_start(self, signals: StageSignals) -> bool:
        """True when the new run is at/near the start line."""
        return (signals.current_time_ms <= 2_000
                or signals.normalized_position <= self._position_reset_to)
