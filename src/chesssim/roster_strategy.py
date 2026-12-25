"""Player-specific experiments. Only development measurements inform proposals."""
from collections import defaultdict
from statistics import mean
from pathlib import Path

import chess

from . import bilateral_cp as cp
from . import cp_directional as direction
from . import cp_v5 as v5
from .cp_preference_pilot import FEATURES, PLAYERS, feature_rows
from .qualified_runtime import STRENGTH_PARTITION

MANIFEST = Path("docs/evidence/roster32-calibration.json")


def manifest():
    doc = cp.load(MANIFEST)
    # This manifest predates the strength-equivalence releases and still lists them.
    earlier = {s for s, a in cp.assets().items() if a.get("partition_version") != STRENGTH_PARTITION}
    pending = {p.slug for p in cp.load_roster()} - earlier
    pairs = doc["pairs"]
    scheduled = [s for pair in pairs for s in pair]
    if (doc["schema"] != "roster-calibration-v1"
            or set(doc["players"]) != pending or any(len(p) not in (1, 2) for p in pairs)
            or len(scheduled) != len(set(scheduled))
            or set(scheduled) != pending - set(PLAYERS)):
        raise ValueError("Frozen, duplicated or missing player")
    for slug, spec in doc["players"].items():
        if (spec["period"] != list(cp.PERIOD[slug]) or spec["phase"] not in cp.PHASES
                or spec["family"] not in {"phase", "search", "stratified", "broad", "limited", "preference"}
                or (spec["family"] == "preference") != (slug in PLAYERS)
                or (spec["family"] == "limited") != (slug in {"keres", "morphy", "philidor"})
                or (spec["anchor"] is None) != (slug in {"nakamura", "philidor"})
                or spec["direction"] not in (-1, 0, 1)
                or len(spec["axes"]) != 2 or any(len(a) != 2 or set(a) - set(cp.EVAL_KEYS)
                                                  for a in spec["axes"])):
            raise ValueError("Invalid player strategy: " + slug)
    return doc


def search_sign(fit, tune):
    error = direction.error_signal(fit, tune)
    return -1 if error > 1 else 1 if error < -1 else 0


def proposals(spec, raw, depth, cap, seen, stage, effective, sign):
    family = spec["family"]
    if stage not in (1, 2) or family == "preference":
        raise ValueError("Wrong experiment")
    used = set(seen) | {v5.identity(raw, depth, cap)}
    result = []

    def add(label, changes=None, d=depth, n=cap):
        blob = v5.changed(raw, changes) if changes else raw
        # Preserve sub-50k anchors, including Caruana at 25k.
        d = direction.depth(d)
        n = min(cp.CAP, max(10000, round(n)))
        key = v5.identity(blob, d, n)
        if key not in used:
            result.append((label, blob, d, n))
            used.add(key)

    a, b = spec["axes"]
    step = (.08 if stage == 1 else .035) * (.5 if family == "limited" else 1)
    for side in (-1, 1):
        for name, keys in (("primary", a), ("secondary", b)):
            add(f"{name}:{side}", dict.fromkeys(keys, side * step))
        add(f"opposed:{side}", dict.fromkeys(a, side * step) | dict.fromkeys(b, -side * step))
        if family == "phase":
            add(f"joint:{side}", dict.fromkeys(a + b, side * step * .65))
            add(f"primary-small:{side}", dict.fromkeys(a, side * step * .5))

    if family in ("search", "broad", "stratified"):
        effective = min(effective or cap, cap)
        factors = (.58, .80) if stage == 1 else (.70, .91)
        for side in (-1, 1):
            for factor in (factors if sign in (0, side) else factors[-1:]):
                if side < 0:
                    add(f"reduce:{factor}", n=effective * factor)
                else:
                    add(f"raise:{factor}", d=depth + (2 if factor < .75 else 1), n=cap / factor)
            if side == sign or sign == 0:
                add(f"depth:{side}", d=depth + side * (2 if stage == 1 else 1),
                    n=cap * (1 + side * .15))
        if sign >= 0 and not any(d > depth or n > cap for _, _, d, n in result):
            # Saturated or previously tested budgets need interaction probes.
            # At the absolute ceiling (Korchnoi), stay within it.
            for i in (-1, 1):
                add(f"ceiling-interaction:{i}", dict.fromkeys(a, i * step * .75),
                    d=depth + (3 if stage == 1 else 1), n=cap * 1.11)
        if sign > 0 and (depth < direction.MAX_DEPTH or cap < cp.CAP) and not any(
                d > depth or n > cap for _, _, d, n in result):
            raise ValueError("No stronger budget tested")
    if len(result) < 2:
        raise ValueError("No independent challenger profiles")
    return result


def stratify(panel, limit=12):
    """Round-robin by side and presence of a historical check or capture."""
    cells = defaultdict(list)
    for row in panel:
        board = cp.board_for(row)
        move = chess.Move.from_uci(row["move"])
        cells[row["phase"], board.turn, board.is_capture(move) or board.gives_check(move)].append(row)
    chosen = []
    for phase in cp.PHASES:
        groups = [cells[k] for k in sorted(cells) if k[0] == phase]
        ranked = [row for i in range(limit) for group in groups for row in group[i:i+1]]
        chosen.extend(ranked[:limit])
    return chosen


def style(rows, cases, target):
    """Distance of mean tendencies on the same boards, separated by phase."""
    gaps = defaultdict(list)
    for row in rows:
        board = cp.board_for(row)
        vectors = feature_rows(board, set(row["moves"].values()))
        human = vectors[row["move"]]
        for k in cases:
            vector = vectors[row["moves"][k]]
            gaps[k, row["phase"]].append([x-y for x, y in zip(vector, human, strict=True)])
    result = {}
    for k in cases:
        by_phase = {}
        for p in cp.PHASES:
            if gaps[k, p]:
                by_phase[p] = dict(zip(FEATURES, map(mean, zip(*gaps[k, p])), strict=True))
        distances = [mean(map(abs, v.values())) for v in by_phase.values()]
        if target in by_phase:
            distances.append(mean(map(abs, by_phase[target].values())))
        result[k] = {"phase_gaps": by_phase, "distance": mean(distances) if distances else None}
    return result
