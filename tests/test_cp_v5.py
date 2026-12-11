from hashlib import sha256
import pytest

from chesssim import cp_v5 as v5


RAW = "".join(f"setoption name {k} value 100\n" for k in
              (*v5.MID, *v5.END, "PawnValueEg", "RookValueEg")).encode()


def panel(delta):
    return {"delta_cp": delta, "numeric": 90,
            "phase_delta": {"opening": 0, "middlegame": 10.9, "endgame": -10.8}}


@pytest.mark.parametrize("slug", sorted(v5.PLAYERS))
def test_actual_individual_plan_has_fresh_second_pass(slug):
    effective = {"mequinho": 756993, "leko": 2910556,
                 "bronstein": 1156443, "pillsbury": 1739081}[slug]
    measured = {v5.identity(RAW, 20, 2500000)}
    original = measured.copy()
    f, t = panel(0), panel(5.8 if slug in ("bronstein", "pillsbury") else 1)
    first = v5.plan(slug, RAW, 20, 2500000, f, t, effective, measured)
    ids = {v5.identity(raw, d, n) for _, raw, d, n in first}
    second = v5.plan(slug, RAW, 20, 2500000, f, t, effective, measured, ids, stage=2)
    assert 2 <= len(first) <= 12 and 2 <= len(second) <= 12
    assert measured == original
    assert len(ids) == len(first)
    assert not ids & {v5.identity(raw, d, n) for _, raw, d, n in second}
    label, raw, _, cap = first[0]
    if slug == "mequinho":
        assert "mid-down-final-up" in label
        assert b"OwnAttack value 96" in raw and b"PassedPawns value 104" in raw
    elif slug == "leko":
        assert label.startswith("mid-down")
        assert b"OwnAttack value 97" in raw and b"PassedPawns value 100" in raw
    else:
        assert label.startswith("effective-cap") and cap < effective
        assert any(n < effective and blob != RAW for _, blob, _, n in first)


def test_truncation_does_not_mark_unemitted_proposals():
    measured = set()
    args = ("leko", RAW, 20, 2500000, panel(0), panel(1), 1000000, measured)
    one = v5.plan(*args, limit=1)
    many = v5.plan(*args, limit=12)
    assert not measured and many[:1] == one and len(many) > 1
    assert sha256(one[0][1]).hexdigest()


def test_fresh_recipes_cannot_all_be_eliminated_by_controls():
    cases = {k: (k, 16, 1000000) for k in ("baseline", "previous-anchor", "a", "b", "c", "d")}
    selected = {k: cases[k] for k in ("baseline", "previous-anchor", "a", "b")}
    result = v5.reserve_fresh(selected, cases, {"c", "d"}, lambda k: k, 4,
                              retain=("baseline", "previous-anchor"))
    assert set(result) == {"baseline", "previous-anchor", "c", "d"}
