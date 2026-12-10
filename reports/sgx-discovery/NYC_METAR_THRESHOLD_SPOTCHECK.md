# Live KLGA threshold spot check: no obtainable price

Read-only capture at **10 December 2026, 07:13:26 UTC**. This is one prospective snapshot of a Polymarket NYC weather event, not a profitability backtest or an SGX market. **No order was placed and no executable edge was found.**

The [December 10 contract](https://polymarket.com/event/highest-temperature-in-nyc-on-december-10-2026) defines the daily high using **routine** KLGA METAR reports. It uses the `T` remark's tenths of a degree Celsius when present, converts to whole Fahrenheit by its specified rounding rule, and excludes SPECI reports. Its correction, fallback and resolution provisions mean an observed temperature can later be revised. The [Aviation Weather Center API](https://aviationweather.gov/data/api/) publishes the source observations; its observation timestamp is not itself the publication timestamp.

At capture, two qualifying reports for the NYC local day had been retrieved. The highest was **44°F** after contract rounding, last observed at **06:51 UTC**. Thus a current, uncorrected daily high could no longer land in **41°F or below** or **42–43°F**. The [spot-check script](../../scripts/nyc_metar_threshold_probe.py) fetched both YES and NO books for those brackets at **five shares**. In both books there was **no NO ask** and **no YES bid** at that size. The first route would buy NO directly; the second would require funding a YES/NO pair and selling YES, retaining NO. Neither had a displayed counterparty, even before fees or correction risk. [Polymarket's position documentation](https://docs.polymarket.com/concepts/positions-tokens) describes a fully backed YES/NO pair; this spot check did not attempt a split or sale.

The [machine-readable result](nyc-metar-threshold-2026-12-10.json) records book timestamps, bracket questions and missing sides. The ignored raw public-data capture is `output/sgx-discovery/nyc-metar-threshold/2026-12-10-raw.json`, SHA-256 `abbd6a381a2247f3dd57fdfa30b7c0c1291fc50a308b0e31c7f4b07b02203277`. The METAR and book calls were sequential, so their receipt times are not a synchronized exchange snapshot. The source's report publication latency was not measured. One no-quote observation cannot rule out an occasional later opportunity.

To repeat a current-day read-only check from the repository root:

```powershell
py -3 -m scripts.nyc_metar_threshold_probe 2026-12-10
py -3 -m pytest -q tests/test_nyc_metar_threshold_probe.py
```

Future days require passing the new local event date and verifying that its Gamma rules still match this parser. A credible algorithm would predeclare the observation rule, timestamp source availability, record both executable sides and depth, include fees and settlement corrections, and follow a series of **new independent days**. This spot check establishes none of those trading outcomes.
