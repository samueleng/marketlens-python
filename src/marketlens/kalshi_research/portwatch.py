"""Official IMF PortWatch Malacca data and retrospective count forecast audit."""
from __future__ import annotations

import datetime as dt
import json
import math
import random
import sqlite3
import statistics
import time

import httpx

from .api import APIError, Response, utc_now
from .store import record_error, record_response

URL = "https://services9.arcgis.com/weJ1QsnbMYJlCHdG/arcgis/rest/services/Daily_Chokepoints_Data/FeatureServer/0/query"
PORTID = "chokepoint5"  # Verified from official response: Malacca Strait.


def _request(client: httpx.Client, params: dict) -> Response:
    for attempt in range(5):
        try:
            response = client.get(URL, params=params)
        except httpx.RequestError as exc:
            if attempt == 4:
                raise APIError(URL, None, str(exc)) from exc
            time.sleep(.5*2**attempt)
            continue
        if response.status_code in (429, 500, 502, 503, 504) and attempt < 4:
            time.sleep(.5*2**attempt)
            continue
        if response.status_code != 200:
            raise APIError(str(response.url), response.status_code, response.text)
        body = response.json()
        if "error" in body:
            raise APIError(str(response.url), 200, json.dumps(body["error"]))
        return Response(str(response.url), body, utc_now(), 200)
    raise AssertionError("unreachable")


def collect_malacca(db: sqlite3.Connection, *, start: str = "2019-01-01",
                    end: str = "2025-12-31") -> dict:
    where = f"portid='{PORTID}' AND date >= '{start}' AND date <= '{end}'"
    with httpx.Client(timeout=45) as client:
        try:
            count_response = _request(client, {"where": where, "returnCountOnly": "true", "f": "json"})
            count = int(count_response.body["count"])
            with db:
                record_response(db, count_response)
            offset = 0
            while offset < count:
                response = _request(client, {"where": where, "outFields": "*", "returnGeometry": "false",
                                             "orderByFields": "date ASC", "resultOffset": offset,
                                             "resultRecordCount": 1000, "f": "json"})
                features = response.body.get("features")
                if not isinstance(features, list) or not features:
                    raise ValueError(f"PortWatch empty page before expected count at offset {offset}")
                with db:
                    rid = record_response(db, response)
                    for feature in features:
                        x = feature["attributes"]
                        db.execute("""INSERT INTO portwatch_daily(portid,observed_date,n_total,
                            n_container,n_dry_bulk,n_general_cargo,n_roro,n_tanker,
                            publication_at,revision_verified,raw_json,response_id)
                            VALUES(?,?,?,?,?,?,?,?,NULL,0,?,?)
                            ON CONFLICT(portid,observed_date) DO UPDATE SET n_total=excluded.n_total,
                            n_container=excluded.n_container,n_dry_bulk=excluded.n_dry_bulk,
                            n_general_cargo=excluded.n_general_cargo,n_roro=excluded.n_roro,
                            n_tanker=excluded.n_tanker,raw_json=excluded.raw_json,response_id=excluded.response_id""",
                            (PORTID, x["date"], x["n_total"], x.get("n_container"),
                             x.get("n_dry_bulk"), x.get("n_general_cargo"), x.get("n_roro"),
                             x.get("n_tanker"), json.dumps(x), rid))
                offset += len(features)
            actual = db.execute("SELECT count(*) FROM portwatch_daily WHERE portid=? AND observed_date BETWEEN ? AND ?",
                                (PORTID, start, end)).fetchone()[0]
            if actual != count:
                raise ValueError(f"PortWatch count mismatch: API {count}, stored unique dates {actual}")
            return {"portid": PORTID, "start": start, "end": end, "api_count": count,
                    "stored_unique_dates": actual, "publication_vintages_available": False}
        except (APIError, ValueError) as exc:
            if isinstance(exc, APIError):
                record_error(db, exc.url, exc.status, exc.detail)
            else:
                record_error(db, URL, None, str(exc))
            raise


def poisson_exceed(lam: float, threshold: int) -> float:
    if lam <= 0 or threshold < 0:
        raise ValueError("invalid Poisson inputs")
    # For daily counts near 200, direct exp(-lambda) can underflow at extremes;
    # recurrence from the mode avoids that in the observed PortWatch range.
    mode = int(lam)
    p_mode = math.exp(-lam+mode*math.log(lam)-math.lgamma(mode+1))
    total = p_mode if mode <= threshold else 0.0
    p = p_mode
    for k in range(mode-1, -1, -1):
        p *= (k+1)/lam
        if k <= threshold:
            total += p
    p = p_mode
    for k in range(mode+1, threshold+1):
        p *= lam/k
        total += p
    return min(1.0, max(0.0, 1-total))


