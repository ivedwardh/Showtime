"""Hit-rate math: raw and recency-weighted rates against a line, across the
standard lookback windows (last 5, last 10, season, home/away, vs opponent).

Pushes (value == line) are excluded from both numerator and denominator, the
sportsbook convention. Recency weighting is exponential with a configurable
half-life measured in games, and every result carries its sample size plus a
small-sample flag so thin evidence is surfaced, never hidden.
"""
from __future__ import annotations

from dataclasses import dataclass

SMALL_SAMPLE_N = 8  # below this, a window is flagged as low-evidence


@dataclass
class RateResult:
    window: str
    n: int
    hits: int
    pushes: int
    rate: float | None            # None when n == 0
    small_sample: bool

    def to_dict(self) -> dict:
        return {
            "window": self.window,
            "n": self.n,
            "hits": self.hits,
            "pushes": self.pushes,
            "rate": self.rate,
            "small_sample": self.small_sample,
        }


def is_hit(value: float, line: float, side: str) -> bool | None:
    """True/False for hit/miss, None for a push."""
    if value == line:
        return None
    return value > line if side == "over" else value < line


def hit_rate(values: list[float], line: float, side: str, window: str = "all") -> RateResult:
    hits = misses = pushes = 0
    for v in values:
        h = is_hit(v, line, side)
        if h is None:
            pushes += 1
        elif h:
            hits += 1
        else:
            misses += 1
    n = hits + misses
    return RateResult(
        window=window,
        n=n,
        hits=hits,
        pushes=pushes,
        rate=(hits / n) if n else None,
        small_sample=n < SMALL_SAMPLE_N,
    )


def weighted_hit_rate(
    values: list[float], line: float, side: str, half_life: float = 8.0
) -> tuple[float | None, float]:
    """Exponentially recency-weighted hit rate.

    `values` are ordered oldest -> newest; the most recent game has weight 1
    and weights halve every `half_life` games back. Returns (rate, effective_n)
    where effective_n is the sum of weights on non-push games — the honest
    sample size behind the weighted rate.
    """
    num = 0.0
    eff_n = 0.0
    last = len(values) - 1
    for i, v in enumerate(values):
        h = is_hit(v, line, side)
        if h is None:
            continue
        w = 0.5 ** ((last - i) / half_life)
        eff_n += w
        if h:
            num += w
    if eff_n == 0:
        return None, 0.0
    return num / eff_n, eff_n


def window_summaries(game_log: list[dict], line: float, side: str) -> list[dict]:
    """The standard lookback windows the UI shows side by side."""
    vals = [g["value"] for g in game_log]
    seasons = sorted({g["season"] for g in game_log})
    out = [
        hit_rate(vals[-5:], line, side, "last_5"),
        hit_rate(vals[-10:], line, side, "last_10"),
    ]
    if seasons:
        cur = seasons[-1]
        out.append(hit_rate([g["value"] for g in game_log if g["season"] == cur], line, side, f"season_{cur}"))
    out.append(hit_rate(vals, line, side, "all"))
    out.append(hit_rate([g["value"] for g in game_log if g["home_away"] == "home"], line, side, "home"))
    out.append(hit_rate([g["value"] for g in game_log if g["home_away"] == "away"], line, side, "away"))
    return [r.to_dict() for r in out]
