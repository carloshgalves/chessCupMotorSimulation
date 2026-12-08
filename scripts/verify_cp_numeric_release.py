"""Check exact frozen product bindings against downloaded original reports."""
import json
from hashlib import sha256
from pathlib import Path
import sys

from chesssim.cp_product_policy import assess
from chesssim.qualified_runtime import assets


def main():
    root = Path(sys.argv[1])
    registry = assets()
    for slug in (sys.argv[2:] or ("taimanov", "gligoric", "grischuk", "mamedyarov",
                                   "portisch", "ivanchuk", "kamsky")):
        raw = (root / slug / "results" / "report.json").read_bytes()
        r = json.loads(raw)
        a = registry[slug]
        ev = a["evidence"]
        assert sha256(raw).hexdigest() == a["qualification_report_sha256"]
        assert r["slug"] == slug and r["profile_base64"] == a["profile_base64"]
        assert r["profile_sha256"] == a["hashes"]["profile"]
        assert r["engine_sha256"] == a["hashes"]["rodent"]
        assert r["source_sha256"] == a["historical_source_sha256"]
        assert r["book_info"]["sha256"] == a["historical_book_digest"]
        assert r["alias"] == a["alias"] and r["test_gate"] == a["test_gate"]
        assert r["recipe"] == [a["wave_variant"], a["depth"], a["uci_node_cap"]]
        if "test_scope" in a:
            assert r["test_scope"] == a["test_scope"]
        for panel, stats in (("fit", r["fit"][r["selected"]]),
                             ("tune", r["tune"][r["selected"]]), ("test", r["test"])):
            assert all(stats[k] == v for k, v in ev[panel].items()), (slug, panel)
        assert assess(ev["fit"], ev["tune"], ev["test"])["eligible"]
        print("CP_PRODUCT_VERIFIED", slug)


if __name__ == "__main__":
    main()
