# Hormuz transit-call thresholds: relevant underlying, no parity quote

Read-only capture **10 December 2026, 07:37 UTC**. **No gross-positive nested-threshold hedge was displayed** in the active [31 January 2027 Strait of Hormuz market](https://polymarket.com/event/7-day-average-ship-traffic-through-the-strait-of-hormuz-on-january-31). No order was placed. This is a Polymarket contract, not a published SGX REO specification.

This event settles six separate YES/NO markets at thresholds **2+, 3+, 4+, 5+, 6+ and 7+** for the **7-day moving average of Strait of Hormuz transit calls** on 31 January 2027. The contract says the [IMF PortWatch chokepoint chart](https://portwatch.imf.org/pages/cb5856222a5b4105adc6ee7e880a1730) rounded value controls settlement, with a rounded downloadable-file fallback, publication delay and data-integrity provisions. The markets have the **same written resolution rule** but are nested thresholds, **not** a mutually exclusive complete-set event. They are tagged geopolitics, currently a [fee-free category](https://docs.polymarket.com/trading/fees).

For any lower threshold `L` and higher threshold `H`, **YES(L) + NO(H)** pays at least $1 across every shared final value: below `L`, between `L` and `H`, and at or above `H`. The [read-only parity scanner](../../scripts/hormuz_threshold_parity.py) priced all **15** such pairs at **five-share displayed depth**, both by direct YES/NO asks and by a funded split/sale of the higher YES. **Zero of 30 priced paths** had a positive gross margin. The best was **−28¢ per $1 payoff**, on 6+ YES with 7+ NO. Order-book timestamps for that pair spanned about **7.1 hours**; a last-update timestamp alone does not prove an order vanished, but sequential API responses do not establish atomic fills.

The [full pair ledger](hormuz-threshold-parity.json) preserves each cost, path and timestamp spread. Ignored raw Gamma/CLOB response: `output/sgx-discovery/hormuz-threshold/hormuz-20261210T073725857309Z.json`, SHA-256 `6b46ffb265fe179c2b428a73452a1e36074734b296bc9027d5f66724886f1fba`.

The independent [PortWatch public ArcGIS dataset](https://services9.arcgis.com/weJ1QsnbMYJlCHdG/arcgis/rest/services/Daily_Chokepoints_Data/FeatureServer/0) identifies Hormuz as `chokepoint6`. At capture, its latest record was **6 December 2026**, and the last seven daily `n_total` values averaged **2.714** before chart rounding. That is a historical observation, **not** an as-of publication-vintage guarantee or a forecast of 31 January. The ignored 14-row source response is `output/sgx-discovery/hormuz-threshold/hormuz-portwatch-latest14.json`, SHA-256 `88ff76ce340c78367676e57ad334f8a196ee924b388114f7b5604459879f33fe`.

The Gamma series `hormuz-transits-neg` currently lists **12 closed 2026 events and two open events** (December and January). These are unusually relevant historical candidates for a **contract-matched** probability test, but they are **not one homogeneous contract vintage**. Earlier events used broad interval brackets, some specified finalized unrounded values and a seven-day fallback, whereas the current January event uses rounded chart values, 2+ through 7+ thresholds and a fourteen-day fallback. Several April dates also overlap in the underlying traffic window. The next study must version every rule, use only PortWatch data demonstrably available before a frozen historical signal, and compare with contemporaneous market prices and executable depth. The [earlier Malacca freight model](README.md) is a different chokepoint and daily metric; its scores cannot substitute for this Hormuz contract. SGX transfer will still require SGX's final published terms and firm negotiated quotes.

Replay the saved snapshot from the repository root:

```powershell
py -3 -m scripts.hormuz_threshold_parity --raw output/sgx-discovery/hormuz-threshold/hormuz-20261210T073725857309Z.json
py -3 -m pytest -q tests/test_hormuz_threshold_parity.py
```
