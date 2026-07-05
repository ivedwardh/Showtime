from app.analytics.hit_rate import hit_rate, is_hit, weighted_hit_rate, window_summaries


def test_is_hit_over_under_push():
    assert is_hit(250, 240.5, "over") is True
    assert is_hit(230, 240.5, "over") is False
    assert is_hit(230, 240.5, "under") is True
    assert is_hit(240.5, 240.5, "over") is None  # push


def test_hit_rate_excludes_pushes():
    r = hit_rate([10, 20, 15, 15], 15, "over")
    assert r.n == 2 and r.hits == 1 and r.pushes == 2
    assert r.rate == 0.5
    assert r.small_sample is True


def test_hit_rate_empty():
    r = hit_rate([], 10, "over")
    assert r.n == 0 and r.rate is None


def test_weighted_hit_rate_recency():
    # early misses, late hits: weighted rate must exceed the raw 50%
    values = [0, 0, 0, 0, 10, 10, 10, 10]
    raw = hit_rate(values, 5, "over").rate
    weighted, eff_n = weighted_hit_rate(values, 5, "over", half_life=2)
    assert raw == 0.5
    assert weighted > 0.65
    assert 0 < eff_n < len(values)


def test_weighted_hit_rate_all_pushes():
    assert weighted_hit_rate([5, 5], 5, "over") == (None, 0.0)


def test_window_summaries_shapes():
    log = [
        {"value": v, "season": 2025, "home_away": "home" if i % 2 else "away"}
        for i, v in enumerate(range(20))
    ]
    out = window_summaries(log, 9.5, "over")
    by = {w["window"]: w for w in out}
    assert by["last_5"]["n"] == 5
    assert by["last_10"]["n"] == 10
    assert by["all"]["n"] == 20
    assert by["home"]["n"] + by["away"]["n"] == 20
    assert by["last_5"]["rate"] == 1.0  # values 15..19 all above 9.5
