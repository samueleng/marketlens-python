"""Chronological, fill-level research; no claim of executable strategy returns."""
from __future__ import annotations

import json
import math
from collections import defaultdict
from pathlib import Path

from .dataset import REVISION
from .features import _literal, planned_trade_paths, verify_derived_cache


FEATURES = (
    "price", "maker_sign", "ln(1+prior_count_5m)",
    "prior_taker_flow_5m/(1+prior_volume_5m)",
    "ln(1+prior_count_1h)", "prior_price_volatility_1h",
)


def _feature_files(data: Path, output: Path) -> dict[int, list[Path]]:
    paths = planned_trade_paths(data)
    verify_derived_cache(data, output, paths=paths)
    by_year: dict[int, list[Path]] = defaultdict(list)
    for relative in paths:
        file = output / "fills" / relative
        if "year=2026" in relative:
            file = file.with_name("data-eighth.parquet")
        if not file.is_file():
            raise ValueError(f"missing feature file: {file}")
        by_year[int(Path(relative).parts[1].split("=")[1])].append(file)
    if set(by_year) != {2023, 2024, 2025, 2026}:
        raise ValueError("chronological study requires the 2023-2026 sample")
    return dict(by_year)


def _read_files(files: list[Path]) -> str:
    return "read_parquet([" + ",".join(_literal(p) for p in files) + "], hive_partitioning=false)"


