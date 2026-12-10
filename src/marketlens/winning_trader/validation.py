"""Post-fill validation: unconditional payoffs and like-for-like maker fills.

This is deliberately NOT an order-placement backtest. It analyzes recorded
fills, and cannot observe the quotes that did not fill or a new trader's queue.
"""
from __future__ import annotations

import json
import math
from collections import defaultdict
from pathlib import Path

from .dataset import REVISION
from .features import _literal
from .study import FEATURES, _feature_files


# Number of fills, number with markouts, signed markout sum, number with
# settlement, signed settlement sum, settled share count, share-weighted
# settlement sum. Retain both selection groups even if a later trade is absent.
FIELDS = ("fills", "marked", "markout_sum", "settled", "payoff_sum",
          "settled_shares", "share_weighted_payoff_sum")


def _score_expression(model: dict) -> tuple[str, float]:
    """Rebuild the FROZEN training formula; never refit on a holdout."""
    if (model.get("training_period") != "2023-2024"
            or list(model.get("features", [])) != list(FEATURES)):
        raise ValueError("model formula or training period has changed")
    vectors = [model.get("coefficients"), model.get("feature_means"),
               model.get("feature_scales")]
    if any(not isinstance(v, list) or len(v) != len(FEATURES) for v in vectors):
        raise ValueError("incomplete frozen model")
    values = [float(model["intercept"]), float(model["threshold"])]
    values += [float(x) for vector in vectors for x in vector]
    if not all(math.isfinite(v) for v in values):
        raise ValueError("nonfinite model coefficient")
    if any(float(x) <= 0 for x in model["feature_scales"]):
        raise ValueError("invalid feature scale")
    terms = [repr(float(model["intercept"]))]
    for coefficient, mean, scale, feature in zip(*vectors, FEATURES):
        terms.append(
            f"({float(coefficient)!r})*(({feature})-({float(mean)!r}))/"
            f"({float(scale)!r})"
        )
    return " + ".join(terms), float(model["threshold"])


def _empty() -> list[float]:
    return [0.0] * len(FIELDS)


def _combine(rows: dict, year: int, category: str, selected: bool) -> list[float]:
    """Aggregate original fill groups without deleting unmarked outcomes."""
    out = _empty()
    for key, nums in rows.items():
        y, cat, _event, _token, _side, _price, _tenor, chosen = key
        if y == year and chosen == selected and (category == "ALL" or cat == category):
            for i, n in enumerate(nums):
                out[i] += n
    return out


def _summary(nums: list[float]) -> dict:
    n, marked, ms, settled, ps, qty, weighted = nums
    return {
        "fills": int(n),
        "one_hour_markouts_observed": int(marked),
        "one_hour_label_coverage": marked / n if n else None,
        "mean_one_hour_markout_cents_observed_only": 100 * ms / marked if marked else None,
        "standalone_settlement_observed": int(settled),
        "settlement_coverage": settled / n if n else None,
        "mean_gross_standalone_settlement_cents": 100 * ps / settled if settled else None,
        "quantity_weighted_gross_settlement_cents": 100 * weighted / qty if qty else None,
        "fees_inventory_and_fill_probability_included": False,
    }


