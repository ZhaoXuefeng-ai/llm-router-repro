"""
Text matching + L0 rules  (no model, no network, no deps)
=========================================================
Two jobs, both pure functions:

    normalize(q)                 -> str            NFKC + strip whitespace + lower
    prepare(q)                   -> PreparedText    two views of the same string
    keyword_hit(kw, prepared)    -> bool            the matcher that matters (see below)
    match_faq(q)                 -> FAQHit | None   meta questions answered in code
    match_risk(q)                -> str | None      forced human review, with a reason code

Why the matcher deserves its own function
-----------------------------------------
Mixed-language keyword matching needs two different rules, and getting it wrong
fails *silently* (a keyword that never fires looks like "the vocabulary is bad"):

  * ASCII keywords must match on word boundaries.
        'hi' as a substring hits "s-hi-pping", and "shipping" is one of the most
        frequent words in e-commerce support traffic -> the greeting rule eats a
        batch of policy questions.
  * CJK keywords must match as substrings, because Chinese has no word boundary:
        '退款' has to hit inside '我要退款'.
  * And the keyword itself has to be re-normalised from its ORIGINAL string:
        normalize() strips whitespace, so 'return window' becomes 'returnwindow'
        and the word-boundary pattern then never matches. Same for
        'noise-canceling' vs 'noise canceling' in the text.

L0 only owns *meta* questions (greeting / capability / hand-off / thanks).
Business answers (return window, shipping fee) must come from retrieval, or the
knowledge base and the code become two sources of truth and drift apart.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

_SPACE_RE = re.compile(r'\s+')
_NON_WORD_RE = re.compile(r'[^0-9a-z\u4e00-\u9fff]+')
_ALNUM_RE = re.compile(r'[0-9a-z\u4e00-\u9fff]')


def normalize(question: str | None) -> str:
    """NFKC, strip all whitespace, lowercase. Empty input -> empty string."""
    if not question:
        return ''
    text = unicodedata.normalize('NFKC', str(question))
    return _SPACE_RE.sub('', text).lower()


@dataclass(frozen=True)
class PreparedText:
    """Two views: `compact` for CJK substring matching, `words` for ASCII word boundaries."""
    compact: str          # 'whopaysforshipping'
    words: str            # 'who pays for shipping '


def prepare(question: str | None) -> PreparedText:
    if not question:
        return PreparedText('', '')
    text = unicodedata.normalize('NFKC', str(question)).lower()
    return PreparedText(_SPACE_RE.sub('', text), _NON_WORD_RE.sub(' ', text))


def _is_ascii(keyword: str) -> bool:
    return all(ord(ch) < 128 for ch in keyword)


def keyword_hit(keyword: str, prepared: PreparedText) -> bool:
    """ASCII -> word boundary on `words`; CJK / symbols -> substring on `compact`."""
    kw = normalize(keyword)
    if not kw:
        return False
    if _ALNUM_RE.search(kw) is None:                        # pure punctuation, e.g. '$'
        return kw in prepared.compact
    if _is_ascii(kw):
        # Rebuild from the ORIGINAL keyword: normalize() already ate the spaces.
        kw_norm = _SPACE_RE.sub(' ', _NON_WORD_RE.sub(' ', str(keyword).lower())).strip()
        if not kw_norm:
            return False
        return re.search(rf'(?<![0-9a-z]){re.escape(kw_norm)}(?![0-9a-z])',
                         prepared.words) is not None
    return kw in prepared.compact


# ---------------------------------------------------------------------------
# L0: canned answers. `rule_id` is what gets written to the ledger, never the
# raw question — logging reason codes keeps transcripts out of the logs.
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class FAQHit:
    rule_id: str
    patterns: tuple[str, ...]
    answer: str
    intent: str = 'chitchat'


FAQ_RULES: tuple[FAQHit, ...] = (
    FAQHit(
        rule_id='greeting',
        patterns=('你好', '您好', '在吗', '在么', 'hi', 'hello',
                  '早上好', '晚上好', 'good morning', 'good afternoon'),
        answer='Hi, this is the support assistant. I can look up orders and shipping, '
               'explain return / refund policies, and answer product questions. '
               'Which one do you need?',
    ),
    FAQHit(
        rule_id='capability',
        patterns=('你能做什么', '你会什么', '能干什么', '有什么功能', '怎么用你', '你是谁',
                  'what can you do', 'who are you', 'what do you do'),
        answer='Four things: order and shipping status, return / refund policy, '
               'product specs, and filing a refund request for human approval. '
               'Anything outside that I hand over to a human agent.',
    ),
    FAQHit(
        rule_id='handoff',
        patterns=('转人工', '找人工', '人工客服', '真人', '客服电话',
                  'human agent', 'talk to a human', 'real person', 'speak to someone'),
        answer='Connecting you to a human agent. Service hours are 9:00-21:00 daily; '
               'messages outside those hours are handled first thing next morning.',
    ),
    FAQHit(
        rule_id='thanks',
        patterns=('谢谢', '多谢', '感谢', 'thanks', 'thank you', 'thankyou', 'thx'),
        answer='Happy to help. Anything else?',
    ),
)


# ---------------------------------------------------------------------------
# Risk signals -> forced human review (L3)
# ---------------------------------------------------------------------------
# Group 1: strong on their own. These words already carry legal / escalation
# weight; nobody asks "what is your 12315 policy".
RISK_STRONG: tuple[str, ...] = (
    '投诉', '差评', '曝光', '举报', '工商', '12315', '消协', '律师', '起诉', '报警',
    '骗子', '欺诈', '维权', '找媒体',
    'chargeback', 'lawyer', 'sue you', 'legal action', 'report you', 'scam', 'fraud',
)

# Group 2: needs money word AND action word. "what is the refund policy" is a
# policy question; "I want a refund or I will complain" is an incident.
#
# Two lists, deliberately asymmetric across languages:
#   'refund' / '退款' alone are far too common to gate on.
#   'can I' / 'can you' are EXCLUDED from action words: asking whether something
#   is possible is a question, not an instruction. 'I want to' / 'please' /
#   'give me' / 'right now' are instructions.
RISK_MONEY_WORDS: tuple[str, ...] = (
    '退款', '退钱', '退我', '打款', '赔',
    'refund', 'repay', 'money back',
)
RISK_ACTION_WORDS: tuple[str, ...] = (
    '我要', '给我', '退我', '马上', '立刻', '赶紧', '必须', '不退就', '不然',
    'i want to', 'i want a', 'i want my', 'i need to', 'i need a', 'give me',
    'refund me', 'send me', 'please', 'right now', 'asap', 'immediately',
)


def match_risk(question: str | None, *, bilingual: bool = True) -> str | None:
    """Return a reason code if the request must go to a human, else None.

    `bilingual=False` reproduces v1, whose risk vocabulary was Chinese-only —
    which is exactly the defect this repo exists to demonstrate: the traffic is
    mostly English, so the gate never fired on the requests it was built for.
    """
    prepared = prepare(question)
    if not prepared.compact:
        return None
    if bilingual:
        strong, money, action = RISK_STRONG, RISK_MONEY_WORDS, RISK_ACTION_WORDS
    else:
        # v1 shipped a Chinese-only gate. The traffic is mostly English, so it
        # silently never fired — see the module docstring in policy.py.
        strong = tuple(w for w in RISK_STRONG if not _is_ascii(normalize(w)))
        money = tuple(w for w in RISK_MONEY_WORDS if not _is_ascii(normalize(w)))
        action = tuple(w for w in RISK_ACTION_WORDS if not _is_ascii(normalize(w)))

    for word in strong:
        if keyword_hit(word, prepared):
            return f'risk_strong:{word}'
    if any(keyword_hit(w, prepared) for w in money) and \
       any(keyword_hit(w, prepared) for w in action):
        return 'risk_money_action'
    return None


def match_faq(question: str | None) -> FAQHit | None:
    """Longest hit wins: '人工客服' is more specific than a bare '客服'."""
    prepared = prepare(question)
    if not prepared.compact:
        return None
    best: tuple[int, FAQHit] | None = None
    for rule in FAQ_RULES:
        hit_len = max((len(normalize(p)) for p in rule.patterns
                       if keyword_hit(p, prepared)), default=0)
        if hit_len and (best is None or hit_len > best[0]):
            best = (hit_len, rule)
    return best[1] if best else None


def _self_check() -> None:
    ids = [r.rule_id for r in FAQ_RULES]
    if len(ids) != len(set(ids)):
        raise ValueError('duplicate FAQ rule_id — ledger attribution would collide')
    if any(not r.patterns or not r.answer for r in FAQ_RULES):
        raise ValueError('FAQ rule without patterns or answer')


_self_check()

__all__ = [
    'FAQHit', 'FAQ_RULES', 'PreparedText', 'RISK_ACTION_WORDS', 'RISK_MONEY_WORDS',
    'RISK_STRONG', 'keyword_hit', 'match_faq', 'match_risk', 'normalize', 'prepare',
]
