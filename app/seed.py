"""Deterministic SAMPLE data generator.

Everything here is synthetic — fictional players on fictional franchises —
so the app is fully demoable and testable without licensed data feeds. The
generator embeds the same causal structure the model looks for (wind
suppresses passing, tough defenses suppress production, pace inflates NBA
counting stats, back-to-backs cost points, home is a small boost), which
means backtests against this data verify the engine end-to-end. Swap in real
providers via app/ingest.py for production use.

Run:  python -m app.seed
"""
from __future__ import annotations

import random
import sqlite3
from datetime import date, datetime, timedelta, timezone

from . import db

RNG_SEED = 42

NFL_VENUES = [
    # name, city, dome, surface, altitude, lat, lon
    ("Cactus Dome", "Phoenix", 1, "turf", 1086, 33.53, -112.26),
    ("Mile High Field", "Denver", 0, "grass", 5280, 39.74, -105.02),
    ("Frozen Tundra Park", "Green Bay", 0, "grass", 640, 44.50, -88.06),
    ("Lone Star Dome", "Dallas", 1, "turf", 600, 32.75, -97.09),
    ("Sound Stadium", "Seattle", 0, "turf", 20, 47.60, -122.33),
    ("Palm Coast Field", "Miami", 0, "grass", 10, 25.96, -80.24),
    ("Motor City Dome", "Detroit", 1, "turf", 600, 42.34, -83.05),
    ("Lakeshore Stadium", "Buffalo", 0, "turf", 600, 42.77, -78.79),
]
NFL_TEAMS = ["PHX", "DEN", "GBY", "DAL", "SEA", "MIA", "DET", "BUF"]
NBA_TEAMS = ["NYK", "LAC", "CHI", "HOU", "ATL", "POR", "MIN", "ORL"]
NBA_CITIES = [
    ("New York", 40.75, -73.99), ("Los Angeles", 34.04, -118.27),
    ("Chicago", 41.88, -87.67), ("Houston", 29.75, -95.36),
    ("Atlanta", 33.76, -84.40), ("Portland", 45.53, -122.67),
    ("Minneapolis", 44.98, -93.28), ("Orlando", 28.54, -81.38),
]

FIRST = ["Marcus", "Deshaun", "Tyler", "Jalen", "Chris", "Andre", "Kenny", "Devon",
         "Isaiah", "Jordan", "Malik", "Trent", "Cole", "Darius", "Evan", "Nico",
         "Rashad", "Tommy", "Xavier", "Zach", "Luka-Jon", "Miles", "Omar", "Pete"]
LAST = ["Whitfield", "Carrow", "Bellamy", "Okafor", "Reyes", "Stanton", "Vance",
        "Holloway", "Mercer", "Quill", "Ashford", "Dune", "Ellison", "Fontaine",
        "Grimes", "Hale", "Ibarra", "Jessup", "Kade", "Lockhart", "Moss", "Navarro"]

# archetype: position -> {stat: (mean, sd)}
NFL_ARCH = {
    "QB": {"passing_yards": (262, 62), "rushing_yards": (18, 14)},
    "RB": {"rushing_yards": (74, 28), "receiving_yards": (22, 15), "receptions": (2.8, 1.6)},
    "WR": {"receiving_yards": (68, 30), "receptions": (5.2, 2.0)},
    "TE": {"receiving_yards": (44, 22), "receptions": (4.0, 1.8)},
}
TD_PROB = {"QB": 0.22, "RB": 0.52, "WR": 0.42, "TE": 0.33}
NBA_ARCH = {
    "PG": {"points": (22, 6.5), "rebounds": (4.5, 1.8), "assists": (8.0, 2.6), "threes": (2.8, 1.5)},
    "SG": {"points": (24, 7.0), "rebounds": (4.0, 1.7), "assists": (4.5, 1.9), "threes": (3.4, 1.7)},
    "SF": {"points": (20, 6.0), "rebounds": (6.5, 2.2), "assists": (4.0, 1.8), "threes": (2.2, 1.3)},
    "PF": {"points": (18, 5.5), "rebounds": (8.5, 2.6), "assists": (3.0, 1.5), "threes": (1.4, 1.1)},
    "C":  {"points": (16, 5.0), "rebounds": (11.0, 3.0), "assists": (2.5, 1.3), "threes": (0.4, 0.7)},
}
PRIMARY_MARKET = {"QB": "passing_yards", "RB": "rushing_yards", "WR": "receiving_yards",
                  "TE": "receiving_yards", "PG": "points", "SG": "points", "SF": "points",
                  "PF": "points", "C": "points"}


