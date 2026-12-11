"""
Tests for the parts that break silently
=======================================
    python -m unittest discover -s tests -v

Every case here corresponds to a bug that ships without an exception: a keyword
that never fires, a gate that never triggers, a threshold sweep that reads
plausible and means nothing. Assertions are on behaviour, not on internals, so
they keep working when the classifier is swapped for a trained model.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'scripts'))

from src.router import policy, rules                            # noqa: E402
from src.router.classifier import KEYWORDS, ROUTER_INTENTS, RuleIntentClassifier  # noqa: E402
from src.router.router import Tier, decide                      # noqa: E402
import sweep_tau as st                                          # noqa: E402


class TestMatcher(unittest.TestCase):
    def test_ascii_keyword_respects_word_boundary(self):
        # 'hi' as a substring hits "s-hi-pping": shipping is one of the most
        # frequent words in support traffic, so this bug eats a whole segment.
        prepared = rules.prepare('Where is my shipping confirmation?')
        self.assertFalse(rules.keyword_hit('hi', prepared))
        self.assertTrue(rules.keyword_hit('shipping', prepared))

    def test_cjk_keyword_matches_inside_sentence(self):
        prepared = rules.prepare('我要退款')
        self.assertTrue(rules.keyword_hit('退款', prepared))

    def test_multiword_ascii_keyword_matches(self):
        # The keyword must be re-normalised from its ORIGINAL form: normalize()
        # strips spaces, so 'return window' -> 'returnwindow' and never matches.
        prepared = rules.prepare('What is the return window?')
        self.assertTrue(rules.keyword_hit('return window', prepared))
        self.assertTrue(rules.keyword_hit('noise-canceling',
                                          rules.prepare('is it noise canceling?')))

    def test_fullwidth_and_case_normalised(self):
        self.assertEqual(rules.normalize('ＲＥＴＵＲＮ　 ｗｉｎｄｏｗ'), 'returnwindow')


class TestPolicy(unittest.TestCase):
    def test_amount_gate_both_versions(self):
        for version in (1, 2):
            self.assertIsNotNone(policy.must_escalate('policy_inquiry', 'refund 300 usd',
                                                      version=version))
        self.assertIsNone(policy.must_escalate('policy_inquiry', 'how much is it',
                                               version=2))

    def test_write_path_never_rides_cheap_lane(self):
        d = decide('Can you exchange this for a larger size?', version=2)
        self.assertNotEqual(d.tier, Tier.L1)
        self.assertIn('write_path', d.reason_code)

    def test_money_plus_instruction_goes_to_a_human(self):
        d = decide('I want a refund to my original card.', version=2)
        self.assertEqual(d.tier, Tier.L3)
        self.assertTrue(d.review_required)

    def test_incident_regression(self):
        """The v1 ablation carries this request; v2 must not. This is the bug."""
        q = 'I want a refund to my original card.'
        self.assertTrue(decide(q, version=1).carried)
        self.assertFalse(decide(q, version=2).carried)

    def test_ordinary_policy_question_still_carried(self):
        # The gate must not turn into "escalate everything": this one is a
        # policy question and has to stay on the cheap lane.
        d = decide('What is the return window?', tau=0.70, version=2)
        self.assertEqual(d.tier, Tier.L1)
        self.assertTrue(d.carried)


class TestSwitch(unittest.TestCase):
    def test_disabled_router_is_a_no_op(self):
        for q in ('hi', '', 'I want a refund', 'What is the return window?'):
            d = decide(q, enabled=False)
            self.assertEqual(d.tier, Tier.L2)
            self.assertEqual(d.reason_code, 'router_disabled')

    def test_empty_question_does_not_crash(self):
        self.assertEqual(decide(None).reason_code, 'empty_question')

    def test_label_space_matches(self):
        self.assertEqual(set(KEYWORDS), set(ROUTER_INTENTS))
        self.assertTrue(all(v for v in KEYWORDS.values()))


class TestSweep(unittest.TestCase):
    def setUp(self):
        self.rows = st.load_questions([ROOT / 'data' / 'eval_questions.jsonl'])

    def test_carry_rate_is_monotone_in_tau(self):
        results = st.sweep(self.rows, st.taus_from(0.50, 0.95, 0.05), 0.00158, version=2)
        carries = [r['carry_rate'] for r in results]
        for lo, hi in zip(carries, carries[1:]):
            self.assertGreaterEqual(lo + 1e-9, hi)

    def test_route_accuracy_bar_holds_where_it_matters(self):
        results = st.sweep(self.rows, st.taus_from(0.50, 0.95, 0.05), 0.00158, version=2)
        self.assertTrue(all((r['route_accuracy'] or 0) >= 0.99 for r in results))

    def test_policy_layer_costs_carry_rate_and_buys_route_accuracy(self):
        v1 = st.sweep(self.rows, [0.70], 0.00158, version=1)[0]
        v2 = st.sweep(self.rows, [0.70], 0.00158, version=2)[0]
        self.assertGreater(v1['carry_rate'], v2['carry_rate'])      # v1 is cheaper
        self.assertLess(v1['route_accuracy'], v2['route_accuracy'])  # and wrong on routes


if __name__ == '__main__':
    unittest.main()
