"""Audit free Hormuz source vintages and an independent AIS proxy, read only."""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import statistics
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import requests

from scripts.nyc_metar_threshold_probe import no_asset_id
from scripts.weather_complete_set_scan import book_cost, fetch_books, yes_asset_id

COMMITS_URL = "https://api.github.com/repos/jasonhjohnson/strait-of-hormuz-data/commits"
RAW_CSV_URL = "https://raw.githubusercontent.com/jasonhjohnson/strait-of-hormuz-data/{sha}/data/transits.csv"
AIS_URL = "https://hormuz.data-tracking.net/api/crossings/daily"
WEEKLY_SLUG = "peak-daily-ship-traffic-through-the-strait-of-hormuz-week-of-december-7"
WEEKLY_URL = "https://gamma-api.polymarket.com/events/slug/" + WEEKLY_SLUG
PRICE_LEDGER = Path("reports/sgx-discovery/hormuz-history-coverage.csv")


def latest_commit_before(commits: list[dict], signal_ts: int) -> dict:
    eligible = [commit for commit in commits
                if datetime.fromisoformat(commit["commit"]["committer"]["date"].replace("Z", "+00:00")).timestamp()
                <= signal_ts]
    if not eligible:
        raise ValueError("No preserved source vintage before signal")
    return max(eligible, key=lambda commit: commit["commit"]["committer"]["date"])


def signal_rows(path: Path = PRICE_LEDGER) -> list[dict]:
    with path.open(newline="", encoding="utf-8") as file:
        rows = list(csv.DictReader(file))
    by_event = {}
    for row in rows:
        if (row["horizon_days"] == "7" and row["event_slug"].startswith("avgpt-")
                and any(month in row["event_slug"] for month in
                        ("july", "august", "september", "october", "november"))):
            by_event[row["event_slug"]] = row
    if len(by_event) != 5:
        raise ValueError("Expected five fixed historical signals")
    return sorted(by_event.values(), key=lambda row: int(row["signal_ts"]))


def correlation_rows(ais: dict[str, int], portwatch: dict[str, int], lag: int) -> dict:
    pairs = [(count, portwatch[shifted]) for day, count in ais.items()
             if (shifted := (date.fromisoformat(day) + timedelta(days=lag)).isoformat()) in portwatch]
    return {"lag_days": lag, "matched_days": len(pairs),
            "pearson_r": round(statistics.correlation([a for a, _ in pairs], [p for _, p in pairs]), 6)
            if len(pairs) >= 3 else None,
            "mean_ais_crossings": round(statistics.mean(a for a, _ in pairs), 6) if pairs else None,
            "mean_portwatch_calls": round(statistics.mean(p for _, p in pairs), 6) if pairs else None}


