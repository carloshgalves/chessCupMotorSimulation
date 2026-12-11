"""Reuse exact engine choices, not reference scores, across development stages."""
from . import bilateral_cp as cp


class MoveCache:
    def __init__(self):
        self.moves = {}
        self.conflicts = set()
        self.hits = 0
        self.misses = 0

    @staticmethod
    def key(row, recipe, profile):
        return cp.digest([row, profile, recipe[1], recipe[2]])

    def remember(self, key, move, telemetry):
        value = (move, telemetry)
        if key in self.conflicts:
            return
        if key in self.moves and self.moves[key] != value:
            self.moves.pop(key)
            self.conflicts.add(key)
        else:
            self.moves[key] = value

    def ingest(self, rows, panel, cases, profiles, labels=None):
        cp.verify_rows(rows, panel, cases)
        for row, pos in zip(rows, panel):
            for label in (labels if labels is not None else cases):
                self.remember(self.key(pos, cases[label], profiles[label]),
                              row["moves"][label], row["telemetry"][label])

    def measure(self, ref, engines, cases, rows, profiles):
        results = []
        for row in rows:
            board = cp.board_for(row)
            moves, telemetry = {"human": row["move"]}, {}
            for label, recipe in cases.items():
                key = self.key(row, recipe, profiles[label])
                value = self.moves.get(key)
                if value is None:
                    self.misses += 1
                    value = cp.engine_move(engines[recipe[0]], board, recipe)
                    self.remember(key, *value)
                else:
                    self.hits += 1
                moves[label], telemetry[label] = value
            # Reference depth/stability depend on all choices in this stage.
            # Always recompute them rather than mixing incomparable scores.
            history = cp.adaptive_reference(ref, board, moves)
            final = history[-1]
            best = final["evals"][final["ranked"][0]["move"]]
            scores = {k: cp._policy_metric(best, final["evals"][move])
                      for k, move in moves.items()}
            results.append({**row, "moves": moves, "scores": scores, "reference": history,
                            "telemetry": telemetry, "stable": not final["inconsistent"]})
        return results


def seed_previous(cache, previous, fit_panel, tune_panel):
    """Reuse the proven selected profile across measured depths/caps, within a report."""
    key = previous["selected"]
    last = previous["passes"][-1]
    fit_rows = last.get("fine_rows", previous["coarse_rows"])
    fit_cases = last.get("fine_cases", previous["coarse_cases"])
    tune_rows, tune_cases = last["tune_rows"], last["cases"]
    if tuple(fit_cases[key]) != tuple(previous["recipe"]) or tuple(tune_cases[key]) != tuple(previous["recipe"]):
        raise ValueError("Previous selected recipe changed")
    for rows, panel, cases, stats in (
            (fit_rows, fit_panel, fit_cases, previous["fit"][key]),
            (tune_rows, tune_panel, tune_cases, previous["tune"][key])):
        if cp.stats(rows, key) != stats:
            raise ValueError("Previous selected statistics mismatch")
        inventory = previous.get("profile_inventory", {})
        hashes = {label: previous["profile_sha256"] for label, recipe in cases.items()
                  if recipe[0] == previous["recipe"][0]}
        # Only final-pass labels have a profile inventory in V4; verify
        # their recipes are identical before importing engine choices.
        for label in cases.keys() & last["cases"].keys() & inventory.keys():
            if tuple(cases[label]) == tuple(last["cases"][label]):
                hashes[label] = inventory[label]
        cache.ingest(rows, panel, cases, hashes, labels=tuple(hashes))
