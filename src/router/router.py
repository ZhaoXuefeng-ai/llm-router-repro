"""
The router: one question in, one tier out
=========================================
    decide(question, *, enabled, tau, version) -> Decision

Decision order — the order *is* the design:

    0. switch off            -> L2   (byte-identical to "no router at all")
    1. empty question        -> L2   (let the downstream report it, don't swallow)
    2. risk signal           -> L3   (human review, never auto-answered)
    3. L0 rule hit           -> L0   (0 tokens, sub-millisecond)
    4. L1: no prediction / intent may not ride / money / conflict / conf < tau -> L2
    5. otherwise             -> L1

Risk runs *before* L0 because "transfer me to a human" is an L0 canned answer
but "refund me or I call a lawyer" must not be answered with a canned line.

Every escalation carries a `reason_code`. Without one, a rising expensive-tier
share has no diagnosis: is tau too strict, did the rules miss, or did a batch of
money questions arrive? A tiered router without reason codes is a fault surface
you cannot see.

Pure function. No model call, no DB, no clock, no logging side effects — the
ledger row is written by the caller, which is what makes the same question
produce the same routing decision in the sweep and in production.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import IntEnum

from src.router import policy, rules
from src.router.classifier import BaseClassifier, RuleIntentClassifier


class Tier(IntEnum):
    L0 = 0        # canned answer
    L1 = 1        # cheap lane: skip the LLM triage call
    L2 = 2        # the expensive model
    L3 = 3        # human review


TIER_LABELS: dict[Tier, str] = {
    Tier.L0: 'l0_rule',
    Tier.L1: 'l1_small',
    Tier.L2: 'l2_llm',
    Tier.L3: 'l3_human',
}


@dataclass(frozen=True)
class Decision:
    tier: Tier
    reason_code: str                       # ledger attribution; never the raw question
    intent: str | None = None
    confidence: float = 0.0
    source: str = ''
    answer: str | None = None              # L0 only
    review_required: bool = False          # L3, and any intent on the write path
    hits: tuple[str, ...] = field(default_factory=tuple)

    @property
    def tier_label(self) -> str:
        return TIER_LABELS[self.tier]

    @property
    def carried(self) -> bool:
        """Served without the expensive tier — this is the saving."""
        return self.tier in (Tier.L0, Tier.L1)


_CLASSIFIER: BaseClassifier | None = None


def _classifier() -> BaseClassifier:
    global _CLASSIFIER
    if _CLASSIFIER is None:
        _CLASSIFIER = RuleIntentClassifier()
    return _CLASSIFIER


def decide(question: str | None, *,
           enabled: bool = True,
           tau: float = 0.70,
           l0_enabled: bool = True,
           version: int = policy.CURRENT_VERSION,
           classifier: BaseClassifier | None = None) -> Decision:
    if not enabled:
        return Decision(Tier.L2, 'router_disabled', source='none')

    if not rules.normalize(question):
        return Decision(Tier.L2, 'empty_question', source='none')

    # 1. risk first: pressure / legal / money+instruction -> human
    risk = rules.match_risk(question, bilingual=(version >= 2))
    if risk:
        return Decision(Tier.L3, risk, review_required=True, source='rule')

    # 2. L0: meta questions only
    if l0_enabled:
        faq = rules.match_faq(question)
        if faq is not None:
            return Decision(Tier.L0, f'l0_hit:{faq.rule_id}', intent=faq.intent,
                            confidence=1.0, source='rule', answer=faq.answer,
                            hits=faq.patterns[:1])

    # 3. L1
    clf = classifier or _classifier()
    pred = clf.classify(question)
    if not pred.decided:
        return Decision(Tier.L2, 'l1_no_prediction', source=pred.source)

    escalate = policy.must_escalate(pred.intent, question,
                                   scores=clf.scores(question), version=version)
    if escalate:
        return Decision(Tier.L2, f'l1_escalate:{escalate}', intent=pred.intent,
                        confidence=pred.confidence, source=pred.source,
                        review_required=pred.intent in policy.MUST_ESCALATE,
                        hits=pred.hits)

    if not policy.l1_allowed(pred.intent, version=version):
        return Decision(Tier.L2, 'l1_intent_not_routable', intent=pred.intent,
                        confidence=pred.confidence, source=pred.source)

    if pred.confidence < tau:
        return Decision(Tier.L2, f'l1_low_confidence:{pred.confidence:.2f}<{tau:.2f}',
                        intent=pred.intent, confidence=pred.confidence,
                        source=pred.source)

    return Decision(Tier.L1, 'l1_confident', intent=pred.intent,
                    confidence=pred.confidence, source=pred.source, hits=pred.hits)


__all__ = ['Decision', 'TIER_LABELS', 'Tier', 'decide']
