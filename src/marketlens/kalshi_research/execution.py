"""Evidence-labelled quote scenarios and read-only book arithmetic."""
from __future__ import annotations

import datetime as dt
import math
from dataclasses import dataclass, field
from decimal import Decimal, ROUND_CEILING
from typing import Literal

Side = Literal["yes", "no"]


def taker_fee(price: float, quantity: int, *, rate: float = 0.07,
              multiplier: float = 1.0, unit: str = "0.01") -> float:
    """Explicit fee *assumption*. Caller must verify historical schedule/version."""
    if not (0 < price < 1) or quantity < 0 or rate < 0 or multiplier < 0:
        raise ValueError("invalid fee inputs")
    raw = Decimal(str(rate)) * Decimal(str(multiplier)) * Decimal(quantity)
    raw *= Decimal(str(price)) * (1 - Decimal(str(price)))
    quantum = Decimal(unit)
    return float((raw / quantum).to_integral_value(rounding=ROUND_CEILING) * quantum)


def round_up_tick(price: float, tick_size: float) -> float:
    if not 0 < price < 1 or not 0 < tick_size < 1:
        raise ValueError("invalid price or tick")
    price_d = Decimal(str(price))
    tick_d = Decimal(str(tick_size))
    return float((price_d/tick_d).to_integral_value(rounding=ROUND_CEILING)*tick_d)


@dataclass(frozen=True)
class Quote:
    ticker: str
    end_ts: int
    yes_bid: float | None
    yes_ask: float | None

    @property
    def valid(self) -> bool:
        return (self.yes_bid is not None and self.yes_ask is not None
                and 0 < self.yes_bid < self.yes_ask < 1)

    def ask(self, side: Side) -> float:
        if not self.valid:
            raise ValueError("invalid, empty or locked quote")
        assert self.yes_bid is not None and self.yes_ask is not None
        return self.yes_ask if side == "yes" else 1 - self.yes_bid


def implied_asks(orderbook: dict) -> dict:
    """Kalshi publishes YES and NO bids; their complements are executable asks."""
    book = orderbook.get("orderbook_fp", orderbook)
    yes_bids = sorted(((float(p), float(q)) for p, q in book.get("yes_dollars", [])), reverse=True)
    no_bids = sorted(((float(p), float(q)) for p, q in book.get("no_dollars", [])), reverse=True)
    return {
        "yes_ask_ladder": [(round(1-p, 4), q) for p, q in no_bids],
        "no_ask_ladder": [(round(1-p, 4), q) for p, q in yes_bids],
        "yes_bid": yes_bids[0][0] if yes_bids else None,
        "no_bid": no_bids[0][0] if no_bids else None,
    }


def walk_book(orderbook: dict, side: Side, quantity: float, *,
              quantity_haircut: float = 0.0, price_haircut: float = 0.0) -> dict:
    if quantity <= 0 or not 0 <= quantity_haircut < 1 or price_haircut < 0:
        raise ValueError("invalid walk settings")
    ladder = implied_asks(orderbook)[f"{side}_ask_ladder"]
    remaining = quantity
    levels = []
    total = 0.0
    for price, size in ladder:
        available = max(0.0, size * (1 - quantity_haircut))
        take = min(remaining, available)
        if take <= 0:
            continue
        effective_price = min(1.0, price + price_haircut)
        levels.append({"price": effective_price, "quantity": take})
        total += take * effective_price
        remaining -= take
        if remaining <= 1e-9:
            break
    filled = quantity - remaining
    return {"requested": quantity, "displayed_supported_quantity": filled,
            "unavailable_quantity": max(0.0, remaining),
            "weighted_ask": total / filled if filled else None,
            "levels": levels, "fill_proven": False}


def passive_fill_evidence(ticker: str, side: Side, limit_price: float,
                          quantity: float, submitted_ts: int, close_ts: int,
                          trades: list[dict], *, assumed_queue_ahead: float | None = None) -> dict:
    """Trade-through is a necessary clue, never proof of our hypothetical queue fill."""
    if not 0 < limit_price < 1 or quantity <= 0 or submitted_ts >= close_ts:
        raise ValueError("invalid passive order")
    through = 0.0
    for trade in trades:
        if trade.get("ticker") != ticker or trade.get("is_block_trade"):
            continue
        ts = trade.get("created_ts")
        if ts is None and trade.get("created_time"):
            ts = int(dt.datetime.fromisoformat(trade["created_time"].replace("Z", "+00:00")).timestamp())
        if ts is None or not submitted_ts < ts < close_ts:
            continue
        yes = float(trade["yes_price_dollars"])
        size = float(trade["count_fp"])
        # A strict trade-through is stronger evidence than a mere touch.
        if (side == "yes" and yes < limit_price) or (side == "no" and 1-yes < limit_price):
            through += size
    possible = through > 0
    likely_assumed = (assumed_queue_ahead is not None and through >= quantity+assumed_queue_ahead)
    return {"ticker": ticker, "side": side, "strict_trade_through_quantity": through,
            "status": "possible_fill" if possible else "no_fill_supported_by_evidence",
            "likely_under_assumed_queue": likely_assumed,
            "assumed_queue_ahead": assumed_queue_ahead,
            "queue_position_verifiable": False, "fill_proven": False,
            "fill_rate_lower_bound": 0.0,
            "fill_rate_upper_bound": 1.0}


