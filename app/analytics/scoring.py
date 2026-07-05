"""Probability scoring engine.

Method
------
1. Baseline: the player's recency-weighted hit rate against the requested
   line, shrunk toward 50% with a pseudo-count prior so a 3-for-3 streak
   cannot claim 100%. Shrinkage strength is fixed (PRIOR_GAMES) and the
   effective sample size is reported alongside the number.
2. Contextual factors: each factor (defensive matchup, weather, rest, pace,
   home/away split, recent form) contributes a *bounded* adjustment in
   log-odds space. Bounds (MAX_FACTOR_LOGIT) keep any single factor from
   overwhelming the observed data.
3. The final probability is sigmoid(logit(baseline) + sum(adjustments)),
   clamped to [0.03, 0.97] — this model is never certain.
4. Each factor reports its marginal probability impact in percentage points
   (probability with all factors minus probability with that factor removed),
   plus a plain-language evidence string, so the output is auditable rather
   than a black box.

Correlation vs causation: factors backed by a documented mechanism (wind on
passing, rest on scoring, defensive strength) carry weight; purely
correlational signals (line movement) are surfaced as zero-weight
informational notes. Confidence is a function of sample size, injury status,
data freshness, and how hard the adjustments override the base data — and the
reasons for a downgrade are listed explicitly.
"""
from __future__ import annotations

import math
import sqlite3
from dataclasses import dataclass, field

from ..markets import MARKETS, Market
from .filters import GameLogFilter, fetch_game_log
from .hit_rate import hit_rate, weighted_hit_rate, window_summaries

PRIOR_GAMES = 6.0          # pseudo-count shrinkage toward 50%
HALF_LIFE_GAMES = 8.0      # recency weighting half-life
MAX_FACTOR_LOGIT = 0.45    # per-factor cap in log-odds space
PROB_FLOOR, PROB_CEIL = 0.03, 0.97
LEAGUE_TEAMS = {"nfl": 32, "nba": 30}

DISCLAIMER = (
    "Statistical analysis of historical performance, not betting advice and not a "
    "prediction guarantee. Past results do not determine future outcomes. "
    "For informational use by adults of legal age in jurisdictions where sports "
    "wagering is lawful. If you or someone you know has a gambling problem, call "
    "1-800-GAMBLER."
)


def _logit(p: float) -> float:
    p = min(max(p, 1e-6), 1 - 1e-6)
    return math.log(p / (1 - p))


def _sigmoid(x: float) -> float:
    return 1.0 / (1.0 + math.exp(-x))


def _clamp(x: float, bound: float = MAX_FACTOR_LOGIT) -> float:
    return max(-bound, min(bound, x))


@dataclass
class UpcomingContext:
    """Conditions of the game being evaluated. Any field may be None; a factor
    with no data contributes nothing and says so."""
    opponent_team_id: int | None = None
    home_away: str | None = None       # 'home' | 'away'
    is_dome: bool | None = None
    wind_mph: float | None = None
    temperature_f: float | None = None
    rest_days: int | None = None
    game_date: str | None = None       # walk-forward cutoff when set
    season: int | None = None
    game_id: int | None = None


@dataclass
class Factor:
    key: str
    label: str
    delta_logit: float                 # signed, already side-adjusted
    evidence: str
    informational: bool = False        # shown but excluded from the number
    flags: list[str] = field(default_factory=list)


