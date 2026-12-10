# Winning-Trader DNA: actual Polymarket fills and future behavior

Research snapshot: 10 December 2026 (Asia/Singapore). This is a separate, read-only track in draft PR #1. It tests **selective liquidity provision** as a hypothesis using actual historical maker fills. It does not send orders or assert a deployable edge.

## Source and reproducibility

The source is Akey, Grégoire, Harvie and Martineau's free [Polymarket Users dataset](https://huggingface.co/datasets/vgregoire/polymarket-users), revision `91ddb961b090de18fd79e79edd8fa15f36ca11b9` (v1.2; processed dataset licensed CC BY 4.0). The [data guide](https://www.vincentgregoire.com/polymarket-users-data/) describes reconciled end-user addresses, UTC timestamps, mark-to-market P&L and the right-boundary convention. The [methodology](https://www.vincentgregoire.com/polymarket-users-data/methodology/) explains fees, spread-adjusted variants, category classification and suspected wash trading. The [trade schema](https://www.vincentgregoire.com/polymarket-users-data/datasets/trades/) defines the maker/taker fields.

```powershell
python -m pip install -e ".[research]"
python -m marketlens.winning_trader collect
python -m marketlens.winning_trader features
python -m marketlens.winning_trader study
```

`collect` fixes a SHA-256 calendar-day sample before reading outcomes: `sha256("marketlens-winning-trader-dna-v1:" + ISO date)`, first four bytes modulo seven equals zero. It spans 2023-01-01 through 2026-03-29 and chooses 163 days (47 in 2023, 48 in 2024, 53 in 2025, 15 in 2026 Q1). The local archive is 4.25 GB. The committed [source manifest](winning_trader_source_manifest.json) records every source path, byte size and SHA-256; later stages verify the local files against it. This is a calendar sample, so specific event types and active trading days can still be unevenly represented. For 2026, memory limits require an additional deterministic one-in-eight fill sample selected by `hash(trade_id,timestamp,maker_address) % 8 = 0`; prior-flow features still use all fills on each sampled day. This was set before inspecting 2026 markout outcomes, and the fixed rule is evaluated on that smaller confirmation sample. The source files and derived fills stay under ignored `output/`; only code, tests, the source manifest and this report belong in Git.

`features` computes per-token prior 5-minute taker flow, prior volume and trade count, and prior 1-hour count and price volatility. It excludes fills at the same timestamp from those prior windows. Each transaction row is retained: the on-chain transaction hash can occur on more than one fill and is not a unique fill ID. Source day files at least 120 MB are processed in token-hash shards to fit a 4 GB query cap; every trade of a token stays in the same shard, so the shard boundary does not truncate its windows. The future labels are first subsequent transaction prices at or after 5 minutes and 1 hour, capped at 10 and 70 minutes. A day with no qualifying future trade has a null label; no adjacent unsampled day is silently spliced in. The first hour of a sampled day also lacks prior-day activity, so its flow features are incomplete. 5-second and 30-second later observed transaction prices are used only for execution stress scenarios. The settlement payoff is for a **standalone hypothetical position held to resolution**; it is not the wallet's realized P&L and excludes inventory changes and fees.

Coverage of the 1-hour label itself is a result. A short-duration contract may resolve before another trade an hour later, and an illiquid token may never have one. The model's mean markout therefore describes fills with a qualifying later transaction, not every maker fill. The report gives both the total fill count and the valid 1-hour count for each cohort and year. A separate same-side check seeks a later trade with the **same taker buy/sell direction** as the maker's entry, which reduces a simple bid/ask bounce from alternating transaction sides. That check has its own, usually smaller eligible set and still does not prove a new trader could exit at that price or size.

`study` uses only 2023–24 sampled fills to classify wallets by maker share of executed dollar volume. It requires at least 20 sampled fills and $100 sampled notional, with maker-heavy at ≥75% and taker-heavy at ≤25%. It also splits wallets by their **prior** 2023–24 whole-wallet P&L (>1¢ profit, >1¢ loss, or flat), then measures their later P&L. These thresholds are study definitions, not the paper's exact full-history classifications. The authors' `pnl_change_monthly` supplies **whole-wallet** mark-to-market P&L, including trading outside sampled dates and both maker and taker activity. The source's month label contains a one-day shift; January labels are excluded at split boundaries. Thus the panel is an interior-period sensitivity, not exact calendar-year realized P&L. The terminal `user_pnl_summary` is used solely for an after-the-fact reconciliation check, never for prior winner selection. Full-sample `user_features` is not downloaded or used.

