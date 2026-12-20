"""Consolidate strength-equivalence reports from downloaded Actions artifacts.

Usage: python scripts/seq_summary.py ARTIFACT_DIR OUTPUT_JSON
ARTIFACT_DIR holds folders named seq-<plan>-<player>-s<N>; the latest segment
with a report.json wins. Writes a JSON summary with file hashes and prints a
Markdown table.
"""
import hashlib
import json
import re
import sys
from pathlib import Path

PHASES = ("opening", "middlegame", "endgame")


def latest_reports(root):
    found = {}
    for folder in sorted(Path(root).iterdir()):
        m = re.fullmatch(r"seq-(strength-equivalence(?:-frozen)?|fallback)-([a-z-]+)-s(\d)", folder.name)
        if not m:
            continue
        plan, player, segment = m.group(1), m.group(2), int(m.group(3))
        report = folder / "report.json"
        key = (plan, player)
        if report.exists() and (key not in found or found[key][0] < segment):
            found[key] = (segment, report)
        elif key not in found or (found[key][1] is None and found[key][0] < segment):
            found.setdefault(key, (segment, None))
    return found


def fmt(x, nd=2):
    return "—" if x is None else f"{x:+.{nd}f}"


def summarize(report, path):
    sel = report.get("selection", {})
    conf = report.get("confirmation", {}).get("pooled", {})
    point, ci = conf.get("point") or {}, conf.get("ci90") or {}
    return {
        "slug": report["slug"], "status": report["status"],
        "report_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "artifact_folder": path.parent.name,
        "recipe": report.get("recipe"), "bound": sel.get("bound"),
        "fit_target_human_wp": sel.get("target"),
        "predicted_power": (sel.get("power") or {}).get("probability"),
        "games": conf.get("games"), "positions": conf.get("positions"), "coverage": conf.get("coverage"),
        "human_wp": point.get("human"), "engine_wp": point.get("engine"),
        "global": point.get("global"), "global_ci90": ci.get("global"),
        "phase": point.get("phase"), "phase_ci90": ci.get("phase"),
        "severe_gap": point.get("severe"), "match": point.get("match"),
        "control_match": point.get("control_match"), "style": point.get("style"),
        "style_ci90": ci.get("style"),
        "decision": report.get("decision"),
        "clock_games": [{k: g.get(k) for k in ("status", "termination", "result", "plies", "usable")}
                        for g in report.get("clock_games", [])],
        "phase_budgets": sel.get("phase_budgets"),
    }


def main():
    root, output = Path(sys.argv[1]), Path(sys.argv[2])
    rows, pending = [], []
    for (plan, player), (segment, path) in sorted(latest_reports(root).items()):
        if path is None:
            pending.append({"plan": plan, "slug": player, "last_segment": segment})
            continue
        item = summarize(json.loads(path.read_text()), path)
        item["plan"] = plan
        rows.append(item)
    output.write_text(json.dumps({"schema": "strength-equivalence-summary-v1", "reports": rows,
                                  "pending": pending}, indent=1, sort_keys=True) + "\n")
    print("| Jogador | Resultado | Receita | Humano / motor | Global (IC 90%) | Abertura | Meio-jogo | Final | Estilo vs Simple | Motivos |")
    print("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for r in rows:
        recipe = f"d{r['recipe'][1]} · {r['recipe'][2]:,} nós".replace(",", ".") if r.get("recipe") else "—"
        ci = r.get("global_ci90")
        glob = f"{fmt(r['global'])} [{ci[0]:+.2f}; {ci[1]:+.2f}]" if ci else fmt(r.get("global"))
        ph = r.get("phase") or {}
        hw = f"{r['human_wp']:.2f} / {r['engine_wp']:.2f}" if r.get("human_wp") is not None else "—"
        style = f"{r['match']:.0%} vs {r['control_match']:.0%}" if r.get("match") is not None else "—"
        dec = r.get("decision") or {}
        reasons = ", ".join(dec.get("reasons", []) + dec.get("wide", [])) or "—"
        print(f"| {r['slug']} | {r['status']} | {recipe} | {hw} | {glob} | {fmt(ph.get('opening'))} | "
              f"{fmt(ph.get('middlegame'))} | {fmt(ph.get('endgame'))} | {style} | {reasons} |")
    for p in pending:
        print(f"| {p['slug']} | em andamento (segmento {p['last_segment']}) | | | | | | | | |")


if __name__ == "__main__":
    main()