def evaluate_prop(
    conn: sqlite3.Connection,
    player_id: int,
    market_key: str,
    line: float,
    side: str,
    ctx: UpcomingContext | None = None,
    include_freshness: bool = True,
) -> dict:
    market = MARKETS[market_key]
    ctx = ctx or UpcomingContext()
    side = side if side in ("over", "under") else "over"
    sign = 1.0 if side == "over" else -1.0   # context factors are modeled in the over direction

    flt = GameLogFilter(before_date=ctx.game_date)
    log = fetch_game_log(conn, player_id, market_key, flt)
    values = [g["value"] for g in log]

    w_rate, eff_n = weighted_hit_rate(values, line, side, HALF_LIFE_GAMES)
    if w_rate is None:
        w_rate, eff_n = 0.5, 0.0
    baseline = (w_rate * eff_n + 0.5 * PRIOR_GAMES) / (eff_n + PRIOR_GAMES)

    factors: list[Factor] = []
    factors += _matchup_factor(conn, player_id, market, ctx, sign, log)
    factors += _weather_factor(market, ctx, sign)
    factors += _rest_factor(market, ctx, sign)
    factors += _pace_factor(conn, market, ctx, sign)
    factors += _home_away_factor(log, line, side, ctx)
    factors += _recent_form_factor(values, sign, market)
    factors += _vs_opponent_factor(conn, log, line, side, ctx)
    factors += _line_movement_note(conn, player_id, market_key, ctx, side)
    injury_flags, injury_factors = _injury_check(conn, player_id, ctx)
    factors += injury_factors

    total_logit = _logit(baseline) + sum(f.delta_logit for f in factors if not f.informational)
    prob = min(max(_sigmoid(total_logit), PROB_FLOOR), PROB_CEIL)

    # Marginal contribution of each factor: probability with everything minus
    # probability with this one factor removed.
    factor_dicts = []
    for f in factors:
        pp = 0.0 if f.informational else (prob - _sigmoid(total_logit - f.delta_logit)) * 100
        factor_dicts.append(
            {
                "key": f.key,
                "label": f.label,
                "delta_pp": round(pp, 1),
                "evidence": f.evidence,
                "informational": f.informational,
                "flags": f.flags,
            }
        )
    factor_dicts.sort(key=lambda d: abs(d["delta_pp"]), reverse=True)

    confidence, reasons = _confidence(eff_n, injury_flags, factors, baseline, prob, conn if include_freshness else None)

    return {
        "player_id": player_id,
        "market": market_key,
        "market_label": market.label,
        "line": line,
        "side": side,
        "probability": round(prob, 4),
        "probability_pct": round(prob * 100, 1),
        "fair_odds": _fair_american_odds(prob),
        "confidence": confidence,
        "confidence_reasons": reasons,
        "baseline": {
            "weighted_hit_rate": round(w_rate, 4),
            "effective_n": round(eff_n, 1),
            "games_in_log": len(values),
            "shrunk_baseline": round(baseline, 4),
            "prior_games": PRIOR_GAMES,
            "half_life_games": HALF_LIFE_GAMES,
        },
        "factors": factor_dicts,
        "windows": window_summaries(log, line, side),
        "game_log": log[-20:],
        "flags": injury_flags,
        "disclaimer": DISCLAIMER,
    }


# --- individual factors -----------------------------------------------------

def _matchup_factor(conn, player_id, market: Market, ctx, sign, log) -> list[Factor]:
    if ctx.opponent_team_id is None or market.binary:
        return []
    player = conn.execute("SELECT position FROM players WHERE id = ?", (player_id,)).fetchone()
    season = ctx.season or (log[-1]["season"] if log else None)
    if player is None or season is None:
        return []
    row = conn.execute(
        """SELECT rank, allowed_per_game FROM defense_vs_position
           WHERE team_id = ? AND season = ? AND position = ? AND stat_key = ?""",
        (ctx.opponent_team_id, season, player["position"], market.key),
    ).fetchone()
    if row is None:
        return []
    # League size comes from the ranking table itself so ranks are centered
    # correctly whatever the pool of ranked teams is.
    counted = conn.execute(
        "SELECT COUNT(DISTINCT team_id) AS c FROM defense_vs_position WHERE season = ? AND position = ? AND stat_key = ?",
        (season, player["position"], market.key),
    ).fetchone()
    n_teams = counted["c"] or LEAGUE_TEAMS[market.sport]
    if n_teams < 4:
        return []
    mid = (n_teams + 1) / 2
    # rank 1 = toughest defense => hardest over; scaled to roughly ±0.45 at the extremes
    delta = _clamp(0.50 * (row["rank"] - mid) / (mid - 1)) * sign
    tier = "tough" if row["rank"] <= n_teams // 3 else ("soft" if row["rank"] > 2 * n_teams // 3 else "average")
    abbr = conn.execute("SELECT abbr FROM teams WHERE id = ?", (ctx.opponent_team_id,)).fetchone()
    return [
        Factor(
            "matchup",
            "Defensive matchup",
            delta,
            f"{abbr['abbr'] if abbr else 'Opponent'} ranks #{row['rank']} of {n_teams} vs "
            f"{player['position']}s in {market.label.lower()} "
            f"({row['allowed_per_game']:.1f} allowed/gm) — a {tier} matchup.",
        )
    ]


def _weather_factor(market: Market, ctx, sign) -> list[Factor]:
    if market.sport != "nfl" or not market.weather_sensitive:
        return []
    if ctx.is_dome:
        return [Factor("weather", "Weather", 0.0, "Dome game — weather is not a factor.", informational=True)]
    if ctx.wind_mph is None:
        return [Factor("weather", "Weather", 0.0, "No wind forecast available yet — factor omitted.",
                       informational=True, flags=["missing_weather"])]
    if ctx.wind_mph <= 12:
        return [Factor("weather", "Weather", 0.0,
                       f"Wind {ctx.wind_mph:.0f} mph — below the ~12 mph threshold where passing efficiency degrades.",
                       informational=True)]
    delta = _clamp(-0.035 * (ctx.wind_mph - 12)) * sign
    return [
        Factor(
            "weather",
            "Weather (wind)",
            delta,
            f"Wind forecast {ctx.wind_mph:.0f} mph outdoors — sustained wind above ~12 mph "
            "historically suppresses passing volume and accuracy.",
        )
    ]


