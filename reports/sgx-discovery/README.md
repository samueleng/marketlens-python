# SGX-relevant algorithm discovery: evidence and decision

Research snapshot: 10 December 2026 (Asia/Singapore). The [reported SGX proposal](https://www.businesstimes.com.sg/companies-markets/capital-markets-currencies/hedging-hormuz-prediction-market-contracts-could-land-sgx-q1-2027-sources) mentions interest rates, oil and freight, but SGX has not published final event-contract specifications in the sources reviewed. No SGX event-contract price or fill history exists in this research.

## Executive decision

- **BEST RATES ALGORITHM:** None qualified. A market-following favorite rule returned **+$0.36** in 2025 and **+$3.27** in 2026 in the central 10-contract quote scenario, but only **three conditional entries per year** and no historical depth or proven fills. Confidence: **inconclusive**.
- **BEST OIL ALGORITHM:** None qualified. The 5¢ reversal rule returned **+$3.53** in 2025 and **+$2.75** in 2026 in that scenario, from **one event in each year**. The 2025 signal has no entry after a 180-second delay. Confidence: **inconclusive**.
- **BEST FREIGHT ALGORITHM:** A rolling negative-binomial probability for Malacca daily vessel counts above **232** is the strongest *forecast research candidate*. It beat the seasonal baseline in 2025, but its 2026 uncertainty interval includes no improvement. There are no matched historical freight-event prices or verified publication vintages. Trading confidence: **inconclusive**.
- **OVERALL BEST CANDIDATE:** The freight count forecast merits the next independent test because it has hundreds of outcome days, but it is **not a deployable trading algorithm**.
- **VERIFIED EXECUTABLE PROFIT:** **NO**.
- **NEXT REQUIRED VALIDATION:** Obtain contemporaneous SGX contract and settlement rules, then prospectively record timestamped public observations, order-book depth and available quotes for the exact freight metric and rate/oil contracts. Freeze signals before observation and run a shadow study through independent events. Historical PortWatch publication vintages must be verified before counting prior forecasts as available at the claimed time.

## SGX-focused scoreboard

The rate and oil entry rules use the next quote after the signal and hold to settlement. The figures below use 10 contracts, 60 seconds of delay, 1¢ extra entry cost and the assumed fee. A conditional net figure assumes that quote had enough size; that is **unproven**.

| Category | Exact tested rule and proposed advantage | Independent coverage and signal quality | Historical opportunities and conditional net | Execution, drawdown and capacity | Confidence and SGX transfer |
| --- | --- | --- | --- | --- | --- |
| Rates | Buy the more likely side at the first eligible quote; hold to resolution. This is a market-following reference with **no identified inefficiency**. | 2025: 6 candidate events, 2026: 4. Market midpoint Brier 0.0005 / 0.0163 on these selected events; no independent forecast advantage shown. | 3 conditional entries each year; +$0.36 / +$3.27 after modeled costs. | No fill proven. Realized drawdown $0 (0% of $1,000) on this tiny winning subset. Depth unavailable, even at 1 contract. | **Inconclusive.** SGX rule, fees, liquidity and available counterparties unknown. |
| Oil | After a midpoint move of at least 5¢, buy the opposite side at the next quote; hold to resolution. Hypothesis: short-term overreaction. | One qualifying independent event in 2025 and one in 2026; no reliable forecast comparison possible. | One conditional entry each year; +$3.53 / +$2.75. The competing momentum rule lost −$4.78 / −$5.48. | No fill proven. Realized drawdown $0 on two wins, while 2025 reversal has no quote after 180 seconds. Depth and 50/100-contract capacity unavailable. | **Inconclusive.** WTI delivery-month settlement and SGX contract equivalence unverified. |
| Freight | Forecast whether Malacca daily vessel count exceeds the frozen threshold of 232 using a rolling negative-binomial model; no market entry rule is testable. Hypothesis: recent traffic regime beats stale seasonality. | 365 days in 2025 and 340 in 2026. Brier 0.2401 / 0.2340 versus seasonal 0.4544 / 0.2645. 2026 gain interval includes zero. | **0** matched event-market prices; net P&L and drawdown **not measurable**. | No quote, fill or position-size evidence. | **Inconclusive as trading.** Requires SGX contract metric/rules, timestamped publication history and prices. |

## Data actually available

| Category | Authentic local evidence | Trade or quote coverage | Critical gap |
| --- | --- | --- | --- |
| Fed rates | Kalshi `KXFED` current rule text, results, minute bid/ask candle closes | 2025: 8 events, 75 markets with minute candles, 8 markets with complete trade tape. 2026: 8 events, 77 markets with minute candles, 0 with complete trade tape. | No historical order-book depth; no verified historical rule versions or point-in-time futures-implied distribution. |
| Oil | Kalshi daily/weekly WTI event markets and current rules | 2025: 277 event groups, 312 markets with minute candles, 37 with complete trade tape. 2026: 245 event groups, 75 markets with minute candles, 0 with complete trade tape. | The vast majority of markets lack an observed quote in the decision window. No verified delivery-month futures curve or archived settlement-rule vintage. No comparable Brent series in this Kalshi store. |
| Freight | IMF PortWatch Malacca daily vessel counts, 2019-01-01 to 2026-12-06 | 2,897 observations; **0** matched freight event-market prices in the local Kalshi and strict Polymarket inventory. | 0 archived publication timestamps and 0 verified revision rows. No historical market P&L is computable. |
| Polymarket cross-check | Pinned v1.2 sampled maker fills; strict question-text candidates, not generic Finance labels | 424 rate-related markets (127 event IDs) and 187 oil-related markets (119 event IDs) in the metadata. 0 strict freight-metric questions. | No archived contract rules, quote depth or unfilled orders. 2026 fills are one-in-eight on 15 sampled days. |

The complete local [Kalshi contract inventory](../../output/sgx-discovery/kalshi-contract-inventory.csv) records exact question, underlying, current settlement rule, event group, result, trades, candles and completeness for each relevant series. It is generated under ignored `output/` because it is 12 MB. The committed [coverage table](coverage.csv) and [Polymarket text candidates](polymarket-text-candidates.csv) give reviewable counts and questions. A text match is **not** proof of settlement compatibility.

## Fixed rule tournament

The [runner](../../src/marketlens/sgx_discovery.py) evaluates three simple rules at the first valid completed bid/ask candle within 24 hours to 15 minutes before the scheduled close, one market per independent event. The next genuinely observed candle after a 60- or 180-second delay supplies a **hypothetical** entry ask; the signal candle itself is never used for entry. Candles have no depth, so these are conditional returns if a taker fill of the requested size were available. The rules are:

1. **Favorite reference:** buy YES when the observed midpoint is at least 50¢, otherwise NO.
2. **5¢ momentum:** follow a midpoint move of at least 5¢ from a quote 5 minutes to 6 hours earlier.
3. **5¢ reversal:** take the opposite side after that move.

All 432 rule/size/delay/slippage combinations are retained in the [scoreboard](strategy-scoreboard.csv) and [per-decision ledger](conditional-trade-ledger.csv), including failures and absent next quotes. Sizes are 1, 10, 50 and 100; entry slip is 0, 1 or 3¢ per contract. The central table below uses **10 contracts, 60 seconds and 1¢**. It models the [Kalshi 7% price-dependent fee formula](https://kalshi.com/fee-schedule) with per-order cent rounding; the actual historical fee version and any series exception were **not verified**. Each event has a $100 collateral cap and the portfolio has $1,000 cash, locked until resolution. Drawdown is on realized settlements; interim marked loss is unavailable.

| Category and rule | 2025 candidate events / conditional entries | 2025 net / realized drawdown | 2026 candidate events / conditional entries | 2026 net / realized drawdown | Judgment |
| --- | ---: | ---: | ---: | ---: | --- |
| Rates: favorite reference | 6 / 3 | +$0.36 / $0 (0% of $1,000) | 4 / 3 | +$3.27 / $0 (0%) | Market price itself forecasts outcomes well in the sparse sample; no independent edge or proven fill. At 3¢ slippage, 2025 has 0 valid entries. |
| Rates: 5¢ momentum or reversal | 0 / 0 | $0 / $0 | 0 / 0 | $0 / $0 | No qualifying signal at the fixed first-observation time. |
| Oil: favorite reference | 14 / 5 | **−$12.54 / $20.09 (2.01%)** | 1 / 1 | +$4.12 / $0 | Loses in 2025; 2026 has one event. |
| Oil: 5¢ momentum | 1 / 1 | **−$4.78 / $4.78 (0.48%)** | 1 / 1 | **−$5.48 / $5.48 (0.55%)** | Loses in both tiny samples. |
| Oil: 5¢ reversal | 1 / 1 | +$3.53 / $0 | 1 / 1 | +$2.75 / $0 | Two events total cannot establish repeatability; 2025 entry disappears with a 180-second delay. |
| No trade | All / 0 | $0 / $0 | All / 0 | $0 / $0 | Capital preserved. |

The [market-probability baseline ledger](forecast-baseline-ledger.csv) scores the observed midpoint against outcomes, one contract per event. The market midpoint Brier score was 0.0005 across six 2025 Fed events and 0.0163 across four 2026 Fed events, versus 0.25 for an uninformed 50% forecast. These are very small and selected samples, but they give no reason to claim the simple rules improve on the market's own forecast. Price-conditioned net P&L remains hypothetical because candle close quotes do not establish depth, queue or a fill.

## Other algorithm families and failures

- **Rates fair value:** The existing New York Fed survey audit has 101 distributions, but **zero point-in-time eligible distributions** for this comparison. A survey question date is not publication of its results; its target-range midpoint is also different from Kalshi's upper-bound settlement. A futures mean alone is not a threshold probability. No futures probability trade was backtested.
- **Oil fair value and volatility:** The stored contracts refer to WTI delivery-month futures settlements and rolling conventions. The local source audit has **zero** verified point-in-time contract-matched futures probabilities, and no historical delivery-month rule versions. An unrelated spot quote would give a false signal. No external-price trade was manufactured.
- **Nested thresholds:** Across 281 aligned Fed and 60,456 aligned WTI minute-pair observations, there were **zero gross price violations**. Historical settlement equivalence and synchronized executable depth remain unverified. The [partition ledger](partition-evidence-ledger.csv) inspected 757 groups: 542 current-text cent-grid candidates, **zero aligned full-ladder minutes**, zero executable basket proofs.
- **Restricted winning-trader scorer:** The frozen 2023–24 ridge score was applied to strict rate/oil question candidates in the sampled Polymarket data. In 2025, selected rate fills averaged **−0.057¢** standalone gross settlement versus **+0.474¢** for rejected fills; in 2026 Q1, **−0.864¢** versus **+0.171¢**. The 2026 selected-settlement coverage was only **65.7%**. The [fill ledger](polymarket-relevant-fill-ledger.csv) also exposes quantity weighting and one-hour label coverage. These are actual historical fills but do not establish a new participant's fill probability, net wallet P&L or SGX transfer.
- **Freight forecast:** The frozen q90 threshold of 232 Malacca daily vessels was selected from pre-2025 data. The rolling negative-binomial Brier score was **0.2401** versus **0.4544** seasonal in 2025 (365 days; month-block gain interval +0.1469 to +0.2806). In 2026 it was **0.2340** versus **0.2645** (340 days; interval −0.0464 to +0.1184). The [2025](freight-q90-2025-forecast-ledger.csv) and [2026](freight-q90-2026-forecast-ledger.csv) ledgers contain every primary forecast. These are retrospective forecasts under an assumed 14-day publication lag, with no matched tradable freight price.

## Reproduction and limits

Run `py -3 -m marketlens.sgx_discovery` from the repository root after preparing the existing local Kalshi SQLite database and pinned Polymarket feature files. This uses only local data and writes `output/sgx-discovery/report.json` plus complete local inventories. The committed [report](report.json) and ledgers are snapshots of that run. `py -3 -m pytest -q` verifies the code; the stale-feature test assertion fix from draft PR #3 is included on this branch so the suite passes.

Input fingerprints for this run: `output/kalshi-research.sqlite` SHA-256 `17a14d9e8e7aa1af02f90a5fd2749ef29d176edebcbce27bed8409d0547b5cc8`; [Polymarket source manifest](../../docs/winning_trader_source_manifest.json) SHA-256 `cd2825cab5733b6876dbf99dfc5554cd9e591b6711b1a6323e6e872067b6a93f`, dataset revision `91ddb961b090de18fd79e79edd8fa15f36ca11b9`. The run verifies derived feature caches against the pinned sample before reading them.

2025 and 2026 were already inspected in earlier research, so neither is a pristine unseen holdout. Kalshi current rule text is present, but **0 historical rule-version flags** are verified. The minute candles are not synchronized order-book depth. PortWatch has no verified publication/revision history. SGX's final rulebook, fees, access and launch date are unconfirmed. Accordingly, no ranked result here is an executable-profit claim.
