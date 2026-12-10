# Hormuz normalization across Kalshi and Polymarket: no positive displayed hedge

Read-only capture **10 December 2026, 07:54 UTC**. [Polymarket's normalization event](https://polymarket.com/event/strait-of-hormuz-traffic-returns-to-normal-byptptpt) lists January, March, June and December 2027 deadlines. [Kalshi's Hormuz normalization series](https://kalshi.com/markets/kxhormuznorm/kxhormuznorm-26mar17) lists approximately matching next-day deadlines. Both refer to IMF PortWatch's 7-day transit-call average, but their written thresholds and some timing terms differ.

Polymarket's currently published rule pays YES when its **rounded chart value is at least 60** for a date by the named deadline, starting at market creation. Kalshi's [public contract rule](https://api.elections.kalshi.com/trade-api/v2/markets/KXHORMUZNORM-26MAR17-B280101) says the reported average must be **above 60** after issuance and before its deadline in Eastern time. Under an ordinary shared date and an unambiguous source value, Polymarket YES covers at least as many traffic outcomes as Kalshi YES. The start date, date boundary, publication, revision and exceptional settlement clauses were **not** proved equivalent. Thus Polymarket YES plus Kalshi NO is only a **conditional payoff floor**, not a certified arbitrage.

The [read-only scanner](../../scripts/hormuz_cross_venue_probe.py) walked displayed books for five shares on each side. Each conditional basket cost more than $1 per $1 floor **before** Kalshi fees, slippage or any failed leg:

| Polymarket last date | Kalshi “before” date | Gross margin per $1 |
| --- | --- | ---: |
| 31 January 2027 | 1 February 2027 | −1.7¢ |
| 31 March 2027 | 1 April 2027 | −2.0¢ |
| 30 June 2027 | 1 July 2027 | −1.0¢ |
| 31 December 2027 | 1 January 2028 | −1.0¢ |

All four are **NO TRADE**. The [pair ledger](hormuz-cross-venue-normalization.json) preserves leg costs and capture time. Kalshi and Polymarket books were fetched in sequence, so even a positive displayed sum would require further work on rule states, synchronized depth, fees and achievable fills. No order was sent.

Ignored raw API response: `output/sgx-discovery/hormuz-cross-venue/normalization-20261210T075411844124Z.json`, SHA-256 `21e491ac86f083f08ad25b3e07cdfcbec0f329836081cf408fcc96b1fbdda78c`.

```powershell
py -3 -m scripts.hormuz_cross_venue_probe --raw output/sgx-discovery/hormuz-cross-venue/normalization-20261210T075411844124Z.json
py -3 -m pytest -q tests/test_hormuz_cross_venue_probe.py
```
