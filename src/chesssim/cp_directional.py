"""Bounded empirical strength controller; fixed recipe, no TEST feedback."""
from math import ceil, isfinite, log, exp

MIN_DEPTH = 6
MAX_DEPTH = 24
MIN_NODES = 50_000
MAX_NODES = 5_000_000
PHASES = ("opening", "middlegame", "endgame")


def error_signal(fit, tune):
    """Positive = motor too strong (human loss minus engine loss)."""
    f, t = fit["delta_cp"], tune["delta_cp"]
    if not all(isinstance(x, (int, float)) and isfinite(x) for x in (f, t)):
        return 0.0
    outside = [x for x, limit in ((f, 3), (t, 5)) if abs(x) > limit]
    if len(outside) == 2 and outside[0] * outside[1] < 0:
        return 0.0  # conflicting evidence: favor phase/profile probes
    if outside:
        return max(outside, key=abs)
    n, m = fit.get("numeric", 1), tune.get("numeric", 1)
    return (f*n + t*m) / (n+m) if n+m else 0.0


def node(value):
    return max(MIN_NODES, min(MAX_NODES, round(value / 5_000) * 5_000))


def depth(value):
    return max(MIN_DEPTH, min(MAX_DEPTH, round(value)))


def profile_order(fit, tune, variants):
    """Prioritize phase-focused static perturbations, measure both signs."""
    worst = {}
    for p in PHASES:
        vals = [x.get("phase_delta", {}).get(p) for x in (fit, tune)]
        vals = [x for x in vals if isinstance(x, (int, float)) and isfinite(x)]
        worst[p] = max(vals, key=abs) if vals else 0
    phase = max(PHASES, key=lambda p: abs(worst[p]))
    group = {"opening": "open", "middlegame": "mid", "endgame": "final"}[phase]
    preferred = "down" if worst[phase] > 0 else "up"
    return sorted(variants, key=lambda name: (not name.startswith("retry-" + group),
                                              preferred not in name, not name.endswith("5"), name))


def probes(anchor, fit, tune, observations=(), alternatives=(), seen=(), limit=12):
    """Propose local steps in the measured correction direction.

    Search strength is not monotone in every position: a measured sign
    crossing allows interpolation; one reverse probe guards against a wrong
    direction hypothesis. Personality perturbations are tested, not assumed.
    """
    name, d, cap = anchor
    error = error_signal(fit, tune)
    direction = -1 if error > 1 else 1 if error < -1 else 0
    step = min(3, max(1, ceil(abs(error)/6)))
    fraction = min(.50, max(.10, abs(error)/30))
    existing = {tuple(x) for x in seen} | {tuple(anchor)}
    result = []

    def add(candidate):
        candidate = tuple(candidate)
        if (candidate not in existing and candidate not in result
                and MIN_DEPTH <= candidate[1] <= MAX_DEPTH
                and MIN_NODES <= candidate[2] <= MAX_NODES and len(result) < limit):
            result.append(candidate)

    # Interpolate only between paired development observations of the same
    # personality with one unchanged coordinate. No extrapolation or TEST.
    points = [(tuple(r), v) for r, v in observations
              if r[0] == name and isinstance(v, (int, float)) and isfinite(v)]
    for axis in (1, 2):
        other = 2 if axis == 1 else 1
        candidates = []
        for i, (a, x) in enumerate(points):
            for b, y in points[i+1:]:
                if a[other] != b[other] or a[other] != anchor[other] or x*y >= 0 or a[axis] == b[axis]:
                    continue
                lo, hi = sorted((a[axis], b[axis]))
                u, v = (log(a[axis]), log(b[axis])) if axis == 2 else (a[axis], b[axis])
                value = u - x*(v-u)/(y-x)
                value = node(exp(value)) if axis == 2 else depth(value)
                if lo < value < hi:
                    r = list(anchor)
                    r[axis] = value
                    candidates.append((hi-lo, tuple(r)))
        for _, r in sorted(candidates)[:1]:
            add(r)

    # If search strength is already close, prioritize static phase corrections.
    # Five-percent probes target near-boundary failures before broad changes.
    phase_first = abs(error) <= 3 and any(
        abs(v) >= 8 for p in (fit, tune) for v in p.get("phase_delta", {}).values()
        if isinstance(v, (int, float)) and isfinite(v))
    ordered = profile_order(fit, tune, alternatives)
    if phase_first:
        for alt in ordered[:4]:
            add((alt, d, node(cap)))
    if direction:
        add((name, depth(d + direction*step), cap))
        add((name, d, node(cap*(1 + direction*fraction))))
        add((name, depth(d + direction), node(cap*(1 + direction*fraction))))
        add((name, depth(d + direction), cap))
        add((name, d, node(cap*(1 + direction*fraction/2))))
    else:
        # Opposing panels or near-zero global error: don't assume a direction.
        add((name, depth(d-1), cap))
        add((name, depth(d+1), cap))
        add((name, d, node(cap*.9)))
        add((name, d, node(cap*1.1)))
    for alt in ordered[:5]:
        add((alt, d, node(cap)))
    if direction:
        add((name, depth(d-direction), cap))
        add((name, d, node(cap*(1-direction*.1))))
    for alt in ordered:
        add((alt, depth(d+direction), node(cap*(1+direction*fraction))))
    return result


