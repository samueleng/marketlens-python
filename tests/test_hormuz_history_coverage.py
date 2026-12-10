from datetime import datetime, timezone

import pytest

from scripts.hormuz_history_coverage import closed_by_cutoff, indicative_market_scores, select_point, signal_time


def test_signal_is_frozen_before_target_day() -> None:
    question = "Will there be between 0 and 4 average daily transits on November 30?"
    assert signal_time(question, 7) == int(datetime(2026, 11, 23, tzinfo=timezone.utc).timestamp())
    assert signal_time(question, 1) == int(datetime(2026, 11, 29, tzinfo=timezone.utc).timestamp())


def test_later_settlement_cannot_expand_frozen_cohort() -> None:
    assert closed_by_cutoff({"closed": True, "closedTime": "2026-12-08T16:01:01Z"})
    assert not closed_by_cutoff({"closed": True, "closedTime": "2027-01-08T16:01:01Z"})


def test_as_of_rejects_future_and_settlement_points() -> None:
    signal = 1_000_000
    valid = {"data": [{"timestamp": signal - 3600, "price": 0.4, "resolution_seconds": 10800}]}
    assert select_point(valid, signal)["price"] == 0.4
    with pytest.raises(ValueError, match="Future or settlement"):
        select_point({"data": [{"timestamp": signal + 1, "price": 0.9,
                                  "resolution_seconds": 10800}]}, signal)
    with pytest.raises(ValueError, match="Future or settlement"):
        select_point({"data": [{"timestamp": signal, "price": 1,
                                  "resolution_seconds": 0}]}, signal)


def test_incomplete_event_is_excluded_from_market_score() -> None:
    rows = [{"event_slug": "complete", "horizon_days": 7, "observed_within_24h": True,
             "price_point": {"price": 0.8}, "resolved_yes": True},
            {"event_slug": "complete", "horizon_days": 7, "observed_within_24h": True,
             "price_point": {"price": 0.2}, "resolved_yes": False},
            {"event_slug": "incomplete", "horizon_days": 7, "observed_within_24h": True,
             "price_point": {"price": 0.5}, "resolved_yes": True},
            {"event_slug": "incomplete", "horizon_days": 7, "observed_within_24h": False,
             "price_point": None, "resolved_yes": False}]
    scores = indicative_market_scores(rows, 7)
    assert scores["events_scored"] == 1
    assert scores["mean_multiclass_brier"] == 0.08
