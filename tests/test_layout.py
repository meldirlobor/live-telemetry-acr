from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from live_telemetry_evo.layout import compute_layout  # noqa: E402


class LayoutTests(unittest.TestCase):
    def test_damper_is_centered_and_on_screen(self) -> None:
        layout = compute_layout(1920, 1080)
        d = layout.damper
        self.assertGreater(d.w, 0)
        self.assertGreater(d.h, 0)
        self.assertGreaterEqual(d.x, 0)
        self.assertGreaterEqual(d.y, 0)
        self.assertLessEqual(d.x + d.w, 1920)
        self.assertLessEqual(d.y + d.h, 1080)
        self.assertAlmostEqual(d.x + d.w / 2.0, 960.0, delta=1.0)
        self.assertAlmostEqual(d.y + d.h / 2.0, 540.0, delta=1.0)

    def test_damper_fits_between_wheel_columns(self) -> None:
        for width, height in ((1920, 1080), (2560, 1440), (1280, 720)):
            layout = compute_layout(width, height)
            left = layout.wheels["FL"]
            right = layout.wheels["FR"]
            gap = right.x - (left.x + left.w)
            self.assertLessEqual(layout.damper.w, gap,
                                 msg=f"{width}x{height} damper wider than gap")

    def test_small_screen_downscales_everything(self) -> None:
        layout = compute_layout(640, 480)
        self.assertLessEqual(layout.damper.x + layout.damper.w, 640)
        self.assertLessEqual(layout.damper.y + layout.damper.h, 480)
        self.assertLessEqual(layout.wheels["FR"].x + layout.wheels["FR"].w, 640)
        self.assertLessEqual(layout.wheels["RR"].y + layout.wheels["RR"].h, 480)


if __name__ == "__main__":
    unittest.main()
