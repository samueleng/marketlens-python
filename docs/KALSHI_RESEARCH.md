# Free Kalshi history for prospective SGX event-contract research

Read-only research, captured 2026-12-09. No live orders, account, paid feed, or scheduled job was used. The Kalshi module is separate from the Polymarket L2 backtester and preserves SVCCA. The [Kalshi historical-data guide](https://docs.kalshi.com/getting_started/historical_data) describes separate market and trade handoffs. Raw JSON, source URL, collection time, SHA-256, errors and checkpoints live in local SQLite. Historical dissemination time and pre-event rule versions are unavailable and explicitly unverified.

## Reproduce on Windows

```powershell
python -m pip install -e .
python -m marketlens.kalshi_research --db output/kalshi-research.sqlite collect --series KXFED KXCPI KXCPIYOY KXGDP KXWTI KXWTIW --year 2025 --sample-series KXCPI --selection all --lookback-days 2 --period 1
python -m marketlens.kalshi_research --db output/kalshi-research.sqlite collect --series KXFED KXCPIYOY KXGDP KXWTI KXWTIW --year 2025 --sample-series KXFED KXCPIYOY KXGDP KXWTIW --selection top-volume-audit --lookback-days 2 --period 1
foreach ($year in 2022,2023,2024,2026) { python -m marketlens.kalshi_research --db output/kalshi-research.sqlite collect --series KXCPI --year $year --sample-series KXCPI --selection fixed-threshold --lookback-days 2 --period 1 }
python -m marketlens.kalshi_research --db output/kalshi-research.sqlite audit --output output/kalshi-audit.json
python -m marketlens.kalshi_research --db output/kalshi-research.sqlite research --year 2025 --output output/research-2025
python -m marketlens.kalshi_research --db output/kalshi-research.sqlite portwatch --start 2019-01-01 --end 2025-12-31 --output output/portwatch-report.json
python -m marketlens.kalshi_research --db output/kalshi-research.sqlite shadow-once --ticker KXCPI-27NOV-T0.9 --quantity 10 --follow-seconds 2
python -m pytest -q
```

The collector is resumable and retries rate limits. Candle requests are capped below 5,000 periods. A failed HTTP request is stored as an error, never as a zero-liquidity observation. Full response pages and deduplicated contracts/trades are stored. The local `output/` directory is ignored by Git because the evidence database is about 265 MB; rerunning the commands rebuilds it. `research-2025` contains the report, pricing studies, forecast scores and per-size conditional ledgers.

### API verification

`/historical/cutoff`, `/historical/markets`, `/historical/markets/{ticker}`, `/historical/markets/{ticker}/candlesticks`, `/historical/trades`, `/markets`, `/markets/trades`, and `/markets/{ticker}/orderbook` returned valid JSON. The current cutoff was 2026-10-10 UTC for settled markets **and** trades, but the fields must be read independently on each run. The requested `/markets/{ticker}/candlesticks` route returned 404; the working live route is `/series/{series_ticker}/markets/{ticker}/candlesticks`. The historical trade endpoint returned 200 with an actual contract ticker. A series ticker is not a contract ticker. A direct 20-contract probe found 13 contracts with a one-minute candle ending 60 seconds after official close; the simulation excludes those observations.

## Data coverage

The table reports 2025 settled-market metadata across all contracts. Minute quotes and trade prints are from downloaded samples. CPI was fully downloaded; the other rows use the most-traded contract per event **only to audit availability**. That ex-post selection is forbidden in strategy evaluation. The two-day window before each market close is sampled, not a full-lifetime minute download. `output/kalshi-audit.json` gives every series/year, settlement range, rule completeness, quote sparsity, months without events or sampled observations, and errors.

| Sector/series | 2025 contracts / events | Nonzero-volume contracts | Final volume | Sampled contracts | Valid pre-close 1m quotes | Trade prints | Median spread |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Fed `KXFED` | 87 / 8 | 84 | 16,947,994 | 8 | 2,702 | 29,870 | 1¢ |
| CPI `KXCPI` | 77 / 12 | 76 | 10,861,151 | **77** | **26,785** | **36,600** | 2¢ |
| CPI YoY `KXCPIYOY` | 114 / 12 | 108 | 23,408,361 | 12 | 9,945 | 24,440 | 3¢ |
| GDP `KXGDP` | 37 / 4 | 37 | 8,329,864 | 4 | 3,127 | 10,698 | 3¢ |
| WTI daily `KXWTI` | 405 / 27 | **63** | 32,846 | 27 | 529 | 255 | **9¢** |
| WTI weekly `KXWTIW` | 165 / 11 | 78 | 212,394 | 11 | 1,078 | 626 | **8¢** |

CPI has events and sampled valid quotes/trades in all 12 calendar months of 2025. Earlier CPI history is real but much thinner: selected fixed-threshold contracts had 875/434/618 valid minute quotes and 2,542/1,663/988 prints in 2022/2023/2024. The 2026 selected sample has 7,992 quotes and 14,184 prints over 11 settled events as of this capture. Current rules text and binary outcomes exist for every 2025 CPI contract, but **zero historical rule versions or historical full-depth books are verified**.

The [official PortWatch ArcGIS layer](https://services9.arcgis.com/weJ1QsnbMYJlCHdG/arcgis/rest/services/Daily_Chokepoints_Data/FeatureServer/0) yielded 2,557 unique Malacca daily observations, 2019-01-01 through 2025-12-31, including vessel-type counts. All 365 dates in 2025 are present. The ArcGIS response gives observation dates but no historical publication vintages or revision trail. IMF [reuse terms](https://www.imf.org/en/about/copyright-and-terms) require review before commercial use. The official Kalshi catalog contains `KXPANAMAWEEKLY`, `KXHORMUZWEEKLY`, `KXHORMUZMAX`, and truck freight-rate series, but those inspected series had **zero settled 2025 contracts**; truck freight is not ocean freight or Malacca traffic.

## Forecast performance

The CPI study uses only earlier settled outcomes for the *same listed strike*, with Beta(1,1) smoothing and a Wilson 95% uncertainty interval. It chooses the first valid quote in a fixed one-hour window ending five minutes before close, then uses that quote's midpoint **only for probability scoring**. Orders never execute at midpoint. The 2025 chronological evaluation scores 51 contracts across 12 independent releases; 26 contracts lacked a valid quote in that decision window. Brier scores and confidence intervals are averages clustered by release, not by threshold:

| 2025 model | Event-mean Brier | Event bootstrap 95% interval |
| --- | ---: | ---: |
| Market-implied midpoint | 0.107 | 0.067–0.155 |
| Exact-strike historical base rate | 0.189 | 0.128–0.267 |
| Base-rate improvement over market | **−0.081** | **−0.139 to −0.028** |

The base rate also lost on the smaller available 2026 confirmation sample (6 independent events: Brier 0.264 versus market 0.097). No independent external CPI forecast with provable historical publication times was available, so combined and specialized models were not asserted. The 2025 metrics were inspected once during implementation while diagnosing sparse older quotes; this is chronological and leakage-guarded but **not a pristine untouched model-selection holdout**. No candidate edge qualifies under Gate 3.

The retrospective Malacca 2025 rolling 56-day count model, using an **assumed** 14-day data lag, had MAE 12.63 transits/day and Brier 0.0082 for a benchmark threshold of 193 (the 2019–2024 median). A lagged-last-observation baseline had MAE 17.85 and Brier 0.0163; the 12-month block-bootstrap Brier gain interval was 0.0032–0.0142. The target was exceeded on 362 of 365 days, so this threshold is nearly trivial; it is not a listed event contract. Public vintages are missing, and no matching 2025 contract prices were found. This is a **retrospective forecast comparison, not a trading edge**.

## Historical trading performance

There were 47 apparent raw CPI pricing edges and 28 edges surviving the base-rate Wilson bound and assumed entry fee at the signal quote. Subsequent independently observed candles reduced eligible conditional entries. The following are **execution scenarios**, not executed or fill-proven returns. They assume the general `0.07 × contracts × price × (1 − price)` taker fee rounded to cents; series-specific historical schedules and tick/minimum-size versions remain unverified. The optimistic bound still uses a subsequent candle and never the signal candle. Conservative uses 60 seconds and 1¢ adverse slippage; stress uses 180 seconds, 3¢ slippage and half-size conditional fills. Missing/invalid/stale quotes and orders at or after close are rejected. Each event has a $100 collateral cap and shared $1,000 cash.

| Conditional order size | Optimistic entries / P&L | Conservative entries / P&L | Conservative realized max drawdown | Stress entries / P&L |
| --- | ---: | ---: | ---: | ---: |
| 1 | 9 / −$1.18 | 7 / −$0.91 | $1.31 | 0 / $0 |
| 10 | 9 / −$11.43 | 8 / **−$9.60** | $13.71 | 7 / −$10.10 |
| 100 | 9 / −$113.77 | 8 / −$95.64 | $136.85 | 7 / −$100.85 |

Stress P&L varies with the number of hypothetical shares filled; it does not provide a monotonic worst-case P&L for a losing strategy. All actual fill outcomes remain unknown. Conditional return on cumulative committed capital at size 10 was −49.0%; practical trade capacity cannot be established from candles without size-at-price. No-trade is $0 and remains preferable to this tested model. A CPI SVCCA minute screen found one apparent 1¢ gross discrepancy across nested thresholds; it has no synchronized depth or contemporaneous settlement-rule proof and is excluded from trading P&L. Of 28 hypothetical passive orders, only five had subsequent non-block strict trade-through, a necessary clue but not fill proof. Queue position remains unverifiable; the fill-rate bound is 0–100%.

## Forward shadow result

One read-only capture of active `KXCPI-27NOV-T0.9` at 2026-12-09 12:27 UTC measured an 860 ms request, YES bid/ask 1¢/2¢ and NO bid/ask 98¢/99¢. The displayed NO-bid quantity supported walking 10 hypothetical YES contracts at 2¢; a 1¢ price haircut raised the assumed walk price to 3¢. The book was unchanged at the bounded follow-up about three seconds later. Zero recent public trades appeared in that request. The decision was **NO_TRADE** because no point-in-time independent probability and uncertainty estimate was supplied. No order or fill was claimed. The two observations cannot establish fill persistence over a longer interval or adverse selection.

## Decision for SGX

| Candidate | Decision | Reason |
| --- | --- | --- |
| CPI liquidity-filtered probability mispricing | `NO VERIFIED EDGE` | Base rate loses to market and conditional scenarios lose. |
| Fed/GDP extension | `RESEARCH-READY` | Real multi-year contracts and 2025 quote/trade samples; strategy not yet tested. |
| Cross-threshold SVCCA | `NO VERIFIED EDGE` | One theoretical 1¢ screen, no synchronized depth or historical rule equivalence. |
| Malacca shipping-count strategy | `DATA BLOCKED` | Historical publication vintages and matching 2025 event-market prices absent. |
| Oil/freight settlement forecasting | `DATA BLOCKED` | 2025 WTI liquidity sparse; exact settlement-matched free freight history and matching prices unverified. |
| Passive liquidity provision | `DATA BLOCKED` | No historical queue/depth or sufficient fill evidence. |

The data-to-P&L path is now reproducible and auditable for CPI, but there is no profitable, execution-supported candidate to transfer to future SGX contracts. SGX specifications, rules, launch timing, liquidity and API remain unknown. The most useful next research step is a publication-vintage-safe independent probability signal, followed by a longer manually initiated forward book sample; no live order should be inferred from this report.
