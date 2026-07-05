"""HTTP API for the Showtime analytics engine."""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from . import db
from .analytics import calibration
from .analytics.scoring import DISCLAIMER, UpcomingContext, evaluate_prop
from .markets import MARKETS, markets_for

router = APIRouter(prefix="/api")


@contextmanager
def get_conn():
    conn = db.connect()
    try:
        yield conn
    finally:
        conn.close()


@router.get("/meta")
def meta():
    with get_conn() as conn:
        freshness = [dict(r) for r in conn.execute("SELECT * FROM data_updates ORDER BY source")]
    return {
        "sports": [{"id": "nfl", "name": "NFL"}, {"id": "nba", "name": "NBA"}],
        "freshness": freshness,
        "disclaimer": DISCLAIMER,
        "sample_data": True,
    }


@router.get("/players")
def players(sport: str, q: str = ""):
    with get_conn() as conn:
        rows = conn.execute(
            """SELECT p.id, p.name, p.position, t.abbr AS team
               FROM players p JOIN teams t ON t.id = p.team_id
               WHERE p.sport_id = ? AND p.name LIKE ? ORDER BY p.name""",
            (sport, f"%{q}%"),
        ).fetchall()
    return [dict(r) for r in rows]


@router.get("/players/{player_id}/markets")
def player_markets(player_id: int):
    with get_conn() as conn:
        p = conn.execute("SELECT * FROM players WHERE id = ?", (player_id,)).fetchone()
        if p is None:
            raise HTTPException(404, "player not found")
        mkts = markets_for(p["sport_id"], p["position"])
        out = []
        for m in mkts:
            last = conn.execute(
                """SELECT AVG(value) avg_v, COUNT(*) n FROM (
                     SELECT s.value FROM player_game_stats s JOIN games g ON g.id = s.game_id
                     WHERE s.player_id = ? AND s.stat_key = ? AND g.status='final'
                     ORDER BY g.game_date DESC LIMIT 10)""",
                (player_id, m.key),
            ).fetchone()
            out.append({
                "key": m.key, "label": m.label, "unit": m.unit, "binary": m.binary,
                "recent_avg": round(last["avg_v"], 1) if last["avg_v"] is not None else None,
                "games": last["n"],
            })
    return {"player": dict(p), "markets": out}


@router.get("/players/{player_id}/next_game")
def next_game(player_id: int):
    """Context defaults for the player's next scheduled game, if one exists."""
    with get_conn() as conn:
        p = conn.execute("SELECT * FROM players WHERE id = ?", (player_id,)).fetchone()
        if p is None:
            raise HTTPException(404, "player not found")
        g = conn.execute(
            """SELECT g.*, tv.abbr AS home_abbr, ta.abbr AS away_abbr FROM games g
               JOIN teams tv ON tv.id = g.home_team_id
               JOIN teams ta ON ta.id = g.away_team_id
               WHERE g.status = 'scheduled' AND (g.home_team_id = ? OR g.away_team_id = ?)
               ORDER BY g.game_date ASC LIMIT 1""",
            (p["team_id"], p["team_id"]),
        ).fetchone()
        if g is None:
            return {"game": None}
        is_home = g["home_team_id"] == p["team_id"]
        opp_id = g["away_team_id"] if is_home else g["home_team_id"]
        prev = conn.execute(
            """SELECT MAX(game_date) d FROM games
               WHERE status='final' AND (home_team_id = ? OR away_team_id = ?)""",
            (p["team_id"], p["team_id"]),
        ).fetchone()
        rest = None
        if prev and prev["d"]:
            from datetime import date
            rest = (date.fromisoformat(g["game_date"]) - date.fromisoformat(prev["d"])).days
        line = conn.execute(
            "SELECT market, line, opening_line FROM betting_lines WHERE game_id = ? AND player_id = ?",
            (g["id"], player_id),
        ).fetchall()
        teams = {t["id"]: dict(t) for t in conn.execute("SELECT * FROM teams WHERE sport_id = ?", (p["sport_id"],))}
    return {
        "game": {
            "game_id": g["id"],
            "date": g["game_date"],
            "home_away": "home" if is_home else "away",
            "opponent_team_id": opp_id,
            "opponent": teams[opp_id]["abbr"],
            "is_dome": bool(g["is_dome"]),
            "wind_mph": g["wind_mph"],
            "temperature_f": g["temperature_f"],
            "rest_days": rest,
            "season": g["season"],
            "posted_lines": [dict(r) for r in line],
        }
    }


@router.get("/teams")
def teams(sport: str):
    with get_conn() as conn:
        rows = conn.execute("SELECT id, abbr, name FROM teams WHERE sport_id = ? ORDER BY abbr", (sport,)).fetchall()
    return [dict(r) for r in rows]


class EvaluateRequest(BaseModel):
    player_id: int
    market: str
    line: float
    side: str = Field(pattern="^(over|under)$")
    opponent_team_id: int | None = None
    home_away: str | None = None
    is_dome: bool | None = None
    wind_mph: float | None = None
    temperature_f: float | None = None
    rest_days: int | None = None
    season: int | None = None
    game_id: int | None = None
    log: bool = False   # record this evaluation in predictions_log


@router.post("/evaluate")
def evaluate(req: EvaluateRequest):
    if req.market not in MARKETS:
        raise HTTPException(400, f"unknown market '{req.market}'")
    ctx = UpcomingContext(
        opponent_team_id=req.opponent_team_id,
        home_away=req.home_away,
        is_dome=req.is_dome,
        wind_mph=req.wind_mph,
        temperature_f=req.temperature_f,
        rest_days=req.rest_days,
        season=req.season,
        game_id=req.game_id,
    )
    with get_conn() as conn:
        p = conn.execute("SELECT id FROM players WHERE id = ?", (req.player_id,)).fetchone()
        if p is None:
            raise HTTPException(404, "player not found")
        result = evaluate_prop(conn, req.player_id, req.market, req.line, req.side, ctx)
        if req.log:
            result["prediction_id"] = calibration.log_prediction(conn, result, req.game_id)
        freshness = [dict(r) for r in conn.execute("SELECT * FROM data_updates ORDER BY source")]
    result["freshness"] = freshness
    return result


@router.get("/calibration")
def calibration_report(
    sport: str | None = None,
    side: str = Query("over", pattern="^(over|under)$"),
    limit: int = Query(300, le=2000),
):
    with get_conn() as conn:
        back = calibration.backtest(conn, sport=sport, side=side, limit=limit)
        calibration.resolve_predictions(conn)
        live = calibration.live_accuracy(conn)
    return {"backtest": back, "live": live, "disclaimer": DISCLAIMER}
