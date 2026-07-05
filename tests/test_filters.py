from app.analytics.filters import GameLogFilter, fetch_game_log


def qb(conn):
    return conn.execute("SELECT id FROM players WHERE position = 'QB' LIMIT 1").fetchone()["id"]


def test_full_log_is_chronological(conn):
    log = fetch_game_log(conn, qb(conn), "passing_yards")
    assert len(log) >= 30
    dates = [g["date"] for g in log]
    assert dates == sorted(dates)


def test_home_away_filter(conn):
    pid = qb(conn)
    home = fetch_game_log(conn, pid, "passing_yards", GameLogFilter(home_away="home"))
    away = fetch_game_log(conn, pid, "passing_yards", GameLogFilter(home_away="away"))
    total = fetch_game_log(conn, pid, "passing_yards")
    assert all(g["home_away"] == "home" for g in home)
    assert len(home) + len(away) == len(total)


def test_def_rank_filter_top10_equivalent(conn):
    pid = qb(conn)
    tough = fetch_game_log(conn, pid, "passing_yards", GameLogFilter(opp_def_rank_max=3))
    assert tough, "expected some games against top-ranked defenses"
    assert all(g["opp_def_rank"] is not None and g["opp_def_rank"] <= 3 for g in tough)


def test_wind_and_dome_filters(conn):
    pid = qb(conn)
    windy = fetch_game_log(conn, pid, "passing_yards", GameLogFilter(min_wind_mph=15, dome_only=False))
    assert all((g["wind_mph"] or 0) >= 15 and not g["is_dome"] for g in windy)
    domes = fetch_game_log(conn, pid, "passing_yards", GameLogFilter(dome_only=True))
    assert all(g["is_dome"] for g in domes)


def test_before_date_walk_forward_guard(conn):
    pid = qb(conn)
    cut = "2025-01-01"
    log = fetch_game_log(conn, pid, "passing_yards", GameLogFilter(before_date=cut))
    assert log and all(g["date"] < cut for g in log)


def test_rest_days_derived(conn):
    pid = qb(conn)
    log = fetch_game_log(conn, pid, "passing_yards")
    rests = [g["rest_days"] for g in log[1:] if g["rest_days"] is not None]
    assert rests and all(r >= 1 for r in rests)
