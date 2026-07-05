# Showtime — Architecture & Methodology

Showtime evaluates the statistical likelihood of specific NFL and NBA betting
outcomes ("Will Player X go over 250.5 passing yards?") from historical
evidence. It is **descriptive-first with a calibrated predictive layer**: the
headline number is a forward-looking probability, but every input to it —
hit rates, splits, contextual adjustments — is shown, sourced, and bounded,
so the output is an argument you can audit, not a black box.

It is explicitly **not** a betting advisor. It presents evidence; it never
recommends a wager.

---

## 1. Scope (v1)

| Sport | Markets |
|---|---|
| NFL | passing yards, rushing yards, receiving yards, receptions, anytime TD |
| NBA | points, rebounds, assists, threes made, points+rebounds+assists |

Sides: over/under against any user-supplied line (binary props such as
anytime TD use an implicit 0.5 line). The market catalog lives in
`app/markets.py`; adding a market is a data change, not a schema change.

## 2. Data architecture

### Schema (`app/schema.sql`, SQLite)

- **games** carry the full game context: date, home/away, venue, dome flag,
  temperature, wind, precipitation, status. Venue rows add surface, altitude,
  and coordinates (rest days and travel distance are *derived* from the
  schedule + coordinates at query time, never stored redundantly).
- **player_game_stats / team_game_stats** are long-form `(entity, game,
  stat_key, value)` so new prop types never require migrations. Team stats
  include pace.
- **defense_vs_position** stores each team's season rank and per-game amount
  allowed versus a position for a stat (rank 1 = toughest). League size is
  derived from this table, not hardcoded.
- **betting_lines + line_outcomes** keep opening line, current/closing line,
  odds, and book separately from graded outcomes, so line movement is a
  first-class signal and lines can exist before games are final.
- **injuries** is an append-only report log; the engine reads the latest
  report at or before the evaluation date.
- **predictions_log** records every probability the engine emits (with the
  full factor breakdown as JSON) and is back-filled with actual outcomes, so
  live accuracy is continuously measurable.
- **data_updates** is the freshness ledger — one row per upstream source.

### Sourcing (production targets; see `app/ingest.py`)

| Domain | Provider |
|---|---|
| NFL stats / play-by-play / snap counts | nflverse (nflfastR data) |
| NBA box scores / usage / pace | stats.nba.com endpoints |
| Weather (forecast + historical) | Open-Meteo, keyed by stadium lat/lon and kickoff hour |
| Injury reports | official league reports (nflverse mirrors; NBA daily report) |
| Betting lines (open/current/close) | odds aggregator (e.g. The Odds API) |
| Defense vs position, pace ranks | aggregated weekly from the stats feeds |

Each provider implements `ProviderAdapter.refresh()`; the pipeline records
success into `data_updates` and records failures without halting — stale
sources degrade model confidence rather than crashing the app. In this
repository all providers are replaced by `app/seed.py`, a deterministic
synthetic-data generator (fictional players, clearly labeled in the UI) that
embeds the same causal structure the model looks for, which is what makes the
end-to-end backtests meaningful.

## 3. Analytical engine (`app/analytics/`)

### Game-log filtering (`filters.py`)