def targeted_probes(anchor, fit, tune, alternatives=(), seen=(), effective_nodes=None, limit=12):
    """Allocate distinct probes to phase corrections and effective search limits.

    Only FIT/TUNE determine directions. A phase correction is a hypothesis,
    not a guaranteed increase/decrease in measured strength.
    """
    name, d, cap = anchor
    existing = {tuple(x) for x in seen} | {tuple(anchor)}
    result = []

    def add(recipe):
        if (recipe not in existing and recipe not in result and len(result) < limit
                and MIN_DEPTH <= recipe[1] <= MAX_DEPTH
                and MIN_NODES <= recipe[2] <= MAX_NODES):
            result.append(recipe)

    # Rank phase-specific families by observed development risk. Take one
    # positive and one negative probe per family before consuming the budget.
    groups = {"opening": "open", "middlegame": "mid", "endgame": "final"}
    def risk(phase):
        vals = [p["phase_delta"].get(phase, 0) for p in (fit, tune)]
        return max((v for v in vals if isinstance(v, (int, float)) and isfinite(v)),
                   key=abs, default=0)
    ordered = sorted(PHASES, key=lambda p: -abs(risk(p)))
    for phase in ordered:
        group = groups[phase]
        preferred = "down" if risk(phase) > 0 else "up"
        for direction in (preferred, "up" if preferred == "down" else "down"):
            names = sorted(k for k in alternatives if k.startswith("retry-" + group + "-v3-")
                           and k.endswith("-" + direction))
            for alt in names:
                before = len(result)
                add((alt, d, cap))
                if len(result) > before:
                    break

    # A cap far above visited nodes is often inactive. Try a meaningful
    # reduction rather than merely adjusting an already inactive cap by 5%.
    error = error_signal(fit, tune)
    sign = -1 if error > 1 else 1 if error < -1 else 0
    if sign <= 0 and isinstance(effective_nodes, (int, float)) and effective_nodes > 0:
        add((name, d, node(min(cap * .75, effective_nodes * .9))))
    if sign >= 0:
        add((name, depth(d + 2), node(max(cap * 1.35, cap))))
        add((name, depth(d + 1), node(cap * 1.2)))
    if sign <= 0:
        add((name, depth(d - 2), cap))
        add((name, depth(d - 1), node(cap * .7)))
    for recipe in probes(anchor, fit, tune, alternatives=alternatives, seen=seen, limit=limit):
        add(recipe)
    return result