def _wallet_panel(db, files: dict[int, list[Path]], data: Path) -> dict:
    training = _read_files(files[2023] + files[2024])
    db.execute(f"""CREATE TEMP TABLE wallets AS
        WITH roles AS (
          SELECT maker_address AS user_address, price*quantity AS maker_usd,
                 0.0 AS taker_usd, 1 AS maker_fills, 0 AS taker_fills FROM {training}
          UNION ALL
          SELECT taker_address, 0.0, price*quantity, 0, 1 FROM {training}
        ), totals AS (
          SELECT user_address, sum(maker_usd) maker_usd, sum(taker_usd) taker_usd,
                 sum(maker_fills) maker_fills, sum(taker_fills) taker_fills
          FROM roles GROUP BY 1
        )
        SELECT *, maker_usd/(maker_usd+taker_usd) AS maker_share,
          CASE WHEN maker_usd/(maker_usd+taker_usd)>=0.75 THEN 'maker-heavy'
               WHEN maker_usd/(maker_usd+taker_usd)<=0.25 THEN 'taker-heavy'
               ELSE 'mixed' END AS role
        FROM totals WHERE maker_fills+taker_fills>=20 AND maker_usd+taker_usd>=100""")
    panel = _literal(data / "pnl_change_monthly.parquet")
    db.execute(f"""CREATE TEMP TABLE sampled_hhi AS
        WITH pairs AS (
          SELECT maker_address AS user_address,taker_address AS counterparty,
                 sum(price*quantity) AS volume FROM {training} GROUP BY 1,2
          UNION ALL
          SELECT taker_address,maker_address,sum(price*quantity)
            FROM {training} GROUP BY 1,2
        ), combined AS (
          SELECT user_address,counterparty,sum(volume) AS volume
          FROM pairs GROUP BY 1,2
        ), totals AS (
          SELECT user_address,sum(volume) AS total FROM combined GROUP BY 1
        ) SELECT c.user_address,sum((c.volume/t.total)*(c.volume/t.total)) AS hhi
          FROM combined c JOIN totals t USING(user_address) GROUP BY 1""")
    db.execute(f"""CREATE TEMP TABLE prior_wallets AS
        SELECT w.*,h.hhi AS sampled_prior_counterparty_hhi,
          coalesce(sum(p.pnl_change) FILTER(
            WHERE p.month>=TIMESTAMPTZ '2023-02-01 00:00:00+00'
              AND p.month<TIMESTAMPTZ '2025-01-01 00:00:00+00'),0) AS prior_pnl
        FROM wallets w JOIN sampled_hhi h USING(user_address)
        LEFT JOIN read_parquet({panel}) p USING(user_address)
        GROUP BY ALL""")
    # The source's monthly labels are first-of-month and include the preceding
    # day. Omit January labels at both split boundaries.
    rows = db.execute(f"""WITH future AS (
      SELECT w.user_address, w.role,
        CASE WHEN w.prior_pnl>0.01 THEN 'prior-profit'
             WHEN w.prior_pnl< -0.01 THEN 'prior-loss'
             ELSE 'prior-flat' END AS prior_profitability,
        CASE WHEN w.maker_fills+w.taker_fills>=100
                   AND w.sampled_prior_counterparty_hhi>=0.5
             THEN 'high-sampled-HHI' ELSE 'other' END AS sample_concentration,
        sum(CASE WHEN p.month>=TIMESTAMPTZ '2025-02-01 00:00:00+00'
                  AND p.month<TIMESTAMPTZ '2026-01-01 00:00:00+00'
                 THEN p.pnl_change ELSE 0 END) AS pnl_2025_interior,
        sum(CASE WHEN p.month>=TIMESTAMPTZ '2026-02-01 00:00:00+00'
                  AND p.month<TIMESTAMPTZ '2026-05-01 00:00:00+00'
                 THEN p.pnl_change ELSE 0 END) AS pnl_2026_q1_interior
      FROM prior_wallets w LEFT JOIN read_parquet({panel}) p USING(user_address)
      GROUP BY 1,2,3,4
    ) SELECT role,coalesce(prior_profitability,'all') AS prior_profitability,
        coalesce(sample_concentration,'all') AS sample_concentration,
        count(*) wallets,
        avg(pnl_2025_interior),median(pnl_2025_interior),stddev_samp(pnl_2025_interior),
        avg(CAST(pnl_2025_interior>0 AS INTEGER)),
        avg(CAST(abs(pnl_2025_interior)>0.01 AS INTEGER)),sum(pnl_2025_interior),
        avg(pnl_2026_q1_interior),median(pnl_2026_q1_interior),stddev_samp(pnl_2026_q1_interior),
        avg(CAST(pnl_2026_q1_interior>0 AS INTEGER)),
        avg(CAST(abs(pnl_2026_q1_interior)>0.01 AS INTEGER)),sum(pnl_2026_q1_interior)
      FROM future GROUP BY GROUPING SETS
        ((role,prior_profitability),(role),(role,sample_concentration))
      ORDER BY role,prior_profitability,sample_concentration""").fetchall()
    pnl_rows = []
    for r in rows:
        pnl_rows.append(dict(zip(("role", "prior_profitability", "sample_concentration",
            "wallets", "mean_2025_usd",
            "median_2025_usd", "sd_2025_usd", "profitable_2025_share",
            "nonzero_2025_pnl_share", "total_2025_usd",
            "mean_2026_q1_usd", "median_2026_q1_usd", "sd_2026_q1_usd",
            "profitable_2026_q1_share", "nonzero_2026_q1_pnl_share",
            "total_2026_q1_usd"), r)))
        row = pnl_rows[-1]
        for label in ("2025", "2026_q1"):
            se = row[f"sd_{label}_usd"] / math.sqrt(row["wallets"]) if row[f"sd_{label}_usd"] is not None else None
            row[f"mean_{label}_95pct_normal_ci_usd"] = (
                [row[f"mean_{label}_usd"] - 1.96*se, row[f"mean_{label}_usd"] + 1.96*se]
                if se is not None else None)
    summary = _literal(data / "user_pnl_summary.parquet")
    reconciliation = db.execute(f"""WITH monthly AS
        (SELECT user_address,sum(pnl_change) AS pnl FROM read_parquet({panel}) GROUP BY 1)
        SELECT count(*),sum(abs(m.pnl-s.pnl_total)),
               sum(CAST(abs(m.pnl-s.pnl_total)>0.01 AS INTEGER)),
               max(abs(m.pnl-s.pnl_total))
        FROM monthly m JOIN read_parquet({summary}) s USING(user_address)""").fetchone()
    return {"selection": "2023-24 sampled fills; >=20 fills, >=$100 notional; maker volume share >=75% or <=25%",
            "prior_profitability": "2023-24 whole-wallet monthly PnL, Feb 2023-Dec 2024 labels; profit >$0.01, loss <-$0.01",
            "wash_sensitivity": "prior sampled counterpart HHI >=0.5 with >=100 sampled fills; not the authors' full-history wash flag",
            "pnl_kind": "authors' whole-wallet mark-to-market monthly delta; not maker-only realized profit",
            "2025_month_labels": "Feb-Dec 2025 (January boundary omitted)",
            "2026_q1_month_labels": "Feb-Apr 2026 (January boundary omitted; April contains March data)",
            "groups": pnl_rows,
            "monthly_vs_terminal_reconciliation_all_users": dict(zip(
                ("wallets", "sum_absolute_usd", "wallets_over_1cent", "max_absolute_usd"), reconciliation))}


