"""Model accountability: walk-forward backtesting and live prediction logging.

The backtest replays every historical line with an outcome, generating a
probability using ONLY data dated strictly before that game (the walk-forward
guard in GameLogFilter), then compares predictions to reality:

* Brier score (lower is better; 0.25 = coin flip on 50/50 props)
* Log loss
* A calibration table: within each predicted-probability bucket, did the
  event actually happen about that often?

`log_prediction` / `resolve_predictions` do the same accounting for live
usage, so accuracy can be audited continuously after launch.
"""
from __future__ import annotations

import json
import math
import sqlite3
from datetime import datetime, timezone

from .scoring import UpcomingContext, evaluate_prop


def _context_for_line(conn: sqlite3.Connection, line_row: sqlite3.Row) -> UpcomingContext:
    g = conn.execute("SELECT * FROM games WHERE id = ?", (line_row["game_id"],)).fetchone()
    p = conn.execute("SELECT team_id FROM players WHERE id = ?", (line_row["player_id"],)).fetchone()
    is_home = g["home_team_id"] == p["team_id"]
    opp = g["away_team_id"] if is_home else g["home_team_id"]
    prev = conn.execute(
        """SELECT MAX(game_date) AS d FROM games
           WHERE status = 'final' AND game_date < ? AND (home_team_id = ? OR away_team_id = ?)""",
        (g["game_date"], p["team_id"], p["team_id"]),
    ).fetchone()
    rest = None
    if prev and prev["d"]:
        from datetime import date
        rest = (date.fromisoformat(g["game_date"]) - date.fromisoformat(prev["d"])).days
    return UpcomingContext(
        opponent_team_id=opp,
        home_away="home" if is_home else "away",
        is_dome=bool(g["is_dome"]),
        wind_mph=g["wind_mph"],
        temperature_f=g["temperature_f"],
        rest_days=rest,
        game_date=g["game_date"],
        season=g["season"],
        game_id=g["id"],
    )


def backtest(
    conn: sqlite3.Connection,
    sport: str | None = None,
    side: str = "over",
    min_history_games: int = 8,
    limit: int | None = None,
) -> dict:
    q = """
        SELECT bl.*, g.game_date, g.sport_id
        FROM betting_lines bl
        JOIN line_outcomes lo ON lo.line_id = bl.id
        JOIN games g ON g.id = bl.game_id
        WHERE bl.player_id IS NOT NULL
    """
    args: list = []
    if sport:
        q += " AND g.sport_id = ?"
        args.append(sport)
    q += " ORDER BY g.game_date ASC"
    lines = conn.execute(q, args).fetchall()
    if limit:
        lines = lines[-limit:]

    preds: list[tuple[float, int]] = []  # (predicted prob, actual 0/1)
    skipped = 0
    for row in lines:
        outcome = conn.execute(
            "SELECT result FROM line_outcomes WHERE line_id = ?", (row["id"],)
        ).fetchone()["result"]
        if outcome == "push":
            skipped += 1
            continue
        ctx = _context_for_line(conn, row)
        res = evaluate_prop(
            conn, row["player_id"], row["market"], row["line"], side, ctx,
            include_freshness=False,
        )
        if res["baseline"]["games_in_log"] < min_history_games:
            skipped += 1
            continue
        actual = 1 if outcome == side else 0
        preds.append((res["probability"], actual))

    return {"side": side, "sport": sport, "skipped": skipped, **_score(preds)}


def _score(preds: list[tuple[float, int]]) -> dict:
    n = len(preds)
    if n == 0:
        return {"n": 0, "brier": None, "log_loss": None, "base_rate": None, "bins": []}
    brier = sum((p - a) ** 2 for p, a in preds) / n
    eps = 1e-9
    ll = -sum(a * math.log(p + eps) + (1 - a) * math.log(1 - p + eps) for p, a in preds) / n
    base = sum(a for _, a in preds) / n
    bins = []
    for lo in range(0, 100, 10):
        hi = lo + 10
        bucket = [(p, a) for p, a in preds if lo <= p * 100 < hi or (hi == 100 and p == 1.0)]
        if bucket:
            bins.append(
                {
                    "bucket": f"{lo}-{hi}%",
                    "n": len(bucket),
                    "predicted_avg": round(sum(p for p, _ in bucket) / len(bucket), 3),
                    "actual_rate": round(sum(a for _, a in bucket) / len(bucket), 3),
                }
            )
    return {
        "n": n,
        "brier": round(brier, 4),
        "brier_coin_flip": 0.25,
        "log_loss": round(ll, 4),
        "base_rate": round(base, 3),
        "bins": bins,
    }


# --- live prediction accounting ----------------------------------------------

def log_prediction(conn: sqlite3.Connection, result: dict, game_id: int | None = None) -> int:
    cur = conn.execute(
        """INSERT INTO predictions_log
           (created_at, player_id, game_id, market, line, side, probability, confidence, inputs_json)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            datetime.now(timezone.utc).isoformat(timespec="seconds"),
            result["player_id"],
            game_id,
            result["market"],
            result["line"],
            result["side"],
            result["probability"],
            result["confidence"],
            json.dumps({"factors": result["factors"], "baseline": result["baseline"]}),
        ),
    )
    conn.commit()
    return cur.lastrowid


def resolve_predictions(conn: sqlite3.Connection) -> int:
    """Fill in actual outcomes for logged predictions whose games are final."""
    rows = conn.execute(
        """SELECT pl.id, pl.player_id, pl.game_id, pl.market, pl.line, pl.side
           FROM predictions_log pl
           JOIN games g ON g.id = pl.game_id
           WHERE pl.outcome IS NULL AND g.status = 'final'"""
    ).fetchall()
    resolved = 0
    for r in rows:
        stat = conn.execute(
            "SELECT value FROM player_game_stats WHERE player_id = ? AND game_id = ? AND stat_key = ?",
            (r["player_id"], r["game_id"], r["market"]),
        ).fetchone()
        if stat is None:
            continue
        v = stat["value"]
        if v == r["line"]:
            outcome = "push"
        elif (v > r["line"]) == (r["side"] == "over"):
            outcome = "hit"
        else:
            outcome = "miss"
        conn.execute(
            "UPDATE predictions_log SET actual_value = ?, outcome = ?, resolved_at = ? WHERE id = ?",
            (v, outcome, datetime.now(timezone.utc).isoformat(timespec="seconds"), r["id"]),
        )
        resolved += 1
    conn.commit()
    return resolved


def live_accuracy(conn: sqlite3.Connection) -> dict:
    rows = conn.execute(
        "SELECT probability, outcome FROM predictions_log WHERE outcome IN ('hit', 'miss')"
    ).fetchall()
    preds = [(r["probability"], 1 if r["outcome"] == "hit" else 0) for r in rows]
    pending = conn.execute(
        "SELECT COUNT(*) AS c FROM predictions_log WHERE outcome IS NULL"
    ).fetchone()["c"]
    return {"pending": pending, **_score(preds)}
