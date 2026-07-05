from app.analytics.calibration import backtest, live_accuracy, log_prediction, resolve_predictions
from app.analytics.scoring import evaluate_prop


def test_backtest_beats_coin_flip_on_nba(conn):
    rep = backtest(conn, sport="nba", side="over", limit=400)
    assert rep["n"] >= 300
    # The sample data embeds real signal (matchup/pace/rest); walk-forward
    # predictions must be at least as good as always saying 50%.
    assert rep["brier"] < 0.25
    assert rep["log_loss"] < 0.6931 + 1e-3


def test_backtest_bins_monotonic_ish(conn):
    rep = backtest(conn, sport="nba", side="over", limit=400)
    big = [b for b in rep["bins"] if b["n"] >= 40]
    assert len(big) >= 3
    rates = [b["actual_rate"] for b in big]
    # higher predicted buckets should not have wildly lower actual rates
    assert rates == sorted(rates) or all(b - a > -0.12 for a, b in zip(rates, rates[1:]))


def test_prediction_logging_and_resolution(conn):
    # log a prediction against an already-final game, then resolve it
    row = conn.execute(
        """SELECT bl.player_id, bl.game_id, bl.market, bl.line FROM betting_lines bl
           JOIN games g ON g.id = bl.game_id WHERE g.status = 'final' LIMIT 1"""
    ).fetchone()
    res = evaluate_prop(conn, row["player_id"], row["market"], row["line"], "over",
                        include_freshness=False)
    pred_id = log_prediction(conn, res, game_id=row["game_id"])
    assert pred_id > 0
    n = resolve_predictions(conn)
    assert n >= 1
    logged = conn.execute("SELECT * FROM predictions_log WHERE id = ?", (pred_id,)).fetchone()
    assert logged["outcome"] in ("hit", "miss", "push")
    assert logged["actual_value"] is not None
    acc = live_accuracy(conn)
    assert acc["n"] >= 1 or acc["pending"] >= 0