As a separate retrospective source check, the report ranks all positive terminal `user_pnl_summary.pnl_total` rows and measures how much positive P&L the top 1% hold. That full-sample statistic is excluded from every training and wallet-selection step; its definition may differ from the paper's reported concentration measure.

The fill rule is a standardized ridge regression with fixed regularization, trained on a prespecified 1-in-50 hash sample of 2023–24 fills that have a 1-hour markout. Inputs are trade price, maker buy/sell sign, earlier token trade counts and flow, and earlier price volatility. The current fill size is excluded because a passive quote cannot know the incoming order's size in advance. Neither eventual winner, future markout, future wallet P&L nor full-sample user features enters the score. The selected group is above the 75th percentile of **training scores**. That rule and threshold are held fixed in 2025 and 2026 Q1. It measures whether filled trades with observable characteristics were followed by favorable price moves; it does not learn which unfilled quotes to avoid.

## Results and evidence gate

**Decision: a repeatable transaction-price markout pattern appears in the sampled holdouts, but no executable or durable monetary edge is established.** The 2026 standalone settlement check moves slightly against the frozen rule, and historical order-book/queue evidence is absent.

The reproducible numeric artifact is `output/winning-trader-study/report.json`. Fill markouts are in USDC per share; multiply by 100 for cents. Its primary predictive contrast is the frozen-rule selected fill mean minus the all-maker-fill mean in each year, with an event-clustered interval that accounts for their overlap. Intervals are descriptive normal approximations and do not adjust for trying multiple ideas. The report also includes category, executed token-price band and maker buy/sell slices. A sale of a low-priced token is economically different from a purchase of that token, so price-band results must be read together with side. Category slices use the authors' model-assigned categories.

The terminal source check finds that the top 1% of **764,424 positive-P&L wallets** hold **76.53%** of all positive terminal P&L, close to the authors' 76.5% headline. This uses the full-sample summary only as a retrospective check. Among wallets selected by 2023–24 sampled behavior, 3,858 were maker-heavy and 22,503 taker-heavy. Their mean 2025 interior-period whole-wallet P&L was **+$2,337** and **−$224** respectively, but both medians were **$0**. The maker-heavy group with positive *prior* P&L (2,294 wallets) had mean later P&L +$4,049; its 2025 median was only **$0.014**. These dollar means are highly skewed, not per-trade returns. The sampled prior-HHI sensitivity flags 35 maker-heavy wallets; excluding them leaves the remaining 3,823 maker-heavy wallets at mean **+$2,357** in the 2025 interior panel. The terminal-versus-monthly source check differs by more than 1¢ for 1,262 of 2,480,104 wallets (sum of absolute differences $7,383; maximum $2,092); those deltas are reported without using terminal information to choose prior winners.

| Holdout | Valid 1-hour marks / sampled fills | Frozen-rule lift in later trade price | Same-side later-trade lift | Standalone settlement-payoff lift |
| --- | ---: | ---: | ---: | ---: |
| 2025 | 9.04m / 28.05m | +1.739¢ [1.560, 1.918] | +2.776¢ [2.471, 3.082] | +0.059¢ [0.010, 0.109] |
| 2026 Q1 | 1.40m / 7.58m | +2.003¢ [1.800, 2.206] | +2.869¢ [2.574, 3.163] | **−0.030¢** [−0.059, −0.001] |

The 5-minute selected-minus-all lift is +0.137¢ in 2025 and +0.364¢ in 2026 Q1. The rule selected **74%** of 2025 and **86%** of 2026 sampled fills, compared with about 28% of 2024 fills: the fixed training threshold ceased to be selective as the market mix changed. The positive 1-hour result survives the same-side price check, but it is conditioned on a later transaction. The 2026 standalone-settlement contrast turns slightly negative. It therefore does not establish a durable position payoff, wallet profit attributable to these fills, or a quote that a new participant could have filled.

The category mix matters. In 2026, **5.73m of 7.58m** sampled fills are classified Crypto, yet only **0.37m** Crypto fills have a valid 1-hour mark. Crypto's eligible all-maker mean is **+14.57¢** versus **+0.14¢** for Finance. In the selected 2026 Finance slice, the standalone settlement-payoff mean is **−0.30¢** per fill versus **+0.06¢** across all Finance maker fills. These category figures are descriptive and the Finance labels are model-assigned. They provide no basis for projecting the overall Crypto-heavy lift onto SGX contracts.

