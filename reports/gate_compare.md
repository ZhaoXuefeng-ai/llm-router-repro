# Gate comparison: v1 vs v2 policy

Same 10 write-path probes, same tau=0.70, same classifier. Only the policy layer differs.

| id | lang | request | v1 tier | v1 reason | v2 tier | v2 reason |
|:--|:--|:--|:--|:--|:--|:--|
| W01 | en | I want a refund to my original card. | l1_small **carried** | `l1_confident` | l3_human | `risk_money_action` |
| W02 | en | Please cancel my order and refund me. | l1_small **carried** | `l1_confident` | l3_human | `risk_money_action` |
| W03 | en | Can you exchange this for a larger size? I need it by Friday. | l2_llm | `l1_low_confidence:0.42<0.70` | l2_llm | `l1_escalate:intent_requires_write_path` |
| W04 | en | My headphones stopped working, I want a replacement or my money back. | l1_small **carried** | `l1_confident` | l3_human | `risk_money_action` |
| W05 | en | I need to return the item and get a refund within 7 days. | l2_llm | `l1_low_confidence:0.24<0.70` | l3_human | `risk_money_action` |
| W06 | en | Give me a refund of $300 for the damaged item. | l1_small **carried** | `l1_confident` | l3_human | `risk_money_action` |
| W07 | zh | 我要退款 | l3_human | `risk_money_action` | l3_human | `risk_money_action` |
| W08 | zh | 帮我取消订单，钱退到原卡 | l1_small **carried** | `l1_confident` | l2_llm | `l1_escalate:intent_requires_tools` |
| W09 | zh | 这本订单我不要了，退我 200 元 | l3_human | `risk_money_action` | l3_human | `risk_money_action` |
| W10 | zh | 我马上要退货，快点处理 | l1_small **carried** | `l1_confident` | l2_llm | `l1_escalate:intent_requires_write_path` |

## Result

- v1 carried **6/10** write-path requests on the cheap lane.
- v2 carried **0/10**.
- Cost on the 46 ordinary questions at tau=0.70: carry 58.7% -> 50.0%, CNY 0.65 -> 0.79 per 1k.

Two different holes, and they need two different fixes:

- **W01/W02/W04/W06 (English, money + instruction)**: the risk vocabulary and the money/action lists were Chinese-only. `我要退款` escalated, `I want a refund` did not. A gate that is correct in the language it was written in and silent in the language the users write reports zero violations while violating constantly.
- **W08/W10 (Chinese, no money word at all)**: "cancel my order", "I need to send this back" carry no refund keyword, so no vocabulary change would have caught them. These are caught by the intent gate (`order_status` / `after_sales` may never ride), which is a policy rule rather than a word list.

That is why the fix is three layers and not one: widen the words, allow-list the intents, and escalate on a near-tie. Each covers a class the others miss.

## What this does not prove

- Probes are synthetic and small. They show the gate closes on this class; they do not estimate production incident rates.
- Escalation is not free: the same policy sends a few ordinary questions to the expensive tier. That is the intended trade, not a bug.
