# January 2027 Fed: conditional cross-venue payoff screen

Read-only snapshots on **10 December 2026, 07:21 UTC**. **No gross-positive basket was displayed at five or ten shares per leg.** No order was placed. This is a Kalshi–Polymarket screen and does not establish SGX access or profitability.

The [Federal Reserve's 9 December statement](https://www.federalreserve.gov/newsevents/pressreleases/monetary20261209a.htm) set the target range to **4.00–4.25%**. [Kalshi `KXFED-27JAN-T4.25`](https://kalshi.com/markets/kxfed/fed-funds-rate/kxfed-27jan) pays YES if the **upper bound exceeds 4.25%** after the 27 January meeting. The [Polymarket January decision event](https://polymarket.com/event/fed-decision-in-january-20260729233815502) has five exhaustive ordinary decision brackets: 50+ bp decrease, 25 bp decrease, no change, 25 bp increase, 50+ bp increase. Its rules measure the upper-bound **change** from the level immediately before that meeting. Given no intervening emergency rate change, Kalshi YES corresponds to either Polymarket increase bracket, while Kalshi NO corresponds to the other three.

The [scanner](../../scripts/fed_cross_venue_probe.py) reads Kalshi's current bid ladders and [Polymarket CLOB order books](https://docs.polymarket.com/market-data/prices-order-books), walks the **opposite bid** to price each Kalshi ask, and walks displayed Polymarket YES/NO asks. It requires full displayed size on every leg and exact event/bracket labels and rule text. The venues were queried sequentially over roughly one second, not as an atomic transaction. All prices below are **gross**, before both venues' fees, network/transfer costs, slippage, cancellation and capital lockup.

| Basket under ordinary decision states | Five-share cost for $1 terminal floor | Ten-share cost for $1 terminal floor | Gross result |
| --- | ---: | ---: | ---: |
| Kalshi YES + Polymarket three non-hike YES brackets | $1.037 | $1.037 | −3.7¢ |
| Kalshi NO + Polymarket two hike YES brackets | **$1.003** | **$1.003** | **−0.3¢** |
| Polymarket five YES brackets | $1.020 | $1.020 | −2.0¢ |
| Kalshi YES + Kalshi NO | $1.020 | $1.020 | −2.0¢ |
| Cheapest single Polymarket YES + NO pair | $1.001 | $1.001 | −0.1¢ |

The scanner also priced five cross-venue Kalshi-side-plus-Polymarket-NO pairs. Their cheapest cost was **$1.010**. Every one of the **14 screened structures** had nonpositive gross margin. The [five-share result](fed-cross-venue-size-5.json) and [ten-share result](fed-cross-venue-size-10.json) retain each leg's displayed cost and capture timestamp. The ignored raw public-data snapshots have SHA-256 `633f1ecb8c96bc51c0e528c559c2b8f94b4fa487bfc5603eae3971dcdd53cdd4` for five shares and `e874d8669f8744a2da4168cba741093b0405885bb0e4b36667a47decdeebab05` for ten shares.

**This is conditional payoff matching, not an unconditional arbitrage proof.** An unscheduled rate change before the January meeting would break the fixed-4.25% versus pre-meeting-change mapping. The venues also word their no-statement and expiry contingencies differently. A future positive screen would first require those states in its payoff table, refreshed rules, firm depth at both venues, all fees, practical cross-venue funding and evidence that every leg could be filled at the frozen prices. This screenshot-like API capture proves none of that.

Replay the exact captured five-share response without network calls from the repository root:

```powershell
py -3 -m scripts.fed_cross_venue_probe --size 5 --raw output/sgx-discovery/fed-cross-venue/january-2027-fed-20261210T072124404704Z-raw.json
py -3 -m scripts.fed_cross_venue_probe --size 10 --raw output/sgx-discovery/fed-cross-venue/january-2027-fed-20261210T072150989563Z-raw.json
py -3 -m pytest -q tests/test_fed_cross_venue_probe.py
```

Running `py -3 -m scripts.fed_cross_venue_probe --size 5` instead collects a new read-only snapshot. The raw files live under ignored `output/` and are not redistributed in the PR. The JSON reports contain derived prices but cannot independently reproduce the books without reacquiring or supplying the matching raw snapshots.
