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
        event = detector.update(StageSignals(current_time_ms=0,
                                             normalized_position=1.0,
                                             track="A", session=1,
                                             speed_kmh=55.0), 2.0)
        self.assertIsNone(event)

    def test_track_change_at_finish_waits_for_start(self) -> None:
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
        # The new run reaches the start line.
        event = detector.update(StageSignals(current_time_ms=0,
                                             normalized_position=0.0,
                                             track="B", session=1,
                                             speed_kmh=0.0), 3.0)
        self.assertIsNotNone(event)
        self.assertEqual(event.reason, "track changed")

    def test_time_reset_near_start_fires(self) -> None:
        detector = StageChangeDetector()
        detector.update(StageSignals(current_time_ms=1000,
                                     normalized_position=0.0,
                                     track="A", session=1,
                                     speed_kmh=0.0), 0.0)
        detector.update(StageSignals(current_time_ms=60000,
                                     normalized_position=0.95,
                                     track="A", session=1,
                                     speed_kmh=60.0), 1.0)
        event = detector.update(StageSignals(current_time_ms=0,
                                             normalized_position=0.0,
                                             track="A", session=1,
                                             speed_kmh=0.0), 2.0)
        self.assertIsNotNone(event)
        self.assertIn("time reset", event.reason)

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