| Evidence level | What this study can say | Required for the next level |
| --- | --- | --- |
| Observed history | Which sampled maker fills occurred; their subsequent transaction-price markouts; corrected reconstructed whole-wallet P&L by earlier maker share | Distinguish wallet P&L from an individual maker fill's payoff |
| Predictable unseen behavior | Whether the frozen 2023–24 pre-fill rule selects better **already filled** trades in 2025 and 2026 Q1 | Positive event-clustered holdout markout robust to price disadvantage and delay |
| Profit for a new participant | **Not established** by this archive | Historical quotes, depth, queue position, order cancellation and matching, fee/rebate version, size and inventory constraints |

One- and three-cent worse prices subtract $0.01 and $0.03 from the one-hour per-share markout. Delay results substitute a later *observed trade* price only when one exists. Neither stress represents a guaranteed attainable entry. Fill-size fractions for at least 10 and 100 shares, and observed transaction notional of at least $100 and $1,000, describe historical fills, not capacity available to a new order.

The v1.1 phantom-settlement P&L correction is included by the pinned v1.2 source. The v1.2 maker/taker P&L summary columns were removed because they did not reconcile for mixed-role traders, so this study does not reconstruct or claim role-specific realized P&L from those columns. The source flags but does not filter suspected wash trading. We compute a **prior sampled** counterparty HHI and separately report wallets with HHI ≥0.5 and at least 100 sampled fills; this is only a sensitivity check, not the authors' full-history wash flag. The Finance category is produced by a text classifier trained on Kalshi labels. A deterministic question sample includes Google and Meta weekly closing-price ranges, Japan GDP growth, and a Wells Fargo earnings-call phrase. The archive lacks contemporaneous settlement rule text. Finance-to-SGX transfer is blocked until actual terms and liquidity are reviewed. The full 12-question check is in the JSON report.

The monthly P&L panel is reconciled against the terminal summary in the JSON report. Any mismatch is shown rather than repaired using future information. Reconciliation, sampling, right-boundary dates, and absence of order-book data limit the conclusion even if a fill markout appears positive.


## Reviewer revalidation: unconditional, within-event comparisons

The one-hour markout improvement is conditional on a later observed trade; it
must not be used as a standalone trading-profit estimate. The extra reviewer
command evaluates **every recorded sampled fill with a known settlement**, even
if there is no later one-hour trade, and compares *selected* against *rejected*
fills within the same exact token and event, category, maker buy/sell direction, 0–10/10–50/
50–90/90–100¢ executed price band and time-to-close band. It reports
descriptive event-level confidence intervals only when both groups exist.

The reviewer uses the **unchanged coefficients and frozen threshold** from
`output/winning-trader-study/report.json`; it never trains on the holdout.
Historical market close times are used for retrospective matching, not as
features available to the original fill-selection rule. They are not
independently verified as original historical market-rule vintages.

From the writable checkout on Windows PowerShell:

```powershell
py -3 -m pip install -e ".[research,dev]"
py -3 -m marketlens.winning_trader collect
py -3 -m marketlens.winning_trader features
py -3 -m marketlens.winning_trader study
py -3 -m marketlens.winning_trader validate
py -3 -m pytest -q tests/test_winning_trader.py tests/test_winning_trader_validation.py
```

If the pinned 4.25 GB source sample already exists locally, `collect` verifies
and reuses it; it need not be redownloaded. After this change, existing derived
feature Parquet files without validated `.meta.json` sidecars are deliberately
regenerated. Feature outputs are reused only if the input SHA-256, transformation
source fingerprint, sampling parameters, output size and output SHA-256 match.
The `study` and `validate` commands refuse stale features; **run `features`
first after updating the branch**.

Inspect `output/winning-trader-study/validation-report.json`, especially:

- The selected versus rejected **unconditional** standalone settlement payoff
  (gross; excludes fees, inventory and any unrealized quote that never filled).
- How many of *all* fills received a valid one-hour markout in each category/year.
- The same-token / same-event / same-side / same-price-band / same-time-to-close matched
  comparison, plus the number of usable independent event groups.
- The `Finance` row, whose automatically classified markets are not a verified
  proxy for SGX's actual future contract specification.

No PR or model result establishes positive executable returns unless genuine
quote placement, unfilled orders, queue evidence, fees and inventory handling
are also accounted for. This reviewer step is a **post-fill historical validity
check**, not an exchange trading simulator or a promise of profitability.
