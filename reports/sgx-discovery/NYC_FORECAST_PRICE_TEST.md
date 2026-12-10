# NYC airport-temperature forecast versus pre-event prices

Research completed 10 December 2026. **This candidate failed its first out-of-year market comparison. No profitable or executable strategy was established.** This is a Polymarket niche-market methodology test, not an SGX contract test.

## Frozen question and causal inputs

The unit is one NYC daily-high event, with mutually exclusive temperature brackets. The signal is **24 hours before the event day's midnight in New York**. The independent feature is the maximum of [Open-Meteo Previous Runs](https://open-meteo.com/en/docs/previous-runs-api) ECMWF IFS 0.25° hourly `temperature_2m_previous_day3` forecasts for that local day. Open-Meteo says each value was predicted 72 hours before its valid hour. Even the last event-day hour was predicted more than a day before the signal; an ordinary several-hour model publication delay would not cross the signal. This is an archived lead-time series, **not an independently timestamped original publication**, and the daily maximum combines values from different model runs.

The request used KLGA coordinates **40.7772422, −73.8726056**, Fahrenheit, `America/New_York`, and **2025-01-22 through 2026-03-31**. The returned model grid point was **40.75, −73.75**, so it is an airport-area forecast, not an observation at the sensor. The ignored raw response is `output/sgx-discovery/weather-forecast/nyc-ecmwf-ifs025-day3-2025-2026.json`, SHA-256 `c840d21c9af9ff892e0e75f913a7afe22f20448e982fad1f26c2148f36c1e405`. Re-request it from `https://previous-runs-api.open-meteo.com/v1/forecast?latitude=40.7772422&longitude=-73.8726056&start_date=2025-01-22&end_date=2026-03-31&hourly=temperature_2m_previous_day3&models=ecmwf_ifs025&temperature_unit=fahrenheit&timezone=America%2FNew_York`; a later archive response could differ.

The pinned [Polymarket Users v1.2 source manifest](../../docs/winning_trader_source_manifest.json) supplies settled event outcomes. Local source-manifest SHA-256: `cd2825cab5733b6876dbf99dfc5554cd9e591b6711b1a6323e6e872067b6a93f`. An event enters only with one winning bracket, a full nonoverlapping integer-Fahrenheit partition, and a forecast for its day. We fit a **single Normal residual bias and standard deviation** by likelihood on **340 settled 2025 events**, then froze the two parameters before scoring **89 events in 2026 Q1**: bias **+1.987°F**, standard deviation **4.025°F**. A model day is one outcome, regardless of the number of bracket markets.

For each holdout event, the [batch CLOB price-history endpoint](https://docs.polymarket.com/api-reference/markets/get-batch-prices-history) supplied hourly historical YES price points. We matched exact Gamma event and bracket sets, required every bracket market to be open at the signal, then used the **last point no later than the signal**, at most two hours old. We normalized its bracket prices to sum to one **only if the unnormalized sum was 0.85–1.15**. This is a forecasting comparison against indicative price history. The endpoint does not give the historical ask, bid depth, simultaneous fill, or a fee-adjusted entry. The 2026 Q1 Gamma input and price cache stay under ignored `output/`, SHA-256 `e65bc8d717ddf4eb7a3b0b6296da5637d7b581a2438e9c62970e838877aaef32` and `07e78ff5849dd216bc113cc735b8b313dd84ac1b820c43659260f18e3bb6e080` respectively.

## Results

| Check | Forecast | Same-time normalized market |
| --- | ---: | ---: |
| Matched 2026 Q1 event groups | 74 | 74 |
| Mean multiclass Brier, lower is better | **0.886** | **0.648** |
| Top bracket correct | **21/74** | **39/74** |

Forecast minus market Brier was **+0.238**: the forecast was worse. The exploratory paired event bootstrap 95% interval was **+0.160 to +0.318**; daily outcomes can share weather regimes, so this interval is not a claim of independent trials. The gap was positive in January (**+0.163**), February (**+0.406**) and March (**+0.151**). Ten otherwise complete price sets failed the 0.85–1.15 sum-quality rule, and five of 89 holdout events lacked an exact match or all-open brackets. Including all **84** complete price sets and normalizing regardless of the raw sum still gives a forecast-minus-market gap of **+0.244**. This sensitivity does not repair the questionable prices; it shows the negative finding does not hinge on the sum filter.

The [forecast report](nyc-forecast-report.json), [comparison report](nyc-market-compare.json), and [74-event ledger](nyc-market-compare.csv) expose the model, exclusions, timestamp ages and individual score differences. The 2025 fit score was Brier **0.886**; all 89 holdout forecast scores averaged **0.891**. Matching to market history narrows the holdout, so the comparison uses its own same-event Brier pair.

## Rule-version and execution limits

The examined [March 2026 NYC contract](https://gamma-api.polymarket.com/events/slug/highest-temperature-in-nyc-on-march-15-2026) names LaGuardia and Weather Underground. The [10 December 2026 contract](https://polymarket.com/event/highest-temperature-in-nyc-on-december-10-2026) instead specifies **routine KLGA METAR observations**, the `T` temperature remark, Fahrenheit conversion and explicit correction/fallback rules. A live weather-threshold algorithm must parse the *current contract's* exact rules and source; the 2026 Q1 comparison cannot simply be carried into December's rule version.

The model's 2026 Q1 scores have been inspected, so new feature choices tuned to these same days would be exploratory. Its probability vector was worse than the market even before spread, fees and slippage. **Reject this ECMWF-only 24-hour forecast as a trading candidate.** A selective station-observation latency hypothesis needs contemporaneous official publication timestamps and attainable NO asks with depth, followed by prospective settlement checks; it has no demonstrated edge here. SGX REO launch is currently described as negotiated large trades rather than a screen order book, subject to approval, so neither venue's execution can be inferred from the other.

## Reproduce locally

From the repository root with `output/winning-trader-data` populated from the pinned manifest and the two ignored raw source files present:

```powershell
py -3 -m scripts.nyc_weather_forecast_study
py -3 -m scripts.nyc_weather_price_collect
py -3 -m scripts.nyc_weather_market_compare
py -3 -m pytest -q tests/test_nyc_weather_forecast_study.py
```

The collector resumes its existing local cache; it only calls public read-only price history for missing eligible days. The raw 2026 Q1 Gamma event file was obtained from `https://gamma-api.polymarket.com/events?series_id=10005&limit=100&end_date_min=2026-01-01T00:00:00Z&end_date_max=2026-04-01T00:00:00Z`.
