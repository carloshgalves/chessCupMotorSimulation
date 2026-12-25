import pytest

from chesssim import serious_corpus as sc


@pytest.mark.parametrize("event,site,reason", [
    ("Barcelona sim", "", "SIMUL"), ("Internet sim1", "", "SIMUL"), ("Cez Trophy Simultaneous", "", "SIMUL"),
    ("Amber-blind 2nd", "", "BLINDFOLD"), ("ISR-Kasparov handicap", "", "ODDS_OR_ANALYSIS"),
    ("Basque Country vs. World Advanced", "", "COMPUTER"), ("GCT Blitz Croatia 2021", "", "BLITZ"),
    ("Tilburg rapid20", "", "RAPID"), ("26th Leon Masters g20", "", "RAPID"), ("Rapid Exhibition g/10", "", "RAPID"),
    ("83rd ch-FRA P/O g15+5", "", "RAPID"), ("Platja d'Aro Legends TB", "", "TIEBREAK"),
    ("Skilling Open Prelim", "chess24.com INT", "ONLINE"), ("Moscow exh m", "", "CASUAL")])
def test_non_classical_games_are_left_out(event, site, reason):
    assert sc.excluded(event, site) == reason


@pytest.mark.parametrize("event,site", [
    ("Linares 10th", "Linares"), ("EUCup G6", "Rethymnon"), ("6th EICC", "Batumi"), ("USA-URS radio-m", "Radio"),
    ("World Championship", "Seville"), ("Saint John", "Saint John"), ("Simferopol", "Simferopol"),
    ("Candidats Tournament", "Moscow"), ("Hastings5960", "Hastings"), ("Mainz", "Mainz")])
def test_serious_games_stay(event, site):
    assert sc.excluded(event, site) is None


def test_peak_games_come_first_and_nearest_years_only_fill_the_gap():
    rows = [{"id": str(i), "year": y} for i, y in enumerate((1990, 1999, 2000, 2003, 2005, 2006, 2012))]
    assert [r["year"] for r in sc.peak_first(rows, 3, (2000, 2005))] == [2000, 2003, 2005]
    assert [r["year"] for r in sc.peak_first(rows, 5, (2000, 2005))] == [2000, 2003, 2005, 1999, 2006]
    # Three peak games allow at most three from other years.
    assert [r["year"] for r in sc.peak_first(rows, 99, (2000, 2005))] == [2000, 2003, 2005, 1999, 2006, 2012]
    assert sc.peak_first([r for r in rows if r["year"] == 1990], 5, (2000, 2005)) == []


PGN = """[Event "{event}"]
[Site "{site}"]
[Date "{date}"]
[White "Polgar, Judit"]
[Black "Other, A"]
[Result "1-0"]

1. e4 e5 2. Nf3 Nc6 3. Bb5 a6 4. Ba4 Nf6 5. O-O Be7 6. Re1 b5 7. Bb3 d6 8. c3 O-O 9. h3 {last} 1-0

"""


def test_census_separates_peak_and_other_years(tmp_path):
    games = [("Linares", "Linares", "2003.02.20", "Nb8"), ("Hastings", "Hastings", "1992.12.29", "Na5"),
             ("Zonal playoff", "Vilnius", "1985.01.01", "Bd7"), ("World Cup playoff", "Moscow", "2005.01.01", "Re8"),
             ("Madrid rapid", "Madrid", "2003.05.01", "Bb7"), ("Titled Tuesday", "chess.com INT", "2004.01.01", "h6")]
    path = tmp_path / "judit-polgar.pgn"
    path.write_text("".join(PGN.format(event=e, site=s, date=d, last=m + " 10. d4") for e, s, d, m in games))
    result = sc.census("judit-polgar", path)
    assert result["records"] == 6 and result["games"] == {"peak": 1, "other": 2}
    assert result["removed"] == {"ONLINE": 1, "RAPID": 1, "TIEBREAK": 1}
    assert result["games_by_phase"]["peak"]["opening"] == 1


def test_pinned_archive_retries_and_rejects_changed_bytes(monkeypatch):
    from hashlib import sha256
    from io import BytesIO
    from zipfile import ZipFile
    buffer = BytesIO()
    with ZipFile(buffer, "w") as archive:
        archive.writestr("PolgarJ.pgn", b"games")
    calls = []

    def request(url, limit):
        calls.append(url)
        if len(calls) == 1:
            raise OSError("temporary")
        return buffer.getvalue()
    monkeypatch.setattr(sc, "_request", request)
    monkeypatch.setattr(sc.time, "sleep", lambda s: None)
    source = {"file": "PolgarJ", "url": sc.SOURCE + "PolgarJ.zip", "pgn_sha256": sha256(b"games").hexdigest()}
    assert sc.pinned_archive(source) == b"games" and len(calls) == 2
    with pytest.raises(ValueError, match="changed"):
        sc.pinned_archive({**source, "pgn_sha256": "0" * 64})
    with pytest.raises(ValueError, match="origin"):
        sc.pinned_archive({**source, "url": "https://example.com/PolgarJ.zip"})
