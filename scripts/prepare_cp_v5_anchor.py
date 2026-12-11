"""Validate original V4 artifacts and preflight each individualized V5 plan."""
import base64
from hashlib import sha256
import json
from pathlib import Path
import sys

from chesssim import cp_v5 as v5


def prepare(root, target, manifest, slug):
    m = json.loads(Path(manifest).read_text())["players"][slug]
    root, target = Path(root), Path(target)
    target.mkdir(parents=True, exist_ok=True)
    reports = []
    for source, name, digest in (
        ("results/report.json", "report.json", m["report_sha256"]),
        ("prior/report.json", "history-prior.json", m["parent_sha256"]),
        ("prior/history-latest.json", "history-v3.json", m["history_v3_sha256"]),
        ("prior/history-parent.json", "history-older.json", m["history_older_sha256"]),
    ):
        raw = (root / source).read_bytes()
        if sha256(raw).hexdigest() != digest:
            raise ValueError("V5 source report hash mismatch: " + source)
        report = json.loads(raw)
        if report["slug"] != slug or sha256(base64.b64decode(report["profile_base64"], validate=True)).hexdigest() != report["profile_sha256"]:
            raise ValueError("V5 source profile mismatch")
        if reports and any(report[k] != reports[0][k] for k in
                           ("source_sha256", "engine_sha256", "stockfish_sha256", "book", "book_info")):
            raise ValueError("V5 source evidence mismatch")
        reports.append(report)
        (target / name).write_bytes(raw)
    r = reports[0]
    if r["profile_sha256"] != m["profile_sha256"] or r["recipe"][1:] != m["anchor_recipe"]:
        raise ValueError("V5 selected anchor mismatch")
    known = set().union(*(v5.measured_identities(h) for h in reports))
    raw = base64.b64decode(r["profile_base64"])
    d, n = r["recipe"][1:]
    k = r["selected"]
    args = (slug, raw, d, n, r["fit"][k], r["tune"][k], r["mean_development_nodes"], known)
    first = v5.plan(*args)
    screened = {v5.identity(blob, depth, cap) for _, blob, depth, cap in first}
    second = v5.plan(*args, screened=screened, stage=2)
    if len(first) < 2 or len(second) < 2:
        raise ValueError("V5 preflight failed: insufficient distinct recipes")
    print("CP_V5_PLAN_VERIFIED", slug, "stage1", len(first), "stage2", len(second),
          "first", first[0][0], "second", second[0][0], flush=True)


if __name__ == "__main__":
    prepare(*sys.argv[1:])
