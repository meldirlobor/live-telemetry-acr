# Damper histogram

The damper-histogram panel accumulates the first derivative of each
wheel's suspension travel over a stage and plots the distribution of
suspension velocities. It is intended to answer three questions:

1. How much time is spent in low-speed vs high-speed movement?
2. Is the car biased toward compression (bump) or extension (rebound)?
3. Do the four corners see similar activity, and does a damper change
   actually move the distribution?

It is a comparison and change-detection tool, as described in the
motorsport data-analysis literature. It does **not** directly tell you
how many clicks of bump or rebound to run.

## Signal chain

```
AC Rally suspensionTravel[4]  (metres, + = compression)
        │
        ▼
SuspensionVelocityTracker        (sources/base.py: _publish)
  v = Δtravel / Δt               → WheelData.susp_vel (m/s)
        │
        ▼
FrameBus.publish                  (includes wheels.*.susp_vel in CSV)
        │
        ▼
DamperHistogram.update            (worker thread, every polled frame)
        │
        ▼
DamperHistogramView.set_snapshot  (UI thread, display refresh rate)
```

The derivative is computed once, in the telemetry source, not in the
widget. That matters because the UI repaints at the monitor rate while
the source can poll at 250 Hz; computing in the widget would throw away
most of the samples.

## Units and sign

- `susp_vel` is metres per second in `WheelData`.
- The histogram converts it to **millimetres per second**.
- Positive = compression / bump.
- Negative = extension / rebound.

The value is **suspension/wheel velocity**, not damper-shaft velocity.
Shared memory publishes suspension travel and no motion ratio. If a
car's motion ratio is known, `DamperHistogram.set_motion_ratio()` can
divide the wheel velocity by it to estimate shaft velocity, but the
widget deliberately leaves the ratio at `1.0` and labels the axis as
suspension velocity.

## Bins and zones

The accumulator (`damper_histogram.py`) always stores the full
±500 mm/s range in 5 mm/s bins (200 bins) so the Configuration Widget's
horizontal scale can be changed without clearing collected data:

| Constant | Default | Meaning |
| --- | --- | --- |
| `V_MIN_MM_S` | −500 | accumulator left edge |
| `V_MAX_MM_S` | +500 | accumulator right edge |
| `BIN_WIDTH_MM_S` | 5 | internal bin width |
| `LOW_HIGH_SPLIT_MM_S` | 150 | default split (0.150 m/s) |
| `SPLIT_KEYS` | front/rear × compression/extension | four split keys |

The widget displays the selected ±limit (default ±300 mm/s from the
Configuration Widget). Samples outside the visible range are clamped
into the edge bins and marked with `<` / `>`. The four-zone percentages
are computed from the full stored bins using the front/rear splits.
For a front wheel the thresholds are the Front Split Compression and
Front Split Extension values; for a rear wheel they are the Rear Split
Compression and Rear Split Extension values:

- low-speed compression: `0 < v ≤ comp_split`
- high-speed compression: `v > comp_split`
- low-speed extension/rebound: `-ext_split ≤ v < 0`
- high-speed extension/rebound: `v < -ext_split`

There are four axle/direction splits — front compression, front
extension, rear compression and rear extension — each editable in
0.025 m/s steps from 0.050 to 0.250 m/s (default 0.150 m/s).
Percentages are over non-zero moving samples, so they sum to 100. A
sample at exactly zero appears in the zero bin of the chart but is
excluded from the four-zone summary (it is neither compression nor
extension). The panel prints `R lo/hi` on the left (negative velocity)
and `C lo/hi` on the right (positive velocity), matching the bars above
them.

## Display options

All of these are controlled from the **Configuration Widget** (the tray
retains shortcuts for a few common values).

- **Size** — XS/S/M/L/XL per widget (default M). The global Size tray
  control / `Ctrl+Shift+S` sets every widget's size.
- **Transparency** — 0…100 % in 10 % steps (default 100 % = opaque) for
  the whole damper panel. Implemented with a widget opacity effect, so
  the background, bars, text and controls fade together. The damper
  background itself is painted opaque so 100 % is genuinely opaque.
  The tray **Data → Damper transparency** submenu shares this value; there
  is no separate global window opacity to compound with it.
- **Bar Size** — `0 (No Bars)` or `0.005 m/s` … `0.050 m/s` in
  0.005 m/s steps (default `0.050 m/s`). Each width aggregates the
  corresponding number of 5 mm/s accumulator bins for display (1 to 10
  bins); `0` hides the bars while keeping the axes, zones and markers.
  This is display-only: it never clears or rebins the accumulated data.
- **Horizontal Scale** — ±100, ±200, ±300, ±400 or ±500 mm/s (default
  ±300 mm/s). Changing the scale is display-only; the accumulator
  stores the full ±500 mm/s range.
