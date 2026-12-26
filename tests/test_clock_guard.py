"""The clock guard binds only when a fixed budget no longer fits the clock."""
import chess.engine
import pytest

from chesssim.clock_guard import guard, move_seconds


def play(clock, increment, wanted, moves=400, overhead=0.05):
    """Clock left after moves that each want ``wanted`` seconds."""
    for _ in range(moves):
        clock -= min(wanted, move_seconds(clock, increment)) + overhead
        if clock <= 0:
            return clock
        clock += increment
    return clock


@pytest.mark.parametrize("wanted", [3, 10, 25, 3600])
def test_a_heavy_budget_never_loses_on_time(wanted):
    assert play(600, 2, wanted) > 0
    assert play(180, 2, wanted) > 0
    assert play(7200, 30, wanted) > 0


def test_without_the_guard_the_same_budget_loses():
    assert 600 - 80 * (10 - 2) < 0 < play(600, 2, 10, moves=80)


def test_without_increment_a_long_game_still_fits():
    assert play(600, 0, 10, moves=100, overhead=0.02) > 0


def test_normal_budgets_are_untouched_while_the_clock_is_healthy():
    # Ten seconds is what 10 million nodes cost at a million per second.
    assert all(move_seconds(clock, 2) >= 10 for clock in range(170, 601))
    assert move_seconds(600, 2) == pytest.approx(31.6)


def test_ceiling_stays_below_the_clock_and_positive():
    for clock in (0, 0.001, 0.5, 1, 5):
        assert move_seconds(clock, 30) <= max(0.01, clock / 2)
        assert move_seconds(clock, 0) > 0


def test_only_fixed_budgets_get_a_ceiling():
    limit = chess.engine.Limit
    assert guard(limit(depth=24, white_clock=600), 600, 2).time == pytest.approx(31.6)
    assert guard(limit(nodes=5_000_000), 60, 2).time == pytest.approx(4.6)
    assert guard(limit(white_clock=600, black_clock=600), 600, 2).time is None
