"""V4: behavioral screening and bounded development-only selection."""
from dataclasses import replace
from hashlib import sha256
from math import isfinite
import re

from . import bilateral_cp as cp
from . import cp_directional as direction
from . import cp_global_policy as policy

PLAYERS = frozenset(("mequinho", "leko", "bronstein", "pillsbury",
                     "carlsen", "shirov", "gelfand", "chigorin"))
SUPPLEMENT = frozenset(("shirov", "gelfand", "chigorin"))


def sample(panel, per_phase=10):
    ids = set()
    for phase in cp.PHASES:
        cells = [p for p in panel if p["phase"] == phase]
        cells.sort(key=lambda p: cp.digest(["v4-sensitivity", p["id"]]))
        ids.update(p["id"] for p in cells[:per_phase])
    return [p for p in panel if p["id"] in ids]


def fingerprint(rows, key):
    return tuple(r["moves"][key] for r in rows)


def finite_abs(v):
    return abs(v) if isinstance(v, (int, float)) and isfinite(v) else float("inf")


def screen(cases, rows, retain=(), limit=8):
    """Prefer distinct observed choices, but retain a same-choice challenger.
    A 30-position fingerprint is screening evidence, not proof of equivalence.
    """
    def rank(k):
        s = cp.stats(rows, k)
        phase = max((finite_abs(v) for v in s["phase_delta"].values()), default=float("inf"))
        return (max(phase / 10, finite_abs(s["delta_cp"]) / 3),
                finite_abs(s["delta_cp"]), -s["coverage"], k)

    ordered = sorted(cases, key=rank)
    chosen = {}
    for k in ("baseline", "previous-anchor", *retain):
        if k in cases and len(chosen) < limit:
            chosen[k] = cases[k]
    seen = {fingerprint(rows, k) for k in chosen}
    for k in ordered:
        if len(chosen) >= max(len(chosen), limit - 1):
            break
        fp = fingerprint(rows, k)
        if fp not in seen:
            chosen[k] = cases[k]
            seen.add(fp)
    # Reserve a slot for a challenger whose differences may lie outside
    # the sample. If diversity is scarce, backfill rather than discard all.
    for k in ordered:
        if len(chosen) >= limit:
            break
        if k not in chosen:
            chosen[k] = cases[k]
    audit = {"positions": len(rows), "probed": len(cases),
             "distinct_move_fingerprints": len({fingerprint(rows, k) for k in cases}),
             "retained": list(chosen), "deprioritized": sorted(set(cases) - set(chosen))}
    return chosen, audit


def select(fit, tune, cases, costs, supplement=None, *, style_penalty=None):
    """Minimize joint violations before optimizing headroom or global error."""
    supplement = supplement or {}

    def rank(k):
        f, t = fit[k], tune[k]
        result = policy.summarize(f, t)
        if result is None:
            return (3, float("inf"), float("inf"), float("inf"), k)
        g = abs(result["global_delta_cp"])
        a = result["absolute_panel_delta_cp"]
        phase = policy.phase_risk(f, t)[2]
        violations = [max(0, finite_abs(f["delta_cp"]) / 3 - 1),
                      max(0, finite_abs(t["delta_cp"]) / 5 - 1),
                      max(0, phase / 10 - 1), max(0, g / 3 - 1),
                      max(0, a / 4 - 1)]
        for p in (f, t):
            violations.extend([max(0, (.85 - p["coverage"]) / .85),
                               max(0, (12 - min(p["phase_support"].values())) / 12),
                               max(0, finite_abs(p["severe_gap"]) / .05 - 1),
                               max(0, finite_abs(p["mate_gap"]) / .05 - 1)])
        valid = policy.development_ok(f, t) and g <= 3 and a <= 4
        # A supplementary development panel is a soft robustness signal;
        # it never replaces the original FIT/TUNE or the reserved TEST.
        extra = supplement.get(k)
        drift = 0
        if extra and extra["delta_cp"] is not None:
            drift = max(finite_abs(extra["delta_cp"]) / 5,
                        policy.phase_risk(extra)[2] / 10)
        headroom = max(phase / 10, g / 3, a / 4)
        return (not valid, max(violations), sum(violations),
                headroom + .20 * min(drift, 3) + (style_penalty or {}).get(k, 0), g, a,
                costs.get(k) if costs.get(k) is not None else float("inf"), k)

    return min(cases, key=rank)


