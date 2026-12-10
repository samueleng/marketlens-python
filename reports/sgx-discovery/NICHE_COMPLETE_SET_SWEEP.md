# Niche multi-outcome sweep: a one-cent mirage

Read-only public-data sample captured **10 December 2026, 07:29 UTC**, followed by a focused check at **07:30–07:31 UTC**. **One gross-positive displayed basket appeared; it is loss-making after published taker fees. No profitable executable algorithm was established.** No orders were placed. This is a Polymarket research proxy, not an SGX trading result.

## Search and coverage

The [sweep script](../../scripts/niche_complete_set_sweep.py) queried the [Gamma events API](https://docs.polymarket.com/api-reference/events/list-events) for the **first 100 active, open events by ascending volume** in each of four bands: $100–$1,000, $1,000–$10,000, $10,000–$100,000, and $100,000–$1 million. This is **400 selected listing rows**, not a random sample or a census of all Polymarket markets. It required a future event end date, `negRisk=true`, three to twenty active order-book markets, and valid YES tokens. **50 event groups** passed metadata selection, covering **341 YES books**. At five shares per leg, all 50 had complete displayed buy depth; **32** had complete sell depth.

The scanner walked every displayed level at the five-share size. A funded sell route would split $1 of collateral into one YES and one NO, convert the NO through [negative-risk conversion](https://docs.polymarket.com/concepts/negative-risk) into YES for the other named outcomes, then sell each YES. The conversion is atomic, but the **three order-book sales are separate**. Augmented negative-risk markets can have changing or unnamed outcomes, so a positive scan requires reviewing each event's full settlement partition. A book snapshot does not prove fills.

The [50-event ledger](niche-complete-set-ledger.csv) preserves every selected event and both directions. The [coverage report](niche-complete-set-sweep.json) records selection and raw-source SHA-256. Its ignored compressed raw snapshot is `output/sgx-discovery/niche-complete-set/niche-sweep-20261210T072908606279Z.json.gz`, SHA-256 `8cf289ea6ed531dc378c01dc5fc28ab4e6826284e7b5686e39306e588dab7b6b`.

## The sole gross-positive row

The [RC Deportivo A Coruña–Athletic Club event](https://polymarket.com/event/lal-dep-bil-2026-12-13) showed five-share YES bids of **29¢ home, 28¢ draw, 44¢ away**. The sum was **$1.01** against $1 of collateral, a **1¢ gross margin per share**. Its event has `negRiskAugmented=true`, but the published market rules name home, draw and away; ordinary 90-minute results select one, and cancellation/no-result provisions assign **draw YES** with the other two **NO**. That supports a complete three-way payoff under the reviewed rule states. It does not prove every possible clarification, onchain conversion, or executable fill.

The [focused read-only recheck](niche-candidate-recheck.json) returned the **same** three displayed bids twice, about two seconds apart. The book timestamps spanned **22.431 seconds** across legs. Those observations show a persistent display during the recheck, not an atomic three-leg sale. The ignored raw focused response is `output/sgx-discovery/niche-complete-set/lal-dep-bil-2026-12-13-20261210T073100952157Z.json`, SHA-256 `c5757fa2d0c3b803b76df7ad49e0b7dda029a31ecb368f7cfed24c40012007b2`.

## Fee test rejects it

[Polymarket's current fee documentation](https://docs.polymarket.com/trading/fees) gives sports taker fees of `shares × 0.05 × price × (1 − price)` on each fill. At the three bids, the unrounded fee is **3.2695¢ per share** in total. The conditional funded sale therefore has a **−2.2695¢ net margin per share** before conversion, gas, price movement or failed legs. At five shares, the displayed gross gain would be $0.05 but the estimated taker fees $0.163475, for **−$0.113475** before those additional costs.

Even the [maximum published taker rebate tier of 60%](https://docs.polymarket.com/programs/taker-rebates) would leave **1.3078¢** of fees per share and a **−0.3078¢** margin before conversion. That tier requires $75 million in 30-day weighted volume; we used it only as a favorable sensitivity, not as a user entitlement. A maker path would require resting orders and actual fills, which this screen has not demonstrated.

**Decision: NO TRADE.** This example shows why gross structural screens must pass rule completeness, synchronized depth, venue fees, operational conversions and fill evidence before a profitable algorithm can be claimed. A soccer outcome also offers no direct evidence for SGX's proposed event contracts.

## Fee-free geopolitics sensitivity

The same selection was repeated with Gamma's `tag_slug=geopolitics`, because [Polymarket currently lists geopolitics as fee-free](https://docs.polymarket.com/trading/fees). That listing returned **298 event rows** across the four volume bands; **six** future, open, three-to-twenty-outcome negative-risk groups qualified, with **46 YES books**. Five had full five-share sell depth. **None** had a positive gross buy or sell basket. The [geopolitics report](geopolitics-complete-set-sweep.json) and [six-event ledger](geopolitics-complete-set-ledger.csv) retain the coverage. Ignored raw snapshot SHA-256: `a66cd00c77e206f4ae65610096c0dfaf5051dd956e94eb69b1b9de25017f48cf`. This small, ascending-volume slice is not a category-wide proof that no opportunities exist.

## Replay

From the repository root, with the ignored raw files present:

```powershell
py -3 -m scripts.niche_complete_set_sweep --raw output/sgx-discovery/niche-complete-set/niche-sweep-20261210T072908606279Z.json.gz
py -3 -m scripts.niche_complete_set_sweep --raw output/sgx-discovery/niche-complete-set/geopolitics/niche-sweep-20261210T073522798665Z.json.gz --out-dir output/sgx-discovery/niche-complete-set/geopolitics
py -3 -m scripts.niche_candidate_recheck --raw output/sgx-discovery/niche-complete-set/lal-dep-bil-2026-12-13-20261210T073100952157Z.json
py -3 -m pytest -q tests/test_niche_complete_set_sweep.py
```

The full public API payloads remain ignored under `output/`. The PR commits derived ledgers and source hashes; it cannot independently recreate the exact displayed books without those snapshots or a new live capture.
