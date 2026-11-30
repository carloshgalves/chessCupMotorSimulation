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


def select(fit, tune):
    if not fit or set(fit) != set(tune):
        raise ValueError("Incomplete development evidence")

    def order(key):
        from .bilateral_cp_recovery import valid_shape
        f, t = fit[key], tune[key]
        result = summarize(f, t)
        if result is None or not valid_shape(f) or not valid_shape(t):
            return (True, True, float("inf"), float("inf"), float("inf"), key)
        return (False, not development_ok(f, t),
                abs(result["global_delta_cp"]), result["absolute_panel_delta_cp"],
                abs(f["delta_cp"]), key)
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
