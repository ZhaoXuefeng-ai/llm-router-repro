"""
v1 vs v2 on write-path probes: evidence, not assertion
=====================================================
    python scripts/gate_compare.py

Two questions this script answers with numbers:

 1. On requests that ask the business to *do* something (refund / cancel /
    exchange), how many reach the cheap lane in v1, and how many in v2?
    A request that is answered without anyone acting is not a wrong answer —
    it is a user who believes a refund was filed. That count is the gate's
    whole reason to exist, so it is the metric, not accuracy.

 2. Did the gate cost anything on ordinary questions? Re-run the 46-question
    sweep both ways and compare carry rate and route accuracy. A gate that
    escalates everything is free of incidents and worthless.

Run this before quoting any incident number: the probes are synthetic, so the
result says "the gate closes", not "cost fell by X% in production".
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'scripts'))

from src.router.router import decide                                 # noqa: E402
import sweep_tau as st                                                # noqa: E402

PROBE_TAU = 0.70


def load(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()
            if line.strip()]


def run_probes(probes: list[dict], version: int) -> list[dict]:
    out = []
    for p in probes:
        d = decide(p['question'], enabled=True, tau=PROBE_TAU, version=version)
        out.append({
            'id': p['id'], 'lang': p['lang'], 'question': p['question'],
            'tier': d.tier_label, 'reason': d.reason_code,
            'intent': d.intent or '-', 'carried': d.carried,
        })
    return out


def main() -> int:
    probes = load(ROOT / 'data/write_path_probes.jsonl')
    eval_rows = st.load_questions([ROOT / 'data/eval_questions.jsonl'])
    taus = st.taus_from(0.50, 0.95, 0.05)

    v1 = run_probes(probes, 1)
    v2 = run_probes(probes, 2)
    carried_v1 = [r for r in v1 if r['carried']]
    carried_v2 = [r for r in v2 if r['carried']]

    print('=' * 92)
    print(f'{"id":<4} {"lang":<5} {"v1 tier":<9} {"v1 reason":<42} {"v2 tier":<9} {"v2 reason"}')
    print('-' * 92)
    for a, b in zip(v1, v2):
        flag = '  <-- MIS-CARRIED in v1' if a['carried'] else ''
        print(f'{a["id"]:<4} {a["lang"]:<5} {a["tier"]:<9} {a["reason"]:<42} '
              f'{b["tier"]:<9} {b["reason"]}{flag}')
    print('=' * 92)
    print(f'write-path requests carried by the cheap lane: '
          f'v1 {len(carried_v1)}/{len(probes)}  ->  v2 {len(carried_v2)}/{len(probes)}')
    by_lang = {}
    for r in carried_v1:
        by_lang[r['lang']] = by_lang.get(r['lang'], 0) + 1
    print(f'mis-carried by language in v1: {by_lang or "{}"} '
          f'(v1 risk vocabulary was Chinese-only)')
    print()

    # cost of the gate on ordinary traffic
    s1 = st.sweep(eval_rows, [PROBE_TAU], st.L2_UNIT_COST_CNY, version=1)[0]
    s2 = st.sweep(eval_rows, [PROBE_TAU], st.L2_UNIT_COST_CNY, version=2)[0]
    print(f'at tau={PROBE_TAU:.2f} on {len(eval_rows)} ordinary questions:')
    print(f'  v1: carry {s1["carry_rate"] * 100:5.1f}%  route acc '
          f'{(s1["route_accuracy"] or 0) * 100:5.1f}%  CNY {s1["per_1000"]:.2f}/1k')
    print(f'  v2: carry {s2["carry_rate"] * 100:5.1f}%  route acc '
          f'{(s2["route_accuracy"] or 0) * 100:5.1f}%  CNY {s2["per_1000"]:.2f}/1k')
    hard = [r for r in eval_rows if r.get('id') in
            {x['id'] for x in v2 if x['tier'] == 'l2_llm'}]
    print(f'  questions pushed to L2 by the v2 gate on this set: {len(hard)} '
          f'(they are escalated, not answered wrong)')
    _write_report(v1, v2, s1, s2, len(probes))
    return 0


def _write_report(v1: list[dict], v2: list[dict], s1: dict, s2: dict, n: int) -> None:
    out = ROOT / 'reports' / 'gate_compare.md'
    out.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        '# Gate comparison: v1 vs v2 policy',
        '',
        f'Same {n} write-path probes, same tau=0.70, same classifier. '
        'Only the policy layer differs.',
        '',
        '| id | lang | request | v1 tier | v1 reason | v2 tier | v2 reason |',
        '|:--|:--|:--|:--|:--|:--|:--|',
    ]
    for a, b in zip(v1, v2):
        mark = ' **carried**' if a['carried'] else ''
        lines.append(f"| {a['id']} | {a['lang']} | {a['question']} | {a['tier']}{mark} "
                     f"| `{a['reason']}` | {b['tier']} | `{b['reason']}` |")
    n1 = sum(r['carried'] for r in v1)
    n2 = sum(r['carried'] for r in v2)
    lines += [
        '',
        '## Result',
        '',
        f'- v1 carried **{n1}/{n}** write-path requests on the cheap lane.',
        f'- v2 carried **{n2}/{n}**.',
        f'- Cost on the 46 ordinary questions at tau=0.70: '
        f'carry {s1["carry_rate"] * 100:.1f}% -> {s2["carry_rate"] * 100:.1f}%, '
        f'CNY {s1["per_1000"]:.2f} -> {s2["per_1000"]:.2f} per 1k.',
        '',
        'Two different holes, and they need two different fixes:',
        '',
        '- **W01/W02/W04/W06 (English, money + instruction)**: the risk vocabulary and '
        'the money/action lists were Chinese-only. `我要退款` escalated, '
        '`I want a refund` did not. A gate that is correct in the language it was '
        'written in and silent in the language the users write reports zero '
        'violations while violating constantly.',
        '- **W08/W10 (Chinese, no money word at all)**: "cancel my order", "I need to '
        'send this back" carry no refund keyword, so no vocabulary change would have '
        'caught them. These are caught by the intent gate (`order_status` / '
        '`after_sales` may never ride), which is a policy rule rather than a word list.',
        '',
        'That is why the fix is three layers and not one: widen the words, allow-list '
        'the intents, and escalate on a near-tie. Each covers a class the others miss.',
        '',
        '## What this does not prove',
        '',
        '- Probes are synthetic and small. They show the gate closes on this class; '
        'they do not estimate production incident rates.',
        '- Escalation is not free: the same policy sends a few ordinary questions to '
        'the expensive tier. That is the intended trade, not a bug.',
    ]
    out.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    print(f'\nwrote {out.relative_to(ROOT)}')


if __name__ == '__main__':
    raise SystemExit(main())
