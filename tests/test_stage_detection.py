from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from live_telemetry_evo.stage_detection import (  # noqa: E402
    StageChangeDetector, StageSignals)


class StageDetectionTests(unittest.TestCase):
    def test_no_event_without_a_baseline_change(self) -> None:
        detector = StageChangeDetector()
        first = StageSignals(current_time_ms=1000, normalized_position=0.0,
                             track="A", session=1, speed_kmh=0.0)
        self.assertIsNone(detector.update(first, 0.0))
        self.assertIsNone(detector.update(first, 1.0))

    def test_finish_line_time_reset_does_not_reset(self) -> None:
        detector = StageChangeDetector()
        detector.update(StageSignals(current_time_ms=1000,
                                     normalized_position=0.0,
                                     track="A", session=1,
                                     speed_kmh=0.0), 0.0)
        detector.update(StageSignals(current_time_ms=60000,
                                     normalized_position=1.0,
                                     track="A", session=1,
                                     speed_kmh=60.0), 1.0)
        # Time reset on the finish line while still moving: candidate is
        # held until the car stops and the next run starts.
        event = detector.update(StageSignals(current_time_ms=0,
                                             normalized_position=1.0,
                                             track="A", session=1,
                                             speed_kmh=55.0), 2.0)
        self.assertIsNone(event)
        self.assertEqual(detector.pending_reason, "stage time reset")

    def test_time_reset_at_rest_fires_when_car_moves(self) -> None:
        detector = StageChangeDetector()
        detector.update(StageSignals(current_time_ms=1000,
                                     normalized_position=0.0,
                                     track="A", session=1,
                                     speed_kmh=0.0), 0.0)
        detector.update(StageSignals(current_time_ms=60000,
                                     normalized_position=0.95,
                                     track="A", session=1,
                                     speed_kmh=60.0), 1.0)
        # Session restarted: clock reset, car stationary at the start.
        event = detector.update(StageSignals(current_time_ms=0,
                                             normalized_position=0.0,
                                             track="A", session=1,
                                             speed_kmh=0.0), 2.0)
        self.assertIsNone(event)
        self.assertEqual(detector.pending_reason, "stage time reset")
        # Driver launches.
        event = detector.update(StageSignals(current_time_ms=300,
                                             normalized_position=0.02,
                                             track="A", session=1,
                                             speed_kmh=15.0), 3.0)
        self.assertIsNotNone(event)
        self.assertIn("time reset", event.reason)

    def test_track_change_at_finish_waits_for_new_start(self) -> None:
        detector = StageChangeDetector()
        detector.update(StageSignals(current_time_ms=1000,
                                     normalized_position=0.0,
                                     track="A", session=1,
                                     speed_kmh=0.0), 0.0)
        detector.update(StageSignals(current_time_ms=60000,
                                     normalized_position=0.95,
                                     track="A", session=1,
                                     speed_kmh=60.0), 1.0)
        # New stage is loading, but the old results screen is still up.
        event = detector.update(StageSignals(current_time_ms=60000,
                                             normalized_position=1.0,
                                             track="B", session=1,
                                             speed_kmh=55.0), 2.0)
        self.assertIsNone(event)
        self.assertEqual(detector.pending_reason, "track changed")
        # The new run reaches the start line and launches.
        event = detector.update(StageSignals(current_time_ms=300,
                                             normalized_position=0.02,
                                             track="B", session=1,
                                             speed_kmh=10.0), 3.0)
        self.assertIsNotNone(event)
        self.assertIn(event.reason, ("track changed", "stage position reset"))

    def test_position_sweep_is_a_strong_signal(self) -> None:
        detector = StageChangeDetector()
        detector.update(StageSignals(current_time_ms=1000,
                                     normalized_position=0.0,
                                     track="A", session=1,
                                     speed_kmh=0.0), 0.0)
        detector.update(StageSignals(current_time_ms=60000,
                                     normalized_position=0.80,
                                     track="A", session=1,
                                     speed_kmh=60.0), 1.0)
        event = detector.update(StageSignals(current_time_ms=61000,
                                             normalized_position=0.02,
                                             track="A", session=1,
                                             speed_kmh=50.0), 2.0)
        self.assertIsNotNone(event)
        self.assertEqual(event.reason, "stage position reset")

    def test_session_live_transition_is_a_boundary(self) -> None:
        detector = StageChangeDetector()
        detector.update(StageSignals(current_time_ms=0,
                                     normalized_position=0.0,
                                     status=0,
                                     track="A", session=1,
                                     speed_kmh=0.0), 0.0)
        # Loading -> live, at the start line.
        event = detector.update(StageSignals(current_time_ms=0,
                                             normalized_position=0.0,
                                             status=2,
                                             track="A", session=1,
                                             speed_kmh=0.0), 1.0)
        self.assertIsNone(event)
        self.assertEqual(detector.pending_reason, "session went live")
        event = detector.update(StageSignals(current_time_ms=500,
                                             normalized_position=0.02,
                                             status=2,
                                             track="A", session=1,
                                             speed_kmh=8.0), 2.0)
        self.assertIsNotNone(event)
        self.assertEqual(event.reason, "session went live")

    def test_lap_counter_reset_is_a_boundary(self) -> None:
        detector = StageChangeDetector()
        detector.update(StageSignals(current_time_ms=60000,
                                     normalized_position=0.95,
                                     completed_laps=3,
                                     track="A", session=1,
                                     speed_kmh=50.0), 0.0)
        detector.update(StageSignals(current_time_ms=61000,
                                     normalized_position=0.3,
                                     completed_laps=0,
                                     track="A", session=1,
                                     speed_kmh=0.0), 1.0)
        self.assertEqual(detector.pending_reason, "lap counter reset")
        event = detector.update(StageSignals(current_time_ms=62000,
                                             normalized_position=0.02,
                                             completed_laps=0,
                                             track="A", session=1,
                                             speed_kmh=10.0), 2.0)
        self.assertIsNotNone(event)
        self.assertEqual(event.reason, "lap counter reset")

    def test_debounce_suppresses_second_event(self) -> None:
        detector = StageChangeDetector()
        detector.update(StageSignals(current_time_ms=1000,
                                     normalized_position=0.0,
                                     track="A", session=1,
                                     speed_kmh=0.0), 0.0)
        detector.update(StageSignals(current_time_ms=60000,
                                     normalized_position=0.80,
                                     track="A", session=1,
                                     speed_kmh=60.0), 1.0)
        first = detector.update(StageSignals(current_time_ms=61000,
                                             normalized_position=0.02,
                                             track="A", session=1,
                                             speed_kmh=50.0), 2.0)
        self.assertIsNotNone(first)
        # Immediately another apparent reset that would otherwise fire:
        # first move the position back up, then sweep it down again.
        detector.update(StageSignals(current_time_ms=62000,
                                     normalized_position=0.80,
                                     track="A", session=1,
                                     speed_kmh=50.0), 2.1)
        second = detector.update(StageSignals(current_time_ms=63000,
                                              normalized_position=0.02,
                                              track="A", session=1,
                                              speed_kmh=50.0), 2.5)
        self.assertIsNone(second)


if __name__ == "__main__":
    unittest.main()