def _score_sql(model, scaler) -> str:
    terms = [repr(float(model.intercept_))]
    for coefficient, mean, scale, feature in zip(model.coef_, scaler.mean_, scaler.scale_, FEATURES):
        terms.append(f"({float(coefficient)!r})*(({feature})-({float(mean)!r}))/({float(scale)!r})")
    return " + ".join(terms)


def _model(db, files: dict[int, list[Path]]) -> tuple[dict, str, float]:
    import numpy as np
    import sklearn
    from sklearn.linear_model import Ridge
    from sklearn.preprocessing import StandardScaler

    training = _read_files(files[2023] + files[2024])
    expressions = ",".join(f"{e} AS f{i}" for i, e in enumerate(FEATURES))
    sample = db.execute(f"""SELECT {expressions},markout_1h AS target
        FROM {training}
        WHERE markout_1h IS NOT NULL
          AND hash(trade_id,timestamp,maker_address) % 50 = 0""").fetchdf()
    if len(sample) < 1000:
        raise ValueError("insufficient chronologically eligible training fills")
    x = sample[[f"f{i}" for i in range(len(FEATURES))]].to_numpy(dtype=float)
    y = sample.target.to_numpy(dtype=float)
    finite = np.isfinite(x).all(axis=1) & np.isfinite(y)
    x, y = x[finite], y[finite]
    scaler = StandardScaler().fit(x)
    model = Ridge(alpha=100.0).fit(scaler.transform(x), y)
    threshold = float(np.quantile(model.predict(scaler.transform(x)), 0.75))
    report = {"type": "standardized ridge regression", "alpha": 100.0,
              "numpy_version": np.__version__, "sklearn_version": sklearn.__version__,
              "training_period": "2023-2024", "training_rows": len(y),
              "sampling": "DuckDB hash(trade_id,timestamp,maker_address) % 50 = 0",
              "features": list(FEATURES), "target": "maker 1h markout per share",
              "selected": "model score at or above training score 75th percentile",
              "threshold": threshold, "intercept": float(model.intercept_),
              "coefficients": [float(v) for v in model.coef_],
              "feature_means": [float(v) for v in scaler.mean_],
              "feature_scales": [float(v) for v in scaler.scale_]}
    return report, _score_sql(model, scaler), threshold


FIELDS = ("fills", "valid_1h", "sum_1h", "positive_1h", "valid_5m", "sum_5m",
          "valid_settlement", "sum_settlement", "valid_delay_5s", "sum_delay_5s",
          "valid_delay_30s", "sum_delay_30s", "quantity_ge_10", "quantity_ge_100",
          "notional_ge_100", "notional_ge_1000")


