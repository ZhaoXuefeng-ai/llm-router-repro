"""
Sweep the confidence threshold and measure what each setting costs
==================================================================
Run from the repo root:

    python scripts/sweep_tau.py                  # default: v2 policy
    python scripts/sweep_tau.py --version 1      # the shipped-before-gate version
    python scripts/sweep_tau.py --tau-min 0.5 --tau-max 0.95 --step 0.05

What it computes, per tau:

    carry rate     = (L0 + L1) / N              share that skips the expensive tier
    intent acc.    = correct intents / carried  how often the cheap lane was right
    ROUTE acc.     = correct *route* / carried  whether the user was actually affected
    cost per 1k    = layer unit prices x counts

Why route accuracy and not intent accuracy decides tau
------------------------------------------------------
The cheap tier's job is not to name the intent, it is to send the request down
the right path. `policy_inquiry` and `product_inquiry` both go to `retrieve`, so
confusing them costs the user nothing; picking `chitchat` (-> direct answer, no
retrieval) on a question that needed the corpus *is* the incident. On this set
intent accuracy is 75% while route accuracy is 100% — quoting only the first
number hides a perfectly shippable router.

Weak labels, and why they are weak
----------------------------------
There is no human-labelled intent set here, so the label is derived from where
the gold answer lives: all sources `*_policy.md` -> policy_inquiry, all product
docs -> product_inquiry. Rows with no single source (pronoun questions,
no-answer rows, cross-source multi-hop) are dropped, and the counts are printed.
The rule is in the code, not in a spreadsheet — an interviewer can audit it.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.router.router import Tier, decide  # noqa: E402

# Measured on 60 real requests in the full system: mean CNY/request for the
# expensive tier (L2), from a per-request ledger (tokens x provider rates).
# The token counts and latencies were measured; the unit *rate* was the price
# list at the time, so absolute CNY is indicative and only relative cost is
# load-bearing. Override with --cost-l2 when you have your own measurement.
L2_UNIT_COST_CNY = 0.00158

EXCLUDED_CATEGORIES = ('ambiguous', 'no_answer')

ROUTE_OF = {
    'product_inquiry': 'retrieve',
    'policy_inquiry': 'retrieve',
    'chitchat': 'direct',
    'order_status': 'tool',
    'after_sales': 'tool',
}


def load_questions(paths: list[Path]) -> list[dict]:
    rows: list[dict] = []
    for path in paths:
        if not path.exists():
            print(f'[warn] missing eval file: {path}', file=sys.stderr)
            continue
        for line in path.read_text(encoding='utf-8').splitlines():
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def intent_of_row(row: dict) -> str | None:
    """Weak intent label from the provenance of the gold answer; None = not judgeable."""
    if row.get('category') in EXCLUDED_CATEGORIES:
        return None
    sources = [s for s in (row.get('gold_sources') or []) if s]
    if not sources:
        return None
    kinds = {'policy_inquiry' if 'policy' in s.lower() else 'product_inquiry'
             for s in sources}
    return kinds.pop() if len(kinds) == 1 else None


def sweep(rows: list[dict], taus: list[float], cost_l2: float,
          version: int = 2) -> list[dict]:
    results: list[dict] = []
    for tau in taus:
        tiers = Counter()
        carried_ok = carried_bad = 0
        route_ok = route_bad = 0
        bad_samples: list[str] = []

        for row in rows:
            decision = decide(row.get('question', ''), enabled=True, tau=tau,
                              version=version)
            tiers[decision.tier] += 1
            weak = intent_of_row(row)
            if weak is None or not decision.carried:
                continue
            if decision.intent == weak:
                carried_ok += 1
            else:
                carried_bad += 1
                if len(bad_samples) < 3:
                    bad_samples.append(f'{decision.intent} <- {row.get("id")}')
            if ROUTE_OF.get(decision.intent or '') == ROUTE_OF[weak]:
                route_ok += 1
            else:
                route_bad += 1

        total = max(1, len(rows))
        carried = tiers[Tier.L0] + tiers[Tier.L1]
        judged = carried_ok + carried_bad
        results.append({
            'tau': tau,
            'l0': tiers[Tier.L0], 'l1': tiers[Tier.L1],
            'l2': tiers[Tier.L2], 'l3': tiers[Tier.L3],
            'carry_rate': carried / total,
            'judged': judged,
            'accuracy': carried_ok / judged if judged else None,
            'route_accuracy': route_ok / (route_ok + route_bad) if (route_ok + route_bad) else None,
            'per_1000': (tiers[Tier.L0] * 0.0 + tiers[Tier.L1] * 0.0
                         + (tiers[Tier.L2] + tiers[Tier.L3]) * cost_l2) / total * 1000,
            'bad_samples': bad_samples,
        })
    return results


def pick_tau(results: list[dict], min_route_accuracy: float = 0.99,
             min_judged: int = 3) -> dict | None:
    """Highest carry rate whose route accuracy clears the bar. Not the cheapest point."""
    usable = [r for r in results
              if r['judged'] >= min_judged
              and (r['route_accuracy'] or 0) >= min_route_accuracy]
    return max(usable, key=lambda r: (r['carry_rate'], r['tau'])) if usable else None


def taus_from(min_tau: float, max_tau: float, step: float) -> list[float]:
    out, tau = [], min_tau
    while tau <= max_tau + 1e-9:
        out.append(round(tau, 4))
        tau += step
    return out


def format_table(results: list[dict]) -> str:
    head = (f"{'tau':>5} {'L0':>4} {'L1':>4} {'L2':>4} {'L3':>4} "
            f"{'carry':>7} {'intent':>7} {'route':>7} {'CNY/1k':>8}")
    lines = [head, '-' * len(head)]
    for r in results:
        acc = '-' if r['accuracy'] is None else f"{r['accuracy'] * 100:6.1f}%"
        racc = '-' if r['route_accuracy'] is None else f"{r['route_accuracy'] * 100:6.1f}%"
        lines.append(f"{r['tau']:5.2f} {r['l0']:4d} {r['l1']:4d} {r['l2']:4d} "
                     f"{r['l3']:4d} {r['carry_rate'] * 100:6.1f}% {acc} {racc} "
                     f"{r['per_1000']:8.2f}")
    return '\n'.join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description='Sweep tau; report cost vs quality')
    ap.add_argument('--eval', default='data/eval_questions.jsonl')
    ap.add_argument('--tau-min', type=float, default=0.50)
    ap.add_argument('--tau-max', type=float, default=0.95)
    ap.add_argument('--step', type=float, default=0.05)
    ap.add_argument('--cost-l2', type=float, default=L2_UNIT_COST_CNY)
    ap.add_argument('--version', type=int, default=2, choices=(1, 2))
    args = ap.parse_args()

    rows = load_questions([ROOT / args.eval])
    if not rows:
        print('no questions loaded — check --eval', file=sys.stderr)
        return 1

    labeled = [r for r in rows if intent_of_row(r)]
    dist = Counter(intent_of_row(r) for r in labeled)
    print(f'questions {len(rows)} | judgeable {len(labeled)} {dict(dist)} '
          f'| excluded: pronoun / no-answer / cross-source multi-hop')
    print(f'policy version {args.version} | L2 unit cost CNY {args.cost_l2:.5f}/request '
          f'(source: ledger, see L2_UNIT_COST_CNY)')
    print()

    results = sweep(rows, taus_from(args.tau_min, args.tau_max, args.step),
                    args.cost_l2, version=args.version)
    print(format_table(results))
    print()

    best = pick_tau(results)
    if best:
        print(f"pick_tau() -> tau={best['tau']:.2f}: carry {best['carry_rate'] * 100:.1f}%, "
              f"route acc {(best['route_accuracy'] or 0) * 100:.1f}%, "
              f"CNY {best['per_1000']:.2f}/1k")
    else:
        print('pick_tau() -> no tau clears the bar: the cheap tier is not accurate '
              'enough yet, fix the vocabulary before enabling the switch')
    for r in results:
        if r['bad_samples']:
            print(f"mis-carried at tau={r['tau']:.2f}: {r['bad_samples']}")
            break
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
