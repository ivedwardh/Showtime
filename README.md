# Showtime — Prop Probability Lab

A data-driven web app that evaluates the statistical likelihood of specific
NFL and NBA betting outcomes — e.g. *"How often does this player clear 250.5
passing yards, and what does that history plus this week's matchup, weather,
and rest imply?"* It produces a calibrated probability with a fully
transparent factor breakdown, confidence level, and data-freshness indicator.

> **Not betting advice.** Showtime presents historical evidence and
> statistical estimates only. It never recommends a wager, and past results
> do not determine future outcomes. 21+, and only where sports wagering is
> lawful. Problem gambling help: 1-800-GAMBLER.
>
> All players, teams, and statistics in this repository are **synthetic
> sample data** so the app runs with zero external dependencies. See
> `app/ingest.py` for wiring real providers.

## Quick start

```bash
pip install -r requirements.txt
uvicorn app.main:app --reload
# open http://localhost:8000
```

The first launch seeds a deterministic sample database at `data/showtime.db`
(override the location with `SHOWTIME_DB=/path/to.db`). Re-generate it any
time with `python -m app.seed`.

## What it does

- **Selection flow**: sport → player → bet type → line → over/under → game
  context (auto-filled from the next scheduled game, editable for scenarios).
- **Probability engine**: recency-weighted hit rate against your line,
  shrunk for sample size, then adjusted by bounded contextual factors —
  defensive matchup vs position, wind (NFL outdoor passing), rest /
  back-to-backs, opponent pace (NBA), home/away splits, recent form.
- **Transparent output**: headline probability + fair odds, confidence level
  with stated reasons, and a ranked list of exactly what moved the number and
  by how many probability points. Correlation-only signals (line movement)
  and availability risk (injury reports) are shown but never silently priced
  in. Small samples are flagged, never hidden.
- **Visual evidence**: game-log trend vs the line (with data-table view),
  hit rates across lookback windows, and a distribution histogram.
- **Accountability**: a walk-forward backtest (no future data leakage) with
  Brier score and a calibration table, plus a live prediction log that grades
  every evaluation once games go final.

## Project layout

```
app/
  schema.sql          data schema (games, stats, context, lines, outcomes, ledger)
  db.py               SQLite connection helpers
  markets.py          supported bet types per sport
  seed.py             deterministic sample-data generator
  ingest.py           provider adapter contract + production source mapping
  api.py, main.py     FastAPI app (API under /api, UI at /)
  analytics/
    filters.py        game-log retrieval + conditional filtering (walk-forward safe)
    hit_rate.py       raw & recency-weighted hit rates, lookback windows
    scoring.py        probability engine, factor attribution, confidence
    calibration.py    backtesting, Brier/log-loss, live prediction grading
static/               vanilla JS + SVG single-page UI (light & dark)
tests/                33 tests: engine math, filters, calibration, API
docs/ARCHITECTURE.md  full methodology, data sourcing, limitations
```

## Tests

```bash
python -m pytest tests/ -q
```

Includes a calibration gate: the walk-forward backtest on the sample data
must beat the coin-flip Brier score, which exercises the entire pipeline —
schema → filters → scoring → backtest — end to end.
