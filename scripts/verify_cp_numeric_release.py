"""Check exact frozen product bindings against downloaded original reports."""
import json
from hashlib import sha256
from pathlib import Path
import sys

from chesssim.cp_product_policy import assess
from chesssim.qualified_runtime import assets


def development_selection(report):
    # Global recovery keeps FIT/TUNE at the top level, even when it also
    # records passes. Roster calibration nests them in the selected pass.
    return report if "fit" in report else report["passes"][-1]


def main():
    root = Path(sys.argv[1])
    registry = assets()
    for slug in (sys.argv[2:] or ("taimanov", "gligoric", "grischuk", "mamedyarov",
                                   "portisch", "ivanchuk", "kamsky")):
        a = registry[slug]
        raw = (root / a.get("qualification_report_path", f"{slug}/results/report.json")).read_bytes()
        r = json.loads(raw)
        ev = a["evidence"]
        assert sha256(raw).hexdigest() == a["qualification_report_sha256"]
        assert r["slug"] == slug and r["profile_base64"] == a["profile_base64"]
        assert r["profile_sha256"] == a["hashes"]["profile"]
        assert r["engine_sha256"] == a["hashes"]["rodent"]
        assert r["source_sha256"] == a["historical_source_sha256"]
        assert r["book_info"]["sha256"] == a["historical_book_digest"]
        selection = development_selection(r)
        if selection is not r:
            # Roster calibration freezes a byte-addressed CpV5 personality.
            assert r["revision"] == a["qualification_revision"]
            assert r["selected"] == a["qualification_selected"] == selection["selected"]
            assert a["alias"] == "CpV5" + r["profile_sha256"][:20]
            assert selection["cases"][r["selected"]] == r["recipe"]
            assert r["product_assessment"]["eligible"]
            assert r["games"] == a["practical_evidence"]["games"]
            assert len(r["games"]) == 4 and all(g["usable"] for g in r["games"])
        else:
            assert r["alias"] == a["alias"]
        assert r["test_gate"] == a["test_gate"]
        assert r["recipe"] == [a["wave_variant"], a["depth"], a["uci_node_cap"]]
        if "test_scope" in a:
            assert r["test_scope"] == a["test_scope"]
        for panel, stats in (("fit", selection["fit"][r["selected"]]),
                             ("tune", selection["tune"][r["selected"]]), ("test", r["test"])):
            assert all(stats[k] == v for k, v in ev[panel].items()), (slug, panel)
        assert assess(ev["fit"], ev["tune"], ev["test"])["eligible"]
        print("CP_PRODUCT_VERIFIED", slug)


if __name__ == "__main__":
    main()