def _rest_factor(market: Market, ctx, sign) -> list[Factor]:
    if ctx.rest_days is None:
        return []
    if ctx.rest_days > (14 if market.sport == "nba" else 21):
        return [Factor("rest", "Rest", 0.0,
                       f"{ctx.rest_days} days since the last game — a long layoff (injury return or "
                       "season opener), which normal rest patterns don't describe. Not weighted.",
                       informational=True)]
    if market.sport == "nba":
        if ctx.rest_days <= 1:
            return [Factor("rest", "Rest", _clamp(-0.18) * sign,
                           "Second night of a back-to-back — scoring and minutes typically dip.")]
        if ctx.rest_days >= 3:
            return [Factor("rest", "Rest", _clamp(0.08) * sign,
                           f"{ctx.rest_days} days of rest — above the league-typical 1–2.")]
    else:
        if ctx.rest_days < 6:
            return [Factor("rest", "Rest", _clamp(-0.10) * sign,
                           f"Short week ({ctx.rest_days} days since last game).")]
        if ctx.rest_days >= 10:
            return [Factor("rest", "Rest", _clamp(0.06) * sign,
                           f"Extra rest ({ctx.rest_days} days — coming off a bye or long week).")]
    return []


def _pace_factor(conn, market: Market, ctx, sign) -> list[Factor]:
    if market.sport != "nba" or ctx.opponent_team_id is None:
        return []
    rows = conn.execute(
        """SELECT team_id, AVG(value) AS pace FROM team_game_stats
           WHERE stat_key = 'pace' GROUP BY team_id"""
    ).fetchall()
    if not rows:
        return []
    paces = {r["team_id"]: r["pace"] for r in rows}
    if ctx.opponent_team_id not in paces:
        return []
    vals = list(paces.values())
    mean = sum(vals) / len(vals)
    sd = (sum((v - mean) ** 2 for v in vals) / max(len(vals) - 1, 1)) ** 0.5 or 1.0
    z = (paces[ctx.opponent_team_id] - mean) / sd
    delta = _clamp(0.20 * z) * sign
    speed = "fast" if z > 0.5 else ("slow" if z < -0.5 else "league-average")
    return [
        Factor(
            "pace",
            "Pace of play",
            delta,
            f"Opponent plays at {paces[ctx.opponent_team_id]:.1f} possessions/gm "
            f"({speed}, {z:+.1f} SD vs league) — more possessions mean more counting-stat opportunities.",
        )
    ]


def _home_away_factor(log, line, side, ctx) -> list[Factor]:
    if ctx.home_away not in ("home", "away") or not log:
        return []
    split = [g["value"] for g in log if g["home_away"] == ctx.home_away]
    overall = [g["value"] for g in log]
    if len(split) < 5:
        return [Factor("venue", "Home/away split", 0.0,
                       f"Only {len(split)} {ctx.home_away} games in the log — split too thin to use.",
                       informational=True, flags=["small_sample"])]
    r_split = hit_rate(split, line, side)
    r_all = hit_rate(overall, line, side)
    if r_split.rate is None or r_all.rate is None:
        return []
    p_s = (r_split.rate * r_split.n + 0.5 * PRIOR_GAMES) / (r_split.n + PRIOR_GAMES)
    p_a = (r_all.rate * r_all.n + 0.5 * PRIOR_GAMES) / (r_all.n + PRIOR_GAMES)
    # Half-weighted: splits are noisy and partially double-count the baseline.
    delta = _clamp(0.5 * (_logit(p_s) - _logit(p_a)))
    return [
        Factor(
            "venue",
            "Home/away split",
            delta,
            f"Hits this line in {r_split.hits}/{r_split.n} {ctx.home_away} games "
            f"({r_split.rate * 100:.0f}%) vs {r_all.rate * 100:.0f}% overall.",
            flags=["small_sample"] if r_split.small_sample else [],
        )
    ]


def _recent_form_factor(values, sign, market: Market) -> list[Factor]:
    if len(values) < 10 or market.binary:
        return []
    recent, season = values[-5:], values
    mean_all = sum(season) / len(season)
    sd = (sum((v - mean_all) ** 2 for v in season) / (len(season) - 1)) ** 0.5
    if sd == 0:
        return []
    z = (sum(recent) / len(recent) - mean_all) / sd
    if abs(z) < 0.25:
        return []
    # Dampened: recency is already in the weighted baseline; this only flags streaks.
    delta = _clamp(0.15 * z, 0.30) * sign
    direction = "above" if z > 0 else "below"
    return [
        Factor(
            "form",
            "Recent form",
            delta,
            f"Last 5 games average {sum(recent) / 5:.1f} {market.unit}, "
            f"{abs(z):.1f} SD {direction} the full-log average of {mean_all:.1f}.",
        )
    ]


