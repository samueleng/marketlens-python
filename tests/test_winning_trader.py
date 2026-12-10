"""Regression checks for source pinning, time direction, and maker economics."""
import datetime as dt
import hashlib
import json

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from marketlens.winning_trader.dataset import (REVISION, SAMPLE_SALT, STATIC,
                                               selected_day, selected_paths)
from marketlens.winning_trader.features import (build_day, build_sharded_day,
                                                planned_trade_paths)
from marketlens.winning_trader.study import FEATURES, _feature_files, _wallet_panel


def test_day_sample_is_deterministic_and_bounded():
    days = [dt.date(2025, 1, 1) + dt.timedelta(days=i) for i in range(365)]
    first = [d for d in days if selected_day(d)]
    assert first == [d for d in days if selected_day(d)]
    assert 30 < len(first) < 75
    assert len(selected_paths()) == 167


def test_quote_rule_uses_only_pre_fill_inputs():
    expressions = " ".join(FEATURES)
    for forbidden in ("quantity", "winner", "markout", "pnl", "future"):
        assert forbidden not in expressions


def test_manifest_rejects_full_sample_features(tmp_path):
    paths = list(STATIC) + ["user_features.parquet"]
    for path in paths:
        (tmp_path / path).touch()
    (tmp_path / "manifest.json").write_text(json.dumps({
        "revision": REVISION, "sample_salt": SAMPLE_SALT,
        "complete": True, "planned_paths": paths,
        "files": [{"path": p} for p in paths]}))
    with pytest.raises(ValueError, match="forbidden"):
        planned_trade_paths(tmp_path)


def test_pre_fill_flow_excludes_same_second_and_future_prices_are_labels(tmp_path):
    source = tmp_path / "source.parquet"
    target = tmp_path / "features.parquet"
    timestamps = [dt.datetime(2024, 1, 1, 0, minute, tzinfo=dt.timezone.utc)
                  for minute in (0, 0, 1, 7)]
    timestamps.append(dt.datetime(2024, 1, 1, 1, 10, tzinfo=dt.timezone.utc))
    table = pa.table({
        "trade_id": [f"tx{i}" for i in range(5)],
        "timestamp": timestamps, "market_id": ["1"] * 5,
        "event_id": ["e"] * 5, "prediction_id": ["p"] * 5,
        "winner": [True] * 5, "category": ["Finance"] * 5,
        "price": [0.4, 0.4, 0.45, 0.5, 0.55],
        "quantity": [10.0] * 5,
        "maker_address": ["maker"] * 5, "taker_address": ["taker"] * 5,
        "taker_bought": [False] * 5})
    pq.write_table(table, source)
    build_day(source, target)
    rows = duckdb.connect().execute(f"""SELECT trade_id,prior_count_5m,
        markout_5m,markout_1h,standalone_settlement_payoff
        FROM '{target.as_posix()}' ORDER BY trade_id""").fetchall()
    assert rows[0][1] == rows[1][1] == 0
    assert rows[2][1] == 2
    assert rows[0][2] == pytest.approx(0.1)
    assert rows[0][3] == pytest.approx(0.15)
    assert rows[0][4] == pytest.approx(0.6)


def test_maker_sell_markout_changes_sign(tmp_path):
    source = tmp_path / "sell.parquet"
    target = tmp_path / "sell_features.parquet"
    pq.write_table(pa.table({
        "trade_id": ["a", "b"],
        "timestamp": [dt.datetime(2024, 1, 1, 0, 0, tzinfo=dt.timezone.utc),
                      dt.datetime(2024, 1, 1, 1, 1, tzinfo=dt.timezone.utc)],
        "market_id": ["1"] * 2, "event_id": ["e"] * 2,
        "prediction_id": ["p"] * 2, "winner": [True] * 2,
        "category": ["Finance"] * 2, "price": [0.4, 0.6],
        "quantity": [10.0] * 2, "maker_address": ["m"] * 2,
        "taker_address": ["t"] * 2, "taker_bought": [True] * 2}), source)
    build_day(source, target)
    sign, markout, payoff = duckdb.connect().execute(f"""SELECT maker_sign,
        markout_1h,standalone_settlement_payoff FROM '{target.as_posix()}'
        WHERE trade_id='a'""").fetchone()
    assert sign == -1
    assert markout == pytest.approx(-0.2)
    assert payoff == pytest.approx(-0.6)


