"""Causal and settlement-boundary checks for the NYC forecast comparison."""

import hashlib
import json

import pytest

from scripts import nyc_weather_price_collect
from scripts.nyc_weather_forecast_study import (
    bracket, bracket_probability, complete_partition,
)
from scripts.nyc_weather_market_compare import as_of_price


def test_temperature_questions_form_a_complete_exclusive_partition():
    labels = [
        "Will the highest temperature be 41°F or below?",
        "Will the highest temperature be between 42–43°F?",
        "Will the highest temperature be 44°F or higher?",
    ]
    parts = [bracket(label) for label in labels]
    assert parts == [(None, 41), (42, 43), (44, None)]
    assert complete_partition(parts)
    assert not complete_partition([parts[0], (43, 44), (45, None)])
    assert sum(bracket_probability(*part, mean=42.5, sigma=4) for part in parts) == pytest.approx(1)


def test_price_history_cannot_use_future_or_stale_points():
    points = [
        {"t": 100, "p": 0.8},
        {"t": 150, "p": 0.4},
        {"t": 201, "p": 0.01},
    ]
    assert as_of_price(points, 200, max_age_seconds=60) == (0.4, 50)
    points[-1]["p"] = 0.99
    assert as_of_price(points, 200, max_age_seconds=60) == (0.4, 50)
    assert as_of_price(points, 200, max_age_seconds=49) is None
    assert as_of_price([{"t": 200, "p": 1.01}], 200) is None


def test_cached_prices_reject_changed_forecast_source(tmp_path, monkeypatch):
    gamma = tmp_path / "gamma.json"
    forecast = tmp_path / "forecast.json"
    cache = tmp_path / "prices.json"
    gamma.write_text("[]", encoding="utf-8")
    forecast.write_text('{"source":"new"}', encoding="utf-8")
    cache.write_text(json.dumps({
        "gamma_sha256": hashlib.sha256(gamma.read_bytes()).hexdigest(),
        "forecast_sha256": "old-forecast",
        "parameters": {"fidelity_minutes": 60, "lookback_hours": 3,
                       "signal": "24h before local event-day midnight"},
        "events": {},
    }), encoding="utf-8")
    monkeypatch.setattr(nyc_weather_price_collect, "load_forecasts", lambda _: {})
    monkeypatch.setattr(nyc_weather_price_collect, "load_events", lambda *_: ([], {}, []))
    with pytest.raises(ValueError, match="Forecast input changed"):
        nyc_weather_price_collect.collect(tmp_path, forecast, gamma, cache)
