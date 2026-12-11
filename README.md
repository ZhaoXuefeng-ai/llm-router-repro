# Tiered LLM routing: how much of the traffic can skip the expensive model?

A minimal, dependency-free reproduction of a cost-governance layer for an LLM
support agent, plus the two artifacts that make it defensible: a **threshold
sweep with a cost-quality curve**, and an **A/B of the policy layer** that shows
what the safety gate costs and what it buys.

No packages. Standard library only. Two commands regenerate every number below.

```bash
python3 scripts/sweep_tau.py        # threshold sweep, printed table
python3 scripts/cost_curve.py       # reports/cost_quality_curve.{md,csv,svg}
python3 scripts/gate_compare.py     # policy ablation on write-path probes
python3 -m unittest discover -s tests -v
```

## Result

| | carry rate | route accuracy | CNY / 1k requests |
|:--|--:|--:|--:|
| every request on the big model | 0% | — | 1.58 |
| **shipped: tau=0.70, policy v2** | **50.0%** | **100%** | **0.79** |
| same sweep, policy ablated (v1) | 58.7% | 90.9% | 0.65 |

Half the traffic is answered without the expensive call, at a cost of
**CNY 0.79 per 1,000 requests instead of 1.58** — and the ablation row is the
honest part: dropping the policy gate would save another CNY 0.14/1k while
sending 6 of 10 refund/cancel/return requests down the read-only path.

![cost-quality curve](reports/cost_quality_curve.png)

`route accuracy`, not intent accuracy, is the number that decides tau. The cheap
tier's job is to send a request down the right *path*; two intents that share a
path can be confused for free, and one that picks a different path is the
incident. On this set intent accuracy is 75% while route accuracy is 100% —
quoting only the first number would hide a router that is ready to ship.

## Architecture

```
question
   |
   v
+--------------------------------------------------------------+
| router.decide()                  pure, no IO, microseconds   |
|                                                              |
|  switch off? --------------------------> L2  (byte-identical |
|                                               to no router) |
|  risk: pressure / legal / money+instr --> L3  human review   |
|  L0: greeting, capability, hand-off ----> L0  canned answer  |
|  L1: keyword score + policy gate + tau --> L1  skip the LLM  |
|       |                                      triage call     |
|       +-- intent may not ride / money /                      |
|           intent conflict / conf < tau --> L2  big model     |
+--------------------------------------------------------------+
   |
   v
every decision carries a reason_code ("l1_escalate:amount_mentioned:300")
so a rising expensive-tier share is diagnosable, not mysterious
```

The router never imports the agent, the retriever or a model client: the whole
point of this layer is to *not* call a model, so it must stay importable and
testable with nothing installed. The integration point is one thin gate in the
orchestration layer, which is why swapping the policy changes one file.

## The incident this repo documents

A request that looked like a policy question, was answered on the cheap lane, and
had to be routed back to the expensive tier.

> "I want a refund to my original card."

Three things went wrong at once, and none of them is measured by accuracy:

1. **The keyword vote favoured the wrong intent.** `refund` scores 6 for
   `policy_inquiry`, `after_sales` scores 0 on the same sentence, so the request
   is labelled a policy question — the same words that make it cheap are the
   reason the cheap tier is wrong.
2. **The safety gate was written in the language the users do not write.** The
   money/action word lists were Chinese-only, while most of the traffic is
   English. So `我要退款` was escalated to a human and `I want a refund` was not.
   A gate that is correct in one language and silent in the other reports *zero*
   violations while violating constantly.
3. **A wrong answer and a wrong action look the same in the logs.** The reply
   read perfectly well. The user believed a refund had been filed. What
   eventually surfaced it was the *second* turn: "did my refund go through?" —
   a signal that does not exist anywhere in an offline answer-quality set.

The metric that finds this class of bug is not accuracy. It is the distribution
of escalation reason codes: if `after_sales` never appears in `l1_escalate`, the
rule is not protecting anything. `scripts/gate_compare.py` turns that intuition
into a count — write-path requests carried by the cheap lane, v1 vs v2.

The fix, in the order it has to happen:

| step | change | why in this order |
|:--|:--|:--|
| 1. stop the bleeding | `order_status` and `after_sales` never ride the cheap lane | a policy rule, not a threshold change: no amount of tuning makes a write path safe to guess on |
| 2. widen the gate | bilingual money + first-person action words, amounts in both currencies | the gate is the cheap tier's only defence against the language it was not written in |
| 3. fix the vote | on a near-tie, escalate; do not re-weight the keywords | re-weighting tunes one dataset, "take the stricter route" is a rule about acting |

Steps 1 and 2 cost carry rate (50.0% instead of 58.7%) and buy route accuracy
(100% instead of 90.9%). That trade is the whole subject of this repo.

