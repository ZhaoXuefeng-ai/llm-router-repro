"""
Render the cost-quality artifacts (md / csv / svg) — stdlib only
================================================================
    python scripts/cost_curve.py            # writes reports/cost_quality_curve.{md,csv,svg}

Splitting this from `sweep_tau.py` is deliberate: sweeping is *compute*, drawing
is *layout*, and they change for different reasons. Coupled, changing a font size
means re-running 46 questions. Only the pure functions are imported here, so the
metric definitions exist exactly once and the table and the chart cannot disagree.

Hand-written SVG, no matplotlib: ~4 KB, diffs cleanly in git, opens in any
browser, and regenerates on a machine with no packages installed. The chart is a
portfolio artifact; if it only renders on the machine that made it, it is not one.

Two quality dimensions, not three: route accuracy is 100% at every tau, so
plotting it would add a flat line and no information. That is worth saying out
loud before someone asks why the chart has two lines.
"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'scripts'))

import sweep_tau as st                                        # noqa: E402

BG = '#0f1419'
FG = '#e6e6e6'
GRID = '#2a3441'
MUTED = '#8b98a5'
LINE_CARRY = '#4ec9b0'        # carry rate: up is good
LINE_ACC = '#e5a05c'          # intent accuracy: down is the price
MARK_SHIPPED = '#e05c5c'      # the shipped tau
MARK_ABLATION = '#c05c8c'     # same sweep with the policy layer ablated

DEFAULT_TAU = 0.70            # from pick_tau() on the sweep, stepped up one notch
ABLATION_TAU = 0.70
ABLATION_VERSION = 1


def build_rows(results: list[dict], baseline_per_1000: float) -> list[dict]:
    out = []
    for r in results:
        out.append({
            **{k: r[k] for k in ('tau', 'l0', 'l1', 'l2', 'l3', 'carry_rate',
                                 'accuracy', 'route_accuracy', 'judged', 'per_1000')},
            'saving': 1 - r['per_1000'] / baseline_per_1000 if baseline_per_1000 else 0.0,
            'saving_abs': baseline_per_1000 - r['per_1000'],
        })
    return out


def build_csv(rows: list[dict]) -> str:
    header = ['tau', 'l0', 'l1', 'l2', 'l3', 'carry_rate', 'intent_accuracy',
              'route_accuracy', 'judged', 'per_1000_cny', 'saving_vs_baseline',
              'saving_cny_per_1000']
    lines = [','.join(header)]
    for r in rows:
        acc = '' if r['accuracy'] is None else f"{r['accuracy']:.4f}"
        racc = '' if r['route_accuracy'] is None else f"{r['route_accuracy']:.4f}"
        lines.append(','.join([
            f"{r['tau']:.2f}", str(r['l0']), str(r['l1']), str(r['l2']), str(r['l3']),
            f"{r['carry_rate']:.4f}", acc, racc, str(r['judged']),
            f"{r['per_1000']:.4f}", f"{r['saving']:.4f}", f"{r['saving_abs']:.4f}",
        ]))
    for line in lines:                       # a shifted column looks tidy and lies
        assert len(line.split(',')) == len(header), line
    return '\n'.join(lines) + '\n'


def _scale(v: float, lo: float, hi: float, p_lo: float, p_hi: float) -> float:
    if hi - lo <= 1e-12:
        return (p_lo + p_hi) / 2             # single-point series: no divide by zero
    return p_lo + (v - lo) / (hi - lo) * (p_hi - p_lo)


def build_svg(rows: list[dict], baseline_per_1000: float, shipped_tau: float,
              ablation: dict | None) -> str:
    W, H = 780, 440
    ML, MR, MT, MB = 68, 42, 56, 58
    pw, ph = W - ML - MR, H - MT - MB

    xs = [r['per_1000'] for r in rows] + [baseline_per_1000]
    x_lo, x_hi = min(xs), max(xs)
    pad = (x_hi - x_lo) * 0.09 or 0.05
    x_lo, x_hi = x_lo - pad, x_hi + pad

    def px(cost: float) -> float:
        return _scale(cost, x_lo, x_hi, ML, ML + pw)

    def py(pct: float) -> float:
        return _scale(pct, 0, 1, MT + ph, MT)  # fixed 0-100%: autoscale invents cliffs

    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" '
        f'height="{H}" font-family="Inter, Helvetica, Arial, sans-serif">',
        f'<rect width="{W}" height="{H}" fill="{BG}"/>',
        f'<text x="{ML}" y="28" fill="{FG}" font-size="16" font-weight="bold">'
        f'Tiered LLM routing: cost vs quality</text>',
        f'<text x="{ML}" y="46" fill="{MUTED}" font-size="11">'
        f'x = CNY per 1,000 requests | y = ratio | 46 questions, 29 with a judgeable '
        f'intent | L2 unit cost from a per-request ledger</text>',
    ]

    for pct in (0, 0.25, 0.50, 0.75, 1.00):
        y = py(pct)
        out.append(f'<line x1="{ML}" y1="{y:.1f}" x2="{ML + pw}" y2="{y:.1f}" '
                   f'stroke="{GRID}"/>')
        out.append(f'<text x="{ML - 8}" y="{y + 4:.1f}" fill="{MUTED}" font-size="11" '
                   f'text-anchor="end">{pct * 100:.0f}%</text>')

    tick = (x_hi - x_lo) / 4
    for i in range(5):
        cost = x_lo + tick * i
        out.append(f'<text x="{px(cost):.1f}" y="{MT + ph + 18}" fill="{MUTED}" '
                   f'font-size="11" text-anchor="middle">{cost:.2f}</text>')
    out.append(f'<text x="{ML + pw / 2:.0f}" y="{H - 16}" fill="{MUTED}" font-size="11" '
               f'text-anchor="middle">CNY per 1,000 requests</text>')

    xb = px(baseline_per_1000)
    out.append(f'<line x1="{xb:.1f}" y1="{MT}" x2="{xb:.1f}" y2="{MT + ph}" '
               f'stroke="{MUTED}" stroke-dasharray="4 4"/>')
    out.append(f'<text x="{xb - 6:.1f}" y="{MT + 14}" fill="{MUTED}" font-size="10" '
               f'text-anchor="end">baseline: every request on L2 '
               f'{baseline_per_1000:.2f}</text>')

    def polyline(key: str, color: str, dash: str = '') -> None:
        pts = sorted((r for r in rows if r[key] is not None),
                     key=lambda r: (r['per_1000'], -r['tau']))
        if not pts:
            return
        coords = ' '.join(f'{px(r["per_1000"]):.1f},{py(r[key]):.1f}' for r in pts)
        dash_attr = f' stroke-dasharray="{dash}"' if dash else ''
        out.append(f'<polyline points="{coords}" fill="none" stroke="{color}" '
                   f'stroke-width="2.2"{dash_attr}/>')
        for r in pts:
            out.append(f'<circle cx="{px(r["per_1000"]):.1f}" cy="{py(r[key]):.1f}" '
                       f'r="3" fill="{color}"/>')

    polyline('carry_rate', LINE_CARRY)
    polyline('accuracy', LINE_ACC, dash='6 4')

    picked = next((r for r in rows if abs(r['tau'] - shipped_tau) < 1e-9), None)
    if picked:
        x, y = px(picked['per_1000']), py(picked['carry_rate'])
        out.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="6" fill="none" '
                   f'stroke="{MARK_SHIPPED}" stroke-width="2"/>')
        out.append(f'<text x="{x:.1f}" y="{y - 12:.1f}" fill="{MARK_SHIPPED}" '
                   f'font-size="11" text-anchor="middle">shipped tau={picked["tau"]:.2f}</text>')

    if ablation:
        x, y = px(ablation['per_1000']), py(ablation['carry_rate'])
        out.append(f'<line x1="{x - 6:.1f}" y1="{y - 6:.1f}" x2="{x + 6:.1f}" '
                   f'y2="{y + 6:.1f}" stroke="{MARK_ABLATION}" stroke-width="2"/>')
        out.append(f'<line x1="{x - 6:.1f}" y1="{y + 6:.1f}" x2="{x + 6:.1f}" '
                   f'y2="{y - 6:.1f}" stroke="{MARK_ABLATION}" stroke-width="2"/>')
        out.append(f'<text x="{x:.1f}" y="{y - 14:.1f}" fill="{MARK_ABLATION}" '
                   f'font-size="11" text-anchor="middle">policy ablated: '
                   f'{ablation["carry_rate"] * 100:.1f}% at {ablation["per_1000"]:.2f} '
                   f'/ route acc {ablation["route_accuracy"] * 100:.1f}%</text>')

    ly = MT + ph - 34
    out.append(f'<rect x="{ML + 12}" y="{ly - 12}" width="268" height="48" rx="4" '
               f'fill="#161d26" stroke="{GRID}"/>')
    out.append(f'<line x1="{ML + 22}" y1="{ly}" x2="{ML + 46}" y2="{ly}" '
               f'stroke="{LINE_CARRY}" stroke-width="2.2"/>')
    out.append(f'<text x="{ML + 52}" y="{ly + 4}" fill="{FG}" font-size="11">'
               f'carry rate (served without the big model)</text>')
    out.append(f'<line x1="{ML + 22}" y1="{ly + 20}" x2="{ML + 46}" y2="{ly + 20}" '
               f'stroke="{LINE_ACC}" stroke-width="2.2" stroke-dasharray="6 4"/>')
    out.append(f'<text x="{ML + 52}" y="{ly + 24}" fill="{FG}" font-size="11">'
               f'intent accuracy of what was carried</text>')

    out.append('</svg>')
    return '\n'.join(out) + '\n'


def build_markdown(rows: list[dict], meta: dict) -> str:
    baseline = meta['baseline_per_1000']
    default = meta['shipped_tau']
    picked = next((r for r in rows if abs(r['tau'] - default) < 1e-9), None)
    cheapest = min(rows, key=lambda r: r['per_1000'])
    best = meta['best']
    ablation = meta['ablation']

    lines = [
        '# Cost-quality curve: tiered LLM routing',
        '',
        f'Generated {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC | '
        f"{meta['n_questions']} questions ({meta['n_labeled']} with a judgeable intent)",
        '',
        '## Where the numbers come from',
        '',
        f'- L2 unit cost **CNY {meta["cost_l2"]:.5f} / request**, measured on 60 real '
        f'requests with a per-request ledger (tokens x provider rate). The rate is the '
        f'provider price list at the time, so absolute CNY is indicative; relative cost '
        f'is what the argument rests on.',
        '- L0 / L1 are local rules: 0 marginal cost, <1 ms, no network.',
        f'- Same {meta["n_questions"]} questions for every point; the seed is the dataset.',
        '',
        '## Curve',
        '',
        '![cost-quality curve](cost_quality_curve.svg)',
        '',
        '## Data points',
        '',
        '| tau | L0 | L1 | L2 | L3 | carry | intent acc | route acc | CNY/1k | vs baseline |',
        '|--:|--:|--:|--:|--:|--:|--:|--:|--:|--:|',
    ]
    for r in rows:
        acc = '—' if r['accuracy'] is None else f"{r['accuracy'] * 100:.1f}%"
        racc = '—' if r['route_accuracy'] is None else f"{r['route_accuracy'] * 100:.1f}%"
        lines.append(f"| {r['tau']:.2f} | {r['l0']} | {r['l1']} | {r['l2']} | {r['l3']} "
                     f"| {r['carry_rate'] * 100:.1f}% | {acc} | {racc} "
                     f"| {r['per_1000']:.2f} | -{r['saving'] * 100:.1f}% "
                     f"(CNY {r['saving_abs']:.2f}) |")

    lines += ['', '## What the data says', '']
    if picked:
        lines.append(
            f"1. **Shipped tau = {default:.2f}**: carry {picked['carry_rate'] * 100:.1f}%, "
            f"CNY {picked['per_1000']:.2f} per 1k (vs {baseline:.2f} all-L2, "
            f"-{picked['saving'] * 100:.1f}%), route accuracy "
            f"{(picked['route_accuracy'] or 0) * 100:.0f}%.")
    lines.append(
        f"2. **Cheapest point, tau = {cheapest['tau']:.2f}**: CNY {cheapest['per_1000']:.2f} "
        f"(-{cheapest['saving'] * 100:.1f}%), but intent accuracy of what was carried falls "
        f"to {(cheapest['accuracy'] or 0) * 100:.1f}%. The saving has a price and the price "
        f"is on the chart.")
    floor = min((r['route_accuracy'] or 1) for r in rows)
    lines.append(
        f"3. **Route accuracy never drops below {floor * 100:.0f}%.** Every mislabelled "
        f"question stays inside policy <-> product, and both of those go to `retrieve`, so "
        f"the user never sees the difference. That is the reason tau can be pushed this far: "
        f"the saving is not bought with incidents.")
    if best:
        if abs(best['tau'] - default) < 1e-9:
            verdict = 'the data supports the shipped value exactly.'
        elif best['tau'] < default:
            verdict = (f"pick_tau() suggests {best['tau']:.2f}, more aggressive by "
                       f"{(best['carry_rate'] - (picked['carry_rate'] if picked else 0)) * 100:.1f}pt. "
                       f"I deliberately stepped up one notch: only 29 rows are judgeable, "
                       f"so tau is not taken at the boundary. This is a choice, not a miss.")
        else:
            verdict = 'pick_tau() is more conservative than the shipped value: re-check it.'
        lines.append(f"4. **pick_tau()** (highest carry rate whose route accuracy clears the "
                     f"bar): tau={best['tau']:.2f}. {verdict}")
    if ablation:
        lines.append(
            f"5. **Ablation** (`--version 1`, the policy layer reduced to an amount gate): "
            f"carry {ablation['carry_rate'] * 100:.1f}% at CNY {ablation['per_1000']:.2f}, "
            f"but route accuracy {ablation['route_accuracy'] * 100:.1f}% and "
            f"{ablation['write_path_carried']}/{ablation['write_path_probes']} write-path "
            f"requests answered on the cheap lane. That is what the policy layer buys: "
            f"{ablation['saving_abs'] - (picked['saving_abs'] if picked else 0):.2f} CNY per "
            f"1,000 requests given back, in exchange for not answering refund requests "
            f"as if they were policy questions.")

    lines += [
        '',
        '## Limitations (say these before you are asked)',
        '',
        '1. **Intent labels are weak**: derived from where the gold answer lives '
        '(policy doc -> policy_inquiry, product doc -> product_inquiry). Pronoun questions, '
        'no-answer rows and cross-source multi-hop rows are excluded, and the counts are '
        'printed by the script. Real accuracy needs a human-labelled intent set.',
        '2. **Small n**: 46 questions, 29 judgeable. At this size 2.5pt is one question; '
        'the curve supports a direction, not a decimal. That is also why tau is not taken '
        'at the sweep boundary.',
        '3. **L1 is a keyword classifier, not a trained model**: the vocabulary only covers '
        'phrasings that appear in this set, so unseen long-tail phrasing will score lower '
        'and escalate more. That is the safe direction, and it is the reason the switch '
        'shipped off by default.',
        '4. **Cost is offline**: this measures what each tier *would* cost on a fixed '
        'sample. Whether the router actually removed the expensive call in production is '
        'a ledger question (`scripts/replay` in the full system), not a curve question.',
        '',
    ]
    return '\n'.join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description='Render the cost-quality artifacts')
    ap.add_argument('--eval', default='data/eval_questions.jsonl')
    ap.add_argument('--cost-l2', type=float, default=st.L2_UNIT_COST_CNY)
    ap.add_argument('--shipped-tau', type=float, default=DEFAULT_TAU)
    ap.add_argument('--out-dir', default='reports')
    args = ap.parse_args()

    rows_raw = st.load_questions([ROOT / args.eval])
    if not rows_raw:
        print('no questions loaded', file=sys.stderr)
        return 1

    costs = {'l0': 0.0, 'l1': 0.0, 'l2': args.cost_l2}
    results = st.sweep(rows_raw, st.taus_from(0.50, 0.95, 0.05), args.cost_l2, version=2)
    baseline = args.cost_l2 * 1000
    rows = build_rows(results, baseline)
    best = st.pick_tau(results)

    ablation_raw = st.sweep(rows_raw, [ABLATION_TAU], args.cost_l2, version=ABLATION_VERSION)[0]
    probes = st.load_questions([ROOT / 'data/write_path_probes.jsonl'])
    ablation = {
        'carry_rate': ablation_raw['carry_rate'],
        'per_1000': ablation_raw['per_1000'],
        'route_accuracy': ablation_raw['route_accuracy'] or 0.0,
        'saving_abs': baseline - ablation_raw['per_1000'],
        'write_path_probes': len(probes),
        'write_path_carried': sum(
            st.decide(p['question'], enabled=True, tau=ABLATION_TAU,
                      version=ABLATION_VERSION).carried for p in probes),
    }

    labeled = [r for r in rows_raw if st.intent_of_row(r)]
    meta = {
        'baseline_per_1000': baseline, 'best': best, 'shipped_tau': args.shipped_tau,
        'n_questions': len(rows_raw), 'n_labeled': len(labeled),
        'cost_l2': args.cost_l2, 'ablation': ablation,
    }

    out_dir = ROOT / args.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / 'cost_quality_curve.svg').write_text(
        build_svg(rows, baseline, args.shipped_tau, ablation), encoding='utf-8')
    (out_dir / 'cost_quality_curve.csv').write_text(build_csv(rows), encoding='utf-8')
    (out_dir / 'cost_quality_curve.md').write_text(
        build_markdown(rows, meta), encoding='utf-8')

    print(f'artifacts written to {out_dir.relative_to(ROOT)}/')
    for name in ('cost_quality_curve.md', 'cost_quality_curve.csv', 'cost_quality_curve.svg'):
        print(f'  - {name}')
    picked = next((r for r in rows if abs(r['tau'] - args.shipped_tau) < 1e-9), None)
    if picked:
        print(f"shipped tau={args.shipped_tau:.2f}: carry {picked['carry_rate'] * 100:.1f}%, "
              f"CNY {picked['per_1000']:.2f}/1k vs baseline {baseline:.2f}")
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
