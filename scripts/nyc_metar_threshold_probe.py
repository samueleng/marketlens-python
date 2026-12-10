"""Read-only KLGA routine-METAR threshold and NO-ask spot check.

Only screens the current NYC daily-high rule version. An observed temperature
can later be corrected; no displayed ask is a fill or guaranteed payoff.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_FLOOR
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

from scripts.nyc_weather_forecast_study import bracket
from scripts.weather_complete_set_scan import book_cost, book_proceeds, fetch_books, yes_asset_id

NY = ZoneInfo("America/New_York")
GAMMA_EVENT = "https://gamma-api.polymarket.com/events/slug/"
AWC_METAR = "https://aviationweather.gov/api/data/metar"
METAR_TIME = re.compile(r"^(?:METAR\s+(?:COR\s+)?)?KLGA\s+(\d{2})(\d{2})(\d{2})Z\b")
T_REMARK = re.compile(r"\bT([01])(\d{3})[01]\d{3}\b")
BODY_TEMP = re.compile(r"(?<!\S)(M?\d{2})/(?:M?\d{2}|//)(?=\s|$)")


def routine_temperature_f(line: str, event_day: date) -> tuple[datetime, int] | None:
    if line.startswith("SPECI"):
        return None
    match = METAR_TIME.match(line)
    if match is None:
        return None
    day, hour, minute = map(int, match.groups())
    candidates = []
    for offset in (-1, 0, 1, 2):
        candidate_day = event_day + timedelta(days=offset)
        if candidate_day.day == day:
            stamp = datetime(candidate_day.year, candidate_day.month, day,
                             hour, minute, tzinfo=timezone.utc)
            if stamp.astimezone(NY).date() == event_day:
                candidates.append(stamp)
    if len(candidates) != 1:
        return None
    if match := T_REMARK.search(line):
        celsius = Decimal(int(match.group(2))) / Decimal(10)
        if match.group(1) == "1":
            celsius = -celsius
    elif match := BODY_TEMP.search(line.split(" RMK ")[0]):
        celsius = Decimal(match.group(1).replace("M", "-"))
    else:
        return None
    fahrenheit = celsius * Decimal(9) / Decimal(5) + Decimal(32)
    whole_f = int((fahrenheit + Decimal("0.5")).to_integral_value(rounding=ROUND_FLOOR))
    return candidates[0], whole_f


def no_asset_id(market: dict) -> str | None:
    identifiers = (market.get("positionIds") if market.get("version") == "v2"
                   else market.get("clobTokenIds")) or []
    if isinstance(identifiers, str):
        identifiers = json.loads(identifiers)
    return str(identifiers[1]) if len(identifiers) == 2 else None


def capture(event_day: date, out_dir: Path, size: Decimal = Decimal(5)) -> dict:
    if event_day != datetime.now(NY).date():
        raise ValueError("This read-only probe requires the current New York local day")
    session = requests.Session()
    session.headers["User-Agent"] = "MarketLensResearch/0.1 public-readonly"
    slug = f"highest-temperature-in-nyc-on-{event_day.strftime('%B').lower()}-{event_day.day}-{event_day.year}"
    event_response = session.get(GAMMA_EVENT + slug, timeout=30)
    event_response.raise_for_status()
    event = event_response.json()
    if event.get("slug") != slug:
        raise ValueError("Unexpected Gamma event")
    if not event.get("active") or event.get("closed"):
        raise ValueError("Event is not active and open")
    rules = event.get("description", "")
    if ("routine (METAR)" not in rules or "LaGuardia Airport (KLGA)" not in rules
            or "hourly temperature remark" not in rules):
        raise ValueError("Event has different settlement rules; do not screen")
    response = session.get(AWC_METAR, params={"ids": "KLGA", "format": "raw", "hours": 36},
                           timeout=30)
    response.raise_for_status()
    metar_received_at = datetime.now(timezone.utc)
    raw_metar = response.text
    observations = [parsed for line in raw_metar.splitlines()
                    if (parsed := routine_temperature_f(line, event_day)) is not None
                    and parsed[0] <= metar_received_at]
    if not observations:
        raise ValueError("No qualifying current-day routine METAR temperature")
    observed_max = max(value for _, value in observations)
    impossible = []
    for market in event.get("markets", []):
        _, hi = bracket(market["question"])
        if hi is not None and hi < observed_max:
            no_token, yes_token = no_asset_id(market), yes_asset_id(market)
            if no_token is None or yes_token is None:
                raise ValueError("Missing YES/NO token for impossible bracket")
            impossible.append({"market": market, "no_token": no_token,
                               "yes_token": yes_token})
    books = fetch_books(session, [token for row in impossible
                                  for token in (row["no_token"], row["yes_token"])]) if impossible else []
    books_received_at = datetime.now(timezone.utc)
    by_token = {book["asset_id"]: book for book in books}
    rows = []
    for item in impossible:
        market = item["market"]
        no_book, yes_book = by_token.get(item["no_token"]), by_token.get(item["yes_token"])
        if no_book is None or yes_book is None:
            raise ValueError("Missing requested YES/NO book")
        cost = book_cost(no_book, size)
        yes_proceeds = book_proceeds(yes_book, size)
        rows.append({
            "bracket": market["question"], "no_token": item["no_token"],
            "no_ask_levels": len(no_book.get("asks", [])),
            "yes_bid_levels": len(yes_book.get("bids", [])),
            "no_book_timestamp_ms": no_book.get("timestamp"),
            "yes_book_timestamp_ms": yes_book.get("timestamp"),
            "size": str(size), "displayed_no_ask_cost_per_share": str(cost / size) if cost is not None else None,
            "gross_margin_before_fees_per_share": str(Decimal(1) - cost / size) if cost is not None else None,
            "funded_split_sell_yes_proceeds_per_share": (
                str(yes_proceeds / size) if yes_proceeds is not None else None),
        })
    out_dir.mkdir(parents=True, exist_ok=True)
    raw = {"slug": slug, "event": event, "metar": raw_metar,
           "metar_received_at": metar_received_at.isoformat(),
           "books": books, "books_received_at": books_received_at.isoformat()}
    raw_path = out_dir / f"{event_day}-raw.json"
    raw_path.write_text(json.dumps(raw, separators=(",", ":")) + "\n", encoding="utf-8")
    return {
        "event_day": event_day.isoformat(), "slug": slug,
        "metar_received_at": metar_received_at.isoformat(),
        "books_received_at": books_received_at.isoformat(),
        "qualified_routine_observations": len(observations),
        "last_observation_utc": max(stamp for stamp, _ in observations).isoformat(),
        "observed_max_rounded_f": observed_max,
        "impossible_yes_brackets_at_capture": len(impossible),
        "screened_no_asks_with_full_size": sum(row["displayed_no_ask_cost_per_share"] is not None for row in rows),
        "screened_funded_yes_bid_sides_with_full_size": sum(
            row["funded_split_sell_yes_proceeds_per_share"] is not None for row in rows),
        "rows": rows, "raw_snapshot_sha256": hashlib.sha256(raw_path.read_bytes()).hexdigest(),
        "executable_profit_verified": False,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("event_day", type=date.fromisoformat)
    parser.add_argument("--out-dir", type=Path,
                        default=Path("output/sgx-discovery/nyc-metar-threshold"))
    args = parser.parse_args()
    report = capture(args.event_day, args.out_dir)
    (args.out_dir / f"{args.event_day}-report.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
