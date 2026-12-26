import random
from itertools import combinations, permutations

import pytest

from chesssim.matching import max_weight_matching
from chesssim.swiss import (Player, pair_round, round_limits, swiss_rounds,
                            swiss_standings, white_first)


def best(weights, free):
    if len(free) < 2:
        return 0
    first, others = free[0], free[1:]
    return max([best(weights, others)] + [
        weights[first][x] + best(weights, [y for y in others if y != x])
        for x in others if weights[first][x]])


@pytest.mark.parametrize("n", range(2, 10))
def test_matching_equals_brute_force(n):
    rng = random.Random(n)
    for _ in range(120):
        w = [[0] * n for _ in range(n)]
        for i, j in combinations(range(n), 2):
            w[i][j] = w[j][i] = rng.choice([0, rng.randrange(1, 9), rng.randrange(1, 10**30)])
        mate = max_weight_matching(w)
        for i, j in enumerate(mate):
            assert j is None or (mate[j] == i and w[i][j] > 0)
        assert sum(w[i][j] for i, j in enumerate(mate) if j is not None) // 2 == \
            best(w, list(range(n)))


def tournament(n, total, seed):
    names = [f"p{i:02d}" for i in range(n)]
    rng, results = random.Random(seed), {}
    for _ in range(total):
        rounds, byes = swiss_rounds(names, total, seed, results)
        for game in rounds[-1]:
            gap = int(game["black"][1:]) - int(game["white"][1:])
            results[game["id"]] = rng.choices(
                ["1-0", "1/2-1/2", "0-1"], [30 + gap, 30, 30 - gap] if abs(gap) < 25
                else ([60, 20, 5] if gap > 0 else [5, 20, 60]))[0]
    return names, *swiss_rounds(names, total, seed, results), results


@pytest.mark.parametrize("n", [4, 5, 6, 7, 8, 9, 11, 14, 16, 21, 32])
def test_absolute_rules_hold_through_whole_tournaments(n):
    for total in set(round_limits(n)):
        if total > 9:
            continue
        for seed in range(4):
            names, rounds, byes, _ = tournament(n, total, seed)
            assert len(rounds) == total
            pairs = [frozenset((g["white"], g["black"])) for r in rounds for g in r]
            assert len(pairs) == len(set(pairs)), "opponents never meet twice"
            free = [b for b in byes if b]
            assert len(free) == (total if n % 2 else 0) == len(set(free))
            for games, bye in zip(rounds, byes):
                seen = [s for g in games for s in (g["white"], g["black"])]
                assert sorted(seen + ([bye] if bye else [])) == names


@pytest.mark.parametrize("n,total", [(16, 5), (21, 5), (32, 6)])
def test_colours_stay_balanced_before_the_last_round(n, total):
    for seed in range(4):
        names, rounds, _, _ = tournament(n, total, seed)
        for name in names:
            colours = "".join("w" if g["white"] == name else "b"
                              for r in rounds[:-1] for g in r
                              if name in (g["white"], g["black"]))
            assert abs(colours.count("w") - colours.count("b")) <= 2
            assert "www" not in colours and "bbb" not in colours


def test_first_round_is_top_half_against_bottom_half_with_alternating_colours():
    names = list("abcdefgh")
    rounds, byes = swiss_rounds(names, 3, 0, {})
    assert [(g["white"], g["black"]) for g in rounds[0]] == [
        ("a", "e"), ("f", "b"), ("c", "g"), ("h", "d")]
    assert byes == [None] and len(rounds) == 1, "round two waits for the results"
    _, byes = swiss_rounds(names[:7], 3, 0, {})
    assert byes == ["g"], "the lowest seed rests first"


def test_second_round_pairs_equal_scores():
    names = list("abcdefgh")
    results = {"r001-g01": "1-0", "r001-g02": "0-1", "r001-g03": "1-0", "r001-g04": "0-1"}
    rounds, _ = swiss_rounds(names, 3, 0, results)
    # Everybody wants the other colour, so a-c and b-d would clash: a and c had
    # white, b and d had black.
    assert {frozenset((g["white"], g["black"])) for g in rounds[1]} == {
        frozenset("ad"), frozenset("bc"), frozenset("eh"), frozenset("fg")}
    for g in rounds[1]:
        first = next(x for x in rounds[0] if g["white"] in (x["white"], x["black"]))
        assert first["black"] == g["white"], "colours alternate"