The unit of analysis is a game-log row: one player-game joined with opponent,
venue, weather, derived rest days, derived travel miles, opponent defensive
rank vs position, and opponent pace. `GameLogFilter` isolates subsets that
match an upcoming game ("away games vs top-10 pass defenses", "outdoor, 15+
mph wind"). `before_date` is the walk-forward guard used by backtests so no
future information leaks into a historical evaluation.

### Hit rates (`hit_rate.py`)

- Raw hit rates across standard windows: last 5, last 10, current season,
  full log, home, away (plus vs-opponent inside the scoring engine).
- Pushes (value == line) are excluded from numerator and denominator.
- Recency weighting is exponential with an 8-game half-life; the weighted
  rate reports its **effective sample size** (sum of weights), which is the
  honest n behind the number.
- Any window under 8 games carries an explicit `small_sample` flag. Small
  samples lower confidence and are labeled in the UI — never hidden.

### Scoring (`scoring.py`)

```
baseline   = shrink(weighted_hit_rate, effective_n, prior = 6 games @ 50%)
probability = sigmoid( logit(baseline) + Σ clamp(factor_i, ±0.45 logit) )
             clamped to [3%, 97%]
```

1. **Baseline** — the recency-weighted hit rate, shrunk toward 50% with a
   6-game pseudo-count prior (empirical-Bayes style), so a 3-for-3 streak
   cannot claim certainty.
2. **Factors** — each contributes a bounded log-odds adjustment:
   - *Defensive matchup*: opponent's rank vs position for this stat, centered
     on the ranked pool's midpoint.
   - *Weather*: NFL outdoor passing/receiving only; wind above ~12 mph
     applies a graduated penalty. Dome games get an explicit "weather removed"
     note; a missing forecast is flagged, not silently ignored.
   - *Rest*: NBA back-to-back penalty / extra-rest boost; NFL short-week
     penalty / bye-week boost. Layoffs beyond normal in-season patterns are
     surfaced as unweighted notes.
   - *Pace* (NBA): opponent possessions/game as a z-score vs league.
   - *Home/away split* and *history vs opponent*: data-driven, shrunk with the
     same prior and half-weighted because they partially double-count the
     baseline; thin splits (< 5 games / < 3 meetings) become unweighted notes.
   - *Recent form*: last-5 mean vs full-log mean in SD units, dampened because
     recency already lives in the weighted baseline.
3. **Marginal attribution** — each factor's displayed impact is
   `P(all factors) − P(all except this one)`, in probability points, so the
   panel's numbers genuinely decompose the headline figure.

### Correlation vs causation

Factors with a documented mechanism (wind → passing efficiency; rank-based
defensive strength; rest → scoring) carry weight. Purely correlational
market signals — **line movement** — are displayed as zero-weight
informational notes: the market's opinion is context, not an independent
causal driver. **Injury designations do not silently shade the probability**;
they flag the output and downgrade confidence instead, because availability
is a discrete risk, not a marginal one.

### Confidence

Three levels, with the reasons always listed: starts from effective sample
size (≥18 high, ≥9 medium, else low), then downgrades for an active injury
designation, for adjustments that move the number far (> 0.8 logit) from the
observed data, or for stale data sources (> 48h in the freshness ledger).

## 4. Model accountability (`calibration.py`)

- **Walk-forward backtest**: replays historical lines in chronological order,
  scoring each with only data dated before that game. Reports Brier score
  (0.25 = coin flip), log loss, and a decile calibration table
  (predicted bucket vs actual hit rate, with small buckets flagged).
- **Live logging**: every UI evaluation is written to `predictions_log`;
  `resolve_predictions` grades them once games go final, and the accuracy
  report is exposed in the UI next to the backtest.
- On the seeded sample data the NBA walk-forward Brier is ≈ 0.226 vs the
  0.25 coin-flip reference with monotone calibration buckets, verified in
  `tests/test_calibration.py`.

## 5. Interface (`static/`)

Selection flow mirrors the mental model: **sport → player → bet type → line →
side → game context** (context auto-fills from the next scheduled game and is
fully editable for scenario testing).

Results view:
- **Headline card** — hero probability, no-vig fair odds, baseline provenance
  (games, effective n), confidence chip with reasons, injury flags.
- **Factor panel** — ranked diverging bars (blue helping / red hurting) with
  plain-language evidence per factor; informational rows are visually
  de-weighted and labeled "context only".
- **Trend chart** — last 20 games vs the line, over/under encoded on the
  dots, crosshair + tooltip with per-game context, and a full data-table
  toggle (the accessibility channel).
- **Windows table** — hit rate per lookback window with sample sizes and
  small-sample flags; **distribution histogram** shows where the line sits in
  the player's range.
- **Model accuracy panel** — on-demand backtest with calibration table.
- **Freshness badge** — age of the most recent source update, per-source
  detail on hover, driven by the `data_updates` ledger.

Visualization follows a validated design method: one categorical palette
(light and dark selected separately, CVD-checked), diverging blue/red only
for polarity, status colors reserved for confidence states, 2px lines, ring-
separated markers, hairline grids, tooltips everywhere, and table fallbacks.

## 6. Limitations & compliance

- **Informational only.** Every response carries the disclaimer; the UI shows
  a 21+ badge, the problem-gambling helpline, and a jurisdiction notice. A
  public deployment additionally needs real age verification and
  jurisdiction gating before launch — these are product requirements, not
  afterthoughts.
- **Sample data.** All shipped names/teams/stats are synthetic and labeled as
  such in the UI and API (`sample_data: true`).
- **Known data gaps are surfaced**, not masked: missing weather forecasts,
  thin splits, few career meetings, long layoffs, and stale feeds all produce
  visible flags and/or confidence downgrades.
- The factor priors (wind slope, rest penalties) are literature-informed
  constants in v1; the calibration harness exists precisely so they can be
  re-fit against real data before anyone treats the numbers as more than
  evidence summaries.
