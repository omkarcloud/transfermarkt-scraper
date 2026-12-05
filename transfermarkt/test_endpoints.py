"""Offline tests for the marshmallow schemas and the endpoint functions with
the fetch layer monkeypatched to serve fixtures — no network.

    python -m pytest transfermarkt/test_endpoints.py -q
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from schema_fields import load_query  # noqa: E402
from transfermarkt import schemas, players, clubs, competitions, matches, lookup  # noqa: E402

FX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")


def fixture(name):
    with open(os.path.join(FX, name), encoding="utf-8") as f:
        return json.load(f) if name.endswith(".json") else f.read()


# ---- schemas ---------------------------------------------------------------------------------

def test_schema_refs_and_seasons():
    data, err = load_query(schemas.PlayerMatchLogSchema, {
        "player": "https://www.transfermarkt.com/erling-haaland/profil/spieler/418560",
        "season": "25/26", "competition": "gb1"})
    assert err is None and data == {"player": 418560, "season": 2025, "competition": "GB1", "page": 1}


def test_schema_rejects_unknown_and_bad_values():
    _, err = load_query(schemas.ClubSeasonSchema, {"club": "281", "bogus": "1"})
    assert err and "bogus" in err["errors"]
    _, err = load_query(schemas.CompetitionMatchdaySchema, {"competition": "CL", "matchday": "x"})
    assert err and "matchday" in err["errors"]
    _, err = load_query(schemas.LatestTransfersSchema, {"country": "Narnia"})
    assert err and "country" in err["errors"]


def test_advanced_schema_lists_and_ranges():
    data, err = load_query(schemas.AdvancedSearchSchema, {
        "nationality": "Norway", "position_groups": "goalkeeper,defender", "min_age": "18",
        "max_age": "30", "contract_expires": "2026,2027", "is_active": "yes"})
    assert err is None
    assert data["nationality"] == 125 and data["position_groups"] == ["goalkeeper", "defender"]
    assert data["contract_expires"] == ["2026", "2027"] and data["is_active"] is True
    _, err = load_query(schemas.AdvancedSearchSchema, {"min_age": "30", "max_age": "18"})
    assert err and "min_age" in err["errors"]


def test_advanced_search_exclusion_boxes(monkeypatch):
    # The form's "leihen" and "trans_id" boxes EXCLUDE players: on loan, with a new contract.
    from transfermarkt import search
    sent = {}
    monkeypatch.setattr(search, "post_page", lambda path, body, params=None: sent.setdefault("body", dict(body)) and "<html></html>")
    data, err = load_query(schemas.AdvancedSearchSchema, {"competition": "GB1", "exclude_loaned": "true",
                                                          "exclude_new_contract": "true"})
    assert err is None
    search.search_advanced(**data)
    assert sent["body"]["Detailsuche[leihen]"] == "1" and sent["body"]["Detailsuche[trans_id]"] == "1"
    for old in ("is_on_loan", "has_transfer_this_season"):
        _, err = load_query(schemas.AdvancedSearchSchema, {old: "true"})
        assert err and old in err["errors"]


@pytest.mark.parametrize("page,first,club_id,club_name", [
    # A Premier League search (competition=GB1, age 22), 2026-12-05: the column is "Club / Competition".
    ("advanced_search_club_competition.html", "Adam Wharton", 873, "Crystal Palace"),
    # A nationality search (Norway), 2026-12-05: the column is "Club".
    ("advanced_search_club.html", "Erling Haaland", 281, "Manchester City"),
])
def test_advanced_search_rows_carry_the_club(monkeypatch, page, first, club_id, club_name):
    from transfermarkt import search
    monkeypatch.setattr(search, "post_page", lambda path, body, params=None: fixture(page))
    out = search.search_advanced(page=1)
    assert out["players"][0]["player"]["name"] == first
    assert out["players"][0]["club"]["id"] == club_id and out["players"][0]["club"]["name"] == club_name
    assert all(row["club"] for row in out["players"])


# ---- endpoints over fixtures ------------------------------------------------------------------

@pytest.fixture
def offline(monkeypatch):
    player = fixture("tmapi_player.json")["data"]
    game = fixture("tmapi_game.json")["data"]
    perf = fixture("tmapi_performance_game.json")["data"]
    table = fixture("tmapi_competition_table.json")["data"]

    def get_api(path, params=None):
        if path.startswith("/player/") and path.endswith("/performance-game"):
            return perf
        if path.startswith("/player/"):
            return player
        if path.startswith("/game/"):
            return game
        if path.startswith("/competition/") and "/table" in path:
            return table
        if path in ("/clubs", "/competitions", "/players", "/coaches"):
            ids = [v for k, v in (params or []) if k == "ids[]"]
            if path == "/clubs":
                return [{"id": i, "name": f"Club {i}", "relativeUrl": f"/club-{i}/startseite/verein/{i}",
                         "baseDetails": {"shortName": f"C{i}", "countryId": 189}, "crestUrl": None} for i in ids]
            if path == "/competitions":
                return [{"id": i, "name": f"Competition {i}", "relativeUrl": f"/c/startseite/wettbewerb/{i}",
                         "originDetails": {"countryId": 189, "confederationId": 6}, "typeId": 1} for i in ids]
            if path == "/players":
                return [{"id": i, "name": f"Player {i}", "relativeUrl": f"/p/profil/spieler/{i}",
                         "lifeDates": {}, "attributes": {"positionId": 1}} for i in ids]
            return [{"id": i, "name": f"Coach {i}", "lifeDates": {}, "attributes": {}} for i in ids]
        raise AssertionError(f"unexpected tmapi path {path}")

    def get_api_optional(path, params=None):
        return None

    def get_page(path, params=None, expect=None):
        if "/profil/spieler/" in path:
            return fixture("player_profile.html")
        if "/verletzungen/" in path:
            return fixture("player_injuries.html")
        if "/kader/verein/" in path:
            return fixture("club_squad.html")
        if "/startseite/verein/" in path:
            return fixture("club_profile.html")
        if "/spielplan/verein/" in path:
            return fixture("club_fixtures.html")
        if "/spieltag/" in path:
            return fixture("competition_matchday.html")
        raise AssertionError(f"unexpected page {path}")

    for mod in (players, clubs, competitions, matches, lookup):
        for name, fn in (("get_api", get_api), ("get_api_optional", get_api_optional), ("get_page", get_page)):
            if hasattr(mod, name):
                monkeypatch.setattr(mod, name, fn)
    monkeypatch.setattr(competitions, "_controller", lambda code: "wettbewerb")
    lookup._memo.update({"clubs": {}, "competitions": {}, "players": {}, "coaches": {}})
    yield


def test_player_profile(offline):
    out = players.get_profile("418560")
    assert out["name"] == "Erling Haaland" and out["shirt_number"] == 9
    assert out["market_value"]["current"]["amount"] == 220000000
    assert out["caps"] == 55 and out["international_goals"] == 62
    assert out["national_team"]["id"] == 3440
    assert out["agent"]["name"] == "Rafaela Pimenta" and out["agent"]["is_verified"] is True
    assert out["status"] == "active" and out["is_retired"] is False
    assert [s["name"] for s in out["social_links"]] == ["Twitter", "Facebook", "Instagram"]


def _profile_from(monkeypatch, tmapi_fixture, page_fixture):
    """get_profile over one tmapi player payload and one profile page (real, captured 2026-12-04)."""
    player = fixture(tmapi_fixture)["data"]
    original = players.get_api
    monkeypatch.setattr(players, "get_api", lambda path, params=None: player if path.startswith("/player/") else original(path, params))
    monkeypatch.setattr(players, "get_page", lambda path, params=None, expect=None: fixture(page_fixture))
    return players.get_profile(player["id"])


def test_player_profile_reads_the_current_clubs_league_from_the_page(offline):
    out = players.get_profile("418560")
    assert out["current_competition"] == {
        "id": "GB1", "name": "Premier League",
        "link": "https://www.transfermarkt.com/premier-league/startseite/wettbewerb/GB1",
        "logo": out["current_competition"]["logo"], "tier": "First Tier"}
    assert "gb1.png" in out["current_competition"]["logo"]


def test_player_agent_comes_from_the_page_when_tmapi_sends_only_its_id(offline, monkeypatch):
    # Since 2026-12 tmapi's player record carries `consultantAgencyId` and no `consultantAgency`.
    out = _profile_from(monkeypatch, "tmapi_player_agency_id_only.json", "player_profile.html")
    assert out["agent"] == {"id": 282, "name": "Rafaela Pimenta",
                            "link": "https://www.transfermarkt.com/rafaela-pimenta/beraterfirma/berater/282",
                            "is_verified": True}


def test_page_agent_reads_the_whole_name_of_a_long_agency():
    # Bukayo Saka's "Player agent" cell, 2026-12-05: the text is cut, the span's title is whole.
    from transfermarkt import parsers as P
    cell = P.soup(
        '<span class="info-table__content info-table__content--bold info-table__content--flex">'
        '<a href="/elite-project-group-limited/beraterfirma/berater/5620"><span class="cp" title="Elite Project Group Ltd">'
        'Elite Project Group ...</span></a> <img src="verified_premium_minified.png" alt="verified" title="verified"></span>'
    ).select_one("span.info-table__content")
    assert players._page_agent(cell) == {
        "id": 5620, "name": "Elite Project Group Ltd",
        "link": "https://www.transfermarkt.com/elite-project-group-limited/beraterfirma/berater/5620",
        "is_verified": True}


def test_loanee_keeps_the_lending_clubs_contract_with_that_club(offline, monkeypatch):
    out = _profile_from(monkeypatch, "tmapi_player_loanee.json", "player_profile_loanee.html")
    assert out["name"] == "Alejandro Garnacho" and out["current_club"]["id"] == 405
    assert out["contract_until"] == "2027-06-30"              # the loan's end at Aston Villa
    assert out["on_loan_from"]["id"] == 631 and out["on_loan_from"]["name"] == "Chelsea FC"
    assert out["on_loan_from"]["contract_until"] == "2032-06-30"   # "Contract there expires"
    assert "loan_contract_until" not in out
    assert out["contract_option"] == "Obligation to buy with conditions"
    assert out["agent"]["name"] == "#LEADERS" and out["agent"]["id"] == 6931 and out["agent"]["is_verified"] is True
    assert out["current_competition"]["id"] == "GB1"


def test_deceased_player_is_not_active_and_has_no_current_club(offline, monkeypatch):
    out = _profile_from(monkeypatch, "tmapi_player_deceased.json", "player_profile_deceased.html")
    assert out["name"] == "Diego Maradona" and out["date_of_death"] == "2020-11-25"
    assert out["status"] == "deceased" and out["is_retired"] is True
    assert out["current_club"] is None and out["current_competition"] is None   # filed under "---" (4023)
    assert out["agent"] is None


def test_player_stats_and_log(offline):
    out = players.get_stats("418560", season=2026)
    assert out["totals"]["matches"] > 0 and out["stats"]
    log = players.get_match_log("418560", season=2026)
    assert log["pagination"]["total_count"] == out["totals"]["matches"]
    assert log["matches"][0]["match"]["competition"]["name"].startswith("Competition")


def test_player_injuries(offline):
    out = players.get_injuries("418560")
    assert out["injuries"][0]["injury"] == "Knock" and out["injuries"][0]["days"] == 4
    assert out["pagination"]["total_pages"] == 2


def test_club_squad(offline):
    out = clubs.get_squad("281", 2025)
    assert out["count"] == 43 and out["players"][0]["player"]["name"] == "Gianluigi Donnarumma"
    assert out["players"][0]["contract_until"] is None   # fixture hydration carries no contract
    assert out["players"][0]["signed_from"]["name"] == "Paris Saint-Germain"
    assert out["total_market_value"]["amount"] > 1_000_000_000


def test_club_fixtures(offline):
    out = clubs.get_fixtures("281", 2025)
    assert out["count"] == 60 and out["record"]["home"]["wins"] == 14
    assert out["matches"][0]["opponent"]["name"] == "Wolverhampton Wanderers"


def test_competition_standings_and_matchday(offline):
    out = competitions.get_standings("GB1", 2025)
    table = out["groups"][0]["table"]
    assert table[0]["position"] == 1 and table[0]["points"] == 85 and table[0]["club"]["name"] == "Club 11"
    md = competitions.get_matchday("GB1", 2025, 5)
    assert md["count"] == 10 and md["summary"]["matches"] == 10


def test_match_details(offline):
    out = matches.get_details("4361261")
    assert out["home_goals"] == 1 and out["away_goals"] == 0 and out["attendance"] == 73297
    assert len(out["home"]["starting_lineup"]) == 11 and out["home"]["formation"] == "4-2-3-1"
    assert out["events"][0]["type"] in ("goal", "card", "substitution")
    assert out["home"]["statistics"]["possession_percent"] == 55.4
    lineups = matches.get_lineups("4361261")
    assert "statistics" not in lineups["home"]