@dataclass(frozen=True)
class Signal:
    ticker: str
    event_ticker: str
    observed_end_ts: int
    side: Side
    probability_yes: float
    lower_yes: float
    upper_yes: float
    requested_quantity: int
    source: str

    def __post_init__(self) -> None:
        if not (0 <= self.lower_yes <= self.probability_yes <= self.upper_yes <= 1):
            raise ValueError("invalid probability interval")
        if self.requested_quantity < 1:
            raise ValueError("quantity must be positive")


@dataclass(frozen=True)
class Scenario:
    name: str
    latency_seconds: int
    slippage: float
    fill_fraction: float
    max_observation_delay: int = 300


DEFAULT_SCENARIOS = (
    Scenario("optimistic_bound", 0, 0.0, 1.0),
    Scenario("conservative", 60, 0.01, 1.0),
    Scenario("stress", 180, 0.03, 0.5),
)


def choose_next_quote(signal: Signal, quotes: list[Quote], close_ts: int,
                      scenario: Scenario) -> Quote | None:
    """A completed signal bar cannot execute against itself, even at zero latency."""
    available_at = signal.observed_end_ts + 1
    target = available_at + scenario.latency_seconds
    for quote in sorted(quotes, key=lambda q: q.end_ts):
        if quote.ticker != signal.ticker or quote.end_ts <= signal.observed_end_ts:
            continue
        if quote.end_ts < target:
            continue
        if quote.end_ts > close_ts:
            return None
        if quote.end_ts - target > scenario.max_observation_delay:
            return None
        if quote.valid:
            return quote
        # Do not skip an invalid next market state to hunt for a later good quote.
        return None
    return None


def pricing_study(signal: Signal, observed: Quote, *, fee_rate: float = .07) -> dict:
    if observed.ticker != signal.ticker or observed.end_ts != signal.observed_end_ts:
        raise ValueError("signal quote mismatch")
    if not observed.valid:
        return {"status": "invalid_quote", "fill_proven": False}
    ask = observed.ask(signal.side)
    estimate = signal.probability_yes if signal.side == "yes" else 1-signal.probability_yes
    lower = signal.lower_yes if signal.side == "yes" else 1-signal.upper_yes
    fee = taker_fee(ask, signal.requested_quantity, rate=fee_rate)
    return {"status": "pricing_only", "side": signal.side, "observed_ask": ask,
            "raw_edge_per_contract": estimate-ask,
            "conservative_edge_per_contract": lower-ask-fee/signal.requested_quantity,
            "fill_proven": False}


