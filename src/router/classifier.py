"""
L1 intent classifier: keyword scoring with an explicit confidence
=================================================================
The router can only route what it can score, so the cheap tier must emit a
`prob`. Everything here is a pure function of the question text: no model
weights, no network, no randomness — the same question always gets the same
answer, which is what makes an A/B run reproducible.

Why keywords before a model:
    the point of shipping L1 first is to measure *how much traffic could leave
    the expensive tier at all*. A word list that is wrong in ways you can read
    off the screen beats a model that is wrong in ways you cannot. The ONNX
    classifier drops into the same `BaseClassifier` interface later; it has to
    pass the same two admission tests (deps importable, label space ⊆ intents).
"""
from __future__ import annotations

from dataclasses import dataclass, field

from src.router.rules import keyword_hit, normalize, prepare

# Must stay identical to the intent set used downstream. Duplicated on purpose:
# importing the agent module would drag the whole model stack into a layer whose
# only job is to avoid calling a model. A test asserts the two lists agree.
ROUTER_INTENTS: tuple[str, ...] = (
    'product_inquiry',   # what the product is
    'policy_inquiry',    # what the rules are
    'order_status',      # where my parcel is  -> needs a tool
    'after_sales',       # return / refund / repair -> write path
    'chitchat',          # greeting, thanks, hand-off
)

# Scoring is by matched-length, so the longer, more specific phrase wins:
# 'return shipping' (15) beats 'return' (6), and 'shipping' (8) beats 'ship' (4).
KEYWORDS: dict[str, tuple[str, ...]] = {
    'product_inquiry': (
        '参数', '规格', '材质', '兼容', '尺寸', '重量', '电池', '续航', '颜色',
        '库存', '多少钱', '价格', '型号', '功率', '防水', '接口', '刷头', '寿命',
        '维护', '保养', '更换',
        'spec', 'specs', 'size', 'battery', 'battery life', 'charge', 'charging',
        'lifespan', 'life span', 'compatible', 'compatibility', 'weight',
        'price', 'material', 'dimensions', 'noise canceling', 'noise-canceling',
        'waterproof', 'replaceable', 'consumable', 'maintenance', 'replace',
    ),
    'policy_inquiry': (
        '政策', '规则', '运费', '包邮', '退货政策', '退款政策', '退款规则',
        '发票', '支付方式', '分期', '关税', '清关', '发货时间', '几天到', '多久到',
        '退货期限', '保修期', '免运费',
        'return window', 'return shipping', 'return policy', 'refund policy',
        'refund take', 'return', 'refund', 'shipping', 'shipping option',
        'shipping options', 'free shipping', 'warranty', 'defective', 'customs', 'tax',
        'invoice', 'payment', 'pay by', 'bank transfer', 'installment',
        'restocking fee', 'cancel order', 'cancellation', 'ship', 'delivery time',
    ),
    'order_status': (
        '订单', '单号', '物流', '快递', '配送', '发货', '到哪', '签收', '揽收', '运单',
        'tracking', 'tracking number', 'order number', 'order status',
        'where is my', 'shipment', 'carrier', 'eta', 'arrive',
    ),
    'after_sales': (
        '退换', '退货', '换货', '维修', '坏了', '质量', '破损', '漏发', '少发',
        '不要了', '申请退', '退款', '退回',
        'return the item', 'return it', 'send it back', 'exchange', 'replace',
        'repair', 'broken', 'stopped working', 'not working', 'defective item',
    ),
    'chitchat': (
        '你好', '您好', '谢谢', '在吗', '再见',
        'hello', 'hi', 'thanks', 'thank you',
    ),
}


@dataclass(frozen=True)
class IntentPrediction:
    intent: str | None
    confidence: float
    source: str                                   # 'rule' / 'null' / 'rule_empty'
    hits: tuple[str, ...] = field(default_factory=tuple)

    @property
    def decided(self) -> bool:
        return self.intent is not None and self.confidence > 0


class BaseClassifier:
    name = 'base'

    def classify(self, question: str | None) -> IntentPrediction:  # pragma: no cover
        raise NotImplementedError

    def scores(self, question: str | None) -> dict[str, int]:
        """Raw score per intent. The policy layer needs the losers too — see
        `policy.must_escalate`, which escalates when a *different* route scored."""
        return {}


class NullClassifier(BaseClassifier):
    """Never decides: every request falls through to the expensive tier."""
    name = 'null'

    def classify(self, question: str | None) -> IntentPrediction:
        return IntentPrediction(None, 0.0, 'null')


class RuleIntentClassifier(BaseClassifier):
    name = 'rule'

    def _match(self, question: str | None) -> tuple[dict[str, int], dict[str, tuple[str, ...]]]:
        prepared = prepare(question)
        if not prepared.compact:
            return {}, {}
        scores: dict[str, int] = {}
        hits: dict[str, tuple[str, ...]] = {}
        for intent, words in KEYWORDS.items():
            matched = tuple(w for w in words if keyword_hit(w, prepared))
            if matched:
                scores[intent] = sum(len(normalize(w)) for w in matched)
                hits[intent] = matched
        return scores, hits

    def scores(self, question: str | None) -> dict[str, int]:
        return self._match(question)[0]

    def classify(self, question: str | None) -> IntentPrediction:
        scores, hits = self._match(question)
        if not scores:
            return IntentPrediction(None, 0.0, 'rule_empty')

        ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
        top_intent, top_score = ranked[0]
        second = ranked[1][1] if len(ranked) > 1 else 0
        total = sum(scores.values())

        # Confidence = agreement (share of the total score) + margin over the
        # runner-up. Both matter: a 6-vs-6 tie is not confident even at 50% share.
        ratio = top_score / total
        margin = (top_score - second) / top_score
        confidence = 0.6 * ratio + 0.4 * margin
        if len(hits[top_intent]) < 2:
            confidence *= 0.7            # a single hit is a weak signal
        return IntentPrediction(top_intent, round(max(0.0, min(1.0, confidence)), 4),
                                'rule', hits[top_intent])


def build_classifier(name: str = 'rule') -> BaseClassifier:
    return RuleIntentClassifier() if name == 'rule' else NullClassifier()


__all__ = [
    'BaseClassifier', 'IntentPrediction', 'KEYWORDS', 'NullClassifier',
    'ROUTER_INTENTS', 'RuleIntentClassifier', 'build_classifier',
]
