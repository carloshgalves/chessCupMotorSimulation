"""Per-move time ceiling for clocked games.

Rodent ignores the clock whenever a depth or a node budget is set, but it does
obey a time per move given together with them. The ceiling below only binds when
the budget no longer fits the clock; otherwise the search is the same one.
"""
MOVES_LEFT = 20
INCREMENT_SHARE = 0.8
FLOOR = 0.01
DESCRIPTION = f"clock/{MOVES_LEFT}+{INCREMENT_SHARE}*increment"


def guard(limit, clock, increment=0.0):
    """Add the ceiling to a depth or node budget.

    A search limited by the clock alone keeps the engine's own time management.
    """
    if limit.depth is not None or limit.nodes is not None:
        limit.time = move_seconds(clock, increment)
    return limit


def move_seconds(clock, increment=0.0):
    """Longest think that keeps the flag up for any number of further moves.

    A twentieth of the clock plus most of the increment shrinks as the clock
    does, so the clock settles above zero instead of running out.
    """
    clock, increment = max(0.0, float(clock)), max(0.0, float(increment))
    return max(FLOOR, min(clock / 2, clock / MOVES_LEFT + INCREMENT_SHARE * increment))
