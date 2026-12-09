"""Public independent-signal inventories with explicit point-in-time gates."""
from __future__ import annotations

import hashlib
import io
import json
import re
import sqlite3
from collections import defaultdict
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin

import httpx

FED_PAGE = "https://www.newyorkfed.org/markets/market-intelligence/survey-of-market-expectations"
CPI_PAGE = "https://www.clevelandfed.org/indicators-and-data/inflation-nowcasting"
CPI_DATA = "https://www.clevelandfed.org/-/media/files/webcharts/inflationnowcasting/nowcast_month.json?sc_lang=en"


class _Links(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.links: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "a":
            href = dict(attrs).get("href")
            if href:
                self.links.append(href)


def _save_bytes(path: Path, body: bytes, url: str, headers: httpx.Headers) -> dict:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(body)
    return {"url": url, "local_path": str(path), "bytes": len(body),
            "sha256": hashlib.sha256(body).hexdigest(),
            "http_last_modified": headers.get("last-modified"),
            "original_publication_timestamp_verified": False}


def audit_fed(db: sqlite3.Connection, output: str | Path) -> dict:
    """Save actual survey distributions; fail closed on publication and metric."""
    try:
        import openpyxl
    except ImportError as exc:
        raise RuntimeError("Install the free research extra: pip install -e '.[research]'") from exc
    output = Path(output)
    with httpx.Client(timeout=60, follow_redirects=True) as client:
        page = client.get(FED_PAGE)
        page.raise_for_status()
        parser = _Links()
        parser.feed(page.text)
        links = sorted({urljoin(FED_PAGE, href) for href in parser.links
                        if re.search(r"/survey/202[3-6]/[^/]+-data\.xlsx$", href)})
        provenance = []
        distributions = []
        for url in links:
            response = client.get(url)
            response.raise_for_status()
            year = int(re.search(r"/survey/(202[3-6])/", url).group(1))
            path = output / "files" / f"{year}-{url.rsplit('/', 1)[1]}"
            provenance.append(_save_bytes(path, response.content, url, response.headers))
            sheet = openpyxl.load_workbook(io.BytesIO(response.content), read_only=True, data_only=True).active
            iterator = sheet.values
            header = next(iterator)
            groups = defaultdict(list)
            for values in iterator:
                row = dict(zip(header, values))
                panel = "SPD" if year <= 2024 else "Combined"
                if (row.get("panel_type") != panel or row.get("subject") != "fed_funds_target_range"
                        or row.get("question_type") != "probability_distribution"
                        or row.get("aggregation") != "avg" or not row.get("horizon_date")):
                    continue
                key = (url, str(row["survey_release_date"]), str(row["survey_due_date"]),
                       str(row["horizon_date"]))
                groups[key].append(row)
            for (source, question_date, due_date, horizon), rows in groups.items():
                total = sum(float(r["aggregation_value"] or 0) for r in rows)
                distributions.append({"source_url": source, "panel": "SPD" if year <= 2024 else "Combined",
                    "question_published_date": question_date, "survey_due_date": due_date,
                    "result_publication_timestamp_verified": False,
                    "horizon_date": horizon, "question_uses_target_range_midpoint":
                        "midpoint" in str(rows[0]["question_text"]).lower(),
                    "bucket_count": len(rows), "probability_sum": round(total, 8),
                    "buckets": [{"range": r["bucket_range"], "low": r["bucket_low"],
                                 "high": r["bucket_high"], "probability": r["aggregation_value"]}
                                for r in rows]})
    fed_events = defaultdict(list)
    for row in db.execute("SELECT event_ticker,close_time FROM markets WHERE series_ticker='KXFED' AND result IN ('yes','no')"):
        fed_events[row["close_time"][:10]].append(row["event_ticker"])
    matched = [d for d in distributions if d["horizon_date"] in fed_events
               and d["question_published_date"] <= d["horizon_date"]]
    first_event_by_file = {source: min(d["horizon_date"] for d in matched if d["source_url"] == source)
                           for source in {d["source_url"] for d in matched}}
    prior_survey = [d for d in matched if d["horizon_date"] > first_event_by_file[d["source_url"]]]
    result = {"source_page": FED_PAGE, "files": provenance,
              "files_downloaded": len(provenance), "distributions": distributions,
              "distribution_count": len(distributions),
              "kalshi_fed_event_dates": len(fed_events),
              "kalshi_horizon_distributions": len(matched),
              "earlier_survey_future_horizon_candidates": len(prior_survey),
              "point_in_time_eligible_distribution_count": 0,
              "reason": "The xlsx survey_release_date is the QUESTION date. New York Fed publishes RESULTS after the surveyed meeting's minutes, about three weeks later. Exact result publication timestamps were not verified for prior-survey future horizons; the survey asks for the target-range MIDPOINT, whereas Kalshi settles the upper bound. No trade or Brier score is attributed to these files.",
              "decision": "DATA BLOCKED"}
    output.mkdir(parents=True, exist_ok=True)
    (output / "report.json").write_text(json.dumps(result, indent=2, default=str)+"\n", encoding="utf-8")
    return result


def audit_cpi(output: str | Path) -> dict:
    output = Path(output)
    with httpx.Client(timeout=90, follow_redirects=True) as client:
        page = client.get(CPI_PAGE)
        page.raise_for_status()
        response = client.get(CPI_DATA)
        response.raise_for_status()
    provenance = _save_bytes(output / "nowcast_month.json", response.content,
                             str(response.url), response.headers)
    data = response.json()
    result = {"source_page": CPI_PAGE, "chart_provenance": provenance,
              "top_level_type": type(data).__name__,
              "top_level_items": len(data) if isinstance(data, (list, dict)) else None,
              "original_daily_publication_vintages_verified": False,
              "point_in_time_eligible_forecasts": 0,
              "reason": "Current historical chart JSON is a later snapshot. The Cleveland Fed says a long real-time history is unavailable; original publication timestamps and revisions for each forecast were not verified. No threshold probabilities or trades are manufactured.",
              "decision": "DATA BLOCKED"}
    (output / "report.json").write_text(json.dumps(result, indent=2)+"\n", encoding="utf-8")
    return result


def audit_oil(db: sqlite3.Connection, output: str | Path) -> dict:
    counts = []
    for name in ("KXWTI", "KXWTIW"):
        for year in range(2023, 2027):
            rows = db.execute("SELECT volume_fp,raw_json FROM markets WHERE series_ticker=? AND substr(settlement_ts,1,4)=? AND result IN ('yes','no')", (name, str(year))).fetchall()
            counts.append({"series": name, "year": year, "settled_contracts": len(rows),
                           "positive_final_volume_contracts": sum(float(r["volume_fp"] or 0)>0 for r in rows),
                           "current_rules_with_delivery_month": sum(bool(re.search(r"\b(?:January|February|March|April|May|June|July|August|September|October|November|December) 20\d\d contract\b", json.loads(r["raw_json"]).get("rules_primary") or "")) for r in rows)})
    result = {"series_years": counts,
              "historical_ICE_delivery_month_curves_verified": False,
              "historical_settlement_rule_versions_verified": False,
              "point_in_time_probabilities": 0,
              "reason": "The contract references an ICE front-month WTI settlement and rollover, not EIA spot. Free historical ICE delivery-month futures curves and contract-specific historical rule versions were not verified. Structural quote screens remain separate.",
              "decision": "DATA BLOCKED"}
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    (output / "report.json").write_text(json.dumps(result, indent=2)+"\n", encoding="utf-8")
    return result
