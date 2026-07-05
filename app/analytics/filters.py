"""Game-log retrieval and conditional filtering.

The engine's unit of analysis is a *game-log row*: one game for one player,
joined with everything the model needs about that game's context — opponent,
venue, weather, rest days, opponent defensive rank vs the player's position,
and opponent pace. All downstream analytics (hit rates, factor adjustments,
backtests) consume these rows, and `GameLogFilter` lets a user isolate the
subset that matches an upcoming game's conditions ("away games against top-10
pass defenses", "outdoor games with 15+ mph wind").

`before_date` is the walk-forward guard: backtests pass the game date of the
line being evaluated so no information from that game or later leaks in.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from math import asin, cos, radians, sin, sqrt


@dataclass
class GameLogFilter:
    home_away: str | None = None          # 'home' | 'away'
    opponent_team_id: int | None = None
    opp_def_rank_max: int | None = None   # e.g. 10 => top-10 defense only
    opp_def_rank_min: int | None = None   # e.g. 23 => bottom-tier defense only
    max_wind_mph: float | None = None
    min_wind_mph: float | None = None
    dome_only: bool | None = None         # True => domes, False => outdoor only
    min_rest_days: int | None = None
    max_rest_days: int | None = None
    season: int | None = None
    before_date: str | None = None        # exclusive; walk-forward guard


def haversine_miles(lat1, lon1, lat2, lon2) -> float:
    if None in (lat1, lon1, lat2, lon2):
        return 0.0
    r = 3956.0
    dlat, dlon = radians(lat2 - lat1), radians(lon2 - lon1)
    a = sin(dlat / 2) ** 2 + cos(radians(lat1)) * cos(radians(lat2)) * sin(dlon / 2) ** 2
    return 2 * r * asin(sqrt(a))


def fetch_game_log(
    conn: sqlite3.Connection,
    player_id: int,
    stat_key: str,
    flt: GameLogFilter | None = None,
) -> list[dict]:
    """Return the player's games for `stat_key`, oldest first, with context.

    Rest days and travel are derived from the player's team schedule; the
    defensive rank joined is the opponent's season rank against the player's
    position for this stat.
    """
    flt = flt or GameLogFilter()
    player = conn.execute("SELECT * FROM players WHERE id = ?", (player_id,)).fetchone()
    if player is None:
        return []

    rows = conn.execute(
        """
        SELECT g.id AS game_id, g.season, g.week, g.game_date, g.is_dome,
               g.temperature_f, g.wind_mph, g.precip_in,
               g.home_team_id, g.away_team_id, g.venue_id,
               s.value AS stat_value
        FROM player_game_stats s
        JOIN games g ON g.id = s.game_id
        WHERE s.player_id = ? AND s.stat_key = ? AND g.status = 'final'
        ORDER BY g.game_date ASC
        """,
        (player_id, stat_key),
    ).fetchall()

    venues = {v["id"]: dict(v) for v in conn.execute("SELECT * FROM venues")}
    teams = {t["id"]: dict(t) for t in conn.execute("SELECT * FROM teams")}
    def_ranks = {
        (d["team_id"], d["season"]): d["rank"]
        for d in conn.execute(
            "SELECT team_id, season, rank FROM defense_vs_position WHERE position = ? AND stat_key = ?",
            (player["position"], stat_key),
        )
    }
    pace = {
        (r["team_id"], r["game_id"]): r["value"]
        for r in conn.execute("SELECT team_id, game_id, value FROM team_game_stats WHERE stat_key = 'pace'")
    }

    out: list[dict] = []
    prev_date: str | None = None
    prev_venue: int | None = None
    for r in rows:
        team_id = player["team_id"]
        is_home = r["home_team_id"] == team_id
        opp_id = r["away_team_id"] if is_home else r["home_team_id"]
        rest_days = None
        travel_miles = 0.0
        if prev_date is not None:
            from datetime import date
            rest_days = (date.fromisoformat(r["game_date"]) - date.fromisoformat(prev_date)).days
            v1, v2 = venues.get(prev_venue), venues.get(r["venue_id"])
            if v1 and v2:
                travel_miles = haversine_miles(v1["lat"], v1["lon"], v2["lat"], v2["lon"])
        row = {
            "game_id": r["game_id"],
            "season": r["season"],
            "week": r["week"],
            "date": r["game_date"],
            "home_away": "home" if is_home else "away",
            "opponent_id": opp_id,
            "opponent": teams.get(opp_id, {}).get("abbr", "?"),
            "is_dome": bool(r["is_dome"]),
            "temperature_f": r["temperature_f"],
            "wind_mph": r["wind_mph"],
            "precip_in": r["precip_in"],
            "rest_days": rest_days,
            "travel_miles": round(travel_miles),
            "opp_def_rank": def_ranks.get((opp_id, r["season"])),
            "opp_pace": pace.get((opp_id, r["game_id"])),
            "value": r["stat_value"],
        }
        prev_date, prev_venue = r["game_date"], r["venue_id"]
        if _passes(row, flt):
            out.append(row)
    return out


def _passes(row: dict, f: GameLogFilter) -> bool:
    if f.before_date is not None and row["date"] >= f.before_date:
        return False
    if f.season is not None and row["season"] != f.season:
        return False
    if f.home_away is not None and row["home_away"] != f.home_away:
        return False
    if f.opponent_team_id is not None and row["opponent_id"] != f.opponent_team_id:
        return False
    if f.opp_def_rank_max is not None and (row["opp_def_rank"] is None or row["opp_def_rank"] > f.opp_def_rank_max):
        return False
    if f.opp_def_rank_min is not None and (row["opp_def_rank"] is None or row["opp_def_rank"] < f.opp_def_rank_min):
        return False
    if f.dome_only is True and not row["is_dome"]:
        return False
    if f.dome_only is False and row["is_dome"]:
        return False
    if f.max_wind_mph is not None and (row["wind_mph"] or 0) > f.max_wind_mph:
        return False
    if f.min_wind_mph is not None and (row["wind_mph"] or 0) < f.min_wind_mph:
        return False
    if f.min_rest_days is not None and (row["rest_days"] is None or row["rest_days"] < f.min_rest_days):
        return False
    if f.max_rest_days is not None and (row["rest_days"] is not None and row["rest_days"] > f.max_rest_days):
        return False
    return True
