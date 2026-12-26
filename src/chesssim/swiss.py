"""Swiss pairings by the FIDE (Dutch) System, C.04.3.

Each round is a pure function of the starting order and of the results of the
previous rounds. A scoregroup is paired from the top down; the quality criteria
are packed, in order of priority, into the weight of one exact matching over
every player still unpaired, so a bracket can never leave the rest without a
legal pairing. Numbers such as C6 below refer to the FIDE criteria.

Simplifications: C18-C21 (score differences of repeated floaters) are not used
as extra tie-breakers, and there are no requested byes or late entries.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache

from .matching import max_weight_matching

MIN_PLAYERS, MAX_PLAYERS = 4, 64
POINTS = {"win": 1, "draw": 0.5, "loss": 0}
RESULTS = {"1-0": (2, 0), "0-1": (0, 2), "1/2-1/2": (1, 1)}  # Half points.


def round_limits(players: int) -> tuple[int, int]:
    """Recommended and maximum number of rounds.

    Up to half the field (counting the bye as an opponent) a round without
    repeated opponents always exists.
    """
    seats = players + players % 2
    recommended = max(2, (players - 1).bit_length())
    return recommended, max(recommended, seats // 2)


@dataclass
class Player:
    rank: int  # Pairing number: 0 is the top seed.
    score: int = 0  # Half points.
    colours: list[str] = field(default_factory=list)  # Played games only.
    opponents: set[int] = field(default_factory=set)
    floats: list[str] = field(default_factory=list)  # "D", "U" or "" per round.
    bye: bool = False

    @property
    def preference(self) -> tuple[str | None, int]:
        """Wanted colour and strength: 3 absolute, 2 strong, 1 mild, 0 none."""
        if not self.colours:
            return None, 0
        balance = self.colours.count("w") - self.colours.count("b")
        opposite = "b" if self.colours[-1] == "w" else "w"
        if abs(balance) > 1:
            return ("b" if balance > 0 else "w"), 3
        if self.colours[-2:] == [self.colours[-1]] * 2:
            return opposite, 3
        if balance:
            return ("b" if balance > 0 else "w"), 2
        return opposite, 1


def white_first(a: Player, b: Player, initial: str) -> bool:
    """Whether ``a`` gets white. ``a`` is ranked above ``b`` (rules E.1-E.5)."""
    (ca, sa), (cb, sb) = a.preference, b.preference
    if ca != cb or ca is None:
        if ca:
            return ca == "w"
        if cb:
            return cb == "b"
        # Neither has played: odd pairing numbers get the drawn colour.
        return (a.rank % 2 == 0) == (initial == "w")
    if sa != sb:
        return (ca == "w") == (sa > sb)
    if sa == 3:
        wide = [abs(p.colours.count("w") - p.colours.count("b")) for p in (a, b)]
        if wide[0] != wide[1]:
            return (ca == "w") == (wide[0] > wide[1])
    for mine, theirs in zip(reversed(a.colours), reversed(b.colours)):
        if mine != theirs:
            return mine == "b"
    return ca == "w"


class _Weights:
    """Packs prioritized digits; each digit cannot overflow into the next."""

    def __init__(self, edges: int):
        self.edges = edges
        self.values: dict[tuple[int, int], int] = {}

    def start(self, pairs) -> None:
        self.values = {pair: 1 for pair in pairs}

    def add(self, digit, largest: int) -> None:
        """Append a lower-priority criterion: more is better, 0..largest."""
        if largest <= 0:
            return
        base = self.edges * largest + 1
        for pair, value in self.values.items():
            self.values[pair] = value * base + digit(*pair)

    def solve(self, count: int) -> list[int]:
        matrix = [[0] * count for _ in range(count)]
        # A perfect matching outranks everything else.
        full = max(self.values.values(), default=0) * self.edges + 1
        for (i, j), value in self.values.items():
            matrix[i][j] = matrix[j][i] = value + full
        partner = max_weight_matching(matrix)
        if None in partner:
            raise ValueError("Não há emparceiramento possível para esta rodada")
        return partner


def _absolute_clash(a: Player, b: Player) -> bool:
    (ca, sa), (cb, sb) = a.preference, b.preference
    return sa == sb == 3 and ca == cb


def pair_round(players: list[Player], number: int, total: int
               ) -> tuple[list[tuple[Player, Player]], Player | None]:
    """Pairs (higher ranked first) and the player who gets the bye."""
    rest = sorted(players, key=lambda p: (-p.score, p.rank))
    pairs: list[tuple[Player, Player]] = []
    floaters: list[Player] = []
    last_round = number == total
    while rest:
        scores = sorted({p.score for p in rest if p not in floaters}, reverse=True)
        if not scores:
            break
        residents = [p for p in rest if p.score == scores[0] and p not in floaters]
        following = scores[1] if len(scores) > 1 else None
        made = _pair_bracket(rest, floaters, residents, following,
                             number if last_round else None)
        done = {p.rank for pair in made for p in pair}
        pairs += made
        floaters = [p for p in floaters + residents if p.rank not in done]
        rest = [p for p in rest if p.rank not in done]
    return pairs, rest[0] if rest else None


def _pair_bracket(rest, floaters, residents, following, last_round):
    nodes = list(rest)  # Sorted by score and rank: index order is ranking order.
    count = len(nodes) + len(nodes) % 2
    dummy = len(nodes)  # Exists only for an odd number of players.
    index = {p.rank: i for i, p in enumerate(nodes)}
    moved = {index[p.rank] for p in floaters}
    stay = [index[p.rank] for p in residents]
    inside = moved | set(stay)
    near = inside | {i for i, p in enumerate(nodes) if p.score == following}

    def topscorer(p: Player) -> bool:
        return last_round is not None and p.score > last_round - 1

    clash, tolerated, legal = set(), set(), []
    for i in range(len(nodes)):
        for j in range(i + 1, count):
            if j == dummy:
                if not nodes[i].bye:
                    legal.append((i, j))
            elif nodes[j].rank not in nodes[i].opponents:
                legal.append((i, j))
                if _absolute_clash(nodes[i], nodes[j]):
                    (tolerated if topscorer(nodes[i]) or topscorer(nodes[j])
                     else clash).add((i, j))

    ladder = sorted({p.score for p in nodes})
    level = {score: i for i, score in enumerate(ladder)}
    together = {(i, j) for i, j in legal if i in inside and j in inside}

    def criteria(weights: _Weights) -> None:
        add = weights.add
        add(lambda i, j: (i, j) not in clash, 1)  # C3
        add(lambda i, j: len(ladder) - level[nodes[i].score] if j == dummy  # C5
            else len(ladder), len(ladder))
        add(lambda i, j: (i, j) in together, 1)  # C6
        for score in sorted({nodes[i].score for i in inside}, reverse=True):  # C7
            add(lambda i, j, s=score: ((nodes[i].score == s) + (nodes[j].score == s)
                                       if (i, j) in together else 0), 2)
        if following is not None:  # C8
            add(lambda i, j: i in near and j in near and (i, j) not in together, 1)
        if tolerated:  # C10, C11
            add(lambda i, j: (i, j) not in tolerated or (i, j) not in together, 1)

        def same(i: int, j: int, strength: int) -> bool:
            if (i, j) not in together:
                return False
            (ca, sa), (cb, sb) = nodes[i].preference, nodes[j].preference
            return ca is not None and ca == cb and min(sa, sb) >= strength

        add(lambda i, j: not same(i, j, 1), 1)  # C12
        add(lambda i, j: not same(i, j, 2), 1)  # C13
        for back in (1, 2):  # C14-C17
            def floated(k: int, kind: str) -> bool:
                past = nodes[k].floats
                return len(past) >= back and past[-back] == kind
            add(lambda i, j: 2 - sum(k in stay and floated(k, "D") for k in (i, j)
                                     if k != dummy and (i, j) not in together), 2)
            add(lambda i, j: not ((i, j) in together and
                                  nodes[i].score > nodes[j].score and
                                  floated(j, "U")), 1)

    weights = _Weights(count // 2)
    weights.start(legal)
    criteria(weights)
    fixed: dict[int, int] = {}
    if moved:
        # First, the best residents for the players who came from above.
        place = {k: len(stay) - i for i, k in enumerate(stay)}
        for i in sorted(moved):
            weights.add(lambda a, b, i=i: place.get(b, 0) if a == i and
                        (a, b) in together else 0, len(stay))
        partner = weights.solve(count)
        fixed = {i: partner[i] for i in moved if partner[i] in inside}
        weights = _Weights(count // 2)
        held = set(fixed) | set(fixed.values())
        weights.start((i, j) for i, j in legal
                      if (i not in held and j not in held) or
                      fixed.get(i) == j or fixed.get(j) == i)
        criteria(weights)
    else:
        partner = weights.solve(count)
    # Then the remaining residents: top half against bottom half, with the
    # fewest exchanges between halves and the smallest transposition.
    used = set(fixed) | set(fixed.values())
    group = [k for k in stay if k not in used]
    half = sum(partner[k] in inside for k in group) // 2
    seat = {k: i for i, k in enumerate(group)}
    n = len(group)
    if half:
        def tops(i: int, j: int) -> int | None:
            return seat[i] if (i, j) in together and i in seat and j in seat else None

        def leavers(i: int, j: int):
            """Top-half players who are not the first of a pair."""
            top = tops(i, j)
            return [seat[k] for k in (i, j) if k in seat and seat[k] < half and
                    seat[k] != top]

        weights.add(lambda i, j: (tops(i, j) or 0) < half, 1)
        weights.add(lambda i, j: n - (tops(i, j) or 0), n)
        weights.add(lambda i, j: sum(1 << s for s in leavers(i, j)), 1 << half)
        weights.add(lambda i, j: (1 << (n - top) if (top := tops(i, j)) is not None
                                  and top >= half else 0), 1 << n)
        for s in range(n - 1):
            weights.add(lambda i, j, s=s: n - seat[j] if tops(i, j) == s else 0, n)
    partner = weights.solve(count)
    return [(nodes[i], nodes[partner[i]]) for i in sorted(inside)
            if partner[i] in inside and i < partner[i]]


@lru_cache(maxsize=2048)
def _next_round(count: int, total: int, initial: str, played: tuple) -> tuple:
    """((white, black), ...), bye — as pairing numbers, in board order."""
    players = [Player(rank) for rank in range(count)]
    for games, bye in played:
        before = [p.score for p in players]
        for white, black, result in games:
            for me, other, colour, points in ((white, black, "w", RESULTS[result][0]),
                                              (black, white, "b", RESULTS[result][1])):
                player = players[me]
                player.score += points
                player.colours.append(colour)
                player.opponents.add(other)
                player.floats.append("D" if before[me] > before[other] else
                                     "U" if before[me] < before[other] else "")
        if bye is not None:
            players[bye].score += 2
            players[bye].bye = True
            players[bye].floats.append("D")
    pairs, bye = pair_round(players, len(played) + 1, total)
    boards = []
    for a, b in pairs:
        a, b = sorted((a, b), key=lambda p: (-p.score, p.rank))
        order = (-a.score, -b.score, a.rank)
        boards.append((order, (a.rank, b.rank) if white_first(a, b, initial)
                       else (b.rank, a.rank)))
    return tuple(pair for _, pair in sorted(boards)), bye.rank if bye else None


def swiss_rounds(participants: list[str], total: int, seed: int,
                 results: dict[str, str]) -> tuple[list[list[dict]], list[str | None]]:
    """Every round that can already be paired, and who has the bye in each.

    ``participants`` is the starting order. A round exists only after all the
    games of the previous one have a result.
    """
    initial = "w" if seed % 2 == 0 else "b"
    played, rounds, byes = [], [], []
    for number in range(1, total + 1):
        boards, bye = _next_round(len(participants), total, initial, tuple(played))
        games = [{"id": f"r{number:03d}-g{board:02d}", "round": number,
                  "virtual_week": number, "virtual_day": (number - 1) * 7 + 1,
                  "white": participants[white], "black": participants[black],
                  "status": "PENDING"}
                 for board, (white, black) in enumerate(boards, 1)]
        rounds.append(games)
        byes.append(participants[bye] if bye is not None else None)
        if any(game["id"] not in results for game in games):
            break
        played.append((tuple((w, b, results[game["id"]])
                             for (w, b), game in zip(boards, games)), bye))
    return rounds, byes


def swiss_standings(participants: list[str], rounds: list[list[dict]],
                    byes: list[str | None], results: dict[str, str]) -> list[dict]:
    """Points, then Buchholz Cut 1, Buchholz, Sonneborn-Berger, wins and seed.

    A bye counts, for the tie-breaks of who received it, as a game against an
    opponent with the same score.
    """
    rows = {slug: {"slug": slug, "seed": seed, "played": 0, "wins": 0, "draws": 0,
                   "losses": 0, "byes": 0, "points": 0, "sb": 0, "h2h": None}
            for seed, slug in enumerate(participants, 1)}
    met: dict[str, list[tuple[str, int]]] = {slug: [] for slug in participants}
    for games, bye in zip(rounds, byes):
        for game in games:
            result = results.get(game["id"])
            if result is None:
                continue
            for me, other, points in (
                    (game["white"], game["black"], RESULTS[result][0]),
                    (game["black"], game["white"], RESULTS[result][1])):
                rows[me]["played"] += 1
                rows[me][("losses", "draws", "wins")[points]] += 1
                rows[me]["points"] += points
                met[me].append((other, points))
        if bye is not None and all(game["id"] in results for game in games):
            rows[bye]["byes"] += 1
            rows[bye]["points"] += 2
            met[bye].append((bye, 2))
    for slug, row in rows.items():
        faced = [rows[other]["points"] for other, _ in met[slug]]
        row["buchholz"] = sum(faced) / 2
        row["buchholz_cut1"] = (sum(faced) - min(faced, default=0)) / 2
        row["sb"] = sum(rows[other]["points"] * points
                        for other, points in met[slug]) / 4
    for row in rows.values():
        row["points"] = row["points"] / 2
    ordered = sorted(rows.values(), key=lambda r: (
        -r["points"], -r["buchholz_cut1"], -r["buchholz"], -r["sb"], -r["wins"],
        r["seed"]))
    for rank, row in enumerate(ordered, 1):
        row["rank"] = rank
    return ordered
