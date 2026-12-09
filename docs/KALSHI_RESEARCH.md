# Free historical and shadow validation for future SGX event contracts

Research snapshot: 9 December 2026, Asia/Singapore. This is read-only work on existing draft PR #1. It preserves the SVCCA implementation, Kalshi collector, SQLite evidence store, execution scenarios and bounded `shadow-once` capture. No orders, paid feeds or schedules were used. The exact-strike CPI base-rate model remains a **negative control**; its loss does not decide the other families.

## Decision

**No strategy has a repeatable, execution-supported monetary edge.** Three apparent gross nested CPI quote anomalies occur in two releases, but none survives the next *aligned* independent quote at assumed size-10 fees. A nontrivial Malacca count forecast improves retrospective 2025 Brier score, but the 2026 month-block interval crosses zero, original publication vintages are missing, and no matching tradable prices exist. Historical maker scenarios have no queue or fill proof.

`DATA BLOCKED` means a required authentic input could not be verified; it does **not** mean that the underlying economic hypothesis was falsified. A minute candle is a price observation, not proof that 1 or 100 contracts could be bought there.

## Algorithm inventory and evidence gates

| Family / proposed advantage | Required data and minimum coverage | Available evidence / implementation | Feasible inference and blocker |
| --- | --- | --- | --- |
| **A. Nested SVCCA:** deterministic payout inclusion | Same-source/date rules, paired asks, fee version, synchronized depth; 12+ months | `ContractSemantics` / `verify_implication`; 2023–26 Fed, CPI, CPI YoY metadata and two-day minute samples; one 2026 WTI ladder | Four-year gross/fee/latency price screen. No contemporaneous rule versions, synchronized depth or atomic fills. |
| **B. Exhaustive partition:** full outcome coverage | All tails/boundaries, source precision, void rules, all YES asks at once | `verify_partition`; 1,111 groups, 795 WTI cent-grid candidates | Structural candidate screen only. Zero candidates have an aligned valid full-ladder quote minute or historical semantics proof. |
| **C. Independent Fed:** public survey probabilities versus asks | Result timestamp before decision, exact upper-bound mapping, 12+ months | 27 official New York Fed xlsx files, 101 genuine distributions; Kalshi Fed outcomes/prices | 20 prior-survey future-horizon candidates, but no verified original result timestamp. Survey forecasts target-range **midpoint**; Kalshi settles **upper bound**. |
| **D. Independent CPI:** Cleveland nowcast plus prior error calibration | Original forecast values/publication times, exact headline/core and MoM/YoY match, 12+ releases | Current official historical chart JSON; Kalshi CPI/CPI YoY data | Current chart lacks authenticated original vintages. [Cleveland Fed says a long real-time history is unavailable](https://www.clevelandfed.org/our-research/indicators-and-data/inflation-nowcasting). |
| **E. WTI settlement:** futures curve versus contract | ICE delivery-month prices and rollover at decision, rule version, liquidity | 2023–26 metadata; all 2025 daily/weekly two-day candles; one 2026 daily ladder | Structural screens and liquidity audit. No free historical ICE curve matched to exact contracts and times; EIA spot differs. |
| **F. Maritime count forecast:** better transit distribution | Original dated/revisioned Malacca releases, matching market rules/prices, 12+ test months | IMF PortWatch 2019–24 training, 365 daily outcomes in 2025, 340 through 6 Dec 2026 | Retrospective forecasts under an **assumed** 14-day publication lag. No original vintages or matching Malacca contracts. Freight rates/delays are separate targets. |
| **G. Passive liquidity:** spread for supplying liquidity | Complete trades, bid/ask and queue/depth history, maker fee versions, 12+ months | 2025 Fed/CPI/CPI YoY/GDP/WTI quotes; complete trades for a subset; `passive_fill_evidence`, `shadow-once` | Spread/flow/adverse-selection observations and conditional maker/taker scenarios. No historical queue, size-at-price or fills. |

The [Kalshi historical-data guide](https://docs.kalshi.com/getting_started/historical_data) describes separate market and trade handoffs. Our collector checks historical and live endpoints, deduplicates, retains raw response JSON, SHA-256, source URL and collection time, and records errors/checkpoints. Local `output/` is ignored by Git because evidence files are large and source retrievals vary; this report preserves the numerical snapshot.

## Seven-family scoreboard

| Family | Calendar coverage / independent events | Forecast score or price finding | Conditional entries / P&L | Execution evidence, capacity and verdict |
| --- | --- | --- | --- | --- |
| **A Nested SVCCA** | 2023–26 metadata: 31 Fed, 47 CPI, 46 CPI YoY, 829 daily WTI, 158 weekly WTI events; quote coverage is much narrower | Fed **0/332** gross aligned pair-minutes; CPI **3/64,831** (two events), **2** pass assumed size-10 fee at signal; CPI YoY **0/107,188**; sampled 2026 WTI ladder **0/60,456** | **0** fee-positive next-aligned size-10 opportunities at 0/60/180 seconds; $0 under the no-entry rule | Historical semantic proof 0; atomic fills 0; capacity unknown. **`INCONCLUSIVE`**. |
| **B Exhaustive partition** | 2023–26: **1,111** groups, 795 WTI cent-grid candidates (637 daily, 158 weekly) | **0** verified historical partitions; **0** aligned full-ladder quote minutes; 0 observed below-$1 full baskets | No qualified entries; P&L unavailable | Historical tails/void rules and depth unavailable. **`DATA BLOCKED`**. |
| **C Fed independent pricing** | 27 xlsx files, 101 distribution horizons, 47 matching Kalshi event dates, 20 earlier-survey future-horizon candidates | **0** distributions pass publication-time and upper-bound mapping gate; no admissible Brier | No eligible pricing entries/P&L | Same-meeting results published later; earlier-horizon original release times unverified. **`DATA BLOCKED`**. |
| **D CPI independent pricing** | 2023–26 CPI/CPI YoY markets; current Cleveland chart has 162 top-level items | Original pre-release forecast vintages **0 verified**; independent Brier unavailable | No eligible entries/P&L | No original vintage/revision proof. **`DATA BLOCKED`**. |
| **E WTI independent pricing** | 2025: 405 daily contracts/27 events, 165 weekly/11; sampled 75-contract 2026 daily ladder | 2025 daily: **63/405** positive *final* volume; valid quotes in **45 contracts/8 events**, median spread **8¢**; 2026 nested ladder 0 gross violations | No settlement-matched probability; P&L unavailable | ICE curve, rollover mapping, historical rules and depth unverified. **`DATA BLOCKED`**. |
| **F Malacca counts** | 2019–24 training; 2025 **365** daily outcomes; 2026 **340** through Dec 6 | Frozen total-daily q90 = **232**: 2025 rolling NB Brier **0.240** vs seasonal **0.454**; 2026 **0.234** vs **0.264**, gain CI crosses zero | No matching market, so no trade P&L | No original publication vintages or prices. Retrospective signal, **`DATA BLOCKED`** for trading. |
| **G Passive liquidity** | 2025 six series; **45** first-window candidate marks with later quote, **1** strict trade-through | Near-close median spread: Fed **1¢**, CPI **4¢**, WTI **9¢**; after the one trade-through future bid moved **−11¢** | $1,000/size 10/0 delay: maker assumed 100% **19/−$0.85**, 25% **19/−$0.34**, 0% **0/$0**; taker **19/−$24.92** | 0 fills proven; queue, depth and capacity unknown. **`EXECUTION VALIDATION INCOMPLETE`**. |

Pair-minute counts are **not** independent bets. The CPI anomalies are two pairs at one 2023 April minute (41¢ and 17¢ gross) and one 2025 January minute (1¢ gross). At the first independent **same-minute-boundary pair** after each signal, none has positive assumed net size-10 edge. One pair lacks a qualifying later pair. Historical fee versions were not authenticated. Current settlement text is checked for same event, source template, close and secondary rule; a contemporaneous `ContractSemantics` manifest must pass `verify_implication`/`verify_partition` for mathematical proof. The 2026 WTI 60,456 observations come from **one sampled event**, not 60,456 independent oil decisions. Metadata counts elsewhere do not imply complete price coverage.

## Negative-control forecasts and shared execution basis

The exact-strike CPI base rate uses only earlier settled identical-strike outcomes, Beta(1,1) smoothing, a Wilson bound, and the first valid quote in the predefined final-hour window ending five minutes before close. Market midpoint is for **scoring only**. The 2025 data were examined during development and are exploratory; 2026 confirms the negative result without retuning.

| CPI year | Scored contracts / releases | Base-rate event-mean Brier | Market event-mean Brier | Base-rate improvement, 95% event-bootstrap CI |
| --- | ---: | ---: | ---: | ---: |
| 2025 | 51 / 12 | 0.189 | 0.107 | −0.081 [−0.139, −0.028] |
| 2026 | 49 / 11 | 0.323 | 0.053 | −0.270 [−0.444, −0.120] |

The 2025 signal-quote screen had 47 raw and 28 Wilson/fee-adjusted apparent edges. Independent later candles and shared cash/event caps reduce conditional entries. The CPI engine now evaluates both **$1,000 and $10,000** initial cash, sizes **1/10/50/100**, and a **10% per-event** commitment cap. All orders require an independent pre-close quote; no same-bar fill is used. Assumed taker fee is `0.07 × contracts × price × (1 − price)`, rounded up to cents. `optimistic_bound` uses next quote, zero added slippage, 100% assumed fill; `conservative` uses 60 seconds/1¢; `stress` uses 180 seconds/3¢/half-size. These are **conditional**, not observed executions or a monotonic worst-case ordering.

| 2025 CPI, $1,000 | Size 1 | Size 10 | Size 50 | Size 100 |
| --- | ---: | ---: | ---: | ---: |
| Next quote: entries / P&L | 9 / −$1.18 | 9 / −$11.43 | 9 / −$56.91 | 9 / −$113.77 |
| 60 s + 1¢: entries / P&L | 7 / −$0.91 | 8 / **−$9.60** | 8 / −$47.85 | 8 / −$95.64 |
| 180 s + 3¢ + half-size: entries / P&L | 0 / $0 | 7 / −$10.10 | 7 / −$50.44 | 7 / −$100.85 |
| 60 s realized max drawdown | $1.31 | $13.71 | $68.45 | $136.85 |

At $10,000, these 2025 entries/P&Ls match because the $1,000 case was not cash-bound. The 2026 size-10 60-second case has 19 conditional entries, **−$22.41** and $30.80 realized max drawdown at both capital levels. Full capital/size ledgers are local. Capacity at the historical displayed asks cannot be established from candles; 100-contract simulations do not prove 100 were available.

Passive scenarios use both capitals, all four sizes, entry delays 0/60/180 seconds, maker assumed fills 0/25/100%, and taker 100%. The signal is the first valid quote from one hour to five minutes before close. Entry uses the first **independent** quote after the delay; a later bid about 30 minutes after signal is a **hypothetical exit**. Stress doubles assumed fees and subtracts 1¢ from that future bid. At $1,000/size 10/0 delay, maker 100% P&L changes from **−$0.85** to **−$4.85**; taker from **−$24.92** to **−$30.33**. Baseline maker realized max drawdown is $2.02. The 0/60/180 maker baseline P&Ls are −$0.85/−$0.70/−$0.99; taker −$24.92/−$23.74/−$16.84. Each latency sees a different available subset (19/17/21 marks); these differences are not causal latency effects. The one trade-through is only a possible-fill clue. Historical maker fee version and later bid execution are also unverified.

## External source and point-in-time audit

The [New York Fed survey page](https://www.newyorkfed.org/markets/market-intelligence/survey-of-market-expectations) states that questions appear before each FOMC meeting while results/data appear about three weeks **after**, following minutes. The [Fed data hub](https://www.newyorkfed.org/markets/data-hub/) says one business day after minutes. The xlsx field `survey_release_date` dates the **questions**, not the public result. The question asks for the target-range **midpoint**, whereas inspected Kalshi contracts settle the **upper bound**. Translation would require historically confirmed range width and bucket-to-rate mapping. All 27 downloaded files retain URL, hash, path and HTTP metadata; the probed xlsx lacked a `Last-Modified` header. Prior-survey future-horizon distributions remain candidates until original publication time is independently established. No futures-derived model was used without a free, timestamped, contract-mapped historical futures curve.

The [Cleveland Fed page](https://www.clevelandfed.org/indicators-and-data/inflation-nowcasting) offers a current historical chart and describes daily updates. Its downloaded 7.7 MB JSON is a **present-day snapshot**, not a verified archive of what was public before each CPI release. We store its SHA and do not turn point estimates into arbitrary confident threshold probabilities.

WTI current contract language references **ICE front-month futures settlement**, with rollover. [CFTC-filed Kalshi terms](https://www.cftc.gov/sites/default/files/filings/orgrules/24/03/rules03042412315.pdf#page=9) identify the underlying. In 2025 daily WTI, only 63 of 405 contracts have positive *final* volume; valid two-day quotes appear in 8 of 27 events. Final volume is an audit descriptor, **never** an ex-ante strategy filter. EIA spot and generic spot volatility cannot substitute for the specified futures contract. A valid oil probability study needs exact delivery month/roll and archived ICE curve at each decision, then prior-only forecast uncertainty; option-implied probabilities need historical options data.

The [official IMF PortWatch layer](https://services9.arcgis.com/weJ1QsnbMYJlCHdG/arcgis/rest/services/Daily_Chokepoints_Data/FeatureServer/0) supplied 2,557 unique daily Malacca observations in 2019–25 and 340 in 2026 through Dec 6. Observation date does not prove publication time or lack of revision. The frozen design uses **2019–24 quantiles** q25/q50/q75/q90 for total, tanker, container and dry-bulk traffic; daily and complete Monday–Sunday weekly targets; training-constant, seasonal empirical, rolling empirical, Poisson and negative-binomial models. The 14-day lag is an assumption. Total daily q90 = 232 occurred on **55.6%** of 2025 dates and **34.1%** of 2026 dates, replacing the old trivial median target (362/365). The 2025 NB Brier gain over seasonal was 0.214 with 95% month-block interval **[0.147, 0.281]**; 2026 gain 0.030 with **[−0.046, 0.118]**. All **4 streams × 2 horizons × 4 quantiles × 5 models** are reported; no winner was chosen for deployment. 2026 is a partial-year retrospective confirmation. Weekly/vessel-specific scores, MAE and calibration bins are in machine reports.

The prior bounded, manually invoked `shadow-once` capture of `KXCPI-27NOV-T0.9` on Dec 9 returned **NO_TRADE** without an independently timed probability estimate. Visible book depth was instantaneous; no actual order/fill occurred. Repeating it requires an explicit command and starts no daemon.

## Reproduce each family

From the repository root on Windows, run `python -m pip install -e ".[research]"` for the free xlsx parser. The existing database is `output/kalshi-research.sqlite`; collection is resumable. The two-day quote window is **not** full lifetime history.

```powershell
$db = 'output/kalshi-research.sqlite'
# Rebuild settled economic ladders, preserving existing trades.
foreach ($year in 2023,2024,2025,2026) { python -m marketlens.kalshi_research --db $db collect --series KXFED KXCPI KXCPIYOY --year $year --sample-series KXFED KXCPI KXCPIYOY --selection all --skip-trades --lookback-days 2 }
python -m marketlens.kalshi_research --db $db collect --series KXWTI KXWTIW --year 2025 --sample-series KXWTI KXWTIW --selection all --skip-trades --lookback-days 2
python -m marketlens.kalshi_research --db $db collect --series KXWTI --year 2026 --sample-series KXWTI --selection all --event KXWTI-26NOV03 --skip-trades --lookback-days 2
# A: all stored eligible event ladders; B: all 2023–26 event groups.
python -m marketlens.kalshi_research --db $db nested-screen --output output/nested-screen
python -m marketlens.kalshi_research --db $db partition-screen --output output/partition-screen
# C, D and E: independent-source, publication and contract audits.
python -m marketlens.kalshi_research --db $db fed-source-audit --output output/sources/fed
python -m marketlens.kalshi_research --db $db cpi-source-audit --output output/sources/cpi
python -m marketlens.kalshi_research --db $db oil-source-audit --output output/sources/oil
# F: official count collection and frozen forecast evaluation.
python -m marketlens.kalshi_research --db $db portwatch --start 2019-01-01 --end 2025-12-31 --test-year 2025 --output output/portwatch-report.json
python -m marketlens.kalshi_research --db $db portwatch --start 2026-01-01 --end 2026-12-06 --test-year 2026 --output output/portwatch-report-2026.json
python -m marketlens.kalshi_research --db $db shipping-study --year 2025 --output output/shipping-study-2025
python -m marketlens.kalshi_research --db $db shipping-study --year 2026 --output output/shipping-study-2026
# G plus the losing control, coverage and regression suite.
python -m marketlens.kalshi_research --db $db passive-study --year 2025 --output output/passive-study-2025
python -m marketlens.kalshi_research --db $db research --year 2025 --output output/research-2025
python -m marketlens.kalshi_research --db $db research --year 2026 --output output/research-2026
python -m marketlens.kalshi_research --db $db audit --output output/kalshi-audit.json
python -m pytest -q
```

`nested-screen/opportunities.csv` records each gross pair-minute, assumed fee by size and next aligned 0/60/180-second result. `partition-screen/groups.csv` records every event and its rejection reason. `sources/{fed,cpi,oil}/report.json` and saved official source files retain provenance. `shipping-study-{year}/predictions.csv` holds each target/model probability/outcome; JSON reports include calibration, MAE, Brier and month-block intervals. `passive-study-2025/{candidates,ledger}.csv` includes capital, size, latency, fee, fill assumption and every conditional entry/exit. `research-{year}/` contains CPI scores, studies and capital/size ledgers. A modeled fill in any CSV is **not** exchange-confirmed.

## Experiment ledger and false-discovery control

The attempts are fixed in code and output: A all ordered threshold pairs × sizes 1/10/50/100 × delays 0/60/180; B every settled group and full aligned basket; C SPD panels for 2023–24 and Combined for 2025–26, genuine distribution rows only; D current official JSON as an availability audit; E daily/weekly ICE markets and the sampled 2026 threshold ladder; F the full **4 × 2 × 4 × 5** stream/horizon/threshold/model grid in both years; G **2 capitals × 4 sizes × 3 delays × (3 maker fill fractions + 1 taker) × 2 fee/slippage settings**. The CPI losing control was not retuned. All variants, losses and zero-entry cases remain in output reports/ledgers.

The 2025 CPI and shipping samples were seen during development and are exploratory. The 2026 shipping threshold stays frozen at the 2019–24 q90 value; no 2025 result changes it. A future success claim would require later untouched data, at least a year of authentic point-in-time inputs, event-clustered uncertainty surviving multiple-family selection, verified contract semantics and observed depth/queue execution. The 2026 primary shipping interval includes zero, and the CPI control confirmation is negative. There is no selected winning monetary model to correct for multiple comparisons.

For SGX, the transferable artifact is the **measurement procedure**: semantic proof, publication-time gates, provenance, shared cash/collateral accounting and bounded manual shadow capture. Kalshi outcomes, US release schedules, fees, liquidity and settlement rules cannot be transplanted as an SGX profit estimate. SGX specifications and history must be checked if its event contracts become available.
