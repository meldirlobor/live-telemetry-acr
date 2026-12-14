from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from live_telemetry_evo.frame_bus import FrameBus  # noqa: E402
from live_telemetry_evo.telemetry import TelemetryFrame  # noqa: E402


class FrameBusTests(unittest.TestCase):
    def test_listener_sees_every_published_frame(self) -> None:
        bus = FrameBus()
        seen: list[tuple[float, float]] = []

        def listener(frame: TelemetryFrame, now: float) -> None:
            seen.append((now, frame.engine.speed_kmh))

        bus.add_listener(listener)
        for speed in (10.0, 20.0, 30.0):
            frame = TelemetryFrame()
            frame.engine.speed_kmh = speed
            bus.publish(frame)

        self.assertEqual(len(seen), 3)
        self.assertEqual([speed for _, speed in seen], [10.0, 20.0, 30.0])
        self.assertLess(seen[0][0], seen[-1][0] + 1.0)
        self.assertEqual(bus.latest().engine.speed_kmh, 30.0)

    def test_latest_is_a_snapshot_not_the_source_frame(self) -> None:
        bus = FrameBus()
        frame = TelemetryFrame()
        frame.engine.speed_kmh = 42.0
        bus.publish(frame)
        frame.engine.speed_kmh = 99.0
        self.assertEqual(bus.latest().engine.speed_kmh, 42.0)


if __name__ == "__main__":
    unittest.main()
