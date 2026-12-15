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
# Combined 2x2 suspensions widget: two wheel canvases wide by two high.
SUSPENSIONS_LOGICAL_W = WHEEL_LOGICAL_W * 2
SUSPENSIONS_LOGICAL_H = WHEEL_LOGICAL_H * 2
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
# Configuration dashboard — keep in sync with the constants in
# ``widgets/configuration_view.py``.
CONFIG_LOGICAL_W = 800
CONFIG_LOGICAL_H = 700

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
    """Computed positions for all overlay widgets."""

    multiplier: float
    resolution_name: str
    screen_w: int
    screen_h: int
    margin: int
    engine: WidgetPlacement
    inputs: WidgetPlacement
    damper: WidgetPlacement
    suspensions: WidgetPlacement
    config: WidgetPlacement


def compute_layout(
    screen_w: int,
    screen_h: int,
    *,
    multiplier: float | None = None,
    damper_multiplier: float | None = None,
    suspensions_multiplier: float | None = None,
    config_multiplier: float | None = None,
) -> ScreenLayout:
    """Lay out widgets on a screen-sized overlay.

    Engine sits bottom-centre, Inputs top-centre, the damper histogram
    left-centre, the combined suspensions widget right-centre, and the
    configuration dashboard top-centre. Per-widget multipliers let the
    configuration widget resize the damper and suspensions independently;
    an explicit base ``multiplier`` is used by the global size cycle.
    """
    if multiplier is None:
        name, mult = pick_resolution(screen_h)
    else:
        name, mult = "custom", float(multiplier)

    damp_mult = float(mult if damper_multiplier is None
                      else damper_multiplier)
    susp_mult = float(mult if suspensions_multiplier is None
                      else suspensions_multiplier)
    cfg_mult = float(mult if config_multiplier is None
                     else config_multiplier)

    eng_w = int(ENGINE_LOGICAL_W * mult)
    eng_h = int(ENGINE_LOGICAL_H * mult)
    in_w = int(INPUTS_LOGICAL_W * mult)
    in_h = int(INPUTS_LOGICAL_H * mult)
    damp_w = int(DAMPER_LOGICAL_W * damp_mult)
    damp_h = int(DAMPER_LOGICAL_H * damp_mult)
    susp_w = int(SUSPENSIONS_LOGICAL_W * susp_mult)
    susp_h = int(SUSPENSIONS_LOGICAL_H * susp_mult)
    cfg_w = int(CONFIG_LOGICAL_W * cfg_mult)
    cfg_h = int(CONFIG_LOGICAL_H * cfg_mult)
    margin = max(8, int(20 * mult))

    # Down-scale uniformly if the chosen multipliers exceed the screen.
    # Damper and suspensions are placed side-by-side by default, so their
    # combined width is the main horizontal demand.
    width_needed = max(
        damp_w + susp_w + margin * 3,
        eng_w + margin * 2,
        cfg_w + margin * 2,
    )
    height_needed = max(susp_h, damp_h, cfg_h, eng_h) + margin * 2

    if width_needed > screen_w or height_needed > screen_h:
        scale = min(screen_w / width_needed, screen_h / height_needed) * 0.95
        eng_w = int(eng_w * scale)
        eng_h = int(eng_h * scale)
        in_w = int(in_w * scale)
        in_h = int(in_h * scale)
        damp_w = int(damp_w * scale)
        damp_h = int(damp_h * scale)
        susp_w = int(susp_w * scale)
        susp_h = int(susp_h * scale)
        cfg_w = int(cfg_w * scale)
        cfg_h = int(cfg_h * scale)
        margin = max(4, int(margin * scale))

    engine_y = min(screen_h * 4 // 5, screen_h - eng_h - margin)

    engine = WidgetPlacement(
        x=(screen_w - eng_w) // 2,
        y=engine_y,
        w=eng_w,
        h=eng_h,
    )

    inputs = WidgetPlacement(
        x=(screen_w - in_w) // 2,
        y=margin,
        w=in_w,
        h=in_h,
    )

    damper = WidgetPlacement(
        x=margin,
        y=(screen_h - damp_h) // 2,
        w=damp_w,
        h=damp_h,
    )

    suspensions = WidgetPlacement(
        x=screen_w - susp_w - margin,
        y=(screen_h - susp_h) // 2,
        w=susp_w,
        h=susp_h,
    )

    config = WidgetPlacement(
        x=(screen_w - cfg_w) // 2,
        y=margin,
        w=cfg_w,
        h=cfg_h,
    )

    return ScreenLayout(
        multiplier=mult,
        resolution_name=name,
        screen_w=screen_w,
        screen_h=screen_h,
        margin=margin,
        engine=engine,
        inputs=inputs,
        damper=damper,
        suspensions=suspensions,
        config=config,
    )
