"""Verify original report hashes and derive the authorized development anchor."""
import base64
from hashlib import sha256
import json
from pathlib import Path
import sys

root, target, manifest, player = map(str, sys.argv[1:])
root, target = Path(root), Path(target)
m = json.loads(Path(manifest).read_text())["players"][player]

def load(path, expected):
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != expected:
        raise ValueError("Original report hash mismatch: " + str(path))
    r = json.loads(raw)
    if r["slug"] != player or sha256(base64.b64decode(r["profile_base64"], validate=True)).hexdigest() != r["profile_sha256"]:
        raise ValueError("Report/profile identity mismatch")
    return raw, r

raw, latest = load(root / "results/report.json", m["report_sha256"])
old_raw, parent = load(root / "prior/report.json", m["parent_sha256"])
if latest["profile_sha256"] != m["profile_sha256"]:
    raise ValueError("Selected V3 profile mismatch")
for key in ("source_sha256", "engine_sha256", "stockfish_sha256", "book", "book_info"):
    if latest[key] != parent[key]:
        raise ValueError("Historical evidence mismatch: " + key)
target.mkdir(parents=True, exist_ok=True)
(target / "history-latest.json").write_bytes(raw)
(target / "history-parent.json").write_bytes(old_raw)
mode = m.get("anchor", "latest")
if mode == "parent":
    selected = old_raw
elif mode == "alternate":
    key = m["alternate"]
    stage = latest["passes"][0]
    recipe = stage["cases"][key]
    if recipe[0] != "retry-anchor" or recipe[1:] != [15, 3500000]:
        raise ValueError("Unexpected Mequinho recipe")
    derived = dict(latest, selected=key, recipe=recipe, passes=[stage],
                   fit=stage["fit"], tune=stage["tune"], test=None,
                   test_rows=[], test_baseline=None, test_gate="NOT_RUN_DEVELOPMENT_FAILED",
                   status="DEVELOPMENT_TARGET_NOT_ESTABLISHED",
                   profile_base64=parent["profile_base64"], profile_sha256=parent["profile_sha256"],
                   alias=parent["alias"], mean_development_nodes=stage["mean_nodes"][key],
                   global_policy=None, product_assessment=None,
                   anchor_derivation={"source_report_sha256": m["report_sha256"],
                                      "parent_report_sha256": m["parent_sha256"], "pass": 1, "key": key})
    selected = json.dumps(derived, sort_keys=True, allow_nan=False).encode()
else:
    selected = raw
(target / "report.json").write_bytes(selected)
print("CP_V4_ANCHOR_VERIFIED", player, mode, json.loads(selected)["recipe"])