def make(rank, score, colours="", opponents=(), floats=()):
    return Player(rank, score, list(colours), set(opponents), list(floats))


def ranks(pairs):
    return {frozenset((a.rank, b.rank)) for a, b in pairs}


def test_odd_scoregroup_sends_its_lowest_player_down():
    players = [make(0, 2, "wb"), make(1, 2, "bw"), make(2, 2, "wb"),
               make(3, 0, "bw"), make(4, 0, "wb"), make(5, 0, "bw")]
    pairs, bye = pair_round(players, 3, 5)
    assert bye is None
    assert ranks(pairs) == {frozenset((0, 1)), frozenset((2, 3)), frozenset((4, 5))}


def test_last_float_is_not_repeated_when_avoidable():
    players = [make(0, 2, "wb"), make(1, 2, "wb"), make(2, 2, "wb", floats=["D"]),
               make(3, 0, "wb"), make(4, 0, "wb"), make(5, 0, "wb")]
    pairs, _ = pair_round(players, 3, 5)
    down = next(p for pair in pairs for p in pair if p.score == 2 and
                any(q.score == 0 for q in pair))
    assert down.rank != 2


def test_a_bracket_yields_when_the_rest_could_not_be_paired():
    # The two leaders could play each other, but 2 and 3 already met.
    players = [make(0, 4, "wb"), make(1, 4, "bw"),
               make(2, 0, "wb", {3}), make(3, 0, "bw", {2})]
    pairs, _ = pair_round(players, 3, 5)
    assert frozenset((0, 1)) not in ranks(pairs) and len(pairs) == 2


def test_colour_rules():
    assert white_first(make(0, 0, "b"), make(1, 0, "w"), "w")
    assert not white_first(make(0, 0, "w"), make(1, 0, "b"), "w")
    # Same wish: the stronger preference wins, then the higher rank.
    assert not white_first(make(0, 0, "wb"), make(1, 0, "wbb"), "w")
    assert white_first(make(0, 0, "wb"), make(1, 0, "wb"), "w")
    # Same strength: go back to the last round with different colours.
    assert white_first(make(0, 0, "bwwb"), make(1, 0, "wbwb"), "w") is False


def test_topscorers_may_break_colours_only_in_the_last_round():
    def field():
        return [make(0, 6, "bww"), make(1, 6, "bww"), make(2, 1, "wb"), make(3, 1, "wb")]
    assert frozenset((0, 1)) in ranks(pair_round(field(), 4, 4)[0])
    assert frozenset((0, 1)) not in ranks(pair_round(field(), 4, 6)[0])


def official_order(n):
    """Every pairing of one scoregroup in the order the rules try them."""
    half, everyone = n // 2, range(n)
    splits = []
    for top in combinations(everyone, half):
        gone = [x for x in range(half) if x not in top]
        came = [x for x in top if x >= half]
        splits.append(((len(came), sum(top), [-x for x in reversed(gone)], came), top))
    for _, top in sorted(splits):
        bottom = [x for x in everyone if x not in top]
        for order in permutations(bottom):
            yield {frozenset(pair) for pair in zip(top, order)}


@pytest.mark.parametrize("n", [4, 6, 8])
def test_scoregroup_follows_the_official_search_order(n):
    rng = random.Random(n)
    for _ in range(25):
        met = {frozenset(p) for p in combinations(range(n), 2) if rng.random() < .35}
        expected = next((p for p in official_order(n) if not p & met), None)
        if expected is None:
            continue
        players = [make(i, 0, "", {j for j in range(n) if frozenset((i, j)) in met})
                   for i in range(n)]
        assert ranks(pair_round(players, 2, 9)[0]) == expected


def test_standings_count_the_bye_and_use_buchholz():
    names = ["a", "b", "c", "d", "e"]
    results = {"r001-g01": "1-0", "r001-g02": "1/2-1/2"}
    rounds, byes = swiss_rounds(names, 3, 0, results)
    rows = swiss_standings(names, rounds, byes, results)
    table = {r["slug"]: r for r in rows}
    assert byes[0] == "e" and table["e"]["points"] == 1 and table["e"]["played"] == 0
    assert sum(r["points"] for r in rows) == 3
    assert [r["rank"] for r in rows] == [1, 2, 3, 4, 5]


def test_round_limits():
    assert [round_limits(n) for n in (4, 5, 8, 9, 16, 49, 64)] == [
        (2, 2), (3, 3), (3, 4), (4, 5), (4, 8), (6, 25), (6, 32)]
