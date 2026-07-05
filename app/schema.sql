-- Showtime: sports betting analytics data schema (SQLite)
--
-- Design notes
--  * Player/team stats are stored long-form (stat_key/value) so new prop
--    markets never require schema migrations.
--  * Game context (weather, venue, rest) lives on games/venues; rest days and
--    travel distance are derived at query time from the schedule.
--  * Betting lines keep opening AND closing numbers so line movement is a
--    first-class signal, and outcomes are stored separately so a line can
--    exist before its game is final.
--  * predictions_log records every probability the engine emits so model
--    calibration can be measured against reality over time.

PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS sports (
    id   TEXT PRIMARY KEY,          -- 'nfl' | 'nba'
    name TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS venues (
    id          INTEGER PRIMARY KEY,
    name        TEXT NOT NULL,
    city        TEXT NOT NULL,
    is_dome     INTEGER NOT NULL DEFAULT 0,
    surface     TEXT,               -- 'grass' | 'turf' | 'hardwood'
    altitude_ft INTEGER NOT NULL DEFAULT 0,
    lat         REAL,
    lon         REAL
);

CREATE TABLE IF NOT EXISTS teams (
    id       INTEGER PRIMARY KEY,
    sport_id TEXT NOT NULL REFERENCES sports(id),
    abbr     TEXT NOT NULL,
    name     TEXT NOT NULL,
    venue_id INTEGER REFERENCES venues(id),
    UNIQUE (sport_id, abbr)
);

CREATE TABLE IF NOT EXISTS players (
    id       INTEGER PRIMARY KEY,
    sport_id TEXT NOT NULL REFERENCES sports(id),
    team_id  INTEGER NOT NULL REFERENCES teams(id),
    name     TEXT NOT NULL,
    position TEXT NOT NULL           -- QB/RB/WR/TE or PG/SG/SF/PF/C
);

CREATE TABLE IF NOT EXISTS games (
    id            INTEGER PRIMARY KEY,
    sport_id      TEXT NOT NULL REFERENCES sports(id),
    season        INTEGER NOT NULL,
    week          INTEGER,           -- NFL week; NBA uses NULL
    game_date     TEXT NOT NULL,     -- ISO date
    home_team_id  INTEGER NOT NULL REFERENCES teams(id),
    away_team_id  INTEGER NOT NULL REFERENCES teams(id),
    venue_id      INTEGER REFERENCES venues(id),
    is_dome       INTEGER NOT NULL DEFAULT 0,
    temperature_f REAL,              -- NULL for domes / indoor
    wind_mph      REAL,
    precip_in     REAL,
    home_score    INTEGER,
    away_score    INTEGER,
    status        TEXT NOT NULL DEFAULT 'final'  -- 'final' | 'scheduled'
);
CREATE INDEX IF NOT EXISTS idx_games_date  ON games (sport_id, game_date);
CREATE INDEX IF NOT EXISTS idx_games_teams ON games (home_team_id, away_team_id);

CREATE TABLE IF NOT EXISTS player_game_stats (
    player_id INTEGER NOT NULL REFERENCES players(id),
    game_id   INTEGER NOT NULL REFERENCES games(id),
    stat_key  TEXT NOT NULL,         -- e.g. 'passing_yards', 'points'
    value     REAL NOT NULL,
    PRIMARY KEY (player_id, game_id, stat_key)
);
CREATE INDEX IF NOT EXISTS idx_pgs_player ON player_game_stats (player_id, stat_key);

CREATE TABLE IF NOT EXISTS team_game_stats (
    team_id  INTEGER NOT NULL REFERENCES teams(id),
    game_id  INTEGER NOT NULL REFERENCES games(id),
    stat_key TEXT NOT NULL,          -- 'pace', 'points_scored', 'points_allowed'
    value    REAL NOT NULL,
    PRIMARY KEY (team_id, game_id, stat_key)
);

-- Season-level defensive strength versus a position for a stat, refreshed by
-- the ingest pipeline. rank 1 = toughest defense against that stat.
CREATE TABLE IF NOT EXISTS defense_vs_position (
    team_id          INTEGER NOT NULL REFERENCES teams(id),
    season           INTEGER NOT NULL,
    position         TEXT NOT NULL,
    stat_key         TEXT NOT NULL,
    rank             INTEGER NOT NULL,
    allowed_per_game REAL NOT NULL,
    PRIMARY KEY (team_id, season, position, stat_key)
);

CREATE TABLE IF NOT EXISTS injuries (
    id          INTEGER PRIMARY KEY,
    player_id   INTEGER NOT NULL REFERENCES players(id),
    report_date TEXT NOT NULL,
    status      TEXT NOT NULL,       -- 'questionable' | 'doubtful' | 'out' | 'active'
    detail      TEXT
);

CREATE TABLE IF NOT EXISTS betting_lines (
    id           INTEGER PRIMARY KEY,
    game_id      INTEGER NOT NULL REFERENCES games(id),
    player_id    INTEGER REFERENCES players(id),   -- NULL for team markets
    market       TEXT NOT NULL,      -- matches a stat_key for player props
    line         REAL NOT NULL,      -- the current/closing number
    opening_line REAL,
    closing_line REAL,
    over_odds    INTEGER,            -- American odds
    under_odds   INTEGER,
    book         TEXT,
    opened_at    TEXT,
    closed_at    TEXT
);
CREATE INDEX IF NOT EXISTS idx_lines_player ON betting_lines (player_id, market);

CREATE TABLE IF NOT EXISTS line_outcomes (
    line_id      INTEGER PRIMARY KEY REFERENCES betting_lines(id),
    actual_value REAL NOT NULL,
    result       TEXT NOT NULL       -- 'over' | 'under' | 'push'
);

-- Every probability the engine emits is logged so calibration can be audited.
CREATE TABLE IF NOT EXISTS predictions_log (
    id           INTEGER PRIMARY KEY,
    created_at   TEXT NOT NULL,
    player_id    INTEGER REFERENCES players(id),
    game_id      INTEGER REFERENCES games(id),
    market       TEXT NOT NULL,
    line         REAL NOT NULL,
    side         TEXT NOT NULL,      -- 'over' | 'under'
    probability  REAL NOT NULL,
    confidence   TEXT NOT NULL,
    inputs_json  TEXT NOT NULL,      -- full factor breakdown for the audit trail
    actual_value REAL,
    outcome      TEXT,               -- 'hit' | 'miss' | 'push' once resolved
    resolved_at  TEXT
);

-- Freshness ledger: one row per upstream source so the UI can show exactly
-- when stats, injuries, weather, and lines were last incorporated.
CREATE TABLE IF NOT EXISTS data_updates (
    source          TEXT PRIMARY KEY,   -- 'player_stats' | 'injuries' | 'weather' | 'lines' | 'defense_rankings'
    last_updated_at TEXT NOT NULL,
    detail          TEXT
);