def _event_matched(rows: dict, year: int, category: str, measure: str,
                   min_each: int = 5) -> dict:
    """Selected vs REJECTED within event, sign, price and expiry bucket.

    A common-support estimate, not a causal effect or a new-participant P&L.
    Each event contributes once to the descriptive uncertainty interval.
    """
    if measure not in ("markout", "settlement"):
        raise ValueError("invalid outcome type")
    n_idx, s_idx = (1, 2) if measure == "markout" else (3, 4)
    by_event: dict[str, list[tuple[float, float]]] = defaultdict(list)
    matched_strata = 0
    matched_each = 0.0
    groups: dict[tuple, dict[bool, list[float]]] = defaultdict(dict)
    for (y, cat, event, token, side, price, tenor, selected), nums in rows.items():
        if y == year and (category == "ALL" or cat == category):
            groups[(cat, event, token, side, price, tenor)][selected] = nums
    for (_cat, event, _token, _side, _price, _tenor), cohorts in groups.items():
        selected = cohorts.get(True)
        rejected = cohorts.get(False)
        if not selected or not rejected:
            continue
        if min(selected[n_idx], rejected[n_idx]) < min_each:
            continue
        delta = selected[s_idx] / selected[n_idx] - rejected[s_idx] / rejected[n_idx]
        weight = min(selected[n_idx], rejected[n_idx])
        by_event[event].append((delta, weight))
        matched_strata += 1
        matched_each += weight

    per_event = []
    for event, strata in by_event.items():
        weight = sum(w for _, w in strata)
        per_event.append((event, sum(d*w for d, w in strata)/weight))
    values = [x[1] for x in per_event]
    n_events = len(values)
    event_mean = sum(values) / n_events if n_events else None
    ci = None
    if n_events > 1:
        variance = sum((x-event_mean)**2 for x in values) / (n_events-1)
        half_width = 1.96 * math.sqrt(variance / n_events)
        ci = [100 * (event_mean-half_width), 100 * (event_mean+half_width)]
    return {
        "comparison": "selected minus rejected actual maker fills",
        "measure": measure,
        "matching": "same exact token, event, maker side, price band, time-to-close band, category",
        "min_observed_each_stratum": min_each,
        "matched_strata": matched_strata,
        "matched_independent_event_groups": n_events,
        "matched_pairs_effective": int(matched_each),
        "event_mean_difference_cents": 100 * event_mean if event_mean is not None else None,
        "descriptive_event_normal_95pct_ci_cents": ci,
        "inference_warning": "Descriptive event-cluster approximation; sampled days and market types change over time.",
    }


def summarize(rows: dict, *, years: tuple[int, ...] = (2025, 2026)) -> dict:
    """Pure reducer, testable without DuckDB or the historical archive."""
    categories = ("ALL", "Finance", "Crypto", "Commodities")
    result = {}
    for year in years:
        block = {}
        for cat in categories:
            chosen, rejected = _combine(rows, year, cat, True), _combine(rows, year, cat, False)
            if chosen[0] + rejected[0] <= 0:
                continue
            block[cat] = {
                "selected": _summary(chosen),
                "rejected": _summary(rejected),
                "selected_fraction_of_fills": chosen[0] / (chosen[0]+rejected[0]),
                "within_event_one_hour": _event_matched(rows, year, cat, "markout"),
                "within_event_standalone_settlement": _event_matched(rows, year, cat, "settlement"),
            }
        result[str(year)] = block
    return result


