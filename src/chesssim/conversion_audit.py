"""Independent replay and matched Simple control for practical qualification."""
import argparse
import csv
from dataclasses import replace
from math import comb
from pathlib import Path
import time

from . import bilateral_cp as cp
from .conversion_policy import SCHEMA, digest, summarize
from .conversion_review import CONTROL, SIMPLE, panel_from_artifacts, play, replay
from .cp_checkpoints import Checkpoints
from .measured_calibration import exclusive


def contrast(wins, losses):
    """Exact one-sided paired sign test. Missing support never means equivalence."""
    n = wins + losses
    return sum(comb(n, i) for i in range(wins + 1)) / (2 ** n)


def compare(results, baseline):
    summary = summarize(results)
    if not summary["complete"]:
        return summary
    if not summarize(baseline)["complete"]:
        summary["status"] = "INSUFFICIENT_CONTROL"
        return summary
    control = {(i, role): score for i, role, score in baseline}
    for role in ("conversion", "defense"):
        wins = losses = 0
        def success(outcome):
            return outcome == "win" or (role == "defense" and outcome == "draw")
        for i, r, score in results:
            if r != role:
                continue
            shift = int(success(score)) - int(success(control[i, r]))
            wins += shift > 0
            losses += shift < 0
        probability = contrast(wins, losses)
        summary[role].update(gains=wins, setbacks=losses, p_worse=probability,
                             control_successes=summary[role]["successes"] - wins + losses)
        if probability <= 0.025:
            summary["status"] = "REVIEW_DEFICIT"
    return summary


def reference(bundle, folder, panel):
    """Simple vs Simple, one game per position, viewed once from each side."""
    with exclusive(folder):
        results = []
        player = replace(SIMPLE, slug="reference")
        writer = Checkpoints(folder, None, SCHEMA)
        for i, point in enumerate(panel):
            path = folder / f"{i:02}.json"
            key = digest([SCHEMA, digest(panel), CONTROL, cp.RODENT_HASHES["simple"],
                          cp.RODENT_HASHES["rodent"], i])
            if not path.exists():
                pgn = play(bundle, player, CONTROL, point["fen"], point["white_adv"])
                replay(pgn, point["fen"], point["white_adv"])
                writer.write(path, {"pgn": pgn, "hash": digest([key, pgn])})
            doc = cp.load(path)
            if digest([key, doc["pgn"]]) != doc["hash"]:
                raise ValueError("Control changed")
            for role in ("conversion", "defense"):
                white = point["white_adv"] == (role == "conversion")
                results.append((i, role, replay(doc["pgn"], point["fen"], white)))
            print("CONTROL", i + 1, flush=True)
        return results


def verified_results(folder, panel):
    doc = cp.load(folder / "report.json")
    keys = ("schema", "slug", "kind", "profile_sha256", "limits", "panel_sha256", "control",
            "engine_sha256", "simple_sha256", "source_sha256", "implementation")
    identity = {k: doc[k] for k in keys}
    if (doc["schema"] != SCHEMA or doc["panel_sha256"] != digest(panel)
            or doc["control"] != list(CONTROL) or doc["simple_sha256"] != cp.RODENT_HASHES["simple"]
            or doc["engine_sha256"] != cp.RODENT_HASHES["rodent"] or doc["slug"] != folder.name
            or doc["kind"] != folder.parent.name):
        raise ValueError("Unexpected review identity")
    results = []
    for record in doc["evidence"]:
        i, role = record["index"], record["role"]
        if role not in ("conversion", "defense") or type(i) is not int or not 0 <= i < len(panel):
            raise ValueError("Invalid review key")
        point = panel[i]
        white = point["white_adv"] == (role == "conversion")
        binding = digest([identity, i, role, white])
        game = cp.load(folder / f"{i:02}-{role}.json")
        if not (binding == game["binding"] and digest([binding, game["pgn"]]) == game["hash"] == record["hash"]):
            raise ValueError("Game hash mismatch")
        outcome = replay(game["pgn"], point["fen"], white)
        if record["result"] != outcome:
            raise ValueError("Outcome mismatch")
        results.append((i, role, outcome))
    if any(doc.get(k) != value for k, value in summarize(results).items()):
        raise ValueError("Review total mismatch")
    return identity, results


def export(state, out, panel, baseline):
    if (state / "cohort.json").is_file():
        cohort = cp.load(state / "cohort.json")
    else:
        reports = sorted(state.glob("candidate/*/report.json"))
        if not reports:
            raise ValueError("No review reports or cohort")
        cohort = {"players": [{"kind": "candidate", "slug": p.parent.name, "error": None}
                              for p in reports]}
    reports = []
    for task in cohort["players"]:
        folder = state / task["kind"] / task["slug"]
        if (folder / "report.json").exists():
            identity, results = verified_results(folder, panel)
            reports.append({**identity, **compare(results, baseline), "error": task["error"]})
        else:
            reports.append({**task, **summarize([])})
    out.mkdir(exist_ok=True, parents=True)
    tmp = out / "progress.tmp"
    with tmp.open("w", encoding="utf-8-sig") as stream:
        w = csv.writer(stream, delimiter=";")
        w.writerow(["Jogador", "Perfil", "Conversões", "Vantagens", "Defesas", "Posições inferiores",
                    "Revisão", "Erro"])
        for r in reports:
            c, d = r["conversion"], r["defense"]
            w.writerow([r["slug"], r["kind"], c["successes"], c["games"], d["successes"],
                        d["games"], r["status"], r["error"]])
    tmp.replace(out / "progress.csv")
    Checkpoints(out, None, SCHEMA).write(out / "audit.json",
                                        {"control": summarize(baseline), "reports": reports})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("artifacts", "bundle", "state", "output"):
        parser.add_argument("--" + flag, type=Path, required=True)
    parser.add_argument("--watch", action="store_true")
    args = parser.parse_args()
    panel = panel_from_artifacts(args.artifacts)
    with exclusive(args.output):
        export(args.state, args.output, panel, [])
        baseline = reference(args.bundle, args.output / "control", panel)
        while True:
            export(args.state, args.output, panel, baseline)
            if not args.watch:
                break
            time.sleep(120)


if __name__ == "__main__":
    main()
