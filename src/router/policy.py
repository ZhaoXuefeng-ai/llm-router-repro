"""
Policy: who is allowed to ride the cheap lane, and what must escalate
=====================================================================
Every function here is pure — no state, no IO, no clock. That is the point: the
"may this request skip the expensive model" question is a *business rule*, and
business rules must be reviewable in one screen and changeable in one file.
If this lived inside `router.decide()`'s if-ladder, changing the policy would
mean re-reading the control flow; here it is one table.

    ALLOWED_INTENTS      intents whose mistake is cheap and reversible
    MUST_ESCALATE        intents whose mistake is a business incident
    must_escalate()      -> reason code | None

Three rules that do not bend, in priority order:

 1. Reading vs acting. `order_status` needs a tool lookup; `after_sales` can
    trigger a write (a refund). Sending either down a read-only path is not a
    wrong answer, it is a wrong *action* — the user believes something happened.
 2. Any explicit amount escalates. Money questions get the expensive model plus
    a human in the loop; a cheap tier does not get to guess about money.
 3. When two intents disagree, take the stricter one. The classifier returns a
    winner, but a *loser* on the escalation list still means "someone could act
    here" — so an OR over the score table, not just the winner. Escalation is
    one-way: it never demotes.

v1 vs v2
--------
`version=1` reproduces the first release, kept in the repo on purpose:

  * risk vocabulary and money/action words were Chinese-only, while the traffic
    is mostly English -> the gate never fired on the requests it existed for;
  * every intent was allowed to ride L1;
  * only an explicit amount escalated.

`scripts/gate_compare.py` runs the same probes through both versions, which is
how the fix is evidenced instead of asserted.
"""
from __future__ import annotations

import re

from src.router.rules import normalize

CURRENT_VERSION = 2

# How close a losing, escalation-class intent has to be before it blocks the
# cheap lane. 0.6 keeps near-ties ("refund" vs "退款政策") and drops passing
# mentions; tune it against your own set, and keep the number next to the rule.
CONFLICT_MIN_SHARE = 0.6

# Intents allowed on the cheap lane: all "read" intents, mistakes are reversible.
ALLOWED_INTENTS: tuple[str, ...] = ('chitchat', 'policy_inquiry', 'product_inquiry')

MUST_ESCALATE: dict[str, str] = {
    'order_status': 'intent_requires_tools',        # needs a live lookup
    'after_sales': 'intent_requires_write_path',    # may trigger a refund
}

# Numbers plus a currency marker. Deliberately narrow: "how much does it cost"
# is a price question, "300 usd" is an amount that belongs in an approval flow.
_AMOUNT_RE = re.compile(r'(\d+(?:\.\d+)?)\s*(?:美元|美金|元|块|usd|dollars?|\$)',
                        re.IGNORECASE)


def is_amount_mentioned(question: str | None, version: int = CURRENT_VERSION) -> float | None:
    """First amount in the sentence, or None. v1 only understood Chinese units."""
    prepared = normalize(question)
    if not prepared:
        return None
    m = _AMOUNT_RE.search(prepared)
    if not m:
        return None
    try:
        return float(m.group(1))
    except ValueError:                                  # defensive; regex guarantees it
        return None


def l1_allowed(intent: str | None, version: int = CURRENT_VERSION) -> bool:
    if version == 1:
        return intent is not None                       # v1: everything could ride
    return intent in ALLOWED_INTENTS


def must_escalate(intent: str | None, question: str | None, *,
                  scores: dict[str, int] | None = None,
                  version: int = CURRENT_VERSION) -> str | None:
    """Reason code if this request may not ride the cheap lane, else None.

    `version=1` is the **ablation**, not the history: the amount gate alone,
    with no intent list and no conflict rule. scripts/gate_compare.py runs both
    on the same probes, which is how the gate's contribution is measured
    instead of claimed.
    """
    amount = is_amount_mentioned(question, version=version)
    if amount is not None:
        return f'amount_mentioned:{amount:g}'

    if version == 1:
        return None

    if intent in MUST_ESCALATE:
        return MUST_ESCALATE[intent]

    # A losing intent on the escalation list still blocks the cheap lane, but
    # only when it is close to the winner. "I want a refund to my card" scores
    # policy 6 / after_sales 6 — a tie nobody should bet on. A question that
    # merely mentions a return in passing (26 vs 10) is a policy question, and
    # escalating it would buy nothing but cost.
    top = max(scores.values()) if scores else 0
    others = sorted(i for i, s in (scores or {}).items()
                    if i in MUST_ESCALATE and i != intent
                    and top and s >= CONFLICT_MIN_SHARE * top)
    if others:
        return f'intent_conflict:{others[0]}'

    # Note: "money word + first-person action word" (「我要退款」/ "I want a refund
    # to my card") is handled one level up, by the risk layer -> L3 with a human.
    # It is deliberately not duplicated here: two gates with different
    # destinations is how you end up with a request that escalates nowhere.
    return None


__all__ = [
    'ALLOWED_INTENTS', 'CONFLICT_MIN_SHARE', 'CURRENT_VERSION', 'MUST_ESCALATE',
    'is_amount_mentioned', 'l1_allowed', 'must_escalate',
]
