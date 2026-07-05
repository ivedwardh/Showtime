import pytest

from app.analytics.scoring import (
    PROB_CEIL,
    PROB_FLOOR,
    UpcomingContext,
    evaluate_prop,
    _fair_american_odds,
)


def first(conn, sql, *args):
    return conn.execute(sql, args).fetchone()


def qb_ctx(conn, opp_abbr="GBY"):
    opp = first(conn, "SELECT id FROM teams WHERE abbr = ?", opp_abbr)["id"]
    return opp


def test_probability_bounds_and_shape(conn):
    pid = first(conn, "SELECT id FROM players WHERE position = 'QB' LIMIT 1")["id"]
    res = evaluate_prop(conn, pid, "passing_yards", 250.5, "over")
    assert PROB_FLOOR <= res["probability"] <= PROB_CEIL
    assert res["confidence"] in ("low", "medium", "high")
    assert res["windows"] and res["baseline"]["games_in_log"] > 0
    assert "not betting advice" in res["disclaimer"]


def test_over_under_are_complements_without_context(conn):
    pid = first(conn, "SELECT id FROM players WHERE position = 'QB' LIMIT 1")["id"]
    over = evaluate_prop(conn, pid, "passing_yards", 250.5, "over")
    under = evaluate_prop(conn, pid, "passing_yards", 250.5, "under")
    assert over["probability"] + under["probability"] == pytest.approx(1.0, abs=0.02)


def test_extreme_line_monotonicity(conn):
    pid = first(conn, "SELECT id FROM players WHERE position = 'QB' LIMIT 1")["id"]
    low = evaluate_prop(conn, pid, "passing_yards", 50.5, "over")["probability"]
    high = evaluate_prop(conn, pid, "passing_yards", 450.5, "over")["probability"]
    assert low > 0.8 and high < 0.2


def test_wind_hurts_passing_over(conn):
    pid = first(conn, "SELECT id FROM players WHERE position = 'QB' LIMIT 1")["id"]
    calm = evaluate_prop(conn, pid, "passing_yards", 250.5, "over",
                         UpcomingContext(is_dome=False, wind_mph=5))
    windy = evaluate_prop(conn, pid, "passing_yards", 250.5, "over",
                          UpcomingContext(is_dome=False, wind_mph=25))
    assert windy["probability"] < calm["probability"]
    wf = [f for f in windy["factors"] if f["key"] == "weather"][0]
    assert wf["delta_pp"] < 0 and "Wind" in wf["evidence"]


def test_dome_neutralizes_weather(conn):
    pid = first(conn, "SELECT id FROM players WHERE position = 'QB' LIMIT 1")["id"]
    res = evaluate_prop(conn, pid, "passing_yards", 250.5, "over",
                        UpcomingContext(is_dome=True, wind_mph=25))
    wf = [f for f in res["factors"] if f["key"] == "weather"][0]
    assert wf["informational"] and wf["delta_pp"] == 0


def test_matchup_direction(conn):
    """Tough defense should lower the over probability vs a soft one."""
    pid = first(conn, "SELECT id FROM players WHERE position = 'QB' LIMIT 1")["id"]
    season = 2025
    ranks = conn.execute(
        """SELECT team_id, rank FROM defense_vs_position
           WHERE season = ? AND position = 'QB' AND stat_key = 'passing_yards' ORDER BY rank""",
        (season,),
    ).fetchall()
    tough, soft = ranks[0]["team_id"], ranks[-1]["team_id"]
    p_tough = evaluate_prop(conn, pid, "passing_yards", 250.5, "over",
                            UpcomingContext(opponent_team_id=tough, season=season))["probability"]
    p_soft = evaluate_prop(conn, pid, "passing_yards", 250.5, "over",
                           UpcomingContext(opponent_team_id=soft, season=season))["probability"]
    assert p_tough < p_soft


def test_nba_back_to_back_penalty(conn):
    pid = first(conn, "SELECT id FROM players WHERE position = 'PG' LIMIT 1")["id"]
    rested = evaluate_prop(conn, pid, "points", 20.5, "over", UpcomingContext(rest_days=3))
    b2b = evaluate_prop(conn, pid, "points", 20.5, "over", UpcomingContext(rest_days=1))
    assert b2b["probability"] < rested["probability"]


def test_no_history_falls_back_to_prior_with_low_confidence(conn):
    pid = first(conn, "SELECT id FROM players WHERE position = 'QB' LIMIT 1")["id"]
    # receptions is never recorded for QBs in the sample data
    res = evaluate_prop(conn, pid, "receptions", 3.5, "over")
    assert res["baseline"]["games_in_log"] == 0
    assert res["confidence"] == "low"
    assert abs(res["probability"] - 0.5) < 0.1


def test_injury_downgrades_confidence_not_probability(conn):
    row = first(
        conn,
        """SELECT i.player_id, p.position FROM injuries i JOIN players p ON p.id = i.player_id
           WHERE i.status = 'out' LIMIT 1""",
    )
    key = {"WR": "receiving_yards", "TE": "receiving_yards", "RB": "rushing_yards",
           "QB": "passing_yards"}.get(row["position"], "points")
    line = 50.5 if key.endswith("yards") else 18.5
    res = evaluate_prop(conn, row["player_id"], key, line, "over")
    assert any(f.startswith("injury_") for f in res["flags"])
    assert res["confidence"] in ("low", "medium")  # downgraded at least one level


def test_line_movement_is_informational_only(conn):
    row = first(
        conn,
        """SELECT bl.* FROM betting_lines bl JOIN games g ON g.id = bl.game_id
           WHERE g.status = 'scheduled' AND bl.opening_line != bl.line LIMIT 1""",
    )
    if row is None:
        pytest.skip("no moved line in sample upcoming games")
    ctx = UpcomingContext(game_id=row["game_id"])
    res = evaluate_prop(conn, row["player_id"], row["market"], row["line"], "over", ctx)
    lm = [f for f in res["factors"] if f["key"] == "line_move"]
    assert lm and lm[0]["informational"] and lm[0]["delta_pp"] == 0


def test_fair_odds():
    assert _fair_american_odds(0.5) == -100
    assert _fair_american_odds(0.6) == -150
    assert _fair_american_odds(0.4) == 150
