# Hormuz historical-price coverage: a viable benchmark, not a backtest

Read-only audit captured **10 December 2026** for Polymarket's [Strait of Hormuz transit-call series](https://polymarket.com/event/7-day-average-ship-traffic-through-the-strait-of-hormuz-on-january-31). A fixed **10 December 2026 00:00 UTC** closure cutoff selects **12 settled 2026 events** with **74 resolved YES/NO markets**, so later closures cannot silently change this cohort. This is an underlying related to the proposed SGX shipping theme, but it is not a published SGX contract or a Baltic freight index.

The [audit script](../../scripts/hormuz_history_coverage.py) fixed two signal times per market: **00:00 UTC seven days and one day before the target calendar day** stated in the market question. It then queried Polymarket's [Data API v2 `as_of` price history](https://docs.polymarket.com/api-reference/markets/get-a-tokens-price-history) for the YES token. It rejects any point after the signal and any settlement point. A price is considered recently observed if its timestamp is no more than 24 hours before the signal. The [summary](hormuz-history-coverage.json) and [market ledger](hormuz-history-coverage.csv) record every absence and stale point.

| Fixed signal | Markets with any earlier price | Markets with a price ≤24 hours old | Events with a full recent price set |
| --- | ---: | ---: | ---: |
| Seven days before target | 63/74 | 63/74 | 10/12 |
| One day before target | 70/74 | 58/74 | 8/12 |

For those complete event sets alone, the **indicative** normalized market-price benchmark had mean multiclass Brier score **0.163186 across 10 events** at seven days and **0.063405 across eight events** at one day. These are different selected event sets. One score per event avoids treating 74 correlated markets as independent trials. Some underlying seven-day traffic windows overlap. Price points within each event may be observed at different times, and normalization only makes their prices sum to one for scoring; it does not create a simultaneously tradable basket.

The earlier [CLOB historical-prices endpoint](https://docs.polymarket.com/api-reference/markets/get-prices-history) returned empty history for sample older markets where the Data API v2 `as_of` endpoint supplied a point. This improves the feasibility of **forecast-versus-market** testing. It does **not** provide historical ask prices, order-book depth, fill probability, or paid trading costs. It cannot establish an executable return.

The 12 events are also **not one rule vintage**. The exact event descriptions have 11 distinct hashes, partly because they name different dates; the substantive differences include interval brackets versus the current January 2027 nested thresholds, finalized unrounded data versus the current rounded chart value, and different publication fallback terms. A future model must use each event's own contract rule. This initial audit did not contain historical publication vintages for [IMF PortWatch](https://portwatch.imf.org/pages/cb5856222a5b4105adc6ee7e880a1730); a [later free-source audit](NICHE_SOURCE_RESEARCH.md) found timestamped Git mirror snapshots for five of the month-end signals. These establish an available conservative source copy for those signals, not the exact IMF first-publication minute.

**Research status:** A benchmark price series exists, but no contract-matched forecast has beaten it, and no trade is proved profitable. The next useful test is a frozen forecast from source values demonstrably available at signal time, evaluated by event and rule vintage against these price observations, followed by prospective depth capture. The [active January parity screen](HORMUZ_THRESHOLD_PARITY.md) already found no gross-positive nested-threshold hedge.

The ignored raw API response, including all event descriptions and 148 `as_of` query responses, is `output/sgx-discovery/hormuz-history/hormuz-history-raw.json` with SHA-256 `983136e25eb411741f17407d89dcfcdb8fb858a0db7e93c66b2ff9cb9bad10f5`. The committed summary and ledger allow the counts and scoring to be checked, but the raw response is required for exact full replay.

```powershell
py -3 -m scripts.hormuz_history_coverage
py -3 -m pytest -q tests/test_hormuz_history_coverage.py
```