def analyze(raw: dict) -> dict:
    commits = raw["commits"]
    newest = max(commits, key=lambda commit: commit["commit"]["committer"]["date"])
    latest_csv = raw["csv_by_sha"][newest["sha"]]
    latest_rows = list(csv.DictReader(io.StringIO(latest_csv)))
    portwatch = {row["date"]: int(row["n_total"]) for row in latest_rows}
    ais_by_day: dict[str, dict[str, int]] = {}
    for row in raw["ais_daily"]:
        ais_by_day.setdefault(row["day"], {})[row["direction"]] = int(row["count"])
    ais = {day: values["inbound"] + values["outbound"] for day, values in ais_by_day.items()
           if "inbound" in values and "outbound" in values}
    signals = []
    for row in signal_rows():
        commit = latest_commit_before(commits, int(row["signal_ts"]))
        snapshot_rows = list(csv.DictReader(io.StringIO(raw["csv_by_sha"][commit["sha"]])))
        source_day = snapshot_rows[-1]["date"]
        signals.append({"event_slug": row["event_slug"], "signal_utc": row["signal_utc"],
                        "source_commit": commit["sha"],
                        "source_commit_utc": commit["commit"]["committer"]["date"],
                        "last_source_day": source_day,
                        "source_day_age": (date.fromisoformat(row["signal_utc"][:10]) -
                                           date.fromisoformat(source_day)).days})
    lags = [correlation_rows(ais, portwatch, lag) for lag in range(-3, 4)]
    event = raw["weekly_event"]
    if (event.get("slug") != WEEKLY_SLUG or event.get("closed")
            or "December 7, 2026 to December 13, 2026" not in event.get("description", "")
            or "IMF PortWatch" not in event.get("description", "")):
        raise ValueError("Weekly contract or source rule changed")
    market = next(m for m in event["markets"] if m["groupItemTitle"] == "6+")
    books = {book["asset_id"]: book for book in raw["weekly_books"]}
    yes, no = yes_asset_id(market), no_asset_id(market)
    size = Decimal(5)
    observed = [int(row["n_total"]) for row in latest_rows]
    windows = {}
    for lookback in (28, 56):
        samples = [observed[i:i + 7] for i in range(len(observed) - lookback, len(observed) - 6)]
        windows[str(lookback)] = {"overlapping_weeks": len(samples),
                                  "fraction_peak_at_least_6": round(sum(max(sample) >= 6 for sample in samples)
                                                                    / len(samples), 6)}
    weekly = {"slug": WEEKLY_SLUG, "threshold": "peak daily PortWatch n_total >= 6",
              "source_latest_day": latest_rows[-1]["date"],
              "target_week_starts": "2026-12-07", "source_has_target_week_data":
              latest_rows[-1]["date"] >= "2026-12-07",
              "exploratory_rolling_windows": windows,
              "five_share_yes_ask_per_share": str(book_cost(books[yes], size) / size),
              "five_share_no_ask_per_share": str(book_cost(books[no], size) / size),
              "book_timestamp_ms": books[yes]["timestamp"],
              "executable_profit_verified": False}
    return {"captured_at_utc": raw["captured_at_utc"],
            "mirror_commits": len(commits),
            "mirror_first_commit_utc": min(c["commit"]["committer"]["date"] for c in commits),
            "mirror_latest_commit_utc": newest["commit"]["committer"]["date"],
            "mirror_latest_data_day": latest_rows[-1]["date"],
            "source_vintages_at_7d_signals": signals,
            "ais_vs_portwatch": {"method": "AIS inbound + outbound versus IMF PortWatch n_total by calendar date",
                                 "lags": lags, "not_same_contract_measure": True},
            "weekly_6plus_probe": weekly,
            "forecast_edge_tested": False, "executable_profit_verified": False}


def capture(out_dir: Path) -> Path:
    session = requests.Session()
    session.headers["User-Agent"] = "MarketLensResearch/0.1 public-readonly"
    response = session.get(COMMITS_URL, params={"path": "data/transits.csv", "per_page": 100}, timeout=30)
    response.raise_for_status()
    commits = response.json()
    if len(commits) < 5 or response.links.get("next"):
        raise ValueError("Unexpected or paginated source history")
    selected = {latest_commit_before(commits, int(row["signal_ts"]))["sha"] for row in signal_rows()}
    selected.add(max(commits, key=lambda commit: commit["commit"]["committer"]["date"])["sha"])
    csv_by_sha = {}
    for sha in sorted(selected):
        response = session.get(RAW_CSV_URL.format(sha=sha), timeout=30)
        response.raise_for_status()
        csv_by_sha[sha] = response.text
    response = session.get(AIS_URL, params={"days": 45}, timeout=30)
    response.raise_for_status()
    ais_daily = response.json()
    response = session.get(WEEKLY_URL, timeout=30)
    response.raise_for_status()
    weekly_event = response.json()
    market = next(m for m in weekly_event["markets"] if m["groupItemTitle"] == "6+")
    weekly_books = fetch_books(session, [yes_asset_id(market), no_asset_id(market)])
    raw = {"captured_at_utc": datetime.now(timezone.utc).isoformat(),
           "commits": commits, "csv_by_sha": csv_by_sha, "ais_daily": ais_daily,
           "weekly_event": weekly_event, "weekly_books": weekly_books}
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "free-source-raw.json"
    path.write_text(json.dumps(raw, separators=(",", ":")) + "\n", encoding="utf-8")
    return path


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--raw", type=Path)
    parser.add_argument("--out-dir", type=Path, default=Path("output/sgx-discovery/hormuz-free-source"))
    parser.add_argument("--report-dir", type=Path, default=Path("reports/sgx-discovery"))
    args = parser.parse_args()
    raw_path = args.raw or capture(args.out_dir)
    report = analyze(json.loads(raw_path.read_bytes()))
    report.update({"raw_path": str(raw_path), "raw_sha256": hashlib.sha256(raw_path.read_bytes()).hexdigest()})
    args.report_dir.mkdir(parents=True, exist_ok=True)
    (args.report_dir / "hormuz-free-source-audit.json").write_text(json.dumps(report, indent=2) + "\n",
                                                                   encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