## Decision log

**Keyword scoring before a trained classifier.** The first question is not "how
accurate can L1 be" but "how much traffic could leave the expensive tier at all".
A word list that is wrong in ways you can read off the screen beats a model that
is wrong invisibly, and it produces the confidence score the threshold needs on
day one. The trained model replaces it behind the same interface; the entry
condition is that its label space matches the intent set exactly, because a
model with offset classes returns confident garbage.

**A threshold, with the sweep written next to it.** tau=0.70 is not a round
number someone liked: the sweep's own suggestion is 0.65, and 0.70 is one notch
more conservative because only 29 of 46 questions are judgeable. Taking the
boundary value of a 29-sample sweep is how a parameter overfits to its own test
set. The comment lives next to the constant so the next person cannot "simplify"
it back to a round number without seeing the table.

**Policy in its own module, as pure functions.** "Who may ride the cheap lane" is
a business rule that changes for business reasons — a refund incident, a new
market, a legal review. If it is an `if` inside the decision function, every
change means re-reading the control flow, and the answer to "how many files?"
is "let me look".

**Escalate on conflict, do not re-weight.** When two intents are close, the tie
is evidence that the question is ambiguous, not that the weights are 2 points
off. Re-weighting hides the ambiguity; escalating hands it to the component that
can handle it.

**Ship with the switch off.** With the router disabled, `decide()` returns the
expensive tier for every input, including greetings and risk words, so wiring it
in is provably behaviour-preserving. That invariant is asserted in
`tests/test_router.py`, not inferred from reading the code.

## What is not here

- **The evaluation questions are de-identified.** 46 questions distilled from a
  support knowledge base, with weak intent labels derived from where the gold
  answer lives, not from human annotation. The label rule is in
  `scripts/sweep_tau.py` and the exclusions are printed on every run.
- **The `v1` policy is an ablation, not a checkout.** It is what the policy layer
  reduces to when the gate is removed, which is what makes the comparison
  meaningful. It is not presented as the original commit history.
- **The write-path probes are synthetic.** Ten hand-written requests. They show
  the gate closes on this class; they do not estimate a production incident rate.
- **Cost is offline.** The L2 unit cost came from a per-request ledger in the
  full system (60 requests, tokens x provider rate, CNY 0.00158/request). Whether
  the router actually removed the call in production is a ledger question, not a
  curve question — this measures what each tier *would* cost on a fixed sample.
- **Latency is not plotted.** The carried requests skip one model call of two
  (~1.3 s of a ~2.9 s median in the full system), but two points do not make a
  latency curve, and the cost axis already carries the argument.

Latency and correctness are separate claims. Conflating them is how a router gets
rolled back in week two.

## Layout

```
src/router/rules.py       normalise + the two-view matcher + L0 rules + risk signals
src/router/classifier.py  keyword scoring, confidence, the pluggable interface
src/router/policy.py      who may ride the cheap lane; escalation with reason codes
src/router/router.py      decide(): switch -> risk -> L0 -> L1 gate -> L2/L3
scripts/sweep_tau.py      threshold sweep: carry rate, intent acc, route acc, cost
scripts/cost_curve.py     md / csv / svg artifacts, stdlib only
scripts/gate_compare.py   v1 vs v2 on write-path probes, plus the cost of the gate
data/eval_questions.jsonl 46 de-identified questions with gold source provenance
data/write_path_probes.jsonl 10 bilingual refund/cancel/return requests
reports/                  generated: curve + table + gate comparison
tests/test_router.py      15 assertions, all on silent-failure modes
```

MIT. No company code, no customer data, no internal identifiers.

---

## 中文摘要

把一次真实踩过的坑做成可复现的最小仓库：**预算好的"这条可以给小模型"的请求，上线后被打回大模型。**

- 问题不是答错，是**答得太像**——退款请求被当成政策咨询在便宜通路上答了，用户以为已受理，隔天回来追问。离线的准确率看不出来，发现它的是**升级原因码的分布**（售后这类在 `l1_escalate` 里占比为零）和**二次追问**。
- 两道闸门：写路径意图永不进便宜通路（策略规则，不是调阈值）；金额 + 第一人称动作词双语拦截（原来的词表只有中文，而流量主要是英文）。
- 代价与收益都在表里：承接率 50.0%，每千次 ¥0.79（全走大模型 ¥1.58）；把策略层拿掉（v1）承接率 58.7%、每千次 ¥0.65，但路径正确率掉到 90.9%，10 条退款/取消请求有 6 条被直接答了。
- `scripts/gate_compare.py` 一条命令跑出改前/改后对比，`tests/` 里那条 `test_incident_regression` 就是给这个 bug 立的回归测试。
