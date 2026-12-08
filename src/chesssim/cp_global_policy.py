"""Global strength target; development selection never consumes TEST scores."""
from math import isfinite

FIT_LIMIT = 3.0
TUNE_LIMIT = 5.0
TEST_LIMIT = 5.0
GLOBAL_TARGET = 1.0
GLOBAL_TOLERANCE = 3.0
PHASE_LIMIT = 10.0


def summarize(*panels):
    if not panels or any(
        p.get("delta_cp") is None or not isfinite(p["delta_cp"])
        or not isinstance(p.get("numeric"), int) or p["numeric"] <= 0
        for p in panels
    ):
        return None
    total = sum(p["numeric"] for p in panels)
    return {
        "global_delta_cp": sum(p["numeric"] * p["delta_cp"] for p in panels) / total,
        "absolute_panel_delta_cp": sum(p["numeric"] * abs(p["delta_cp"]) for p in panels) / total,
        "numeric": total,
    }


def phase_risk(*panels):
    """Worst phase excess, total excess and worst absolute phase gap."""
    from .bilateral_cp import PHASES
    gaps = []
    for panel in panels:
        for phase in PHASES:
            v = panel.get("phase_delta", {}).get(phase)
            if v is None or not isfinite(v):
                return (float("inf"),) * 3
            gaps.append(abs(v))
    if not gaps:
        return (float("inf"),) * 3
    excess = [max(0.0, v - PHASE_LIMIT) for v in gaps]
    return max(excess), sum(excess), max(gaps)


def shortlist(summary, cases, limit=6, retain=()):
    """Reserve places for balanced FIT and diverse near-boundary candidates."""
    from .cp_product_policy import panel_shape as valid_shape
    if set(summary) != set(cases) or not summary or limit < 1:
        raise ValueError("Incomplete FIT inventory")
    def gap(k):
        v = summary[k].get("delta_cp")
        return abs(v) if v is not None and isfinite(v) else float("inf")
    def order(k):
        p = summary[k]
        return (not valid_shape(p), *phase_risk(p)[:2],
                gap(k) > FIT_LIMIT, gap(k), phase_risk(p)[2], k)
    ranked = sorted(summary, key=order)
    result = {}
    if "baseline" in cases:
        result["baseline"] = cases["baseline"]
    for key in ("previous-anchor", *retain):
        if key in cases and len(result) < limit:
            result[key] = cases[key]
    # Keep strongest phase-aware candidates, then cover different
    # personality families where available rather than only adjacent depths.
    for k in ranked:
        if len(result) >= min(limit, max(4, limit - 2)):
            break
        result[k] = cases[k]
    for k in ranked:
        if len(result) >= limit:
            break
        if cases[k][0] not in {v[0] for v in result.values()}:
            result[k] = cases[k]
    for k in ranked:
        if len(result) >= limit:
            break
        result[k] = cases[k]
    return result


def development_ok(fit, tune):
    from .bilateral_cp_recovery import valid_shape
    return (valid_shape(fit) and valid_shape(tune)
            and abs(fit["delta_cp"]) <= FIT_LIMIT
            and abs(tune["delta_cp"]) <= TUNE_LIMIT
            and phase_risk(fit, tune)[0] == 0)


def development_target(fit, tune):
    result = summarize(fit, tune)
    return (development_ok(fit, tune) and result is not None
            and abs(result["global_delta_cp"]) <= GLOBAL_TARGET
            and result["absolute_panel_delta_cp"] <= 3)


def measured_cost(rows, key):
    """Mean visited nodes; incomplete telemetry must not look cheaper."""
    values = [row.get("telemetry", {}).get(key, {}).get("nodes") for row in rows]
    if not values or any(type(v) is not int or v <= 0 for v in values):
        return None
    return sum(values) / len(values)


def select(fit, tune, cases=None, costs=None, robust=False):
    if not fit or set(fit) != set(tune):
        raise ValueError("Incomplete development evidence")

    if cases is not None and set(cases) != set(fit):
        raise ValueError("Incomplete recipe inventory")
    costs = costs or {}

    def order(key):
        from .bilateral_cp_recovery import valid_shape
        f, t = fit[key], tune[key]
        result = summarize(f, t)
        if result is None:
            return (True, True, True, float("inf"), float("inf"), float("inf"), float("inf"), float("inf"), float("inf"), key)
        if not valid_shape(f) or not valid_shape(t):
            risk = phase_risk(f, t)
            # Diagnostic ranking only: never grant development eligibility.
            # Compare normalized excess of both phase and panel limits, rather
            # than selecting a gross panel failure just for a tiny phase gain.
            margins = (risk[0] / PHASE_LIMIT,
                       max(0, abs(f["delta_cp"]) - FIT_LIMIT) / FIT_LIMIT,
                       max(0, abs(t["delta_cp"]) - TUNE_LIMIT) / TUNE_LIMIT)
            return (True, True, True, max(margins), sum(margins),
                    abs(result["global_delta_cp"]), result["absolute_panel_delta_cp"],
                    risk[2], float("inf"), key)
        if robust and development_ok(f, t):
            # All candidates here pass FIT/TUNE. Prefer a safety buffer against
            # phase drift; do not consult the reserved panel.
            phase_gap = phase_risk(f, t)[2]
            g = abs(result["global_delta_cp"])
            a = result["absolute_panel_delta_cp"]
            return (False, False, g > GLOBAL_TOLERANCE or a > 4,
                    max(phase_gap / PHASE_LIMIT, g / GLOBAL_TOLERANCE, a / 4),
                    phase_gap, g, a,
                    costs.get(key) if costs.get(key) is not None else float("inf"),
                    cases[key][2] if cases else float("inf"), key)
        cost = costs.get(key)
        cap = cases[key][2] if cases is not None else float("inf")
        depth = cases[key][1] if cases is not None else float("inf")
        return (False, not development_ok(f, t), not development_target(f, t),
                abs(result["global_delta_cp"]), result["absolute_panel_delta_cp"],
                abs(f["delta_cp"]), cost if cost is not None else float("inf"),
                cap, depth, key)
    return min(fit, key=order)


def classify(fit, tune=None, test=None):
    panels = [p for p in (fit, tune, test) if p is not None]
    result = summarize(*panels)
    if result is None:
        return {"category": "MISSING", "activation": False}
    g = abs(result["global_delta_cp"])
    a = result["absolute_panel_delta_cp"]
    bounded = all(abs(p["delta_cp"]) <= limit for p, limit in
                  zip((fit, tune, test), (FIT_LIMIT, TUNE_LIMIT, TEST_LIMIT)) if p is not None)
    peak = max(abs(p["delta_cp"]) for p in panels)
    category = ("A" if bounded and g <= GLOBAL_TARGET and a <= 3 else
                "B" if bounded and g <= GLOBAL_TOLERANCE and a <= 4 else
                "C" if g <= 5 and peak <= 10 else "D")
    risk = phase_risk(*panels)
    return {**result, "category": category, "complete": tune is not None and test is not None,
            "phase_limit_cp": PHASE_LIMIT,
            "phase_balance_ok": risk[0] == 0,
            "max_phase_gap_cp": risk[2] if isfinite(risk[2]) else None,
            "activation": False,
            "scope": "descriptive; independent evidence and runtime review required"}
