from __future__ import annotations

from dataclasses import dataclass


# Logical pixel sizes inherited from the original AC plugin.
ENGINE_LOGICAL_W = 512
# Original AC plugin used 120 (boost bar + RPM bar + label + chip strip).
# We add a 28-px row at the bottom for Phase 2 analog readouts (water /
# oil temperatures, pressures, fuel, brake bias) plus a 26-px row at the
# top for the hybrid-battery bar (hidden on pure ICE cars but always
# part of the widget rectangle) — keep this in sync with ``LOGICAL_H``
# in ``widgets/engine_view.py``.
ENGINE_LOGICAL_H = 174
WHEEL_LOGICAL_W = 512
WHEEL_LOGICAL_H = 316
# Phase 3 inputs widget — pedals + steering + FFB + G-meter + damage /
# tyres-out / performance mode. Keep in sync with the constants in
# ``widgets/inputs_view.py``.
INPUTS_LOGICAL_W = 480
INPUTS_LOGICAL_H = 160
# Damper histogram panel — a 2x2 grid (FL/FR/RL/RR) with header and
# footer. Keep in sync with the constants in
# ``widgets/damper_histogram_view.py``.
DAMPER_LOGICAL_W = 840
DAMPER_LOGICAL_H = 540

# Resolution -> multiplier table from lt_components.BoxComponent.resolution_map.
# We pick the row whose nominal vertical resolution best matches the actual
# screen height so widgets keep the original aspect at every common display.
_RESOLUTION_TABLE = (
    ("240p", 240, 0.16),
    ("360p", 360, 0.25),
    ("480p", 480, 0.33),
    ("576p", 576, 0.40),
    ("HD", 720, 0.50),
    ("FHD", 1080, 0.75),
    ("1440p", 1440, 1.00),
    ("UHD", 2160, 1.50),
    ("4K", 2160, 1.60),  # legacy alias kept for parity with the AC plugin
    ("8K", 4320, 3.00),
)


def pick_resolution(screen_height: int) -> tuple[str, float]:
    """Return (name, multiplier) for the closest standard vertical resolution."""
    name, _, mult = min(
        _RESOLUTION_TABLE,
        key=lambda row: abs(row[1] - screen_height),
    )
    return name, mult


@dataclass(frozen=True)
class WidgetPlacement:
    """Absolute on-screen rectangle for a single overlay widget."""

    x: int
    y: int
    w: int
    h: int


@dataclass(frozen=True)
class ScreenLayout:
    """Computed positions for engine + 4 wheel widgets + inputs widget."""

    multiplier: float
    resolution_name: str
    screen_w: int
    screen_h: int
    margin: int
    engine: WidgetPlacement
    inputs: WidgetPlacement
    damper: WidgetPlacement
    wheels: dict[str, WidgetPlacement]


def compute_layout(screen_w: int, screen_h: int,
                   *, multiplier: float | None = None) -> ScreenLayout:
    """Lay out widgets on a screen-sized overlay.

    Engine bar sits top-centre. Wheel widgets occupy the four corners
    (FL top-left, FR top-right, RL bottom-left, RR bottom-right) at the
    multiplier picked from the screen's vertical resolution. Pass an
    explicit ``multiplier`` to override the resolution-based pick — used
    by the in-overlay size-cycle button.
    """
    if multiplier is None:
        name, mult = pick_resolution(screen_h)
    else:
        name, mult = "custom", float(multiplier)

    eng_w = int(ENGINE_LOGICAL_W * mult)
    eng_h = int(ENGINE_LOGICAL_H * mult)
    in_w = int(INPUTS_LOGICAL_W * mult)
    in_h = int(INPUTS_LOGICAL_H * mult)
    damp_w = int(DAMPER_LOGICAL_W * mult)
    damp_h = int(DAMPER_LOGICAL_H * mult)
    wheel_w = int(WHEEL_LOGICAL_W * mult)
    wheel_h = int(WHEEL_LOGICAL_H * mult)
    margin = max(8, int(20 * mult))

    # Down-scale uniformly if the chosen multiplier exceeds the screen.
    # Each side needs one wheel widget, top + bottom each need wheel
    # height. Engine and the damper histogram both sit horizontally
    # between the wheel columns; whichever is wider sets the width
    # demand. The damper also needs vertical room between the top and
    # bottom wheel rows.
    side_demand = wheel_w + margin
    top_demand = wheel_h + margin
    bottom_demand = wheel_h + margin
    width_needed = max(side_demand * 2 + eng_w + margin * 2,
                       side_demand * 2 + damp_w + margin * 2)
    height_needed = max(top_demand + bottom_demand, damp_h + margin * 2)

    if width_needed > screen_w or height_needed > screen_h:
        scale = min(screen_w / width_needed, screen_h / height_needed) * 0.95
        eng_w = int(eng_w * scale)
        eng_h = int(eng_h * scale)
        in_w = int(in_w * scale)
        in_h = int(in_h * scale)
        damp_w = int(damp_w * scale)
        damp_h = int(damp_h * scale)
        wheel_w = int(wheel_w * scale)
        wheel_h = int(wheel_h * scale)
        margin = max(4, int(margin * scale))

    # Engine bar sits in the bottom fifth of the screen, centered
    # horizontally so it fills the gap between the two rear wheels.
    # Falls back to "stuck against the bottom margin" on the rare case
    # the screen is short enough that 4/5 would push the bar off-screen.
    engine_y = min(screen_h * 4 // 5, screen_h - eng_h - margin)

    engine = WidgetPlacement(
        x=(screen_w - eng_w) // 2,
        y=engine_y,
        w=eng_w,
        h=eng_h,
    )

    # Inputs widget mirrors the engine bar's anchor, but at the top of
    # the screen — sits between the front wheel widgets in the same way
    # the engine sits between the rear wheels.
    inputs = WidgetPlacement(
        x=(screen_w - in_w) // 2,
        y=margin,
        w=in_w,
        h=in_h,
    )

    # Damper histogram sits in the middle of the screen, between the
    # four corner wheel widgets. The user can drag it anywhere; this is
    # just the default.
    damper = WidgetPlacement(
        x=(screen_w - damp_w) // 2,
        y=(screen_h - damp_h) // 2,
        w=damp_w,
        h=damp_h,
    )

    top_y = margin
    bot_y = screen_h - wheel_h - margin
    left_x = margin
    right_x = screen_w - wheel_w - margin

    wheels = {
        "FL": WidgetPlacement(left_x, top_y, wheel_w, wheel_h),
        "FR": WidgetPlacement(right_x, top_y, wheel_w, wheel_h),
        "RL": WidgetPlacement(left_x, bot_y, wheel_w, wheel_h),
        "RR": WidgetPlacement(right_x, bot_y, wheel_w, wheel_h),
    }

    return ScreenLayout(
        multiplier=mult,
        resolution_name=name,
        screen_w=screen_w,
        screen_h=screen_h,
        margin=margin,
        engine=engine,
        inputs=inputs,
        damper=damper,
        wheels=wheels,
    )
