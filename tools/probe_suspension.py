"""Probe AC Rally suspension-travel telemetry and stage-detection fields.

Run this on the Windows machine with AC Rally already in a stage. It
samples the physics block at a fixed rate (default 250 Hz) for a set
duration while you drive, then reports:

* the actual sampling rate and how often ``suspensionTravel`` changed;
* repeated-value / quantisation behaviour;
* suspension-velocity percentiles and the useful histogram range;
* the four low/high damping-zone percentages;
* transitions in the graphics fields the auto stage detector relies on
  (``iCurrentTime``, ``normalizedCarPosition``, ``session``,
  ``sessionIndex``, ``completedLaps``) and the static track name.

Example::

    python tools/probe_suspension.py --seconds 45

Optional CSV output for offline inspection::

    python tools/probe_suspension.py --seconds 45 --csv suspension.csv

The script is read-only against shared memory and must run on Windows.
"""
from __future__ import annotations

import argparse
import csv
import statistics
import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, "src")

try:
    from live_telemetry_evo.sources._win32_mapping import NamedMapping
    from live_telemetry_evo.sources.acc import (
        _SPageFileGraphic, _SPageFilePhysics, _SPageFileStatic,
        GRAPHICS_SIZE, GRAPHICS_TAG, PHYSICS_SIZE, PHYSICS_TAG,
        STATIC_SIZE, STATIC_TAG)
except Exception as exc:  # pragma: no cover - Windows-only tool
    print(f"Could not import the shared-memory reader: {exc}")
    print("Run this script on Windows, from the repository root.")
    raise SystemExit(2) from exc


WHEEL_IDS = ("FL", "FR", "RL", "RR")


def _percentile(values: list[float], fraction: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1,
                max(0, int(round(fraction * (len(ordered) - 1)))))
    return ordered[index]