- **Vertical Scale** — fixed 20 %…50 % in 5 % steps (default 20 %);
  `Auto` remains available from the tray's Damper scale submenu (tallest
  bin, 2 % floor).
- **Front/Rear splits** — **Front Split Compression**, **Front Split
  Extension**, **Rear Split Compression** and **Rear Split Extension**
  each from 0.050 to 0.250 m/s in 0.025 m/s steps (default 0.150 m/s).
  The threshold lines and zone summary use the values immediately; the
  histogram is not cleared.
- **Reset button** — the circular-arrow button at the top-right of the
  panel clears the histogram without opening the tray. It is hidden when
  the HUD is mirrored to VR (use `Ctrl+Shift+H` there).

## Sampling rate

The literature recommends at least 200 Hz for suspension-position data,
preferably 500 Hz, because high-speed damper events are short. The
overlay offers 250 Hz in **Data → Polling Hz**. The source timers use
`QTimer.PreciseTimer` so Windows does not batch the ~4 ms interval to
the default ~16 ms timer granularity.

The widget displays the **measured** rate, not the requested one. If it
shows amber ("set Polling Hz to 250"), the histogram's high-speed bins
are not trustworthy. The accumulator is fed on the polling thread, so
the UI refresh rate does not limit it.

## Accumulation window

- Only moving samples (`speed_kmh ≥ 1`) are accumulated. Parked time
  would otherwise fill the zero bin and look like a permanent bump bias.
- The histogram resets on a new source connection, a car change, and a
  detected new run (if **Data → Damper auto-reset** is on).
- Manual reset: **Data → Reset damper histogram**, `Ctrl+Shift+H`, or the
  circular-arrow button on the panel.
- The data is in memory only. It is not written to `positions.json` and
  is not persisted across restarts.

### Auto stage detection

AC Rally does not expose a single "stage started" flag. The source
combines several graphics/static signals (`stage_detection.py`):

- normalised position sweeping back toward the start while moving;
- stage clock resetting, lap counter resetting;
- track / track-configuration / session / session-index changes;
- the session status transitioning to live near a zero clock.

A position sweep fires immediately. The other signals are held as
*pending* until the car has stopped once and then started the new run.
That prevents the results screen from wiping the just-completed stage's
histogram, while still catching a session restart where the car sits at
the start line before launching. Every candidate and confirmation is
logged (`stage boundary candidate (...)` / `new stage confirmed (...)`),
so a missed or false reset can be diagnosed from `logs/session.log`. If
it false-triggers on your build, turn **Damper auto-reset** off and use
the manual reset.

`tools/probe_suspension.py` prints the stage-detection fields (including
`status`, session/index, completed laps, track and any time/position
resets) so the heuristics can be checked against the real game.

## Reading the graph

- A symmetric, bell-shaped distribution with similar front/rear shapes
  is the theoretical starting point.
- More time in compression than rebound means the car is spending more
  time being pushed down (or the body is settling slowly). More time in
  rebound is the opposite.
- A change that increases damping in one zone usually reduces the time
  in that zone and moves it into the opposite zone.
- Compare the shape before/after a setup change, not the absolute
  percentages. The histogram is most useful as an A/B tool.
- The four corners are plotted on a shared y-scale so their heights can
  be compared directly. The y-scale is fixed by the Configuration Widget
  (default 20 %, 20–50 %) or auto-ranged with a 2 % floor when `Auto` is
  selected from the tray.

## CSV validation

`wheels.FL.susp_vel` … `wheels.RR.susp_vel` are written to the CSV log
automatically. You can differentiate them offline against
`wheels.*.susp_t` to check the widget and try different bin widths or
filters without touching the app.

## References

- Data For Motorcycles, *Histograms and Suspension Velocity Analysis*:
  <https://www.datamc.org/data-acquisition/suspension-data-analysis/histograms-and-suspension-velocity-analysis/>
- OptimumG, *Data Analysis, Vehicle Setup and Common Misconceptions*:
  <https://optimumg.com/data-analysis-vehicle-setup-and-common-misconceptions-qa-series-ep-3/>
- Racecomp Engineering, *Dampers Part 5: Critical Damping*:
  <https://www.racecompengineering.com/blogs/the-apex-files/dampers-part-5-critical-damping>
- HP Academy, *Damper Analysis / Damping Histogram* (course):
  <https://www.hpacademy.com/courses/professional-motorsport-data-analysis/damper-analysis-damping-histogram/>
- Assetto Corsa forum, *Motec: A Journey*:
  <https://www.assettocorsa.net/forum/index.php?threads/motec-a-journey-getting-the-most-from-data-analysis.69903/#post-1202566>
- `Rgosh/ac-pro-engineer` (AC telemetry analysis reference):
  <https://github.com/Rgosh/ac-pro-engineer>
