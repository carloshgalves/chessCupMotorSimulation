"""Global strength target; development selection never consumes TEST scores."""
from math import isfinite

FIT_LIMIT = 3.0
TUNE_LIMIT = 5.0
TEST_LIMIT = 5.0
GLOBAL_TARGET = 1.0
GLOBAL_TOLERANCE = 3.0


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


def development_ok(fit, tune):
    from .bilateral_cp_recovery import valid_shape
    return (valid_shape(fit) and valid_shape(tune)
            and abs(fit["delta_cp"]) <= FIT_LIMIT
            and abs(tune["delta_cp"]) <= TUNE_LIMIT)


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


def select(fit, tune, cases=None, costs=None):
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
            from . import bilateral_cp as cp
            phase = max((abs(v) if v is not None else float("inf"))
                        for p in (f, t) for v in p["phase_delta"].values())
            # Diagnostic ranking only: never grant development eligibility.
            return (True, True, True, max(0, phase - cp.PHASE_MARGIN),
                    abs(result["global_delta_cp"]), result["absolute_panel_delta_cp"],
                    abs(f["delta_cp"]), float("inf"), float("inf"), key)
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
    return {**result, "category": category, "complete": tune is not None and test is not None,
            "activation": False,
            "scope": "descriptive; independent evidence and runtime review required"}
