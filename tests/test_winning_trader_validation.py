"""Regression tests for unconditional and matched historical-fill validation."""
from __future__ import annotations

import math

import pytest

from marketlens.winning_trader.features import (
    _cache_expected, _cached, _write_cache_meta,
)
from marketlens.winning_trader.validation import (
    _score_expression, _event_matched, summarize,
)


def _key(year: int, event: str, selected: bool, *,
         category: str = "Finance", token: str = "t1", side: int = 1,
         band: str = "50-90c", expiry: str = "1h-1d") -> tuple:
    return (year, category, event, token, side, band, expiry, selected)


def _stats(n: int, observed: int, mark_sum: float,
           payoff_sum: float, *, resolved: int | None = None) -> list[float]:
    settled = n if resolved is None else resolved
    return [n, observed, mark_sum, settled, payoff_sum,
            settled * 10, payoff_sum * 10]


def test_unconditional_settlement_keeps_fills_without_later_trades():
    rows = {
        _key(2025, "e1", True): _stats(10, 2, 0.04, -0.30),
        _key(2025, "e1", False): _stats(10, 10, 0.10, 0.20),
    }
    summary = summarize(rows)["2025"]["Finance"]
    assert summary["selected_fraction_of_fills"] == pytest.approx(.5)
    assert summary["selected"]["one_hour_label_coverage"] == pytest.approx(.2)
    assert summary["selected"]["mean_one_hour_markout_cents_observed_only"] == pytest.approx(2)
    assert summary["selected"]["settlement_coverage"] == pytest.approx(1)
    assert summary["selected"]["mean_gross_standalone_settlement_cents"] == pytest.approx(-3)
    assert summary["rejected"]["mean_gross_standalone_settlement_cents"] == pytest.approx(2)
    assert summary["selected"]["fees_inventory_and_fill_probability_included"] is False


def test_event_matched_compares_selected_with_rejected_not_all():
    rows = {}
    for event in ("e1", "e2", "e3"):
        rows[_key(2025, event, True)] = _stats(10, 10, 0.3, 0.3)
        rows[_key(2025, event, False)] = _stats(10, 10, 0.1, -0.1)
    result = summarize(rows)["2025"]["Finance"]["within_event_standalone_settlement"]
    assert result["matched_strata"] == 3
    assert result["matched_independent_event_groups"] == 3
    assert result["event_mean_difference_cents"] == pytest.approx(4.0)
    assert result["descriptive_event_normal_95pct_ci_cents"] == pytest.approx([4, 4])


def test_unmatched_events_or_market_conditions_never_count_as_mates():
    rows = {
        _key(2025, "e1", True): _stats(10, 10, 1, 1),
        _key(2025, "e2", False): _stats(10, 10, -1, -1),
        _key(2025, "e1", False, side=-1): _stats(10, 10, -1, -1),
        _key(2025, "e1", False, token="different-token"): _stats(10, 10, -1, -1),
        _key(2025, "e1", False, band="00-10c"): _stats(10, 10, -1, -1),
        _key(2025, "e1", False, expiry="<1h"): _stats(10, 10, -1, -1),
    }
    result = _event_matched(rows, 2025, "Finance", "settlement")
    assert result["matched_strata"] == 0
    assert result["event_mean_difference_cents"] is None


def test_report_keeps_year_and_category_separate():
    rows = {
        _key(2025, "e1", True, category="Finance"): _stats(10, 8, 0.08, -0.05),
        _key(2026, "e2", True, category="Crypto"): _stats(10, 5, 1, 2),
    }
    result = summarize(rows)
    assert "Crypto" not in result["2025"]
    assert "Finance" not in result["2026"]
    assert result["2025"]["Finance"]["selected"]["mean_gross_standalone_settlement_cents"] == pytest.approx(-.5)


def test_frozen_rule_cannot_refit_or_change_features():
    model = {
        "training_period": "2023-2024",
        "features": [
            "price", "maker_sign", "ln(1+prior_count_5m)",
            "prior_taker_flow_5m/(1+prior_volume_5m)",
            "ln(1+prior_count_1h)", "prior_price_volatility_1h",
        ],
        "coefficients": [0] * 6,
        "feature_means": [0] * 6,
        "feature_scales": [1] * 6,
        "intercept": .4,
        "threshold": .42,
    }
    sql, threshold = _score_expression(model)
    assert "prior_taker_flow_5m" in sql and threshold == .42
    with pytest.raises(ValueError, match="training"):
        _score_expression(model | {"training_period": "2025"})
    with pytest.raises(ValueError, match="formula"):
        _score_expression(model | {"features": ["winner"]})
    with pytest.raises(ValueError, match="nonfinite"):
        _score_expression(model | {"threshold": math.inf})


def test_cache_refuses_changed_source_transform_and_outputs(tmp_path):
    source = tmp_path / "source.parquet"
    target = tmp_path / "derived.parquet"
    source.write_bytes(b"input-v1")
    target.write_bytes(b"output-v1")
    expected = _cache_expected(source, fill_modulus=1, shard_modulus=1,
                               shard_index=0, kind="day")
    assert not _cached(target, expected)
    _write_cache_meta(target, expected)
    assert _cached(target, expected)
    assert not _cached(target, expected | {"fill_modulus": 8})
    target.write_bytes(b"corrupted")
    assert not _cached(target, expected)
    target.write_bytes(b"output-v1")
    source.write_bytes(b"input-v2")
    new_expected = _cache_expected(source, fill_modulus=1, shard_modulus=1,
                                   shard_index=0, kind="day")
    assert not _cached(target, new_expected)