@dataclass
class Ledger:
    starting_cash: float
    max_event_collateral: float
    cash: float = field(init=False)
    committed_by_event: dict[str, float] = field(default_factory=dict)
    open_positions: list[dict] = field(default_factory=list)
    rows: list[dict] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.cash = self.starting_cash

    def settle_until(self, timestamp: int) -> None:
        remaining = []
        for pos in sorted(self.open_positions, key=lambda p: p["settlement_ts"]):
            if pos["settlement_ts"] > timestamp:
                remaining.append(pos)
                continue
            payout = pos["quantity"] * int(pos["result"] == pos["side"])
            self.cash += payout
            self.committed_by_event[pos["event_ticker"]] -= pos["cost"]
            self.rows.append({"kind": "settlement", "ticker": pos["ticker"],
                              "event_ticker": pos["event_ticker"], "timestamp": pos["settlement_ts"],
                              "quantity": pos["quantity"], "cash_change": payout,
                              "pnl": payout-pos["cost"], "scenario": pos["scenario"]})
        self.open_positions = remaining

    def enter(self, signal: Signal, quote: Quote, market: dict, scenario: Scenario,
              *, fee_rate: float = .07, fee_multiplier: float = 1.0) -> dict:
        self.settle_until(quote.end_ts)
        if market.get("ticker") != signal.ticker or market.get("event_ticker") != signal.event_ticker:
            raise ValueError("cross-market execution forbidden")
        close_ts = market["close_ts"]
        if quote.end_ts >= close_ts or signal.observed_end_ts >= close_ts:
            return {"status": "after_close", "fill_proven": False}
        if market.get("result") not in ("yes", "no") or market.get("settlement_ts") is None:
            return {"status": "settlement_unknown", "fill_proven": False}
        if not quote.valid:
            return {"status": "invalid_quote", "fill_proven": False}
        ask = quote.ask(signal.side)
        tick_size = market.get("tick_size", .01)
        price = round_up_tick(min(0.9999, ask + scenario.slippage), tick_size)
        if price >= 1:
            return {"status": "unexecutable_tick_price", "fill_proven": False}
        lower = signal.lower_yes if signal.side == "yes" else 1-signal.upper_yes
        n = math.floor(signal.requested_quantity * scenario.fill_fraction)
        if n < 1:
            return {"status": "no_fill_assumed", "fill_proven": False}
        # No future total volume or future spread is used as a liquidity filter.
        cap = min(self.cash, self.max_event_collateral-self.committed_by_event.get(signal.event_ticker, 0.0))
        while n > 0:
            fee = taker_fee(price, n, rate=fee_rate, multiplier=fee_multiplier)
            cost = n*price + fee
            if cost <= cap + 1e-9:
                break
            n -= 1
        if n < 1:
            return {"status": "insufficient_cash_or_event_cap", "fill_proven": False}
        if lower <= price + fee/n:
            return {"status": "no_positive_conservative_edge", "fill_proven": False,
                    "assumed_ask": price, "lower_probability": lower}
        self.cash -= cost
        self.committed_by_event[signal.event_ticker] = self.committed_by_event.get(signal.event_ticker, 0.0) + cost
        self.open_positions.append({"ticker": signal.ticker, "event_ticker": signal.event_ticker,
                                    "side": signal.side, "quantity": n, "cost": cost,
                                    "result": market["result"], "settlement_ts": market["settlement_ts"],
                                    "scenario": scenario.name})
        row = {"kind": "conditional_entry", "status": "fill_unknown", "fill_proven": False,
               "ticker": signal.ticker, "event_ticker": signal.event_ticker,
               "timestamp": quote.end_ts, "signal_end_ts": signal.observed_end_ts,
               "side": signal.side, "quantity": n, "unfilled_quantity": signal.requested_quantity-n,
               "assumed_ask": price, "fee": fee, "cash_change": -cost,
               "scenario": scenario.name, "source": signal.source}
        self.rows.append(row)
        return row

    def reconcile(self) -> bool:
        movements = sum(row["cash_change"] for row in self.rows)
        return abs(self.cash-(self.starting_cash+movements)) < 1e-7


def run_scenario(signals: list[Signal], quotes: dict[str, list[Quote]],
                 markets: dict[str, dict], scenario: Scenario, *,
                 starting_cash: float = 1000, max_event_collateral: float = 100,
                 fee_rate: float = .07) -> dict:
    ledger = Ledger(starting_cash, max_event_collateral)
    rejected = []
    for signal in sorted(signals, key=lambda s: (s.observed_end_ts, s.ticker)):
        market = markets[signal.ticker]
        quote = choose_next_quote(signal, quotes.get(signal.ticker, []), market["close_ts"], scenario)
        if quote is None:
            rejected.append({"ticker": signal.ticker, "status": "no_independent_preclose_quote",
                             "scenario": scenario.name, "fill_proven": False})
            continue
        row = ledger.enter(signal, quote, market, scenario, fee_rate=fee_rate)
        if row.get("status") != "fill_unknown":
            rejected.append({"ticker": signal.ticker, "scenario": scenario.name, **row})
    ledger.settle_until(2**63-1)
    assert ledger.reconcile()
    entries = [r for r in ledger.rows if r["kind"] == "conditional_entry"]
    settlements = [r for r in ledger.rows if r["kind"] == "settlement"]
    committed = sum(-r["cash_change"] for r in entries)
    realized_equity = starting_cash
    peak = starting_cash
    max_drawdown = 0.0
    for settlement in sorted(settlements, key=lambda r: r["timestamp"]):
        realized_equity += settlement["pnl"]
        peak = max(peak, realized_equity)
        max_drawdown = max(max_drawdown, peak-realized_equity)
    return {"scenario": scenario.name, "starting_cash": starting_cash,
            "conditional_final_cash": ledger.cash,
            "conditional_pnl": ledger.cash-starting_cash,
            "conditional_total_committed": committed,
            "conditional_return_on_committed": (ledger.cash-starting_cash)/committed if committed else None,
            "conditional_realized_max_drawdown_dollars": max_drawdown,
            "conditional_entries": len(entries), "rejections": rejected,
            "fill_proven": False, "fee_schedule_verified": False,
            "rows": ledger.rows,
            "pnl_reconciles": abs(sum(r["pnl"] for r in settlements)-(ledger.cash-starting_cash)) < 1e-7}
