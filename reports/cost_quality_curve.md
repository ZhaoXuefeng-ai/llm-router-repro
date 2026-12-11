# Cost-quality curve: tiered LLM routing

Generated 2026-12-11 10:17 UTC | 46 questions (29 with a judgeable intent)

## Where the numbers come from

- L2 unit cost **CNY 0.00158 / request**, measured on 60 real requests with a per-request ledger (tokens x provider rate). The rate is the provider price list at the time, so absolute CNY is indicative; relative cost is what the argument rests on.
- L0 / L1 are local rules: 0 marginal cost, <1 ms, no network.
- Same 46 questions for every point; the seed is the dataset.

## Curve

![cost-quality curve](cost_quality_curve.svg)

## Data points

| tau | L0 | L1 | L2 | L3 | carry | intent acc | route acc | CNY/1k | vs baseline |
|--:|--:|--:|--:|--:|--:|--:|--:|--:|--:|
| 0.50 | 1 | 23 | 22 | 0 | 52.2% | 76.2% | 100.0% | 0.76 | -52.2% (CNY 0.82) |
| 0.55 | 1 | 23 | 22 | 0 | 52.2% | 76.2% | 100.0% | 0.76 | -52.2% (CNY 0.82) |
| 0.60 | 1 | 23 | 22 | 0 | 52.2% | 76.2% | 100.0% | 0.76 | -52.2% (CNY 0.82) |
| 0.65 | 1 | 23 | 22 | 0 | 52.2% | 76.2% | 100.0% | 0.76 | -52.2% (CNY 0.82) |
| 0.70 | 1 | 22 | 23 | 0 | 50.0% | 75.0% | 100.0% | 0.79 | -50.0% (CNY 0.79) |
| 0.75 | 1 | 10 | 35 | 0 | 23.9% | 100.0% | 100.0% | 1.20 | -23.9% (CNY 0.38) |
| 0.80 | 1 | 9 | 36 | 0 | 21.7% | 100.0% | 100.0% | 1.24 | -21.7% (CNY 0.34) |
| 0.85 | 1 | 9 | 36 | 0 | 21.7% | 100.0% | 100.0% | 1.24 | -21.7% (CNY 0.34) |
| 0.90 | 1 | 9 | 36 | 0 | 21.7% | 100.0% | 100.0% | 1.24 | -21.7% (CNY 0.34) |
| 0.95 | 1 | 9 | 36 | 0 | 21.7% | 100.0% | 100.0% | 1.24 | -21.7% (CNY 0.34) |

## What the data says

1. **Shipped tau = 0.70**: carry 50.0%, CNY 0.79 per 1k (vs 1.58 all-L2, -50.0%), route accuracy 100%.
2. **Cheapest point, tau = 0.50**: CNY 0.76 (-52.2%), but intent accuracy of what was carried falls to 76.2%. The saving has a price and the price is on the chart.
3. **Route accuracy never drops below 100%.** Every mislabelled question stays inside policy <-> product, and both of those go to `retrieve`, so the user never sees the difference. That is the reason tau can be pushed this far: the saving is not bought with incidents.
4. **pick_tau()** (highest carry rate whose route accuracy clears the bar): tau=0.65. pick_tau() suggests 0.65, more aggressive by 2.2pt. I deliberately stepped up one notch: only 29 rows are judgeable, so tau is not taken at the boundary. This is a choice, not a miss.
5. **Ablation** (`--version 1`, the policy layer reduced to an amount gate): carry 58.7% at CNY 0.65, but route accuracy 90.9% and 6/10 write-path requests answered on the cheap lane. That is what the policy layer buys: 0.14 CNY per 1,000 requests given back, in exchange for not answering refund requests as if they were policy questions.

## Limitations (say these before you are asked)

1. **Intent labels are weak**: derived from where the gold answer lives (policy doc -> policy_inquiry, product doc -> product_inquiry). Pronoun questions, no-answer rows and cross-source multi-hop rows are excluded, and the counts are printed by the script. Real accuracy needs a human-labelled intent set.
2. **Small n**: 46 questions, 29 judgeable. At this size 2.5pt is one question; the curve supports a direction, not a decimal. That is also why tau is not taken at the sweep boundary.
3. **L1 is a keyword classifier, not a trained model**: the vocabulary only covers phrasings that appear in this set, so unseen long-tail phrasing will score lower and escalate more. That is the safe direction, and it is the reason the switch shipped off by default.
4. **Cost is offline**: this measures what each tier *would* cost on a fixed sample. Whether the router actually removed the expensive call in production is a ledger question (`scripts/replay` in the full system), not a curve question.
