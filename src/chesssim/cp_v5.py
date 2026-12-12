"""V5: bounded, individually targeted behavioral recovery for four engines."""
from dataclasses import replace
from hashlib import sha256
from math import isfinite
import re

from . import bilateral_cp as cp
from . import cp_directional as direction
from . import cp_sensitivity as sensitivity
from . import cp_global_policy as policy

PLAYERS = frozenset(("mequinho", "leko", "bronstein", "pillsbury"))
MID = ("OwnAttack", "PiecePressure", "OwnMobility")
END = ("PassedPawns", "PawnStructure")
LIMIT = 12


def identity(raw, depth, cap):
    return (sha256(raw).hexdigest(), depth, cap)


def changed(raw, changes):
    original = raw.decode("utf-8-sig")
    params = {}
    for key, frac in changes.items():
        values = re.findall(rf"(?m)^setoption name {re.escape(key)} value (-?\d+)[ \t]*$", original)
        if len(values) != 1:
            raise ValueError("Missing or ambiguous targeted parameter: " + key)
        value = int(values[0])
        params[key] = max(0, round(value * (1 + frac)))
    return cp.render(original, params).encode("utf-8")


def combine(mid=0, end=0, mobility=0):
    changes = {k: mid for k in MID}
    changes.update({k: end for k in END})
    if mobility:
        changes["OwnMobility"] = mobility
    return {k: v for k, v in changes.items() if v}


def plan(slug, raw, depth, cap, fit, tune, effective, measured, screened=(), stage=1, limit=LIMIT):
    """Pure planner. Neither measured nor screened is mutated.

    A plan is not evidence. Exclude exact prior measurements and current
    cycle probes; only emitted recipes enter the separate screening ledger.
    The second pass uses a different grid, even if the anchor did not change.
    """
    if slug not in PLAYERS or stage not in (1, 2) or not 1 <= limit <= LIMIT:
        raise ValueError("Invalid V5 plan")
    if not isinstance(effective, (int, float)) or not isfinite(effective) or effective <= 0:
        effective = cap
    unavailable = set(measured) | set(screened) | {identity(raw, depth, cap)}
    emitted = set()
    proposals = []

    def add(label, changes=None, d=depth, n=cap):
        if len(proposals) >= limit:
            return
        blob = changed(raw, changes) if changes else raw
        d, n = direction.depth(d), direction.node(n)
        key = identity(blob, d, n)
        if key in unavailable or key in emitted:
            return
        emitted.add(key)
        proposals.append((label, blob, d, n))

    # FIT and TUNE drive search direction; phase hypotheses are evaluated
    # empirically in both signs, not treated as monotonic strength knobs.
    sign = -1 if direction.error_signal(fit, tune) > 1 else 1 if direction.error_signal(fit, tune) < -1 else 0
    if slug == "mequinho":
        # Opposing phase errors require combined static perturbations.
        fractions = (.04, .07, .10) if stage == 1 else (.025, .055, .085, .125)
        for f in fractions:
            add(f"mid-down-final-up-{f}", combine(-f, f))
            add(f"mid-down-final-up-asymmetric-{f}", combine(-f, f * .5))
        for f in fractions:
            add(f"mid-up-final-down-control-{f}", combine(f, -f))
            add(f"final-material-up-{f}", {"PawnValueEg": f * .4, "RookValueEg": f * .3,
                                         "OwnAttack": -f, "PiecePressure": -f})
    elif slug == "leko":
        # Small mid-game reductions without indiscriminately weakening finals.
        fractions = (.03, .06, .09) if stage == 1 else (.02, .045, .075, .12)
        for f in fractions:
            add(f"mid-down-{f}", combine(-f))
            add(f"mid-down-final-preserve-{f}", combine(-f, f * .35))
        for f in fractions:
            add(f"mid-up-control-{f}", combine(f))
            add(f"mid-pressure-only-{f}", {"PiecePressure": -f, "OwnAttack": -f * .5})
    elif slug in ("bronstein", "pillsbury"):
        # Real visited-node scale, not the nominal maximum.
        fractions = ((.55, .72, .88) if stage == 1 else (.43, .63, .80, .95))
        if sign > 0:
            fractions = tuple(1.0 / f for f in fractions)
        for f in fractions:
            budget = min(cap * .95, effective * f) if sign <= 0 else effective * f
            add(f"effective-cap-{f}", n=budget)
            add(f"effective-cap-mid-down-{f}", combine(-.04 if stage == 1 else -.07), n=budget)
        for f in ((.04, .08, .12) if stage == 1 else (.025, .065, .105, .16)):
            add(f"mid-down-{f}", combine(-f))
            add(f"mid-up-control-{f}", combine(f))
    # New cap/depth combinations on the selected profile or the combined
    # profiles, as fallback when exact historical identities exhaust a grid.
    for factor in ((.58, .76, .93, 1.15) if stage == 1 else (.48, .68, .83, 1.22)):
        for delta in (0, -1, 1, -2, 2):
            add(f"fallback-{factor}-{delta}", d=depth + delta, n=effective * factor)
    return proposals