def test_fill_subsample_keeps_all_prior_trades_in_flow(tmp_path):
    source = tmp_path / "day.parquet"
    target = tmp_path / "sampled.parquet"
    start = dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc)
    pq.write_table(pa.table({
        "trade_id": [f"tx{i}" for i in range(48)],
        "timestamp": [start + dt.timedelta(seconds=10*i) for i in range(48)],
        "market_id": ["1"] * 48, "event_id": ["e"] * 48,
        "prediction_id": ["p"] * 48, "winner": [True] * 48,
        "category": ["Finance"] * 48, "price": [0.4] * 48,
        "quantity": [10.0] * 48, "maker_address": ["m"] * 48,
        "taker_address": ["t"] * 48, "taker_bought": [False] * 48}), source)
    build_day(source, target, fill_modulus=8)
    c = duckdb.connect()
    expected = {r[0] for r in c.execute(f"""SELECT trade_id FROM '{source.as_posix()}'
        WHERE hash(trade_id,timestamp,maker_address)%8=0""").fetchall()}
    rows = c.execute(f"""SELECT trade_id,prior_count_5m FROM '{target.as_posix()}'""").fetchall()
    assert {r[0] for r in rows} == expected
    assert rows
    for trade_id, count in rows:
        assert count == min(int(trade_id[2:]), 30)
    sharded = tmp_path / "sampled_sharded.parquet"
    build_sharded_day(source, sharded, fill_modulus=8, shards=4)
    assert c.execute(f"""SELECT trade_id,prior_count_5m FROM '{sharded.as_posix()}'
        ORDER BY trade_id""").fetchall() == sorted(rows)


def test_chronological_feature_inventory_fails_on_missing_day(tmp_path):
    trade = "trades/year=2024/month=01/day=02/data.parquet"
    paths = list(STATIC) + [trade]
    for path in paths:
        target = tmp_path / "source" / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.touch()
    manifest = {"revision": REVISION, "sample_salt": SAMPLE_SALT,
                "complete": True, "planned_paths": paths,
                "files": [{"path": p, "bytes": 0,
                           "sha256": hashlib.sha256(b"").hexdigest()} for p in paths]}
    (tmp_path / "source" / "manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="missing/stale derived features"):
        _feature_files(tmp_path / "source", tmp_path / "output")
    (tmp_path / "source" / trade).write_bytes(b"changed")
    with pytest.raises(ValueError, match="checksum mismatch"):
        planned_trade_paths(tmp_path / "source")


def test_wallet_panel_excludes_right_boundary_january_labels(tmp_path):
    fills = tmp_path / "fills.parquet"
    pq.write_table(pa.table({"maker_address": ["maker"] * 20,
        "taker_address": ["taker"] * 20, "price": [0.5] * 20,
        "quantity": [20.0] * 20}), fills)
    months = [dt.datetime(y, m, 1, tzinfo=dt.timezone.utc)
              for y, m in ((2025, 1), (2025, 2), (2026, 1), (2026, 2), (2026, 4))]
    pq.write_table(pa.table({"user_address": ["maker"] * 5 + ["taker"] * 5,
        "month": months * 2,
        "pnl_change": [100.0, 10.0, 100.0, 3.0, 4.0,
                       -100.0, -10.0, -100.0, -3.0, -4.0]}),
        tmp_path / "pnl_change_monthly.parquet")
    pq.write_table(pa.table({"user_address": ["maker", "taker"],
        "pnl_total": [217.0, -217.0]}), tmp_path / "user_pnl_summary.parquet")
    result = _wallet_panel(duckdb.connect(), {2023: [fills], 2024: []}, tmp_path)
    maker = next(row for row in result["groups"]
                 if row["role"] == "maker-heavy" and row["prior_profitability"] == "all"
                 and row["sample_concentration"] == "all")
    taker = next(row for row in result["groups"]
                 if row["role"] == "taker-heavy" and row["prior_profitability"] == "all"
                 and row["sample_concentration"] == "all")
    assert maker["total_2025_usd"] == 10.0
    assert maker["total_2026_q1_usd"] == 7.0
    assert taker["total_2025_usd"] == -10.0