def run_validation(data_dir: str | Path, output_dir: str | Path) -> dict:
    """Use existing local features and the frozen model; no paid API or orders."""
    import duckdb

    data, output = Path(data_dir), Path(output_dir)
    existing = output / "report.json"
    if not existing.is_file():
        raise FileNotFoundError("First run 'python -m marketlens.winning_trader study' to freeze the model")
    report = json.loads(existing.read_text(encoding="utf-8"))
    if report.get("source_revision") != REVISION:
        raise ValueError("historical dataset revision differs from the frozen report")
    score_sql, threshold = _score_expression(report["model"])
    files = _feature_files(data, output)  # verifies every source SHA-256 and feature file
    db = duckdb.connect()
    db.execute("SET TimeZone='UTC'")
    db.execute("SET threads=3")
    db.execute("SET memory_limit='4GB'")
    db.execute(f"SET temp_directory={_literal(output / '_duckdb_tmp_validate')}")
    rows: dict[tuple, list[float]] = defaultdict(_empty)
    try:
        # These historical close times are diagnostic strata only. Do NOT
        # present them to the model or imply the current metadata is a vintage.
        db.execute(f"""CREATE TEMP TABLE market_closes AS
            SELECT CAST(market_id AS VARCHAR) AS mid,
                   max(try_cast(close_time AS TIMESTAMPTZ)) AS close_at
            FROM read_parquet({_literal(data / 'markets.parquet')})
            GROUP BY 1""")
        for year in (2025, 2026):
            for i, feature in enumerate(files[year], 1):
                query = f"""WITH scored AS (
                    SELECT
                        coalesce(cast(f.event_id AS VARCHAR),
                                 cast(f.market_id AS VARCHAR)) AS event_key,
                        coalesce(cast(f.category AS VARCHAR),'unknown') AS category,
                        cast(f.prediction_id AS VARCHAR) AS token_key,
                        cast(f.maker_sign AS INTEGER) AS maker_sign,
                        CASE WHEN f.price<0.10 THEN '00-10c'
                             WHEN f.price<0.50 THEN '10-50c'
                             WHEN f.price<0.90 THEN '50-90c'
                             ELSE '90-100c' END AS price_band,
                        CASE WHEN m.close_at IS NULL THEN 'unknown'
                             WHEN epoch(m.close_at)-epoch(f.timestamp)<0 THEN 'postclose'
                             WHEN epoch(m.close_at)-epoch(f.timestamp)<3600 THEN '<1h'
                             WHEN epoch(m.close_at)-epoch(f.timestamp)<86400 THEN '1h-1d'
                             WHEN epoch(m.close_at)-epoch(f.timestamp)<604800 THEN '1d-7d'
                             ELSE '>=7d' END AS expiry_band,
                        ({score_sql}) >= {threshold!r} AS selected,
                        f.markout_1h, f.standalone_settlement_payoff AS payoff,
                        f.quantity
                    FROM read_parquet({_literal(feature)},hive_partitioning=false) f
                    LEFT JOIN market_closes m ON CAST(f.market_id AS VARCHAR)=m.mid
                )
                SELECT event_key,category,token_key,maker_sign,price_band,expiry_band,selected,
                    count(*) AS fills,
                    count(markout_1h) AS marked,
                    coalesce(sum(markout_1h),0) AS markout_sum,
                    count(payoff) AS settled,
                    coalesce(sum(payoff),0) AS payoff_sum,
                    coalesce(sum(CASE WHEN payoff IS NOT NULL THEN quantity ELSE 0 END),0) AS settled_shares,
                    coalesce(sum(CASE WHEN payoff IS NOT NULL THEN payoff*quantity ELSE 0 END),0) AS share_weighted_payoff
                FROM scored
                GROUP BY 1,2,3,4,5,6,7"""
                for event, cat, token, sign, band, tenor, chosen, *stats in db.execute(query).fetchall():
                    key = (year, cat, event or "unknown", str(token), int(sign), band, tenor, bool(chosen))
                    for index, value in enumerate(stats):
                        rows[key][index] += float(value or 0)
                if i % 10 == 0 or i == len(files[year]):
                    print(f"validation: {year} {i}/{len(files[year])} days", flush=True)
    finally:
        db.close()
    findings = {
        "source_revision": REVISION,
        "frozen_training_period": report["model"]["training_period"],
        "holdout_years": [2025, 2026],
        "data_scope": "hash-selected calendar days; 2026 adds one-in-eight fill subsample",
        "post_fill_selection_only": True,
        "gross_payoff_definition": "maker_sign * (YES_outcome - executed_YES_price); excludes inventory, fees and order placement",
        "markout_missingness": "No 1h label unless a same-token trade was observed 60–70m later on sampled day",
        "market_close_strata": "Retrospective current market close time used only for matching, never as a model input",
        "execution_validated": False,
        "reproducibility": "frozen coefficients from existing report.json; source checksums validated",
        "results": summarize(rows),
        "verdict": "POST-FILL DIAGNOSTIC ONLY; not a strategy P&L or proof a new quote would fill",
    }
    dest = output / "validation-report.json"
    dest.write_text(json.dumps(findings, indent=2, allow_nan=False)+"\n", encoding="utf-8")
    return {"report": str(dest), "results": findings["results"], "execution_validated": False}