def install(dest, players, anchor, slug, fit, tune, effective, measured, screened, stage):
    parent = players[anchor[0]]
    raw = cp.profile_bytes(dest, parent)
    recipes = plan(slug, raw, anchor[1], anchor[2], fit, tune, effective,
                   measured, screened, stage)
    return install_recipes(dest, players, anchor, recipes, stage)


def install_recipes(dest, players, anchor, recipes, stage):
    """Install a batch with byte-addressed profiles and verify the registry."""
    parent = players[anchor[0]]
    raw = cp.profile_bytes(dest, parent)
    directory = dest / "personalities"
    ini = directory / "basic.ini"
    registered = cp.registered_aliases(ini)
    additions, cases, metadata = {}, {}, {}
    for i, (label, blob, d, n) in enumerate(recipes):
        digest = sha256(blob).hexdigest()
        name = anchor[0]
        if blob != raw:
            alias = cp.safe_alias("CpV5" + digest[:20])
            filename = alias.lower() + ".txt"
            path = directory / filename
            if path.exists() and path.read_bytes() != blob:
                raise ValueError("V5 profile collision")
            if alias in registered and registered[alias] != filename:
                raise ValueError("V5 alias collision")
            path.write_bytes(blob)
            name = "v5-profile-" + digest[:20]
            players[name] = replace(parent, rodent_alias=alias, rodent_file=filename)
            if alias not in registered:
                additions[alias] = filename
        key = f"v5p{stage}-{i:02d}"
        cases[key] = (name, d, n)
        metadata[key] = {"hypothesis": label, "profile_sha256": digest, "depth": d, "nodes": n}
    if additions:
        ini.write_text(cp.add_to_first_set(ini.read_text(), additions), encoding="utf-8")
    for name in sorted({v[0] for v in cases.values()}):
        cp.validate(dest, players[name], players[name])
    return cases, metadata


def measured_identities(report):
    """Only full development measurements with a proven profile digest."""
    result = sensitivity.known_recipes(report)
    inventory = report.get("profile_inventory", {})
    last = report["passes"][-1]
    for k, recipe in last["cases"].items():
        if k in inventory and k in last["fit"] and k in last["tune"]:
            result.add((inventory[k], *recipe[1:]))
    for stage in report.get("development_inventory", []):
        for item in stage["recipes"].values():
            if item.get("full_fit") and item.get("full_tune"):
                result.add((item["profile_sha256"], item["depth"], item["nodes"]))
    return result


def reserve_fresh(chosen, cases, fresh, rank, limit, retain=(), minimum=2):
    """Prevent unchanged controls from consuming the entire next stage."""
    result = dict(chosen)
    fresh = set(fresh) & set(cases)
    desired = min(minimum, len(fresh), max(0, limit - len(set(retain) & set(cases))))
    for k in sorted(fresh - set(result), key=rank):
        if len(set(result) & fresh) >= desired:
            break
        if len(result) >= limit:
            drop = [x for x in result if x not in fresh and x not in retain]
            if not drop:
                break
            del result[max(drop, key=rank)]
        result[k] = cases[k]
    if len(set(result) & fresh) < desired:
        raise ValueError("New V5 recipes lost at selection")
    return result


def pilot_screen(cases, rows, fresh, retain=(), limit=8):
    selected, audit = sensitivity.screen(cases, rows, retain=retain, limit=limit)
    def rank(k):
        stats = cp.stats(rows, k)
        return (max(policy.phase_risk(stats)[2] / 10,
                    sensitivity.finite_abs(stats["delta_cp"]) / 3), k)
    selected = reserve_fresh(selected, cases, fresh, rank, limit,
                             retain=("baseline", "previous-anchor", *retain))
    audit.update(retained=list(selected), deprioritized=sorted(set(cases) - set(selected)),
                 fresh_probed=len(fresh), fresh_retained=len(set(selected) & set(fresh)))
    return selected, audit


def full_shortlist(stats, cases, fresh, retain=(), limit=8):
    chosen = policy.shortlist(stats, cases, limit=limit, retain=retain)
    def rank(k):
        p = stats[k]
        return (max(policy.phase_risk(p)[2] / 10,
                    sensitivity.finite_abs(p["delta_cp"]) / 3), k)
    return reserve_fresh(chosen, cases, fresh, rank, limit,
                         retain=("baseline", "previous-anchor", *retain))
