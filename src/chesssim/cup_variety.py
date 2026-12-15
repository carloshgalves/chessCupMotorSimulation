"""Persistent opening attempts and identity of completed rematches."""
from pathlib import Path

from .cup_rules import checksum
from .game_diversity import mainline_identity


POLICY = "unique-complete-v1"
MAX_ATTEMPTS = 64
RETRIES_PER_RUN = 4


def opening_seed(cup_id: str, config: dict, game_id: str, attempt: int) -> int:
    if type(attempt) is not int or not 1 <= attempt <= MAX_ATTEMPTS:
        raise ValueError("Tentativa de abertura inválida")
    base = int(checksum([POLICY, cup_id, config["seed"], game_id])[:16], 16)
    return (base + attempt - 1) % 2**31


def completed_mainlines(workspace: Path, white: str, black: str) -> dict[str, str]:
    # Reuse the same PGN, receipt and provenance validation as History and Elo.
    from .history_stats import verified_competition_games
    from .history_archive import _raw_pgn

    records, _ = verified_competition_games(workspace)
    known = {}
    for record in records:
        if (record["status"] == "COMPLETED" and
                {record["white"], record["black"]} == {white, black}):
            _, game = _raw_pgn(workspace, record)
            digest, plies = mainline_identity(game)
            if plies:
                known.setdefault(digest, record["id"])
    return known