def seed(conn: sqlite3.Connection, today: date | None = None) -> None:
    rng = random.Random(RNG_SEED)
    today = today or date.today()
    db.init_schema(conn)
    conn.execute("INSERT OR REPLACE INTO sports VALUES ('nfl', 'NFL'), ('nba', 'NBA')")

    names = [f"{f} {l}" for f in FIRST for l in LAST]
    rng.shuffle(names)
    name_iter = iter(names)

    # --- venues & teams ---
    venue_ids: dict[str, int] = {}
    for i, (name, city, dome, surf, alt, lat, lon) in enumerate(NFL_VENUES):
        conn.execute("INSERT INTO venues (id, name, city, is_dome, surface, altitude_ft, lat, lon) VALUES (?,?,?,?,?,?,?,?)",
                     (i + 1, name, city, dome, surf, alt, lat, lon))
        venue_ids[NFL_TEAMS[i]] = i + 1
    for i, ((city, lat, lon), abbr) in enumerate(zip(NBA_CITIES, NBA_TEAMS)):
        vid = 100 + i
        conn.execute("INSERT INTO venues (id, name, city, is_dome, surface, altitude_ft, lat, lon) VALUES (?,?,?,?,?,?,?,?)",
                     (vid, f"{city} Arena", city, 1, "hardwood", 0, lat, lon))
        venue_ids[abbr] = vid

    team_ids: dict[str, int] = {}
    tid = 1
    for abbr in NFL_TEAMS:
        conn.execute("INSERT INTO teams (id, sport_id, abbr, name, venue_id) VALUES (?,?,?,?,?)",
                     (tid, "nfl", abbr, f"{abbr} (sample)", venue_ids[abbr]))
        team_ids[abbr] = tid
        tid += 1
    for abbr in NBA_TEAMS:
        conn.execute("INSERT INTO teams (id, sport_id, abbr, name, venue_id) VALUES (?,?,?,?,?)",
                     (tid, "nba", abbr, f"{abbr} (sample)", venue_ids[abbr]))
        team_ids[abbr] = tid
        tid += 1

    # --- players ---
    players: list[dict] = []
    pid = 1
    for abbr in NFL_TEAMS:
        for pos in ["QB", "RB", "WR", "WR", "TE"]:
            players.append({"id": pid, "sport": "nfl", "team": abbr, "pos": pos, "name": next(name_iter)})
            pid += 1
    for abbr in NBA_TEAMS:
        for pos in ["PG", "SG", "SF", "PF", "C"]:
            players.append({"id": pid, "sport": "nba", "team": abbr, "pos": pos, "name": next(name_iter)})
            pid += 1
    for p in players:
        conn.execute("INSERT INTO players (id, sport_id, team_id, name, position) VALUES (?,?,?,?,?)",
                     (p["id"], p["sport"], team_ids[p["team"]], p["name"], p["pos"]))
        # per-player skill multiplier so players differ within an archetype
        p["skill"] = rng.uniform(0.82, 1.18)

    # --- latent defensive quality (z; + = weak defense = allows more) ---
    def_z: dict[tuple[str, str], float] = {}
    for abbr in NFL_TEAMS + NBA_TEAMS:
        for stat in ["passing_yards", "rushing_yards", "receiving_yards", "receptions",
                     "points", "rebounds", "assists", "threes", "pra"]:
            def_z[(abbr, stat)] = rng.uniform(-1.4, 1.4)
    pace_by_team = {abbr: rng.uniform(96.0, 104.5) for abbr in NBA_TEAMS}

    gid = 1
    line_id = 1

    def game_effects(sport, player, opp_abbr, is_home, wind, rest, pace_ratio):
        mult = 1.0 + (0.03 if is_home else -0.03)
        if rest is not None:
            if sport == "nba" and rest <= 1:
                mult *= 0.95
            if sport == "nfl" and rest is not None and rest < 6:
                mult *= 0.96
        return mult

    def emit_stats(conn, player, game_id, opp_abbr, is_home, wind, rest, pace_ratio):
        arch = NFL_ARCH[player["pos"]] if player["sport"] == "nfl" else NBA_ARCH[player["pos"]]
        base_mult = game_effects(player["sport"], player, opp_abbr, is_home, wind, rest, pace_ratio)
        stats = {}
        for stat, (mean, sd) in arch.items():
            m = mean * player["skill"] * base_mult
            m *= 1.0 + 0.10 * def_z[(opp_abbr, stat)]
            if player["sport"] == "nfl" and stat in ("passing_yards", "receiving_yards", "receptions") \
                    and wind is not None and wind > 12:
                m *= 1.0 - 0.013 * (wind - 12)
            if player["sport"] == "nba":
                m *= pace_ratio
            v = max(0.0, rng.gauss(m, sd))
            stats[stat] = round(v) if stat != "receptions" else float(int(v))
        if player["sport"] == "nba":
            stats["threes"] = float(int(stats.get("threes", 0)))
            stats["pra"] = stats["points"] + stats["rebounds"] + stats["assists"]
        if player["sport"] == "nfl":
            p_td = TD_PROB[player["pos"]] * base_mult * (1.0 + 0.15 * def_z[(opp_abbr, "rushing_yards" if player["pos"] in ("RB", "QB") else "receiving_yards")])
            stats["anytime_td"] = 1.0 if rng.random() < p_td else 0.0
        for stat, v in stats.items():
            conn.execute("INSERT INTO player_game_stats VALUES (?,?,?,?)", (player["id"], game_id, stat, v))
        return stats

    history: dict[int, list[tuple[str, dict]]] = {p["id"]: [] for p in players}  # pid -> [(date, stats)]
    last_game_date: dict[str, date] = {}

    def make_line(conn, player, game_id, market, game_date_iso, actual):
        nonlocal line_id
        prior = [h[1][market] for h in history[player["id"]] if market in h[1]][-10:]
        if len(prior) < 4:
            return
        est = sum(prior) / len(prior) + rng.gauss(0, 2 if player["sport"] == "nba" else 6)
        line = round(est * 2) / 2
        if line == int(line):
            line += 0.5  # books avoid whole-number pushes on props
        opening = line + rng.choice([-1.5, -1.0, -0.5, 0, 0, 0.5, 1.0, 1.5])
        conn.execute(
            """INSERT INTO betting_lines (id, game_id, player_id, market, line, opening_line,
               closing_line, over_odds, under_odds, book, opened_at, closed_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (line_id, game_id, player["id"], market, line, opening, line,
             rng.choice([-120, -115, -110, -105]), rng.choice([-120, -115, -110, -105]),
             "SampleBook", game_date_iso, game_date_iso))
        if actual is not None:
            result = "push" if actual == line else ("over" if actual > line else "under")
            conn.execute("INSERT INTO line_outcomes VALUES (?,?,?)", (line_id, actual, result))
        line_id += 1

    def play_game(sport, season, week, d: date, home: str, away: str, status="final", forecast_wind=None):
        nonlocal gid
        vid = venue_ids[home]
        v = conn.execute("SELECT * FROM venues WHERE id = ?", (vid,)).fetchone()
        is_dome = bool(v["is_dome"])
        wind = temp = precip = None
        if sport == "nfl" and not is_dome:
            wind = forecast_wind if forecast_wind is not None else round(max(0.0, rng.gauss(9, 6)), 1)
            month = d.month
            base_temp = {9: 72, 10: 60, 11: 48, 12: 36, 1: 32}.get(month, 65)
            temp = round(rng.gauss(base_temp, 8))
            precip = round(max(0.0, rng.gauss(-0.1, 0.25)), 2)
        pace_ratio = 1.0
        if sport == "nba":
            game_pace = (pace_by_team[home] + pace_by_team[away]) / 2 + rng.gauss(0, 1.5)
            pace_ratio = game_pace / 100.0
        conn.execute(
            """INSERT INTO games (id, sport_id, season, week, game_date, home_team_id, away_team_id,
               venue_id, is_dome, temperature_f, wind_mph, precip_in, status)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (gid, sport, season, week, d.isoformat(), team_ids[home], team_ids[away],
             vid, int(is_dome), temp, wind, precip, status))
        if sport == "nba":
            for abbr in (home, away):
                conn.execute("INSERT INTO team_game_stats VALUES (?,?,?,?)",
                             (team_ids[abbr], gid, "pace", round(pace_by_team[abbr] + rng.gauss(0, 1.0), 1)))
        for abbr, opp, is_home in ((home, away, True), (away, home, False)):
            rest = (d - last_game_date[abbr]).days if abbr in last_game_date else None
            for p in players:
                if p["team"] != abbr:
                    continue
                market = PRIMARY_MARKET[p["pos"]]
                if status == "final":
                    stats = emit_stats(conn, p, gid, opp, is_home, wind, rest, pace_ratio)
                    make_line(conn, p, gid, market, d.isoformat(), stats.get(market))
                    history[p["id"]].append((d.isoformat(), stats))
                else:
                    make_line(conn, p, gid, market, d.isoformat(), None)
        for abbr in (home, away):
            last_game_date[abbr] = d
        gid += 1

    # --- NFL: two full sample seasons, weekly pairings ---
    for season, start in [(2024, date(2024, 9, 8)), (2025, date(2025, 9, 7))]:
        for week in range(1, 18):
            teams = NFL_TEAMS[:]
            rng.shuffle(teams)
            d = start + timedelta(weeks=week - 1)
            for i in range(0, 8, 2):
                # occasional Thursday game so short weeks exist in the data
                gd = d - timedelta(days=3) if (i == 0 and week > 1 and rng.random() < 0.35) else d
                play_game("nfl", season, week, gd, teams[i], teams[i + 1])

    # --- NBA: two sample seasons, ~34 rounds each with real back-to-backs ---
    for season, start in [(2025, date(2024, 10, 22)), (2026, date(2025, 10, 21))]:
        d = start
        for rnd in range(34):
            teams = NBA_TEAMS[:]
            rng.shuffle(teams)
            for i in range(0, 8, 2):
                play_game("nba", season, None, d, teams[i], teams[i + 1])
            d += timedelta(days=rng.choice([1, 2, 2, 3, 3]))

    # --- defensive ranks derived from the same latent quality the sim used ---
    for sport, abbrs, positions, stats, seasons in [
        ("nfl", NFL_TEAMS, {"passing_yards": ["QB"], "rushing_yards": ["RB", "QB"],
                            "receiving_yards": ["WR", "TE", "RB"], "receptions": ["WR", "TE", "RB"]},
         None, [2024, 2025]),
        ("nba", NBA_TEAMS, {"points": ["PG", "SG", "SF", "PF", "C"], "rebounds": ["PG", "SG", "SF", "PF", "C"],
                            "assists": ["PG", "SG", "SF", "PF", "C"], "threes": ["PG", "SG", "SF", "PF"],
                            "pra": ["PG", "SG", "SF", "PF", "C"]},
         None, [2025, 2026]),
    ]:
        base_allowed = {"passing_yards": 240, "rushing_yards": 110, "receiving_yards": 230,
                        "receptions": 21, "points": 112, "rebounds": 44, "assists": 26,
                        "threes": 12, "pra": 182}
        for stat, poss in positions.items():
            ordered = sorted(abbrs, key=lambda a: def_z[(a, stat)])  # least allowed first
            for rank, abbr in enumerate(ordered, start=1):
                allowed = base_allowed[stat] * (1 + 0.10 * def_z[(abbr, stat)])
                for season in seasons:
                    for pos in poss:
                        conn.execute("INSERT INTO defense_vs_position VALUES (?,?,?,?,?,?)",
                                     (team_ids[abbr], season, pos, stat, rank, round(allowed, 1)))

    # --- upcoming (scheduled) sample games with lines but no outcomes ---
    up = today + timedelta(days=2)
    play_game("nfl", 2025, 18, up, "GBY", "DEN", status="scheduled", forecast_wind=17.0)
    play_game("nfl", 2025, 18, up, "DAL", "MIA", status="scheduled")
    play_game("nba", 2026, None, today + timedelta(days=1), "NYK", "LAC", status="scheduled")
    play_game("nba", 2026, None, today + timedelta(days=1), "CHI", "POR", status="scheduled")

    # --- injuries: a few current designations + clean history ---
    inj_pool = [p for p in players if p["pos"] in ("WR", "RB", "SG", "PF")]
    picks = rng.sample(inj_pool, 5)
    statuses = ["questionable", "questionable", "doubtful", "out", "active"]
    details = ["hamstring", "ankle", "knee", "concussion protocol", "returned to full practice"]
    for p, st, dt in zip(picks, statuses, details):
        conn.execute("INSERT INTO injuries (player_id, report_date, status, detail) VALUES (?,?,?,?)",
                     (p["id"], (today - timedelta(days=1)).isoformat(), st, dt))

    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    for source, detail in [
        ("player_stats", "sample generator"), ("injuries", "sample generator"),
        ("weather", "sample generator"), ("lines", "sample generator"),
        ("defense_rankings", "sample generator"),
    ]:
        conn.execute("INSERT OR REPLACE INTO data_updates VALUES (?,?,?)", (source, now, detail))
    conn.commit()


def main() -> None:
    p = db.db_path()
    if p.exists():
        p.unlink()
    conn = db.connect(p)
    seed(conn)
    counts = {t: conn.execute(f"SELECT COUNT(*) c FROM {t}").fetchone()["c"]
              for t in ["players", "games", "player_game_stats", "betting_lines", "line_outcomes"]}
    print(f"Seeded sample database at {p}: {counts}")


if __name__ == "__main__":
    main()
