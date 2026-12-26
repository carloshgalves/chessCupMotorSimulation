"""Rating tab: one live list for each pace, reachable from the main menu."""
from importlib.resources import files

import re


def text(name):
    return files("chesssim.data").joinpath(name).read_text(encoding="utf-8")


def test_every_area_closes_the_rating_list():
    for name in ("cup.js", "league.js", "history.js", "my_games.js"):
        assert "ChessSimRatingNavigation?.hide()" in text(name), name


def test_the_page_has_every_element_the_script_uses():
    html, script = text("arena.html"), text("rating_list.js")
    ids = set(re.findall(r'\$\("([a-z-]+)"\)', script))
    ids |= {"rating-pace-" + pace for pace in ("classical", "rapid", "blitz", "bullet")}
    for ident in ids:
        assert html.count(f'id="{ident}"') == 1, ident
    assert "innerHTML" not in script and "eval(" not in script
    assert 'src="/rating-list.js"' in html
