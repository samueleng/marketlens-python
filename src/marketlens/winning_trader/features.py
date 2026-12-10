"""Pre-fill features and later trade-price markouts from actual maker fills."""
from __future__ import annotations

import json
import os
from pathlib import Path

import duckdb

from .dataset import REVISION, SAMPLE_SALT, STATIC, _hash_file


def _literal(path: Path) -> str:
    return "'" + path.resolve().as_posix().replace("'", "''") + "'"


def _cache_expected(source: Path, *, fill_modulus: int, shard_modulus: int,
                    shard_index: int, kind: str) -> dict:
    """Bind derived features to their source, transformation, and parameters."""
    return {
        "schema": "winning-trader-features-cache-v2",
        "source_sha256": _hash_file(source),
        "transform_sha256": _hash_file(Path(__file__)),
        "fill_modulus": fill_modulus,
        "shard_modulus": shard_modulus,
        "shard_index": shard_index,
        "kind": kind,
    }


def _cache_meta(target: Path) -> Path:
    return target.with_name(target.name + ".meta.json")


def _cached(target: Path, expected: dict) -> bool:
    metadata = _cache_meta(target)
    if not target.is_file() or not metadata.is_file():
        return False
    try:
        actual = json.loads(metadata.read_text(encoding="utf-8"))
        return (actual.get("source") == expected
                and actual.get("output_size") == target.stat().st_size
                and actual.get("output_sha256") == _hash_file(target))
    except (OSError, ValueError, TypeError, KeyError):
        return False


def _write_cache_meta(target: Path, expected: dict) -> None:
    metadata = _cache_meta(target)
    temporary = metadata.with_name(metadata.name + ".part")
    record = {"source": expected,
              "output_size": target.stat().st_size,
              "output_sha256": _hash_file(target)}
    temporary.write_text(json.dumps(record, sort_keys=True, indent=2) + "\n",
                         encoding="utf-8")
    temporary.replace(metadata)


def planned_trade_paths(root: Path) -> list[str]:
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    if (manifest.get("revision") != REVISION or manifest.get("sample_salt") != SAMPLE_SALT
            or not manifest.get("complete")):
        raise ValueError("pinned source manifest is incomplete or mismatched")
    paths = [p for p in manifest["planned_paths"] if p not in STATIC]
    stored = {r["path"]: r for r in manifest["files"]}
    if any(p not in stored or not (root / p).is_file() for p in manifest["planned_paths"]):
        raise ValueError("source file missing from manifest")
    if any("user_features" in p for p in manifest["planned_paths"]):
        raise ValueError("full-sample user features are forbidden in the point-in-time study")
    for path in manifest["planned_paths"]:
        record = stored[path]
        file = root / path
        if file.stat().st_size != record.get("bytes") or _hash_file(file) != record.get("sha256"):
            raise ValueError(f"source checksum mismatch: {path}")
    return paths


