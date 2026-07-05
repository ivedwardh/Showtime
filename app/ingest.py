"""Data ingestion adapters.

Production data comes from external providers; this module defines the
adapter contract each provider implements plus the refresh pipeline that
keeps the freshness ledger honest. The sample generator (app/seed.py) stands
in for all of these in development.

Provider mapping (v1 targets)
-----------------------------
player/team stats   nflverse (nflfastR play-by-play + weekly rosters/snap
                    counts) for NFL; stats.nba.com endpoints (leaguegamelog,
                    boxscoretraditionalv2) for NBA. Both expose game-level
                    box scores that map 1:1 onto player_game_stats.
defense vs position aggregated from the same play-by-play/box-score feeds
                    weekly; DVOA-style efficiency can be layered in later
                    from FTN/Football Outsiders data if licensed.
weather             Open-Meteo forecast + ERA5 historical reanalysis keyed
                    by stadium lat/lon and kickoff hour; dome games skip it.
injuries            official NFL injury reports (nflverse mirrors) and NBA
                    daily injury report; refreshed at least hourly on game
                    days because designations move lines and lineups.
betting lines       an odds aggregator (e.g. The Odds API) polled for
                    opening/current numbers per market; outcomes joined from
                    the stats feed after games go final.

Every refresh MUST call `mark_updated` — the UI's freshness indicator and the
confidence model's staleness penalty both read the data_updates ledger.
"""
from __future__ import annotations

import sqlite3
from abc import ABC, abstractmethod
from datetime import datetime, timezone


class ProviderAdapter(ABC):
    """One upstream source. Implementations fetch remote data, upsert rows,
    and return a count of records written."""

    #: key written to the data_updates ledger
    source: str

    @abstractmethod
    def refresh(self, conn: sqlite3.Connection) -> int: ...


def mark_updated(conn: sqlite3.Connection, source: str, detail: str = "") -> None:
    conn.execute(
        "INSERT OR REPLACE INTO data_updates VALUES (?, ?, ?)",
        (source, datetime.now(timezone.utc).isoformat(timespec="seconds"), detail),
    )
    conn.commit()


def run_pipeline(conn: sqlite3.Connection, adapters: list[ProviderAdapter]) -> dict[str, int]:
    """Run all adapters; a failing source is recorded but doesn't block the
    rest (stale sources then degrade confidence rather than crash the app)."""
    results: dict[str, int] = {}
    for a in adapters:
        try:
            n = a.refresh(conn)
            mark_updated(conn, a.source, f"{n} records")
            results[a.source] = n
        except Exception as exc:  # noqa: BLE001 - pipeline must keep going
            results[a.source] = -1
            conn.execute(
                "UPDATE data_updates SET detail = ? WHERE source = ?",
                (f"refresh failed: {exc}", a.source),
            )
            conn.commit()
    return results
