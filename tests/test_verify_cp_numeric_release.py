"""Original global reports may also record passes without nesting selection."""
from pathlib import Path
import runpy


selection = runpy.run_path(str(Path(__file__).resolve().parents[1] /
                               "scripts/verify_cp_numeric_release.py"))["development_selection"]


def test_global_report_retains_top_level_selection_with_pass_inventory():
    report = {"fit": {"anchor": {}}, "tune": {"anchor": {}},
              "selected": "anchor", "passes": [{"candidates": ["anchor"]}]}
    assert selection(report) is report


def test_roster_report_uses_final_development_pass():
    first = {"fit": {}, "tune": {}, "selected": "old"}
    final = {"fit": {}, "tune": {}, "selected": "chosen"}
    assert selection({"passes": [first, final]}) is final
