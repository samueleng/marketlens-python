# Live niche screen: complete daily-temperature outcome sets

Read-only snapshot captured **10 December 2026, 06:45:58 UTC**. No orders were placed. **No gross price contradiction was found.** This is a screen of current Polymarket international contracts, not an SGX backtest.

## Payoff and price test

[Polymarket's negative-risk documentation](https://docs.polymarket.com/concepts/negative-risk) says exactly one named outcome in a standard complete event wins, and a NO position can be converted into YES positions on the other outcomes. Its [position documentation](https://docs.polymarket.com/concepts/positions-tokens) says 1 pUSD splits into a YES and NO pair; a winning YES pays 1 pUSD. Thus, subject to each event's exact terms, a complete basket of one YES in every temperature bracket has a $1 terminal payoff. A trader can theoretically buy that basket at asks or create it from collateral by splitting and converting, then sell it to bids. Sequential execution and onchain conversion are **not atomic with the order-book fills**.

The [public Gamma event API](https://docs.polymarket.com/api-reference/events/get-event-by-slug) supplied 79 active 11-bracket events for 11 December 2026. The [batch CLOB book API](https://docs.polymarket.com/api-reference/market-data/get-order-books-request-body) supplied 869 YES books. The script [weather_complete_set_scan.py](../../scripts/weather_complete_set_scan.py) sorts each side by price and walks displayed depth for **five shares per bracket**. It checks event/market activity, `negRisk`, token identity and minimum order size. The [event-level ledger](weather-complete-set-2026-12-11.csv) retains every result, including missing bid-side capacity.

| Funded direction | Events with all 11 legs at five-share depth | Gross-positive events | Best displayed result per $1 payoff/collateral |
| --- | ---: | ---: | ---: |
| Buy every YES at asks | 79 | **0** | Cost $1.053; gross loss **5.3¢** |
| Split/convert $1, sell every YES at bids | 4 | **0** | Proceeds $0.916; gross loss **8.4¢** |

These are **gross** figures: [current Polymarket weather fees](https://polymarket.com/fees), conversion/gas costs, changing quotes and any price impact are omitted. All worsen the shown economics. The 79 events and 869 books came from three sequential API batches, so this is not an atomic synchronized snapshot. It would be especially unsafe to call a future positive screen a fill or a risk-free realized profit without confirming every leg, fee, conversion, rules and final settlement.

The 8.7 MB raw public-data snapshot stays under ignored `output/sgx-discovery/weather-complete-set/2026-12-11-raw.json`. SHA-256: `6619bee4737a734924f2c3fbe78ba0609704ee3853aa900009c70e88b0a5b662`. Re-score it without network calls:

```powershell
py -3 scripts/weather_complete_set_scan.py 2026-12-11 --raw output/sgx-discovery/weather-complete-set/2026-12-11-raw.json --csv-out reports/sgx-discovery/weather-complete-set-2026-12-11.csv
```

This screen rejects a live **complete-set price** opportunity at this size and instant. It says nothing about a calibrated station-specific weather forecast, future quote changes, or contracts SGX might eventually list. As [Trading Technologies describes](https://tradingtechnologies.com/support-updates/eex-support-for-fok-orders-hkex-data-center-failover-test-2026-and-more/), the proposed SGX REO launch would begin with negotiated large trades rather than a screen order book, subject to approval.