def _aggregate_fills(db, files: dict[int, list[Path]], score_sql: str,
                     threshold: float) -> dict:
    totals = defaultdict(lambda: [0.0] * len(FIELDS))
    # Per-event pairs: 1h, settlement, 5m (eligible count and signed sum).
    events = defaultdict(lambda: [0.0] * 6)
    for year in (2023, 2024, 2025, 2026):
        for index, file in enumerate(files[year], 1):
            source = _read_files([file])
            # A single pass provides all fills and the frozen-rule subset.
            rows = db.execute(f"""WITH scored AS (
              SELECT coalesce(event_id,cast(market_id AS VARCHAR)) AS event_key,
                category, price, quantity, maker_sign,
                CASE WHEN price<0.1 THEN '00-10c'
                     WHEN price<0.5 THEN '10-50c'
                     WHEN price<0.9 THEN '50-90c'
                     ELSE '90-100c' END AS price_band,
                markout_1h,markout_5m,
                standalone_settlement_payoff,move_after_5s,move_after_30s,
                ({score_sql}) >= {threshold!r} AS chosen
              FROM {source}
            ), roles AS (
              SELECT *, 'all' AS cohort FROM scored
              UNION ALL SELECT *, 'selected' FROM scored WHERE chosen
            ) SELECT event_key,category,price_band,maker_sign,cohort,
              count(*),count(markout_1h),sum(markout_1h),
              count(*) FILTER(WHERE markout_1h>0),
              count(markout_5m),sum(markout_5m),
              count(standalone_settlement_payoff),sum(standalone_settlement_payoff),
              count(*) FILTER(WHERE markout_1h IS NOT NULL AND move_after_5s IS NOT NULL),
              sum(markout_1h-move_after_5s) FILTER(WHERE markout_1h IS NOT NULL AND move_after_5s IS NOT NULL),
              count(*) FILTER(WHERE markout_1h IS NOT NULL AND move_after_30s IS NOT NULL),
              sum(markout_1h-move_after_30s) FILTER(WHERE markout_1h IS NOT NULL AND move_after_30s IS NOT NULL),
              count(*) FILTER(WHERE quantity>=10),count(*) FILTER(WHERE quantity>=100),
              count(*) FILTER(WHERE price*quantity>=100),
              count(*) FILTER(WHERE price*quantity>=1000)
              FROM roles GROUP BY 1,2,3,4,5""").fetchall()
            for event, category, price_band, maker_sign, cohort, *numbers in rows:
                numbers = [float(n or 0) for n in numbers]
                for key in ((year, cohort, "total"),
                            (year, cohort, f"category:{category or 'unknown'}"),
                            (year, cohort, f"price:{price_band}"),
                            (year, cohort, "side:buy" if maker_sign == 1 else "side:sell")):
                    aggregate = totals[key]
                    for j, value in enumerate(numbers):
                        aggregate[j] += value
                group = events[(year, cohort, event or "unknown")]
                group[0] += numbers[1]
                group[1] += numbers[2]
                group[2] += numbers[6]
                group[3] += numbers[7]
                group[4] += numbers[4]
                group[5] += numbers[5]
            if index % 10 == 0 or index == len(files[year]):
                print(f"study aggregates: {year} {index}/{len(files[year])} days", flush=True)
    def finish(year, cohort, group, nums):
        d = dict(zip(FIELDS, nums))
        def avg(sum_key, n_key):
            return d[sum_key] / d[n_key] if d[n_key] else None
        n, mean = d["valid_1h"], avg("sum_1h", "valid_1h")
        clusters = [(v[0], v[1]) for (cy, cc, _), v in events.items()
                    if cy == year and cc == cohort and v[0]]
        if group == "total" and mean is not None and len(clusters) > 1:
            g = len(clusters)
            se = math.sqrt(g / (g-1) * sum((cs-mean*cn)**2 for cn, cs in clusters)) / n
            ci = [mean-1.96*se, mean+1.96*se]
        else:
            ci = None
        return {"year": year, "cohort": cohort, "group": group,
                "fills": int(d["fills"]), "valid_1h": int(n),
                "mean_1h_per_share": mean, "event_cluster_95pct_ci": ci,
                "positive_1h_share": avg("positive_1h", "valid_1h"),
                "mean_5m_per_share": avg("sum_5m", "valid_5m"),
                "mean_standalone_settlement_per_share": avg("sum_settlement", "valid_settlement"),
                "mean_1h_if_one_cent_worse": mean-0.01 if mean is not None else None,
                "mean_1h_if_three_cents_worse": mean-0.03 if mean is not None else None,
                "mean_1h_from_5s_later_trade_price": avg("sum_delay_5s", "valid_delay_5s"),
                "mean_1h_from_30s_later_trade_price": avg("sum_delay_30s", "valid_delay_30s"),
                "fraction_quantity_ge_10": avg("quantity_ge_10", "fills"),
                "fraction_quantity_ge_100": avg("quantity_ge_100", "fills"),
                "fraction_trade_notional_ge_100_usd": avg("notional_ge_100", "fills"),
                "fraction_trade_notional_ge_1000_usd": avg("notional_ge_1000", "fills"),
                "event_clusters": len(clusters) if group == "total" else None}
    finished = [finish(*key, value) for key, value in sorted(totals.items())]
    contrasts = []
    settlement_contrasts = []
    five_minute_contrasts = []
    def event_contrast(year: int, count_index: int, sum_index: int,
                       event_count_index: int, event_sum_index: int) -> dict | None:
        base_values = totals.get((year, "all", "total"))
        selected_values = totals.get((year, "selected", "total"))
        if not base_values or not selected_values:
            return None
        bn = base_values[count_index]
        sn = selected_values[count_index]
        if not bn or not sn:
            return None
        bm = base_values[sum_index] / bn
        sm = selected_values[sum_index] / sn
        event_keys = {event for (y, _, event), values in events.items()
                      if y == year and values[event_count_index]}
        influences = []
        for event in event_keys:
            bv = events.get((year, "all", event), [0.0] * 6)
            sv = events.get((year, "selected", event), [0.0] * 6)
            influences.append((sv[event_sum_index] - sm*sv[event_count_index])/sn -
                              (bv[event_sum_index] - bm*bv[event_count_index])/bn)
        g = len(influences)
        se = math.sqrt(g/(g-1)*sum(v*v for v in influences)) if g > 1 else None
        delta = sm-bm
        return {"year": year, "selected_minus_all_per_share": delta,
                "event_cluster_95pct_ci": [delta-1.96*se, delta+1.96*se]
                if se is not None else None, "event_clusters": g,
                "selected_valid": int(sn), "all_valid": int(bn)}
    for year in (2023, 2024, 2025, 2026):
        one_hour = event_contrast(year, 1, 2, 0, 1)
        five_minutes = event_contrast(year, 4, 5, 4, 5)
        settlement = event_contrast(year, 6, 7, 2, 3)
        if one_hour:
            contrasts.append(one_hour)
        if five_minutes:
            five_minute_contrasts.append(five_minutes)
        if settlement:
            settlement_contrasts.append(settlement)
    return {"rows": finished, "predictive_contrasts": contrasts,
            "five_minute_contrasts": five_minute_contrasts,
            "standalone_settlement_contrasts": settlement_contrasts,
            "markout_unit": "USDC per YES-share equivalent (multiply by 100 for cents)",
            "delays": "conditioned on a later observed trade; a hypothetical price, not an obtainable fill",
            "capacity": "observed fill-size thresholds, not queue or available quote size",
            "cluster_ci": "normal approximation, clustered by event; descriptive, no multiple-testing correction"}