def _vs_opponent_factor(conn, log, line, side, ctx) -> list[Factor]:
    if ctx.opponent_team_id is None:
        return []
    vs = [g["value"] for g in log if g["opponent_id"] == ctx.opponent_team_id]
    if len(vs) < 3:
        if vs:
            return [Factor("vs_opp", "History vs opponent", 0.0,
                           f"Only {len(vs)} prior meeting(s) — history vs this opponent is anecdotal.",
                           informational=True, flags=["small_sample"])]
        return []
    r = hit_rate(vs, line, side)
    if r.rate is None:
        return []
    p = (r.rate * r.n + 0.5 * PRIOR_GAMES) / (r.n + PRIOR_GAMES)
    delta = _clamp(0.4 * (_logit(p) - _logit(0.5)))
    return [
        Factor(
            "vs_opp",
            "History vs opponent",
            delta,
            f"Hits this line in {r.hits}/{r.n} career meetings ({r.rate * 100:.0f}%).",
            flags=["small_sample"] if r.small_sample else [],
        )
    ]


def _line_movement_note(conn, player_id, market_key, ctx, side) -> list[Factor]:
    """Line movement is correlated with outcomes but is the market's opinion,
    not an independent causal driver — surfaced as information, never weighted."""
    if ctx.game_id is None:
        return []
    row = conn.execute(
        """SELECT opening_line, line FROM betting_lines
           WHERE game_id = ? AND player_id = ? AND market = ?""",
        (ctx.game_id, player_id, market_key),
    ).fetchone()
    if row is None or row["opening_line"] is None or row["opening_line"] == row["line"]:
        return []
    moved = row["line"] - row["opening_line"]
    direction = "up" if moved > 0 else "down"
    return [
        Factor(
            "line_move",
            "Line movement (market signal)",
            0.0,
            f"Line moved {direction} from {row['opening_line']:g} to {row['line']:g} since open. "
            "Shown for context only — market moves are not weighted in this probability.",
            informational=True,
        )
    ]


def _injury_check(conn, player_id, ctx) -> tuple[list[str], list[Factor]]:
    cutoff = ctx.game_date
    q = "SELECT status, detail, report_date FROM injuries WHERE player_id = ?"
    args: list = [player_id]
    if cutoff:
        q += " AND report_date <= ?"
        args.append(cutoff)
    q += " ORDER BY report_date DESC LIMIT 1"
    row = conn.execute(q, args).fetchone()
    if row is None or row["status"] == "active":
        return [], []
    flag = f"injury_{row['status']}"
    return [flag], [
        Factor(
            "injury",
            "Injury report",
            0.0,
            f"Listed {row['status'].upper()} ({row['detail'] or 'no detail'}, reported {row['report_date']}). "
            "Availability risk is not priced into the probability — confidence is downgraded instead.",
            informational=True,
            flags=[flag],
        )
    ]


# --- confidence & odds -------------------------------------------------------

def _confidence(eff_n, injury_flags, factors, baseline, prob, conn) -> tuple[str, list[str]]:
    levels = ["low", "medium", "high"]
    if eff_n >= 18:
        level, reasons = 2, [f"Effective sample of {eff_n:.0f} weighted games."]
    elif eff_n >= 9:
        level, reasons = 1, [f"Moderate effective sample ({eff_n:.0f} weighted games)."]
    else:
        level, reasons = 0, [f"Small effective sample ({eff_n:.0f} weighted games) — treat with caution."]
    if injury_flags:
        level = max(0, level - 1)
        reasons.append("Active injury designation adds availability risk.")
    adj = abs(_logit(prob) - _logit(baseline))
    if adj > 0.8:
        level = max(0, level - 1)
        reasons.append("Contextual adjustments move the number far from the observed hit rate.")
    missing = [fl for f in factors for fl in f.flags if fl.startswith("missing")]
    if missing:
        reasons.append("Some contextual data (e.g. weather forecast) is not yet available.")
    if conn is not None:
        stale = conn.execute(
            "SELECT source FROM data_updates WHERE last_updated_at < datetime('now', '-2 days')"
        ).fetchall()
        if stale:
            level = max(0, level - 1)
            reasons.append(f"Stale data sources: {', '.join(s['source'] for s in stale)}.")
    return levels[level], reasons


def _fair_american_odds(p: float) -> int:
    """Odds implied by the probability with no vig — for context only."""
    if p >= 0.5:
        return -int(round(100 * p / (1 - p)))
    return int(round(100 * (1 - p) / p))