def build_day(source: Path, target: Path, *, fill_modulus: int = 1,
              shard_modulus: int = 1, shard_index: int = 0) -> dict:
    """No post-fill field enters a feature; future prices enter labels only."""
    if fill_modulus < 1 or shard_modulus < 1 or not 0 <= shard_index < shard_modulus:
        raise ValueError("invalid fill or token shard")
    target.parent.mkdir(parents=True, exist_ok=True)
    expected = _cache_expected(source, fill_modulus=fill_modulus,
                               shard_modulus=shard_modulus,
                               shard_index=shard_index, kind="day")
    if _cached(target, expected):
        return {"source": str(source), "feature_file": str(target), "reused": True}
    temp = target.with_name(f"{target.stem}.part-{os.getpid()}.parquet")
    db = duckdb.connect()
    try:
        db.execute("SET threads=3")
        db.execute("SET memory_limit='4GB'")
        db.execute(f"SET temp_directory={_literal(target.parent / f'_duckdb_tmp_{os.getpid()}')}")
        db.execute(f"""CREATE TEMP TABLE raw AS
            SELECT trade_id, timestamp, market_id, event_id, prediction_id,
                   winner, category, price, quantity, maker_address,
                   taker_address, taker_bought
            FROM read_parquet({_literal(source)})
            WHERE price > 0 AND price < 1 AND quantity > 0
              AND maker_address IS NOT NULL AND taker_address IS NOT NULL
              AND prediction_id IS NOT NULL AND timestamp IS NOT NULL
              AND hash(prediction_id) % {shard_modulus} = {shard_index}""")
        db.execute(f"""CREATE TEMP TABLE selected AS
            SELECT *,
              CASE WHEN taker_bought THEN -1 ELSE 1 END AS maker_sign,
              count(*) OVER w5 AS prior_count_5m,
              coalesce(sum(CASE WHEN taker_bought THEN price*quantity
                                ELSE -price*quantity END) OVER w5, 0) AS prior_taker_flow_5m,
              coalesce(sum(price*quantity) OVER w5, 0) AS prior_volume_5m,
              count(*) OVER w60 AS prior_count_1h,
              coalesce(stddev_pop(price) OVER w60, 0) AS prior_price_volatility_1h
            FROM raw
            WINDOW w5 AS (PARTITION BY prediction_id ORDER BY epoch(timestamp)
                          RANGE BETWEEN 300 PRECEDING AND 1 PRECEDING),
                   w60 AS (PARTITION BY prediction_id ORDER BY epoch(timestamp)
                           RANGE BETWEEN 3600 PRECEDING AND 1 PRECEDING)
            QUALIFY hash(trade_id,timestamp,maker_address) % {fill_modulus} = 0""")
        db.execute(f"""COPY (
            SELECT b.trade_id, b.timestamp, b.market_id, b.event_id,
                   b.prediction_id, b.category, b.price, b.quantity,
                   b.maker_address, b.taker_address, b.taker_bought, b.winner,
                   b.maker_sign, b.prior_count_5m, b.prior_taker_flow_5m,
                   b.prior_volume_5m, b.prior_count_1h,
                   b.prior_price_volatility_1h,
                   CASE WHEN f5.timestamp <= b.timestamp + INTERVAL '10 minutes'
                        THEN b.maker_sign*(f5.price-b.price) END AS markout_5m,
                   CASE WHEN f60.timestamp <= b.timestamp + INTERVAL '70 minutes'
                        THEN b.maker_sign*(f60.price-b.price) END AS markout_1h,
                   CASE WHEN d5.timestamp <= b.timestamp + INTERVAL '65 seconds'
                        THEN b.maker_sign*(d5.price-b.price) END AS move_after_5s,
                   CASE WHEN d30.timestamp <= b.timestamp + INTERVAL '150 seconds'
                        THEN b.maker_sign*(d30.price-b.price) END AS move_after_30s,
                   CASE WHEN b.winner IS NOT NULL
                        THEN b.maker_sign*(CAST(b.winner AS INTEGER)-b.price)
                        END AS standalone_settlement_payoff
            FROM selected b
            ASOF LEFT JOIN raw f5 ON b.prediction_id=f5.prediction_id
                                  AND b.timestamp + INTERVAL '5 minutes' <= f5.timestamp
            ASOF LEFT JOIN raw f60 ON b.prediction_id=f60.prediction_id
                                   AND b.timestamp + INTERVAL '1 hour' <= f60.timestamp
            ASOF LEFT JOIN raw d5 ON b.prediction_id=d5.prediction_id
                                  AND b.timestamp + INTERVAL '5 seconds' <= d5.timestamp
            ASOF LEFT JOIN raw d30 ON b.prediction_id=d30.prediction_id
                                   AND b.timestamp + INTERVAL '30 seconds' <= d30.timestamp
        ) TO {_literal(temp)} (FORMAT PARQUET, COMPRESSION ZSTD)""")
        rows = db.execute(f"SELECT count(*) FROM read_parquet({_literal(temp)})").fetchone()[0]
        # DuckDB keeps the COPY handle open until the connection closes on Windows.
        db.close()
        temp.replace(target)
        _write_cache_meta(target, expected)
        return {"source": str(source), "feature_file": str(target), "rows": rows,
                "fill_modulus": fill_modulus, "shard_modulus": shard_modulus,
                "shard_index": shard_index, "reused": False}
    finally:
        try:
            db.close()
        except Exception:
            pass
        if temp.exists():
            temp.unlink()


