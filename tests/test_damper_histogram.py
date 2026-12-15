from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from live_telemetry_evo.damper_histogram import (  # noqa: E402
    DamperHistogram, combine_bins)
from live_telemetry_evo.telemetry import TelemetryFrame, WHEEL_IDS  # noqa: E402


class DamperHistogramTests(unittest.TestCase):
    def _frame(self, speed: float = 100.0) -> TelemetryFrame:
        frame = TelemetryFrame()
        frame.engine.speed_kmh = speed
        return frame

    def _set_velocity(self, frame: TelemetryFrame, meters_per_second: float) -> None:
        for wid in WHEEL_IDS:
            frame.wheels[wid].susp_vel = meters_per_second

    def test_bin_and_zone_placement(self) -> None:
        hist = DamperHistogram(
            v_min_mm_s=-100.0, v_max_mm_s=100.0,
            bin_width_mm_s=10.0, low_high_split_mm_s=50.0)
        frame = self._frame()
        frame.wheels["FL"].susp_vel = 0.020   # +20 mm/s low bump
        frame.wheels["FR"].susp_vel = 0.080   # +80 mm/s high bump
        frame.wheels["RL"].susp_vel = -0.020  # -20 mm/s low rebound
        frame.wheels["RR"].susp_vel = -0.080  # -80 mm/s high rebound
        hist.update(frame, 0.0)

        snap = hist.snapshot()
        fl = snap.wheels["FL"]
        self.assertEqual(fl.total, 1)
        self.assertEqual(fl.counts[12], 1)  # (20 - (-100)) / 10
        self.assertEqual(fl.bump_low_pct, 100.0)
        self.assertEqual(fl.bump_high_pct, 0.0)

        fr = snap.wheels["FR"]
        self.assertEqual(fr.counts[18], 1)
        self.assertEqual(fr.bump_high_pct, 100.0)

        rl = snap.wheels["RL"]
        self.assertEqual(rl.counts[8], 1)
        self.assertEqual(rl.rebound_low_pct, 100.0)

        rr = snap.wheels["RR"]
        self.assertEqual(rr.counts[2], 1)
        self.assertEqual(rr.rebound_high_pct, 100.0)

    def test_zero_velocity_is_binned_but_excluded_from_zones(self) -> None:
        hist = DamperHistogram(
            v_min_mm_s=-100.0, v_max_mm_s=100.0,
            bin_width_mm_s=10.0, low_high_split_mm_s=50.0)
        frame = self._frame()
        self._set_velocity(frame, 0.0)
        hist.update(frame, 0.0)
        wheel = hist.snapshot().wheels["FL"]
        self.assertEqual(wheel.total, 1)
        self.assertEqual(wheel.counts[10], 1)
        self.assertEqual(wheel.bump_low_pct, 0.0)
        self.assertEqual(wheel.bump_pct + wheel.rebound_pct, 0.0)

    def test_zones_sum_to_100_over_nonzero_samples(self) -> None:
        hist = DamperHistogram(
            v_min_mm_s=-100.0, v_max_mm_s=100.0,
            bin_width_mm_s=10.0, low_high_split_mm_s=50.0)
        frame = self._frame()
        self._set_velocity(frame, 0.0)
        hist.update(frame, 0.0)
        self._set_velocity(frame, 0.020)
        hist.update(frame, 0.01)
        wheel = hist.snapshot().wheels["FL"]
        self.assertEqual(wheel.total, 2)
        self.assertEqual(wheel.bump_low_pct, 100.0)
        self.assertEqual(wheel.bump_pct + wheel.rebound_pct, 100.0)

    def test_moving_only_skips_parked_frames(self) -> None:
        hist = DamperHistogram(moving_only=True)
        parked = self._frame(speed=0.0)
        self._set_velocity(parked, 0.1)
        hist.update(parked, 0.0)
        self.assertEqual(hist.snapshot().total_samples, 0)

        moving = self._frame(speed=50.0)
        self._set_velocity(moving, 0.1)
        hist.update(moving, 0.01)
        self.assertEqual(hist.snapshot().total_samples, 1)

    def test_effective_rate(self) -> None:
        hist = DamperHistogram()
        frame = self._frame()
        self._set_velocity(frame, 0.05)
        for index in range(3):
            hist.update(frame, index * 0.01)
        snap = hist.snapshot()
        self.assertEqual(snap.total_samples, 3)
        self.assertAlmostEqual(snap.effective_hz, 100.0, places=6)

    def test_overflow_is_clamped_and_flagged(self) -> None:
        hist = DamperHistogram(
            v_min_mm_s=-100.0, v_max_mm_s=100.0,
            bin_width_mm_s=10.0)
        frame = self._frame()
        frame.wheels["FL"].susp_vel = 0.200   # +200 mm/s
        frame.wheels["FR"].susp_vel = -0.200  # -200 mm/s
        hist.update(frame, 0.0)
        snap = hist.snapshot()
        self.assertEqual(snap.wheels["FL"].overflow_high, 1)
        self.assertEqual(snap.wheels["FL"].counts[-1], 1)
        self.assertEqual(snap.wheels["FR"].overflow_low, 1)
        self.assertEqual(snap.wheels["FR"].counts[0], 1)

    def test_stage_change_resets_by_default(self) -> None:
        hist = DamperHistogram(
            v_min_mm_s=-100.0, v_max_mm_s=100.0,
            bin_width_mm_s=10.0, low_high_split_mm_s=50.0)
        frame = self._frame()
        self._set_velocity(frame, 0.08)
        hist.update(frame, 0.0)
        self.assertEqual(hist.snapshot().wheels["FL"].total, 1)

        frame.stage_epoch += 1
        self._set_velocity(frame, 0.02)
        hist.update(frame, 0.01)
        snap = hist.snapshot()
        self.assertEqual(snap.reset_reason, "new stage")
        self.assertEqual(snap.wheels["FL"].total, 1)
        self.assertEqual(snap.wheels["FL"].counts[12], 1)

    def test_stage_reset_can_be_disabled(self) -> None:
        hist = DamperHistogram(auto_reset_stage=False)
        frame = self._frame()
        self._set_velocity(frame, 0.08)
        hist.update(frame, 0.0)
        frame.stage_epoch += 1
        hist.update(frame, 0.01)
        self.assertEqual(hist.snapshot().wheels["FL"].total, 2)

    def test_car_change_resets_even_with_stage_reset_disabled(self) -> None:
        hist = DamperHistogram(auto_reset_stage=False)
        frame = self._frame()
        self._set_velocity(frame, 0.08)
        hist.update(frame, 0.0)
        frame.car_epoch += 1
        hist.update(frame, 0.01)
        snap = hist.snapshot()
        self.assertEqual(snap.reset_reason, "car change")
        self.assertEqual(snap.wheels["FL"].total, 1)

    def test_motion_ratio_scales_velocity(self) -> None:
        hist = DamperHistogram(
            v_min_mm_s=-200.0, v_max_mm_s=200.0,
            bin_width_mm_s=10.0, low_high_split_mm_s=50.0,
            motion_ratio=2.0)
        frame = self._frame()
        self._set_velocity(frame, 0.1)  # 100 mm/s wheel -> 50 mm/s shaft
        hist.update(frame, 0.0)
        snap = hist.snapshot()
        self.assertAlmostEqual(snap.wheels["FL"].current_mm_s, 50.0)
        self.assertEqual(snap.wheels["FL"].bump_pct, 100.0)

    def test_manual_reset_clears_counts(self) -> None:
        hist = DamperHistogram()
        frame = self._frame()
        self._set_velocity(frame, 0.05)
        hist.update(frame, 0.0)
        hist.reset("manual")
        snap = hist.snapshot()
        self.assertEqual(snap.total_samples, 0)
        self.assertEqual(snap.reset_reason, "manual")
        self.assertEqual(snap.wheels["FL"].total, 0)

    def test_front_rear_compression_extension_splits(self) -> None:
        hist = DamperHistogram(
            v_min_mm_s=-200.0, v_max_mm_s=200.0,
            bin_width_mm_s=10.0)
        hist.set_splits({
            "front_compression": 50.0,
            "front_extension": 100.0,
            "rear_compression": 75.0,
            "rear_extension": 25.0,
        })
        frame = self._frame()
        frame.wheels["FL"].susp_vel = 0.080   # front comp high (>50)
        frame.wheels["FR"].susp_vel = 0.030   # front comp low
        frame.wheels["RL"].susp_vel = 0.080   # rear comp high (>75)
        frame.wheels["RR"].susp_vel = -0.080  # rear ext high (>25)
        hist.update(frame, 0.0)
        snap = hist.snapshot()
        self.assertEqual(snap.wheels["FL"].compression_split_mm_s, 50.0)
        self.assertEqual(snap.wheels["FL"].extension_split_mm_s, 100.0)
        self.assertEqual(snap.wheels["RL"].compression_split_mm_s, 75.0)
        self.assertEqual(snap.wheels["RL"].extension_split_mm_s, 25.0)
        self.assertEqual(snap.wheels["FL"].bump_high_pct, 100.0)
        self.assertEqual(snap.wheels["FR"].bump_low_pct, 100.0)
        self.assertEqual(snap.wheels["RL"].bump_high_pct, 100.0)
        self.assertEqual(snap.wheels["RR"].rebound_high_pct, 100.0)

        frame = self._frame()
        frame.wheels["FL"].susp_vel = -0.080   # front ext low (<100)
        frame.wheels["FR"].susp_vel = -0.120   # front ext high (>100)
        frame.wheels["RL"].susp_vel = -0.020   # rear ext low (<25)
        frame.wheels["RR"].susp_vel = 0.070    # rear comp low (<75)
        hist.update(frame, 0.01)
        snap = hist.snapshot()
        self.assertAlmostEqual(snap.wheels["FL"].rebound_low_pct, 50.0)
        self.assertAlmostEqual(snap.wheels["FL"].rebound_high_pct, 0.0)
        self.assertAlmostEqual(snap.wheels["FR"].rebound_high_pct, 50.0)
        self.assertAlmostEqual(snap.wheels["FR"].rebound_low_pct, 0.0)
        self.assertAlmostEqual(snap.wheels["RL"].rebound_low_pct, 50.0)
        self.assertAlmostEqual(snap.wheels["RR"].rebound_high_pct, 50.0)
        self.assertAlmostEqual(snap.wheels["RR"].bump_low_pct, 50.0)

    def test_set_split_updates_front_only(self) -> None:
        hist = DamperHistogram(
            v_min_mm_s=-200.0, v_max_mm_s=200.0,
            bin_width_mm_s=10.0, low_high_split_mm_s=50.0)
        hist.set_split("front_extension", 120.0)
        hist.set_split("unknown", 999.0)  # ignored
        snap = hist.snapshot()
        self.assertEqual(snap.wheels["FL"].extension_split_mm_s, 120.0)
        self.assertEqual(snap.wheels["FR"].extension_split_mm_s, 120.0)
        self.assertEqual(snap.wheels["RL"].extension_split_mm_s, 50.0)
        self.assertEqual(snap.wheels["RR"].compression_split_mm_s, 50.0)

    def test_combine_bins_keeps_single_bins(self) -> None:
        self.assertEqual(combine_bins((1, 2, 3), 1), (1, 2, 3))

    def test_combine_bins_sums_pairs(self) -> None:
        self.assertEqual(combine_bins((1, 2, 3, 4, 5), 2), (3, 7, 5))

    def test_combine_bins_keeps_partial_tail(self) -> None:
        self.assertEqual(combine_bins((1, 2, 3, 4, 5), 4), (10, 5))


if __name__ == "__main__":
    unittest.main()
