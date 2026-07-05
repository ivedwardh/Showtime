"""Market catalog: which bet types are supported per sport, and how each one
maps onto stats, positions, and contextual factors.

`weather_sensitive` gates the weather factor (NFL outdoor passing/receiving
markets only); `binary` marks yes/no props (anytime TD) where the "line" is
implicitly 0.5 occurrences.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Market:
    key: str                 # stat_key in player_game_stats / betting_lines
    label: str
    sport: str               # 'nfl' | 'nba'
    positions: tuple[str, ...]
    unit: str
    binary: bool = False
    weather_sensitive: bool = False
    typical_line_step: float = 0.5


MARKETS: dict[str, Market] = {
    m.key: m
    for m in [
        Market("passing_yards", "Passing yards", "nfl", ("QB",), "yds", weather_sensitive=True),
        Market("rushing_yards", "Rushing yards", "nfl", ("RB", "QB"), "yds"),
        Market("receiving_yards", "Receiving yards", "nfl", ("WR", "TE", "RB"), "yds", weather_sensitive=True),
        Market("receptions", "Receptions", "nfl", ("WR", "TE", "RB"), "rec"),
        Market("anytime_td", "Anytime touchdown", "nfl", ("RB", "WR", "TE", "QB"), "td", binary=True),
        Market("points", "Points", "nba", ("PG", "SG", "SF", "PF", "C"), "pts"),
        Market("rebounds", "Rebounds", "nba", ("PG", "SG", "SF", "PF", "C"), "reb"),
        Market("assists", "Assists", "nba", ("PG", "SG", "SF", "PF", "C"), "ast"),
        Market("threes", "Three-pointers made", "nba", ("PG", "SG", "SF", "PF"), "3PM"),
        Market("pra", "Points + rebounds + assists", "nba", ("PG", "SG", "SF", "PF", "C"), "PRA"),
    ]
}


def markets_for(sport: str, position: str | None = None) -> list[Market]:
    out = [m for m in MARKETS.values() if m.sport == sport]
    if position:
        out = [m for m in out if position in m.positions]
    return out