def build_sharded_day(source: Path, target: Path, *, fill_modulus: int,
                      shards: int = 8) -> dict:
    """Keep each token entirely within a shard, preserving its time windows."""
    expected = _cache_expected(source, fill_modulus=fill_modulus,
                               shard_modulus=shards, shard_index=-1, kind="merged")
    if _cached(target, expected):
        return {"source": str(source), "feature_file": str(target), "reused": True,
                "shards": shards}
    pieces = []
    for index in range(shards):
        piece = target.with_name(f"{target.stem}.shard{index}.parquet")
        pieces.append(build_day(source, piece, fill_modulus=fill_modulus,
                                shard_modulus=shards, shard_index=index))
    temp = target.with_name(f"{target.stem}.merge-{os.getpid()}.parquet")
    db = duckdb.connect()
    try:
        files = ",".join(_literal(Path(p["feature_file"])) for p in pieces)
        db.execute(f"COPY (SELECT * FROM read_parquet([{files}], hive_partitioning=false)) "
                   f"TO {_literal(temp)} (FORMAT PARQUET, COMPRESSION ZSTD)")
        rows = db.execute(f"SELECT count(*) FROM read_parquet({_literal(temp)})").fetchone()[0]
        db.close()
        temp.replace(target)
        _write_cache_meta(target, expected)
        return {"source": str(source), "feature_file": str(target),
                "rows": rows,
                "fill_modulus": fill_modulus, "shards": shards, "reused": False}
    finally:
        try:
            db.close()
        except Exception:
            pass
        if temp.exists():
            temp.unlink()


def verify_derived_cache(root: str | Path, output: str | Path, *,
                         paths: list[str] | None = None) -> None:
    """Reject stale or missing feature outputs before reading research results."""
    root, output = Path(root), Path(output)
    for relative in (paths if paths is not None else planned_trade_paths(root)):
        source = root / relative
        year = int(Path(relative).parts[1].split("=")[1])
        fill_modulus = 8 if year == 2026 else 1
        is_sharded = year == 2026 and source.stat().st_size >= 120_000_000
        target = output / "fills" / relative
        if year == 2026:
            target = target.with_name("data-eighth.parquet")
        expected = _cache_expected(
            source, fill_modulus=fill_modulus,
            shard_modulus=8 if is_sharded else 1,
            shard_index=-1 if is_sharded else 0,
            kind="merged" if is_sharded else "day",
        )
        if not _cached(target, expected):
            raise ValueError(
                f"missing/stale derived features: {target}; "
                "rerun 'python -m marketlens.winning_trader features'"
            )


def build_all(root: str | Path, output: str | Path) -> dict:
    root, output = Path(root), Path(output)
    paths = planned_trade_paths(root)
    results = []
    for index, relative in enumerate(paths, 1):
        target = output / "fills" / relative
        year = int(Path(relative).parts[1].split("=")[1])
        modulus = 8 if year == 2026 else 1
        if modulus > 1:
            target = target.with_name("data-eighth.parquet")
        source = root / relative
        if year == 2026 and source.stat().st_size >= 120_000_000:
            results.append(build_sharded_day(source, target, fill_modulus=modulus))
        else:
            results.append(build_day(source, target, fill_modulus=modulus))
        if index % 10 == 0 or index == len(paths):
            print(f"maker fill features: {index}/{len(paths)} days", flush=True)
    report = {"source_revision": REVISION, "sampled_days": len(paths),
              "completed_days": len(results), "days": results,
              "2026_fill_sampling": "hash(trade_id,timestamp,maker_address) % 8 = 0 after all-trade prior features",
              "large_day_processing": "source files >=120 MB sharded by hash(prediction_id) % 8 without changing rows",
              "feature_columns_point_in_time": ["price", "maker_sign",
                  "prior_count_5m", "prior_taker_flow_5m", "prior_volume_5m",
                  "prior_count_1h", "prior_price_volatility_1h"],
              "fill_only_columns": ["quantity", "taker_address"],
              "future_only_columns": ["winner", "markout_5m", "markout_1h",
                  "move_after_5s", "move_after_30s", "standalone_settlement_payoff"],
              "same_block_prior_trades_excluded": True,
              "markout_price_is_later_transaction_not_executable_exit": True}
    output.mkdir(parents=True, exist_ok=True)
    (output / "features-report.json").write_text(json.dumps(report, indent=2)+"\n", encoding="utf-8")
    return {"sampled_days": len(paths), "completed_days": len(results)}
