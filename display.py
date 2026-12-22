"""Pure display-resolution helpers: mode deduplication and preset matching (1080p / 900p / 720p).

No macOS imports here so both macbackend.py and demo.py share the exact same logic and CI tests it on Linux.
"""
from __future__ import annotations

PRESET_WIDTHS = {
    "1080p": 1920,
    "900p": 1600,
    "720p": 1280,
}

MIN_W, MIN_H = 800, 500


def dedupe_modes(raw: list[dict], cur_hz: float = 0.0) -> list[dict]:
    """Keep the best usable mode per logical (w, h): prefer HiDPI, then matching / highest refresh rate."""
    best: dict[tuple[int, int], dict] = {}
    for m in raw:
        if not m.get("usable", True):
            continue
        w, h = int(m["w"]), int(m["h"])
        if w < MIN_W or h < MIN_H:
            continue
        key = (w, h)
        score = (
            1 if m.get("hidpi") else 0,
            1 if (cur_hz > 0 and abs(float(m.get("hz", 0.0)) - cur_hz) < 1.5) else 0,
            float(m.get("hz", 0.0)),
        )
        prev = best.get(key)
        if prev is None or score > prev["_score"]:
            best[key] = {**m, "w": w, "h": h, "_score": score}
    out = sorted(best.values(), key=lambda x: (x["w"], x["h"]), reverse=True)
    for m in out:
        m.pop("_score", None)
    return out


def pick_mode(
    modes: list[dict],
    *,
    w: int | None = None,
    h: int | None = None,
    preset: str | None = None,
    cur_w: float | None = None,
    cur_h: float | None = None,
) -> dict | None:
    """Pick either an exact (w, h) mode or the closest same-aspect mode for a preset ('1080p' | '900p' | '720p')."""
    if not modes:
        return None
    if w is not None and h is not None:
        tw, th = int(w), int(h)
        for m in modes:
            if int(m["w"]) == tw and int(m["h"]) == th:
                return m
        return None
    if preset in PRESET_WIDTHS:
        tw = PRESET_WIDTHS[preset]
        ar = (float(cur_w) / float(cur_h)) if (cur_w and cur_h) else (16.0 / 9.0)
        same_ar = [m for m in modes if abs((m["w"] / m["h"]) - ar) / ar <= 0.06]
        pool = same_ar or modes
        return min(pool, key=lambda m: (abs(m["w"] - tw), 0 if m.get("hidpi") else 1, abs(m["w"] - tw)))
    return None


def public_mode(m: dict, cur_w: float = 0, cur_h: float = 0) -> dict:
    """Strip internal refs so a mode dict is JSON-serializable for clients."""
    return {
        "w": int(m["w"]),
        "h": int(m["h"]),
        "hidpi": bool(m.get("hidpi", False)),
        "hz": round(float(m.get("hz", 0.0))),
        "current": int(m["w"]) == int(round(cur_w)) and int(m["h"]) == int(round(cur_h)),
    }