def _open(tag: str, size: int) -> NamedMapping | None:
    try:
        return NamedMapping(tag, size)
    except OSError as exc:
        print(f"  {tag}: unavailable ({exc})")
        return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=float, default=30.0,
                        help="duration to sample (default 30 s)")
    parser.add_argument("--hz", type=float, default=250.0,
                        help="target sampling rate (default 250 Hz)")
    parser.add_argument("--csv", type=Path, default=None,
                        help="optional path for a raw sample CSV")
    args = parser.parse_args()

    physics_mm = _open(PHYSICS_TAG, PHYSICS_SIZE)
    graphics_mm = _open(GRAPHICS_TAG, GRAPHICS_SIZE)
    static_mm = _open(STATIC_TAG, STATIC_SIZE)
    if physics_mm is None:
        print("Physics mapping is required; is AC Rally running in a stage?")
        return 2

    prev_travel = [0.0] * 4
    prev_time: float | None = None
    samples = 0
    changed = [0] * 4
    repeated = [0] * 4
    velocities: list[list[float]] = [[] for _ in range(4)]
    quant_steps: list[list[float]] = [[] for _ in range(4)]
    delta_counts: list[Counter] = [Counter() for _ in range(4)]
    zone_counts = [[0, 0, 0, 0] for _ in range(4)]  # C-low, C-high, R-low, R-high
    travel_values: list[list[float]] = [[] for _ in range(4)]
    speed_values: list[float] = []

    graphics_seen: dict[str, object] = {}
    time_resets: list[tuple[float, int, int]] = []
    position_drops: list[tuple[float, float, float]] = []
    session_values: set[int] = set()
    session_index_values: set[int] = set()
    completed_laps_values: set[int] = set()
    status_values: set[int] = set()
    track_values: set[str] = set()
    last_static_check = -1.0

    rows_writer = None
    csv_file = None
    if args.csv is not None:
        csv_file = args.csv.open("w", newline="", encoding="utf-8")
        rows_writer = csv.writer(csv_file)
        rows_writer.writerow(["ts_mono", "speed_kmh",
                              "travel_FL", "travel_FR", "travel_RL", "travel_RR"])

    print(f"Sampling for {args.seconds:.0f} s at ~{args.hz:.0f} Hz. Drive now...")
    start = time.perf_counter()
    next_sample = start
    target_dt = 1.0 / max(1.0, args.hz)
    previous_graphics: tuple[int, float, int, int, int] | None = None
    last_graphics_tick = -1

    try:
        while True:
            now = time.perf_counter()
            if now - start >= args.seconds:
                break
            if now < next_sample:
                time.sleep(min(next_sample - now, 0.01))
                continue
            next_sample += target_dt

            try:
                phys = _SPageFilePhysics.from_buffer_copy(physics_mm.read(), 0)
            except (OSError, ValueError) as exc:
                print(f"physics read failed: {exc}")
                break

            travel = [float(phys.suspensionTravel[i]) for i in range(4)]
            speed = float(phys.speedKmh)
            speed_values.append(speed)

            dt = 0.0 if prev_time is None else now - prev_time
            if 0.0 < dt <= 0.25:
                for i in range(4):
                    delta = travel[i] - prev_travel[i]
                    if delta == 0.0:
                        repeated[i] += 1
                    else:
                        changed[i] += 1
                        step = abs(delta)
                        quant_steps[i].append(step)
                        delta_counts[i][round(delta, 7)] += 1
                        velocity = delta / dt * 1000.0  # mm/s
                        velocities[i].append(velocity)
                        if velocity > 100.0:
                            zone_counts[i][1] += 1
                        elif velocity > 0.0:
                            zone_counts[i][0] += 1
                        elif velocity < -100.0:
                            zone_counts[i][3] += 1
                        elif velocity < 0.0:
                            zone_counts[i][2] += 1
                samples += 1

            for i in range(4):
                travel_values[i].append(travel[i])
                prev_travel[i] = travel[i]
            prev_time = now

            if rows_writer is not None:
                rows_writer.writerow([f"{now - start:.5f}", f"{speed:.3f}",
                                      *[f"{v:.7f}" for v in travel]])

            # Graphics is HUD-rate; reading it every physics tick is
            # unnecessary. Sample it at ~10 Hz.
            graphics_tick = int(now * 10)
            if (graphics_mm is not None
                    and graphics_tick != last_graphics_tick):
                last_graphics_tick = graphics_tick
                try:
                    gr = _SPageFileGraphic.from_buffer_copy(
                        graphics_mm.read(), 0)
                except (OSError, ValueError):
                    gr = None
                if gr is not None:
                    current = int(gr.iCurrentTime)
                    position = float(gr.normalizedCarPosition)
                    session = int(gr.session)
                    session_index = int(gr.sessionIndex)
                    laps = int(gr.completedLaps)
                    status = int(gr.status)
                    session_values.add(session)
                    session_index_values.add(session_index)
                    completed_laps_values.add(laps)
                    status_values.add(status)
                    graphics_seen = {
                        "iCurrentTime": current,
                        "normalizedCarPosition": position,
                        "session": session,
                        "sessionIndex": session_index,
                        "completedLaps": laps,
                        "status": status,
                    }
                    if previous_graphics is not None:
                        old_time, old_pos, old_session, old_index, old_laps = (
                            previous_graphics)
                        if old_time > 5000 and current < 1500:
                            time_resets.append((now - start, old_time, current))
                        if old_pos - position > 0.5:
                            position_drops.append((now - start, old_pos, position))
                    previous_graphics = (current, position, session,
                                         session_index, laps)

            # Static changes rarely (car/track); poll once a second so a
            # stage/track change shows up in the report.
            second = int(now - start)
            if static_mm is not None and second != last_static_check:
                last_static_check = second
                try:
                    st = _SPageFileStatic.from_buffer_copy(
                        static_mm.read(), 0)
                    track = (st.track or "").strip()
                    if track:
                        track_values.add(track)
                except (OSError, ValueError):
                    pass
    finally:
        if csv_file is not None:
            csv_file.close()
        for mm in (physics_mm, graphics_mm, static_mm):
            if mm is not None:
                mm.close()

    elapsed = time.perf_counter() - start
    print()
    print("=" * 70)
    print(f"Duration: {elapsed:.2f} s   physics iterations: {samples}   "
          f"effective: {samples / elapsed if elapsed > 0 else 0:.1f} Hz")
    if speed_values:
        print(f"Speed: min {min(speed_values):.1f}  max {max(speed_values):.1f} km/h")
    if samples == 0:
        print("No usable samples. Was the car moving and the game in a stage?")
        return 1

    print()
    print("Per-wheel suspension travel / velocity")
    for i, wid in enumerate(WHEEL_IDS):
        values = velocities[i]
        intervals = changed[i] + repeated[i]
        repeat_pct = (repeated[i] * 100.0 / intervals) if intervals else 0.0
        print(f"  {wid}: travel {min(travel_values[i]):.4f}..{max(travel_values[i]):.4f} m"
              f"  changed {changed[i]}/{intervals} ({100.0 - repeat_pct:.1f}%)")
        if not values:
            print("       no non-zero movement")
            continue
        abs_values = [abs(v) for v in values]
        steps = quant_steps[i]
        print(f"       velocity mm/s: min {min(values):+.1f}  max {max(values):+.1f}"
              f"  mean {statistics.fmean(values):+.1f}")
        print(f"       abs p1 {_percentile(abs_values, .01):.1f}"
              f"  p5 {_percentile(abs_values, .05):.1f}"
              f"  p50 {_percentile(abs_values, .50):.1f}"
              f"  p95 {_percentile(abs_values, .95):.1f}"
              f"  p99 {_percentile(abs_values, .99):.1f}"
              f"  max {max(abs_values):.1f}")
        print(f"       position step min {min(steps):.7f} m"
              f"  ({(min(steps) * 1000):.4f} mm)")
        common = ", ".join(f"{d:+.6f} m x{n}"
                           for d, n in delta_counts[i].most_common(4))
        print(f"       common deltas: {common}")

        total_zone = sum(zone_counts[i])
        if total_zone:
            c_low, c_high, r_low, r_high = zone_counts[i]
            print(f"       zones: C low {c_low * 100.0 / total_zone:.1f}%"
                  f"  C high {c_high * 100.0 / total_zone:.1f}%"
                  f"  R low {r_low * 100.0 / total_zone:.1f}%"
                  f"  R high {r_high * 100.0 / total_zone:.1f}%")

    print()
    print("Stage-detection fields")
    if graphics_mm is None:
        print("  graphics block unavailable")
    else:
        print(f"  latest: {graphics_seen}")
        print(f"  session values seen: {sorted(session_values)}")
        print(f"  sessionIndex values seen: {sorted(session_index_values)}")
        print(f"  completedLaps values seen: {sorted(completed_laps_values)}")
        print(f"  status values seen: {sorted(status_values)}")
        print(f"  track values seen: {sorted(track_values)}")
        if time_resets:
            print(f"  time resets (t, old_ms, new_ms): {time_resets[:10]}")
        else:
            print("  time resets: none observed")
        if position_drops:
            print(f"  position drops >0.5 (t, old, new): {position_drops[:10]}")
        else:
            print("  position drops >0.5: none observed")

    if static_mm is not None:
        try:
            st = _SPageFileStatic.from_buffer_copy(static_mm.read(), 0)
            track = (st.track or "").strip()
            config = (st.trackConfiguration or "").strip()
            track_values.add(track)
            print(f"  static track={track!r} config={config!r}")
            print(f"  suspensionMaxTravel="
                  f"{[round(float(st.suspensionMaxTravel[i]), 4) for i in range(4)]}")
        except (OSError, ValueError) as exc:
            print(f"  static read failed: {exc}")

    if args.csv is not None:
        print(f"  raw samples written to {args.csv}")

    print()
    print("Interpretation")
    print("  - If 'changed' is near 100 %, the game updates travel every tick.")
    print("  - If the position step is coarse relative to your motion, the game")
    print("    quantises travel; raise the polling rate or widen the bins.")
    print("  - The p99/max values suggest the useful x-axis range. The default")
    print("    accumulator range is +/-500 mm/s; default display is +/-300 mm/s.")
    print("  - Drive a stage normally. If no time reset / position drop /")
    print("    track change appears, auto stage detection will rely on the")
    print("    fields that did change (or the manual reset hotkey).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
