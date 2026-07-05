import os
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    db_file = tmp_path_factory.mktemp("db") / "test.db"
    os.environ["SHOWTIME_DB"] = str(db_file)
    from app import db as dbmod
    from app.seed import seed
    conn = dbmod.connect(db_file)
    seed(conn, today=date(2026, 7, 5))
    conn.close()
    from app.main import app
    with TestClient(app) as c:
        yield c
    os.environ.pop("SHOWTIME_DB", None)


def test_meta(client):
    m = client.get("/api/meta").json()
    assert m["sample_data"] is True
    assert {f["source"] for f in m["freshness"]} >= {"player_stats", "injuries", "weather", "lines"}
    assert "1-800-GAMBLER" in m["disclaimer"]


def test_player_search_and_markets(client):
    players = client.get("/api/players", params={"sport": "nfl", "q": ""}).json()
    assert len(players) == 40
    qb = next(p for p in players if p["position"] == "QB")
    mk = client.get(f"/api/players/{qb['id']}/markets").json()
    keys = {m["key"] for m in mk["markets"]}
    assert "passing_yards" in keys and "points" not in keys


def test_next_game_context(client):
    players = client.get("/api/players", params={"sport": "nba", "q": ""}).json()
    got = None
    for p in players:
        g = client.get(f"/api/players/{p['id']}/next_game").json()["game"]
        if g:
            got = g
            break
    assert got is not None
    assert got["home_away"] in ("home", "away") and got["opponent"]


def test_evaluate_endpoint(client):
    players = client.get("/api/players", params={"sport": "nfl", "q": ""}).json()
    qb = next(p for p in players if p["position"] == "QB")
    teams = client.get("/api/teams", params={"sport": "nfl"}).json()
    body = {
        "player_id": qb["id"], "market": "passing_yards", "line": 245.5, "side": "over",
        "opponent_team_id": teams[0]["id"], "home_away": "away",
        "is_dome": False, "wind_mph": 18, "rest_days": 7, "log": True,
    }
    r = client.post("/api/evaluate", json=body)
    assert r.status_code == 200
    res = r.json()
    assert 3 <= res["probability_pct"] <= 97
    assert res["factors"] and res["windows"] and res["freshness"]
    assert "prediction_id" in res
    assert any(f["key"] == "weather" for f in res["factors"])


def test_evaluate_validation(client):
    assert client.post("/api/evaluate", json={"player_id": 1, "market": "nope", "line": 1, "side": "over"}).status_code == 400
    assert client.post("/api/evaluate", json={"player_id": 999999, "market": "points", "line": 1, "side": "over"}).status_code == 404
    assert client.post("/api/evaluate", json={"player_id": 1, "market": "points", "line": 1, "side": "sideways"}).status_code == 422


def test_calibration_endpoint(client):
    r = client.get("/api/calibration", params={"sport": "nba", "limit": 120}).json()
    assert r["backtest"]["n"] > 0
    assert r["backtest"]["brier"] is not None
    assert "live" in r


def test_ui_served(client):
    r = client.get("/")
    assert r.status_code == 200
    assert "Prop Probability Lab" in r.text
