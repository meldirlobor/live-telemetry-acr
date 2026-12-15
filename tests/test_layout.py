from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from live_telemetry_evo.layout import compute_layout  # noqa: E402


class LayoutTests(unittest.TestCase):
    def test_widgets_are_on_screen_and_damper_clear_of_suspensions(self) -> None:
        for width, height in ((1920, 1080), (2560, 1440), (1280, 720)):
            layout = compute_layout(width, height)
            for placement in (layout.engine, layout.inputs, layout.damper,
                              layout.suspensions, layout.config):
                self.assertGreater(placement.w, 0)
                self.assertGreater(placement.h, 0)
                self.assertGreaterEqual(placement.x, 0)
                self.assertGreaterEqual(placement.y, 0)
                self.assertLessEqual(placement.x + placement.w, width)
                self.assertLessEqual(placement.y + placement.h, height)
            self.assertLessEqual(layout.damper.x + layout.damper.w,
                                 layout.suspensions.x,
                                 msg=f"{width}x{height} damper overlaps suspensions")

    def test_combined_suspensions_is_two_by_two_wheel_size(self) -> None:
        layout = compute_layout(1920, 1080)
        self.assertGreater(layout.suspensions.w, layout.damper.w)
        self.assertAlmostEqual(layout.suspensions.w / layout.suspensions.h,
                               1024.0 / 632.0, places=2)

    def test_per_widget_multipliers_change_only_their_widget(self) -> None:
        base = compute_layout(1920, 1080)
        bigger = compute_layout(1920, 1080,
                                damper_multiplier=1.0,
                                suspensions_multiplier=1.0)
        self.assertGreater(bigger.damper.w, base.damper.w)
        self.assertGreater(bigger.suspensions.w, base.suspensions.w)
        self.assertEqual(bigger.engine.w, base.engine.w)

    def test_small_screen_downscales_everything(self) -> None:
        layout = compute_layout(640, 480)
        for placement in (layout.engine, layout.damper,
                          layout.suspensions, layout.config):
            self.assertLessEqual(placement.x + placement.w, 640)
            self.assertLessEqual(placement.y + placement.h, 480)


if __name__ == "__main__":
    unittest.main()
