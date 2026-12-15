"""Persist per-widget positions and runtime preferences across sessions.

Stored as a single JSON file resolved via :mod:`overlay.paths` — next to
the bundled ``.exe`` in release builds, in the current working directory
during dev runs (see ``overlay.paths`` for the full resolution policy).
Schema is intentionally trivial — one entry per widget id with absolute
screen-pixel coords, plus a handful of top-level scalars (``size_index``,
``polling_hz``):

.. code-block:: json

    {
      "engine": {"x": 700, "y": 16},
      "FL":     {"x": 16,  "y": 200},
      "size_index": 2,
      "polling_hz": 250,
      "damper_auto_reset": true,
      "damper_scale": "20",
      "damper_bar_size": 0.05,
      "damper_horizontal_limit": 300,
      "damper_splits": {
        "front_compression": 0.15,
        "front_extension": 0.15,
        "rear_compression": 0.15,
        "rear_extension": 0.15
      },
      "damper_transparency": 100,
      "suspensions_transparency": 100,
      "damper_size_index": 2,
      "suspensions_size_index": 2
    }

The validators below survive a corrupt or partial file by dropping the
bad entries rather than failing the whole load.
"""
from __future__ import annotations

import json

from .paths import settings_path

# Damper split choices in m/s (0.150 m/s = 150 mm/s default).
DAMPER_SPLIT_VALUES: tuple[float, ...] = tuple(
    round(0.050 + index * 0.025, 3) for index in range(9)
)
DAMPER_SPLIT_DEFAULT = 0.150
DAMPER_SPLIT_KEYS: tuple[str, ...] = (
    "front_compression", "front_extension",
    "rear_compression", "rear_extension",
)
# Bar width choices in m/s: 0 (no bars) then 0.005..0.050 in 0.005 steps.
DAMPER_BAR_VALUES: tuple[float, ...] = tuple(
    round(index * 0.005, 3) for index in range(11)
)


def _positions_path():
    return settings_path()


def _read() -> dict:
    path = _positions_path()
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _write(data: dict) -> None:
    try:
        _positions_path().write_text(json.dumps(data, indent=2), encoding="utf-8")
    except OSError:
        pass


def load_positions() -> dict[str, tuple[int, int]]:
    """Return ``{widget_id: (x, y)}`` for any saved positions, ``{}`` if none."""
    out: dict[str, tuple[int, int]] = {}
    for key, val in _read().items():
        if not isinstance(val, dict):
            continue
        try:
            out[str(key)] = (int(val["x"]), int(val["y"]))
        except (KeyError, TypeError, ValueError):
            continue
    return out


def load_visibility() -> dict[str, bool]:
    """Return ``{widget_id: visible}`` only for entries that explicitly
    persisted a visibility flag. Anything missing is treated as visible."""
    out: dict[str, bool] = {}
    for key, val in _read().items():
        if isinstance(val, dict) and "visible" in val:
            out[str(key)] = bool(val["visible"])
    return out


def save_position(widget_id: str, x: int, y: int) -> None:
    """Update one widget's saved position. Other entries are preserved."""
    data = _read()
    entry = data.get(widget_id)
    if not isinstance(entry, dict):
        entry = {}
    entry["x"] = int(x)
    entry["y"] = int(y)
    data[widget_id] = entry
    _write(data)


def save_visibility(widget_id: str, visible: bool) -> None:
    """Persist a widget's visibility (close button / reset toggles this)."""
    data = _read()
    entry = data.get(widget_id)
    if not isinstance(entry, dict):
        entry = {}
    entry["visible"] = bool(visible)
    data[widget_id] = entry
    _write(data)


def delete_entries(widget_ids: list[str]) -> None:
    """Drop saved state for the listed widgets — used by the reset button
    to wipe positions+visibility while preserving entries we want to
    keep (the reset button's own placement)."""
    data = _read()
    changed = False
    for wid in widget_ids:
        if wid in data:
            del data[wid]
            changed = True
    if changed:
        _write(data)


def load_size_index(default: int, count: int) -> int:
    """Return the persisted size-cycle index, clamped to ``[0, count)``."""
    val = _read().get("size_index")
    if isinstance(val, int) and 0 <= val < count:
        return val
    return default


def save_size_index(idx: int) -> None:
    data = _read()
    data["size_index"] = int(idx)
    _write(data)


def load_polling_hz(default: int, allowed: tuple[int, ...]) -> int:
    """Return the persisted polling rate, snapping to one of ``allowed``.
    Anything else (corrupt entry, removed value) falls back to ``default``."""
    val = _read().get("polling_hz")
    if isinstance(val, int) and val in allowed:
        return val
    return default


def save_polling_hz(hz: int) -> None:
    data = _read()
    data["polling_hz"] = int(hz)
    _write(data)


def load_damper_auto_reset(default: bool = True) -> bool:
    """Return whether the damper histogram resets on a detected new stage."""
    val = _read().get("damper_auto_reset")
    if isinstance(val, bool):
        return val
    return default


def save_damper_auto_reset(enabled: bool) -> None:
    data = _read()
    data["damper_auto_reset"] = bool(enabled)
    _write(data)


