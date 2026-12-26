"""Quando uma partida já está empatada, embora as regras ainda permitam jogar.

O python-chess encerra sozinho os casos em que o mate é impossível (rei contra
rei, rei e uma peça menor contra rei, bispos da mesma cor). Aqui entram também
os finais em que só haveria mate com a ajuda do adversário: uma peça menor de
cada lado e dois cavalos contra rei. É a convenção usual dos sites de xadrez.
"""
from __future__ import annotations

import chess

# Long enough for a real game to end by the rules; only stops a runaway one.
MAX_PLIES = 800
TERMINATION = chess.Termination.INSUFFICIENT_MATERIAL


def dead_draw(board: chess.Board) -> bool:
    if board.pawns or board.rooks or board.queens:
        return False
    white = chess.popcount(board.occupied_co[chess.WHITE]) - 1
    black = chess.popcount(board.occupied_co[chess.BLACK]) - 1
    if white <= 1 and black <= 1:
        return True
    return min(white, black) == 0 and max(white, black) == 2 and not board.bishops


def game_outcome(board: chess.Board, *, claim_draw: bool = True) -> chess.Outcome | None:
    """Fim de jogo a aplicar durante uma partida; xeque-mate sempre prevalece."""
    outcome = board.outcome(claim_draw=claim_draw)
    if outcome is None and dead_draw(board):
        return chess.Outcome(TERMINATION, None)
    return outcome


def proven_outcome(board: chess.Board, termination: object, *,
                   claim_draw: bool = True) -> chess.Outcome | None:
    """Fim comprovado de uma partida gravada.

    Só aceita a regra ampliada quando o registro a declara: partidas antigas que
    seguiram jogando e caíram no tempo continuam valendo como foram gravadas.
    """
    outcome = board.outcome(claim_draw=claim_draw)
    if outcome is None and termination == TERMINATION.name and dead_draw(board):
        return chess.Outcome(TERMINATION, None)
    return outcome