def forecast_audit(db: sqlite3.Connection, *, test_year: int = 2025,
                   assumed_publication_lag_days: int = 14) -> dict:
    rows = [(dt.date.fromisoformat(r["observed_date"]), r["n_total"])
            for r in db.execute("SELECT observed_date,n_total FROM portwatch_daily WHERE portid=? ORDER BY observed_date", (PORTID,))]
    train = [v for d, v in rows if d.year < test_year]
    test = [(d, v) for d, v in rows if d.year == test_year]
    if len(train) < 365 or len(test) < 300:
        raise ValueError("insufficient PortWatch training or full-year test coverage")
    threshold = int(statistics.median(train))
    predictions = []
    for day, actual in test:
        available = [v for d, v in rows if d <= day-dt.timedelta(days=assumed_publication_lag_days)]
        recent = [v for d, v in rows if day-dt.timedelta(days=assumed_publication_lag_days+56) < d
                  <= day-dt.timedelta(days=assumed_publication_lag_days)]
        if len(recent) < 40:
            continue
        baseline_mean = statistics.mean(available)
        rolling_mean = statistics.mean(recent)
        persistence_mean = available[-1]
        event = int(actual > threshold)
        baseline_p = poisson_exceed(baseline_mean, threshold)
        rolling_p = poisson_exceed(rolling_mean, threshold)
        persistence_p = poisson_exceed(persistence_mean, threshold)
        predictions.append({"date": day.isoformat(), "actual": actual, "test_event_above": threshold,
                            "event": event, "baseline_count": baseline_mean,
                            "rolling_count": rolling_mean, "persistence_count": persistence_mean,
                            "baseline_probability": baseline_p,
                            "rolling_probability": rolling_p,
                            "persistence_probability": persistence_p})
    if not predictions:
        raise ValueError("no shipping forecasts")
    def summary(prefix: str) -> dict:
        errors = [r[f"{prefix}_count"]-r["actual"] for r in predictions]
        briers = [(r[f"{prefix}_probability"]-r["event"])**2 for r in predictions]
        bins = []
        for low in (0, .2, .4, .6, .8):
            group = [r for r in predictions if low <= r[f"{prefix}_probability"] < low+.2 or
                     (low == .8 and r[f"{prefix}_probability"] == 1)]
            if group:
                bins.append({"forecast_bin": [low, low+.2], "n": len(group),
                             "mean_probability": statistics.mean(r[f"{prefix}_probability"] for r in group),
                             "observed_frequency": statistics.mean(r["event"] for r in group)})
        return {"mae": statistics.mean(abs(e) for e in errors),
                "rmse": math.sqrt(statistics.mean(e*e for e in errors)),
                "brier": statistics.mean(briers),
                "classification_accuracy_at_0_5": statistics.mean((r[f"{prefix}_probability"] >= .5) == bool(r["event"]) for r in predictions),
                "calibration": bins}
    all_dates = {d for d, _ in test}
    first, last = min(all_dates), max(all_dates)
    missing = [(first+dt.timedelta(days=i)).isoformat() for i in range((last-first).days+1)
               if first+dt.timedelta(days=i) not in all_dates]
    rolling_summary = summary("rolling")
    persistence_summary = summary("persistence")
    by_month = {}
    for row in predictions:
        by_month.setdefault(row["date"][:7], []).append(row)
    monthly_brier_gain = [statistics.mean((r["persistence_probability"]-r["event"])**2
                                          -(r["rolling_probability"]-r["event"])**2 for r in group)
                          for group in by_month.values()]
    rng = random.Random(7)
    boot = sorted(statistics.mean(rng.choices(monthly_brier_gain, k=len(monthly_brier_gain)))
                  for _ in range(2000))
    return {"source": URL, "portid": PORTID, "test_year": test_year,
            "training_observations": len(train), "test_observations": len(test),
            "missing_test_dates": missing, "threshold": threshold,
            "threshold_definition": "median of earlier years; forecast benchmark only, not a listed contract",
            "assumed_publication_lag_days": assumed_publication_lag_days,
            "historical_publication_vintages_verified": False,
            "revisions_verified": False, "market_prices_matched": False,
            "baseline": summary("baseline"), "persistence": persistence_summary,
            "rolling": rolling_summary,
            "rolling_brier_gain_vs_persistence_month_bootstrap_ci95": [boot[50], boot[1950]],
            "independent_month_blocks": len(by_month),
            "predictions": predictions,
            "decision": "DATA BLOCKED",
            "decision_reason": "No historical publication vintages and no matching 2025 Malacca event-market prices; forecast is retrospective only."}
