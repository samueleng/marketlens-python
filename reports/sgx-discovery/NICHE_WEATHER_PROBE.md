# Niche market probe: daily temperature brackets

10 December 2026. Exploratory research; **no profitable or executable strategy found**.

## Why this niche

The pinned [Polymarket Users v1.2 dataset](../../docs/winning_trader_source_manifest.json) has 434 New York City and 434 London daily-weather event records (2025 through March 2026 listings), with roughly 11 mutually exclusive temperature brackets per event. These are unusual contracts with a repeated independent outcome: one city-day, not one trade or one bracket, is the unit of evidence. Polymarket's [NYC example](https://polymarket.com/event/highest-temperature-in-nyc-on-march-20-2026) names LaGuardia/KLGA in its resolution source; the [London example](https://polymarket.com/fr/event/highest-temperature-in-london-on-march-20-2026) names London City Airport/EGLC and Wunderground. Exact historical rules and station data still require per-contract verification.

Weather is a **methodology proxy** for niche event contracts, not a known SGX product. [SGX's FY2026 annual report](https://links.sgx.com/FileOpen/2026%20SGX%20Annual%20Report.ashx?App=Announcement&FileID=905317#page=10) says it is studying prediction markets. The [9 December report](https://www.businesstimes.com.sg/singapore/singapore-exchange-aims-start-prediction-market-asia-first/) describes a possible Q1 2027 launch. [Trading Technologies](https://tradingtechnologies.com/support-updates/eex-support-for-fok-orders-hkex-data-center-failover-test-2026-and-more/) says the proposed REO contracts would initially register negotiated large trades through Titan OTC, with screen trading later, subject to approval. Public contract definitions, executable quotes and final rules remain unavailable.

## Frozen exploratory rule and measured result

The reproducible screen is [scripts/niche_weather_probe.py](../../scripts/niche_weather_probe.py). For each event, it keeps the **first observed** historical taker-bought `NO` print priced 80–95¢, with at least 10 shares, at least 24 hours before the local calendar day. It takes one bracket per city-day. It scores one share at the printed price, with zero fees, then separately subtracts 1¢ as an adverse-price sensitivity. We chose the price band and timing before looking at the resulting payoffs; the city pair was chosen after inspecting coverage, so this is still exploratory and not a pristine discovery/holdout test.

| Local event year | Independent events | Winning `NO` outcomes | Printed-price gross P&L | With 1¢ adverse price per share |
| --- | ---: | ---: | ---: | ---: |
| 2025 | 6 | 6 | +$0.91 | +$0.85 |
| 2026 Q1 | 19 | 15 | −$1.77 | −$1.96 |

The 2026 result is worse than 2025 despite more event observations. London alone lost roughly $2.00 with 1¢ adverse price across ten 2026 events. There were 2,303 price/size qualifying prints, but almost all were too close to the event day; only 25 distinct events passed the time rule. The [25-event ledger](niche-weather-ledger.csv) retains the signal timestamp, printed price, size and outcome. The sample covers only selected calendar days and ends in March 2026, so the 25 observations are not a random sample of all 868 listed events.

**This is not an executable backtest.** A trade print does not show a contemporaneous ask, queue, available order-book depth, a next-quote fill, or the price a new entrant could obtain. Even the 2025 positive row cannot establish a tradable edge. Venue fees, settlement disputes, capital lockup and access are omitted; the one-cent adjustment is a sensitivity, not a realistic complete cost model. The raw sample files are local under ignored `output/`; the script writes its event ledger to ignored `output/sgx-discovery/niche-weather-probe.json`. The pinned manifest SHA-256 in this run was `cd2825cab5733b6876dbf99dfc5554cd9e591b6711b1a6323e6e872067b6a93f`.

## Better next test

The potentially defensible algorithm is **station-specific forecast disagreement**: use only a forecast run known to be public before a fixed signal time, translate its calibrated distribution to the exact airport's settlement brackets, and trade only if its conservative probability exceeds the *actual executable ask plus all costs*. [Open-Meteo's Single Runs API](https://open-meteo.com/en/docs/single-runs-api) preserves individual ECMWF runs from March 2024. Its run timestamp is **initialisation**, not public availability; global-model output commonly arrives hours later. Its [Previous Runs API](https://open-meteo.com/en/docs/previous-runs-api) is useful for lead-time skill analysis but fixed lead offsets cannot by themselves prove which forecast was available at an arbitrary trade time.

Predeclare city, station, forecast vintage, calibration period, signal time, price limit and one-event exposure before evaluating new dates. Compare forecast accuracy against the same-time market, count all NO TRADE days, verify full book depth and fees, then test on genuinely new events. If SGX lists a commodity or freight contract instead, map this design to **its published settlement source and firm negotiated quotes** at launch, or to its exchange order book if screen trading later begins. Temperature-market performance cannot transfer by analogy.
