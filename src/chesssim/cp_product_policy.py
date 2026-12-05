"""Numeric product release policy, separate from scientific equivalence.

Point estimates remain mandatory. Small corpora may have weaker support but
cannot bypass phase, loss, mate or global limits. No TEST means no ordinary
numeric release; earlier explicit exceptions are separately recorded.
"""
from math import isfinite

PHASES = ("opening", "middlegame", "endgame")
MIN_COVERAGE = .80
MIN_PHASE = 8
MIN_GAMES = 20
LIMITS = (3, 5, 5)


def finite(value):
    return type(value) in (int, float) and isfinite(value)


def panel_shape(panel):
    if not isinstance(panel, dict):
        return False
    phase = panel.get("phase_delta", {})
    support = panel.get("phase_support", {})
    return (finite(panel.get("delta_cp"))
            and finite(panel.get("coverage")) and MIN_COVERAGE <= panel["coverage"] <= 1
            and type(panel.get("numeric")) is int and panel["numeric"] >= MIN_PHASE * len(PHASES)
            and all(finite(phase.get(p)) and abs(phase[p]) <= 10
                    and type(support.get(p)) is int and support[p] >= MIN_PHASE for p in PHASES)
            and sum(support[p] for p in PHASES) == panel["numeric"]
            and all(finite(panel.get(k)) and abs(panel[k]) <= .05
                    for k in ("severe_gap", "mate_gap")))


def assess(fit, tune, test):
    panels = (fit, tune, test)
    if not all(panel_shape(p) for p in panels):
        return {"eligible": False, "reason": "MISSING_OR_UNBALANCED_PANEL"}
    if any(type(p.get("games")) is not int or p["games"] < MIN_GAMES for p in panels):
        return {"eligible": False, "reason": "INSUFFICIENT_PRODUCT_GAME_SUPPORT"}
    if any(abs(p["delta_cp"]) > limit for p, limit in zip(panels, LIMITS)):
        return {"eligible": False, "reason": "PANEL_MARGIN"}
    n = sum(p["numeric"] for p in panels)
    global_delta = sum(p["numeric"] * p["delta_cp"] for p in panels) / n
    absolute = sum(p["numeric"] * abs(p["delta_cp"]) for p in panels) / n
    if abs(global_delta) > 3 or absolute > 4:
        return {"eligible": False, "reason": "GLOBAL_MARGIN", "global_delta_cp": global_delta}
    return {"eligible": True, "global_delta_cp": global_delta,
            "absolute_panel_delta_cp": absolute,
            "category": "A" if abs(global_delta) <= 1 and absolute <= 3 else "B"}