def install_profiles(dest, players, anchor, slug, prefix):
    """Static combined perturbations; actual UCI choices determine efficacy."""
    directory = dest / "personalities"
    ini = directory / "basic.ini"
    registered = cp.registered_aliases(ini)
    existing = {sha256(cp.profile_bytes(dest, p)).hexdigest() for p in players.values()}
    parent = players[anchor]
    raw = cp.profile_bytes(dest, parent).decode("utf-8-sig")
    groups = {
        "open": (("mobility", ("OwnMobility", "OppMobility", "PawnShield"), .12),),
        "mid": (("pressure", ("PiecePressure", "OwnAttack", "OwnMobility"), .15),
                ("activity", ("OwnMobility", "Outposts"), .18)),
        "final": (("pawns", ("PassedPawns", "PawnStructure"), .15),
                  ("material", ("PawnValueEg", "KnightValueEg", "BishopValueEg"), .04)),
    }
    if slug == "carlsen":
        groups["final"] += (("major", ("RookValueEg", "QueenValueEg"), .04),)
    additions, variants = {}, []
    for phase, family in groups.items():
        for label, keys, frac in family:
            for sign, suffix in ((-1, "down"), (1, "up")):
                params = {}
                for key in keys:
                    match = re.search(rf"(?m)^setoption name {key} value (-?\d+)[ \t]*$", raw)
                    if match:
                        params[key] = max(0, round(int(match[1]) * (1 + sign * frac)))
                if not params:
                    continue
                content = cp.render(raw, params).encode("utf-8")
                digest = sha256(content).hexdigest()
                if digest in existing:
                    continue
                existing.add(digest)
                alias = cp.safe_alias("CpV4" + digest[:20])
                filename = alias.lower() + ".txt"
                path = directory / filename
                if path.exists() and path.read_bytes() != content:
                    raise ValueError("V4 profile collision")
                if alias in registered and registered[alias] != filename:
                    raise ValueError("V4 alias collision")
                path.write_bytes(content)
                name = f"{prefix}-{phase}-{label}-{suffix}"
                players[name] = replace(parent, rodent_alias=alias, rodent_file=filename)
                variants.append(name)
                if alias not in registered:
                    additions[alias] = filename
    if additions:
        ini.write_text(cp.add_to_first_set(ini.read_text(), additions), encoding="utf-8")
    for name in variants:
        cp.validate(dest, players[name], players[name])
    return variants


def identity(dest, players, recipe):
    return (sha256(cp.profile_bytes(dest, players[recipe[0]])).hexdigest(), *recipe[1:])


def known_recipes(report):
    """Older reports only bind exact bytes for their selected personality."""
    name = report["recipe"][0]
    digest = report["profile_sha256"]
    cases = list(report["coarse_cases"].values())
    for stage in report["passes"]:
        cases.extend(stage["cases"].values())
        cases.extend(stage.get("fine_cases", {}).values())
    return {(digest, d, n) for p, d, n in cases if p == name}


def proposals(dest, players, anchor, fit, tune, variants, known, effective, limit=12):
    name, d, cap = anchor
    proposals = []
    def add(r):
        if not (6 <= r[1] <= 24 and 50000 <= r[2] <= 5000000):
            return
        key = identity(dest, players, r)
        if key not in known:
            known.add(key)
            proposals.append(r)
    error = direction.error_signal(fit, tune)
    sign = -1 if error > 1 else 1 if error < -1 else 0
    # Meaningfully cross the observed search budget; don't perturb an inactive cap.
    if sign <= 0 and effective and effective > 0:
        for frac in (.65, .85):
            add((name, d, direction.node(min(cap * .85, effective * frac))))
    if sign >= 0:
        add((name, direction.depth(d + 2), direction.node(cap * 1.3)))
    if sign <= 0:
        add((name, direction.depth(d - 2), cap))
    phases = {"opening": "open", "middlegame": "mid", "endgame": "final"}
    def phase_error(p):
        vals = [s["phase_delta"].get(p) for s in (fit, tune)]
        return max((v for v in vals if v is not None), key=abs, default=0)
    for phase in sorted(phases, key=lambda p: -abs(phase_error(p))):
        prefer = "down" if phase_error(phase) > 0 else "up"
        for suffix in (prefer, "up" if prefer == "down" else "down"):
            for alt in sorted(k for k in variants if f"-{phases[phase]}-" in k and k.endswith(suffix)):
                old = len(proposals)
                add((alt, d, cap))
                if len(proposals) > old:
                    break
    for alt in variants:
        add((alt, direction.depth(d + sign), direction.node(cap * (1 + .2 * sign))))
    for delta in (-1, 1, -3, 3):
        add((name, direction.depth(d + delta), cap))
    return proposals[:limit]