def _finance_examples(db, data: Path) -> list[dict]:
    market = _literal(data / "markets.parquet")
    rows = db.execute(f"""SELECT market_id,question,category_original,close_time
        FROM read_parquet({market}) WHERE lower(category)='finance'
        ORDER BY hash(market_id) LIMIT 12""").fetchall()
    return [dict(zip(("market_id", "question", "category_original", "close_time"),
                     (str(r[0]), r[1], r[2], str(r[3])))) for r in rows]


def _same_side_markouts(db, files: dict[int, list[Path]], data: Path,
                        output: Path, score_sql: str, threshold: float) -> list[dict]:
    """Use a later trade with the same taker direction to reduce spread bounce."""
    groups = defaultdict(lambda: [0, 0, 0.0])
    for year in (2023, 2024, 2025, 2026):
        for index, feature in enumerate(files[year], 1):
            relative = feature.relative_to(output / "fills").with_name("data.parquet")
            source = data / relative
            shards = 8 if source.stat().st_size >= 120_000_000 else 1
            for shard in range(shards):
                part = (f" AND hash(prediction_id) % {shards} = {shard}"
                        if shards > 1 else "")
                rows = db.execute(f"""WITH b AS (
                  SELECT coalesce(event_id,cast(market_id AS VARCHAR)) AS event_key,
                    prediction_id,taker_bought,timestamp,price,maker_sign,
                    ({score_sql}) >= {threshold!r} AS chosen
                  FROM read_parquet({_literal(feature)},hive_partitioning=false)
                  WHERE true {part}
                ), f AS (
                  SELECT prediction_id,taker_bought,timestamp,price
                  FROM read_parquet({_literal(source)},hive_partitioning=false)
                  WHERE price>0 AND price<1 AND quantity>0
                    AND prediction_id IS NOT NULL AND timestamp IS NOT NULL {part}
                ), matched AS (
                  SELECT b.event_key,b.chosen,
                    CASE WHEN f.timestamp<=b.timestamp+INTERVAL '70 minutes'
                         THEN b.maker_sign*(f.price-b.price) END AS same_side_1h
                  FROM b ASOF LEFT JOIN f
                    ON b.prediction_id=f.prediction_id
                   AND b.taker_bought=f.taker_bought
                   AND b.timestamp+INTERVAL '1 hour'<=f.timestamp
                ), roles AS (
                  SELECT event_key,'all' AS cohort,same_side_1h FROM matched
                  UNION ALL
                  SELECT event_key,'selected',same_side_1h FROM matched WHERE chosen
                ) SELECT event_key,cohort,count(*),count(same_side_1h),sum(same_side_1h)
                  FROM roles GROUP BY 1,2""").fetchall()
                for event, cohort, fills, valid, total in rows:
                    agg = groups[(year, cohort, event or "unknown")]
                    agg[0] += fills
                    agg[1] += valid
                    agg[2] += total or 0.0
            if index % 10 == 0 or index == len(files[year]):
                print(f"same-side check: {year} {index}/{len(files[year])} days", flush=True)
    result = []
    for year in (2023, 2024, 2025, 2026):
        per = {}
        for cohort in ("all", "selected"):
            sample = [(n, v, s) for (y, c, _), (n, v, s) in groups.items()
                      if y == year and c == cohort]
            fills = sum(n for n, _, _ in sample)
            valid = sum(v for _, v, _ in sample)
            mean = sum(s for _, _, s in sample)/valid if valid else None
            per[cohort] = {"fills": fills, "valid_1h": valid,
                           "mean_1h_per_share": mean}
        if per["all"]["mean_1h_per_share"] is None or per["selected"]["mean_1h_per_share"] is None:
            continue
        base, selected = per["all"], per["selected"]
        influence = []
        keys = {event for (y, _, event), (_, n, _) in groups.items() if y == year and n}
        for event in keys:
            _, bn, bs = groups.get((year, "all", event), (0, 0, 0))
            _, sn, ss = groups.get((year, "selected", event), (0, 0, 0))
            influence.append((ss-selected["mean_1h_per_share"]*sn)/selected["valid_1h"] -
                             (bs-base["mean_1h_per_share"]*bn)/base["valid_1h"])
        delta = selected["mean_1h_per_share"]-base["mean_1h_per_share"]
        g = len(influence)
        se = math.sqrt(g/(g-1)*sum(x*x for x in influence)) if g > 1 else None
        result.append({"year": year, "all": base, "selected": selected,
                       "selected_minus_all_per_share": delta,
                       "event_cluster_95pct_ci": [delta-1.96*se, delta+1.96*se]
                       if se is not None else None, "event_clusters": g})
    return result