def load_damper_scale(default: str = "20",
                      allowed: tuple[str, ...] = ("auto", "20", "25", "30",
                                                  "35", "40", "45", "50")) -> str:
    """Return the persisted histogram vertical scale (auto or a %)."""
    val = _read().get("damper_scale")
    if isinstance(val, str) and val in allowed:
        return val
    return default


def save_damper_scale(mode: str) -> None:
    data = _read()
    data["damper_scale"] = str(mode)
    _write(data)


def load_widget_size_index(widget_id: str, default: int, count: int) -> int:
    """Return a per-widget size index clamped to ``[0, count)``."""
    key = f"{widget_id}_size_index"
    val = _read().get(key)
    if isinstance(val, int) and 0 <= val < count:
        return val
    return default


def save_widget_size_index(widget_id: str, idx: int) -> None:
    data = _read()
    data[f"{widget_id}_size_index"] = int(idx)
    _write(data)


def load_damper_bar_size(default: float = 0.050) -> float:
    """Return the persisted bar width in m/s (0 = no bars)."""
    val = _read().get("damper_bar_size")
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        value = round(float(val), 3)
        if any(abs(value - option) < 1e-6 for option in DAMPER_BAR_VALUES):
            return value
    return default


def save_damper_bar_size(width_ms: float) -> None:
    data = _read()
    data["damper_bar_size"] = round(float(width_ms), 3)
    _write(data)


def load_damper_horizontal_limit(
    default: int = 300,
    allowed: tuple[int, ...] = (100, 200, 300, 400, 500),
) -> int:
    """Return the persisted histogram horizontal half-range in mm/s."""
    val = _read().get("damper_horizontal_limit")
    if isinstance(val, int) and val in allowed:
        return val
    return default


def save_damper_horizontal_limit(limit_mm_s: int) -> None:
    data = _read()
    data["damper_horizontal_limit"] = int(limit_mm_s)
    _write(data)


def load_damper_splits(default_ms: float = DAMPER_SPLIT_DEFAULT) -> dict[str, float]:
    """Return front/rear compression/extension splits in m/s."""
    raw = _read().get("damper_splits")
    out = {key: float(default_ms) for key in DAMPER_SPLIT_KEYS}
    if not isinstance(raw, dict):
        return out
    for key in DAMPER_SPLIT_KEYS:
        val = raw.get(key)
        if not isinstance(val, (int, float)) or isinstance(val, bool):
            continue
        value = round(float(val), 3)
        if any(abs(value - option) < 1e-6 for option in DAMPER_SPLIT_VALUES):
            out[key] = value
    return out


def save_damper_splits(splits: dict[str, float]) -> None:
    data = _read()
    data["damper_splits"] = {
        key: round(float(splits.get(key, DAMPER_SPLIT_DEFAULT)), 3)
        for key in DAMPER_SPLIT_KEYS
    }
    _write(data)


def load_damper_transparency(default: int = 100) -> int:
    """Return the whole-widget damper opacity percentage (100 = opaque)."""
    val = _read().get("damper_transparency")
    if isinstance(val, int) and 0 <= val <= 100:
        return val
    return default


def save_damper_transparency(percent: int) -> None:
    data = _read()
    data["damper_transparency"] = int(percent)
    _write(data)


def load_suspensions_transparency(default: int = 100) -> int:
    """Return the whole-widget suspensions opacity percentage."""
    val = _read().get("suspensions_transparency")
    if isinstance(val, int) and 0 <= val <= 100:
        return val
    return default


def save_suspensions_transparency(percent: int) -> None:
    data = _read()
    data["suspensions_transparency"] = int(percent)
    _write(data)


def load_vr_placement(default: str = "head", allowed: tuple[str, ...] = ("head", "dash")) -> str:
    """Return the persisted VR overlay placement (``"head"`` / ``"dash"``),
    falling back to ``default`` for a missing or unrecognised entry."""
    val = _read().get("vr_placement")
    if isinstance(val, str) and val in allowed:
        return val
    return default


def save_vr_placement(mode: str) -> None:
    data = _read()
    data["vr_placement"] = str(mode)
    _write(data)


def _load_vr_float(key: str, default: float, allowed: tuple[float, ...]) -> float:
    """Return the persisted VR ``key`` snapped to the nearest ``allowed``
    value, or ``default`` when the entry is missing or not a number. Snapping
    (rather than exact match) keeps the tray radio button in sync even if a
    stored value drifts slightly through the JSON round-trip."""
    val = _read().get(key)
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        return min(allowed, key=lambda a: abs(a - float(val)))
    return default


def load_vr_spread(default: float = 0.8,
                   allowed: tuple[float, ...] = (
                       0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0, 1.1, 1.2)) -> float:
    """Return the persisted VR horizontal spread factor, snapped to one of
    ``allowed``."""
    return _load_vr_float("vr_spread", default, allowed)


def save_vr_spread(factor: float) -> None:
    data = _read()
    data["vr_spread"] = float(factor)
    _write(data)


def load_vr_distance(default: float = 1.4,
                     allowed: tuple[float, ...] = (1.0, 1.2, 1.4, 1.6, 1.8, 2.0)) -> float:
    """Return the persisted VR panel distance in metres, snapped to one of
    ``allowed``."""
    return _load_vr_float("vr_distance", default, allowed)


def save_vr_distance(meters: float) -> None:
    data = _read()
    data["vr_distance"] = float(meters)
    _write(data)