def _terminal_profit_concentration(db, data: Path) -> dict:
    """Retrospective full-sample cross-check; never used to choose wallets."""
    summary = _literal(data / "user_pnl_summary.parquet")
    row = db.execute(f"""WITH ranked AS (
      SELECT pnl_total,
        row_number() OVER (ORDER BY pnl_total DESC) AS profit_rank,
        count(*) OVER () AS profitable_wallets
      FROM read_parquet({summary}) WHERE pnl_total>0
    ) SELECT max(profitable_wallets),sum(pnl_total),
        sum(pnl_total) FILTER (WHERE profit_rank<=ceil(profitable_wallets*0.01)),
        sum(pnl_total) FILTER (WHERE profit_rank<=ceil(profitable_wallets*0.01))
           /sum(pnl_total)
      FROM ranked""").fetchone()
    return dict(zip(("profitable_wallets", "total_positive_pnl_usd",
                     "top_1pct_positive_pnl_usd", "top_1pct_share"), row)) | {
        "scope": "all 2022-26 terminal wallets; descriptive only, not ex-ante selection"}


def run(data: str | Path, output: str | Path) -> dict:
    import duckdb

    data, output = Path(data), Path(output)
    files = _feature_files(data, output)
    db = duckdb.connect()
    db.execute("SET TimeZone='UTC'")
    db.execute("SET threads=3")
    db.execute("SET memory_limit='4GB'")
    db.execute(f"SET temp_directory={_literal(output / '_duckdb_tmp_study')}")
    try:
        wallet = _wallet_panel(db, files, data)
        print("study: completed wallet panel", flush=True)
        model, score_sql, threshold = _model(db, files)
        print("study: fitted frozen 2023-24 fill rule", flush=True)
        fills = _aggregate_fills(db, files, score_sql, threshold)
        same_side = _same_side_markouts(db, files, data, output, score_sql, threshold)
        report = {"source_revision": REVISION, "duckdb_version": duckdb.__version__,
                  "sampled_days_by_year": {str(k): len(v) for k, v in files.items()},
                  "wallet_pnl": wallet, "model": model, "fill_markouts": fills,
                  "same_side_later_trade_markouts": same_side,
                  "terminal_profit_concentration": _terminal_profit_concentration(db, data),
                  "finance_market_examples_for_manual_review": _finance_examples(db, data),
                  "finance_to_sgx_transfer": "blocked: dataset market metadata lacks contemporaneous settlement rule text",
                  "evidence_levels": {
                    "observed": "real maker fills and corrected reconstructed whole-wallet PnL",
                    "predictable": "fixed 2023-24 pre-fill rule tested unchanged on 2025 and 2026 Q1 fills",
                    "new_participant": "not established: no historical order book, queue, cancelled quotes, or guaranteed fills"}}
        output.mkdir(parents=True, exist_ok=True)
        (output / "report.json").write_text(json.dumps(report, indent=2, default=str,
                                                      allow_nan=False)+"\n",
                                             encoding="utf-8")
        return {"report": str(output / "report.json"), "source_revision": REVISION,
                "sampled_days": sum(map(len, files.values()))}
    finally:
        db.close()
