"""Offline analyses of completed authoring outputs and expert assessments.
Output-based analyses use 2,693 completed outputs. Condition means average available
repetitions within each specification, scheme, and scenario. Runtime and clarification
analyses use all 2,700 attempts. Statistical functions return pointwise t intervals.
"""
from __future__ import annotations

import ast
import gzip
import json
import math
import re
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats
from scipy.linalg import helmert

# --------------------------------------------------------------------------
# Paths and constants
# --------------------------------------------------------------------------

def find_root(start: Path | None = None) -> Path:
    p = (start or Path.cwd()).resolve()
    for q in [p, *p.parents]:
        if (q / 'data' / 'original-judge.json.gz').exists() and (q / 'scripts' / 'analysis.py').exists():
            return q
    raise FileNotFoundError('Run from inside the bundle (directory containing data/ and scripts/).')


ROOT = find_root()
DATA = ROOT / 'data'
RESULTS = ROOT / 'results'
FIGS = RESULTS / 'figures'
RESULTS.mkdir(exist_ok=True)
FIGS.mkdir(exist_ok=True)

KEY = ['spec_id', 'scenario', 'scheme', 'run_idx']
SC = ['one-shot', 'fixed-pipeline', 'single-author', 'single-author-pg', 'multi-author', 'multi-author-pg']
SN = ['S1', 'S2', 'S3']
AGENTIC = SC[2:]
LABEL = dict(zip(SC, ['Direct Generation', 'Fixed Pipeline', 'Single Agent', 'Single Agent + Reviewer',
                      'Multi Agents', 'Multi Agents + Reviewer']))
SHORT = dict(zip(SC, ['Direct', 'Fixed', 'Single', 'Single+R', 'Multi', 'Multi+R']))
RATED_DIMS = ['encoding', 'query_compliance', 'data_compliance', 'layout_and_composition',
              'interaction_and_coordination', 'axes_and_legends', 'styling_and_visual_clarity']
EXPERT_DIMS = {  # survey field -> manuscript D-code / label
    'mark_encoding_appropriateness': ('D1', 'Mark & encoding'),
    'query_compliance': ('D2', 'Query compliance'),
    'layout_and_composition': ('D3', 'Layout & composition'),
    'interaction': ('D4', 'Interaction & coordination'),
    'axes_and_legends': ('D5', 'Axes & legends'),
    'proactive_enhancements': ('D6', 'Proactive enhancements'),
    'styling_and_visual_clarity': ('D7', 'Styling & visual clarity'),
    'data_compliance': ('D8', 'Data compliance'),
}

CHECKS: list[dict] = []



def readgz(name):
    with gzip.open(DATA / name, 'rt', encoding='utf-8') as f:
        return json.load(f)


def key(r):
    return tuple(r[k] for k in KEY)


def check(name, ok, detail=''):
    """Record a structural/statistical integrity check (not a manuscript-value assertion)."""
    ok = bool(ok)
    CHECKS.append(dict(check=name, passed=ok, detail=str(detail)))
    if not ok:
        raise AssertionError(f'{name}: {detail}')
    return ok


def full_grid(judge: pd.DataFrame, ledger: pd.DataFrame):
    g = ledger[KEY + ['level', 'has_spec', 'run_id']].merge(judge.drop(columns=['level']), on=KEY, how='left',
                                                              indicator=True, validate='one_to_one')
    check('judged outputs are exactly the ledger attempts with a spec',
          ((g._merge == 'both') == g.has_spec).all())
    check('2693 outputs + 7 missing = 2700', (g.has_spec.sum(), (~g.has_spec).sum()) == (2693, 7))
    check('every completed output has a composite score (gate failures scored 0)',
          g.loc[g.has_spec, 'composite'].notna().all())
    g['status'] = np.where(g.has_spec, 'output', 'missing_output')
    g.loc[~g.has_spec, 'composite'] = np.nan   # attempts without a final spec are excluded from output analyses
    return g.drop(columns='_merge')


def cell_matrix(grid, col='composite'):
    out = grid[grid.has_spec]
    c = out.groupby(['spec_id', 'scheme', 'scenario'])[col].mean().unstack(['scheme', 'scenario'])
    c = c.reindex(columns=pd.MultiIndex.from_product([SC, SN], names=['scheme', 'scenario']))
    check('50 specifications with complete scheme x scenario cells for repeated-measures ANOVA',
          c.shape[0] == 50 and c.notna().all().all())
    return c


# --------------------------------------------------------------------------
# Statistics helpers
# --------------------------------------------------------------------------

def paired(v):
    """One-sample t on paired differences. Returns pointwise 95% t CI (not SE)."""
    v = pd.Series(v).dropna().to_numpy(float)
    n = len(v)
    mean = v.mean()
    se = stats.sem(v) if n > 1 else np.nan
    if n > 1 and se > 0:
        t, p = stats.ttest_1samp(v, 0)
    else:
        t, p = 0.0, 1.0
    margin = stats.t.ppf(.975, n - 1) * se if n > 1 else np.nan
    return dict(n=n, mean_difference=mean, se=se, ci95_low=mean - margin, ci95_high=mean + margin,
                t=float(t), df=n - 1, p=float(p))


def rm_anova(x: np.ndarray, n_a=6, n_b=3):
    """Two-way repeated-measures ANOVA via orthonormal contrasts + Greenhouse-Geisser.

    x: (n_subjects, n_a*n_b) with column order a-major (scheme-major, scenario-minor).
    """
    n = len(x)
    mats = {'scheme': np.kron(helmert(n_a), np.ones((1, n_b)) / np.sqrt(n_b)),
            'scenario': np.kron(np.ones((1, n_a)) / np.sqrt(n_a), helmert(n_b)),
            'scheme:scenario': np.kron(helmert(n_a), helmert(n_b))}
    out = []
    for effect, c in mats.items():
        z = np.einsum('ij,kj->ik', x, c)  # einsum avoids spurious Accelerate matmul warnings
        q = z.shape[1]
        avg = z.mean(0)
        ss_eff = n * np.sum(avg ** 2)
        ss_err = np.sum((z - avg) ** 2)
        F = (ss_eff / q) / (ss_err / ((n - 1) * q))
        cov = np.cov(z, rowvar=False)
        eps = np.trace(cov) ** 2 / (q * np.trace(cov @ cov))
        out.append(dict(effect=effect, F=F, df1_uncorrected=q, df2_uncorrected=(n - 1) * q,
                        p_uncorrected=stats.f.sf(F, q, (n - 1) * q), gg_epsilon=eps,
                        gg_lower_bound=1 / q, df1_gg=q * eps, df2_gg=(n - 1) * q * eps,
                        p_gg=stats.f.sf(F, q * eps, (n - 1) * q * eps)))
    return pd.DataFrame(out)


def anova_statsmodels_check(cells_long):
    from statsmodels.stats.anova import AnovaRM
    return AnovaRM(cells_long, 'composite', 'spec_id', within=['scheme', 'scenario']).fit().anova_table


def fmt_p(p):
    return '<.001' if p < .001 else f'{p:.3f}'.lstrip('0')


# --------------------------------------------------------------------------
# Judge data
# --------------------------------------------------------------------------

def load_selected_judge():
    original = readgz('original-judge.json.gz')
    repl = readgz('clarification-replacements.json.gz')
    check('original judgments = 2693', len(original) == 2693, len(original))
    check('replacement judgments = 22', len(repl) == 22, len(repl))
    sel = {key(r): r for r in original}
    check('original keys unique', len(sel) == 2693)
    rkeys = [key(r) for r in repl]
    check('22 unique replacement keys', len(set(rkeys)) == 22)
    check('every replacement matches an original key', all(k in sel for k in rkeys))
    rows = []
    for r in repl:
        k = key(r)
        rows.append(dict(zip(KEY, k), original_id=sel[k]['id'], replacement_id=r['id'],
                         old_composite=sel[k]['result']['composite'], new_composite=r['result']['composite']))
        sel[k] = r
    return sel, pd.DataFrame(rows), {key(r): r['id'] for r in original}


def judge_table(sel, original_ids, replaced_keys):
    rows = []
    for k, r in sel.items():
        j = r['result']
        g = j['gates']
        dims = j.get('dimensions') if isinstance(j.get('dimensions'), dict) else None
        a = dict(zip(KEY, k), level=r['level'], original_id=original_ids[k], judge_record_id=r['id'],
                 replaced=k in replaced_keys,
                 composite=float(j['composite']), rated=dims is not None,
                 not_scorable_reason=j.get('not_scorable_reason'),
                 gate_pass=bool(g['gate']), g1_fail=int(not g['G1_schema_valid']['pass']),
                 g2_fail=int(not g['G2_renders_from_provided_data']['pass']))
        for grp in ['data', 'visualization', 'interaction']:
            a['group_' + grp] = (j.get('group_scores') or {}).get(grp, np.nan) if dims else np.nan
        for d_ in RATED_DIMS:
            a['level_' + d_] = dims[d_].get('level') if dims else np.nan
        rows.append(a)
    return pd.DataFrame(rows)


def misleading_table(sel):
    """Rated outputs only: how many of the seven rated dimensions have nature 'misleading'."""
    rows = []
    for k, r in sel.items():
        dims = r['result'].get('dimensions')
        if not isinstance(dims, dict):
            continue
        hits = [d_ for d_ in RATED_DIMS if dims[d_].get('nature') == 'misleading']
        rows.append(dict(zip(KEY, k), n_misleading=len(hits), any_misleading=int(bool(hits)),
                         **{'misleading_' + d_: int(d_ in hits) for d_ in RATED_DIMS}))
    return pd.DataFrame(rows)


def misleading_tests(rated, schemes=('one-shot', 'fixed-pipeline')):
    """Per specification and scheme, the share of rated outputs with a misleading rating, outputs
    pooled over scenarios; each scheme is compared with the equally weighted mean of the four
    agentic schemes' shares by a paired two-sided t-test across specifications."""
    w = rated.groupby(['spec_id', 'scheme']).any_misleading.mean().unstack().reindex(columns=SC)
    agentic = w[AGENTIC].mean(1)
    rows = []
    for s in schemes:
        r = paired(w[s] - agentic)
        rows.append(dict(comparison=f'{LABEL[s]} minus pooled agentic', scheme_mean_share=w[s].mean(),
                         agentic_mean_share=agentic.mean(), **r))
    return pd.DataFrame(rows), w


def load_ledger():
    L = pd.DataFrame(readgz('run-ledger.json.gz'))
    check('run ledger has 2700 attempts', len(L) == 2700, len(L))
    check('ledger keys unique', not L.duplicated(KEY).any())
    check('ledger = 50 specs x 6 schemes x 3 scenarios x 3 reps',
          (L.spec_id.nunique(), L.scheme.nunique(), L.scenario.nunique(), L.run_idx.nunique()) == (50, 6, 3, 3))
    check('every spec x scheme x scenario cell has 3 attempts', L.groupby(['spec_id', 'scheme', 'scenario']).size().eq(3).all())
    return L






def as_y(cells):
    x = cells.to_numpy()
    return x.reshape(len(x), 6, 3)


def scheme_scenario_means(cells):
    y = as_y(cells)
    rows = []
    for i, s in enumerate(SC):
        for j, c in enumerate(SN):
            v = y[:, i, j]
            se = stats.sem(v)
            rows.append(dict(scheme=s, label=LABEL[s], scenario=c, n_specs=len(v), mean=v.mean(),
                             se_across_specs=se, ci95_low=v.mean() - stats.t.ppf(.975, len(v) - 1) * se,
                             ci95_high=v.mean() + stats.t.ppf(.975, len(v) - 1) * se))
    return pd.DataFrame(rows)


def judge_followups(cells):
    y = as_y(cells)
    S = {s: i for i, s in enumerate(SC)}
    J = {c: j for j, c in enumerate(SN)}
    out = []

    def add(name, v):
        out.append(dict(comparison=name, **paired(v)))
    for a, b in [('S2', 'S1'), ('S3', 'S1'), ('S3', 'S2')]:
        add(f'{a} minus {b} (all schemes)', y[:, :, J[a]].mean(1) - y[:, :, J[b]].mean(1))
    for c in SN:
        add(f'Pooled agentic minus Direct, {c}', y[:, 2:, J[c]].mean(1) - y[:, 0, J[c]])
    add('Multi minus Single, S3', y[:, S['multi-author'], 2] - y[:, S['single-author'], 2])
    add('Single S3 minus S1', y[:, S['single-author'], 2] - y[:, S['single-author'], 0])
    add('Multi S3 minus S1', y[:, S['multi-author'], 2] - y[:, S['multi-author'], 0])
    add('Multi decline minus Single decline (S3-S1)',
        (y[:, 4, 2] - y[:, 4, 0]) - (y[:, 2, 2] - y[:, 2, 0]))
    add('Reviewer overall (both bases, all scenarios)', ((y[:, 3, :] - y[:, 2, :]) + (y[:, 5, :] - y[:, 4, :])).mean(1) / 2)
    add('Reviewer in Single, S3', y[:, 3, 2] - y[:, 2, 2])
    add('Reviewer in Multi, S3', y[:, 5, 2] - y[:, 4, 2])
    add('Reviewer in Multi, S2', y[:, 5, 1] - y[:, 4, 1])
    return pd.DataFrame(out).set_index('comparison')


# --------------------------------------------------------------------------
# Authoring behaviour (deterministic field extraction, field extraction)
# --------------------------------------------------------------------------
AGG = {'agg', 'aggregate', 'sum', 'mean', 'median', 'min', 'max', 'count', 'value_counts', 'quantile',
       'histogram', 'histogram2d', 'bincount', 'percentile', 'std', 'var'}


def _walk(z):
    if isinstance(z, dict):
        yield z
        for v in z.values():
            yield from _walk(v)
    elif isinstance(z, list):
        for v in z:
            yield from _walk(v)


def load_authoring():
    recs = readgz('authoring-records.json.gz')
    check('authoring records = 2693', len(recs) == 2693, len(recs))
    return recs


def behavior_table(recs):
    rows = []
    for r in recs:
        a = {k: r[k] for k in KEY}
        a['has_event_log'] = r['has_event_log']
        a['spec_inline_sources_present'] = int(any(
            isinstance(v.get('data'), dict) and (v['data'].get('type') == 'inline' or isinstance(v['data'].get('values'), list))
            for v in _walk(r['spec'])))
        if not r['has_event_log']:
            a.update(tool_query_data=np.nan, query_ast_aggregate_calls_present=np.nan, ast_parse_failures=np.nan)
            rows.append(a)
            continue
        a['tool_query_data'] = len(r['query_events'])
        agg = bad = 0
        for e in r['query_events']:
            args = e['event'].get('arguments', {})
            args = json.loads(args) if isinstance(args, str) else args
            code = args.get('code')
            if not isinstance(code, str):
                continue
            try:
                tree = ast.parse(code)
            except (SyntaxError, ValueError):
                try:  # documented fallback: code with escaped newlines only
                    assert '\\n' in code and '\n' not in code
                    tree = ast.parse(code.replace('\\n', '\n'))
                except (AssertionError, SyntaxError, ValueError):
                    bad += 1
                    continue
            for node in ast.walk(tree):
                if isinstance(node, ast.Call):
                    f = node.func
                    name = f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else ''
                    agg += name in AGG
        a['query_ast_aggregate_calls_present'] = int(agg > 0) if not bad else np.nan
        a['ast_parse_failures'] = bad
        rows.append(a)
    return pd.DataFrame(rows)




# --------------------------------------------------------------------------
# Clarification (Sec. 6.4.5)
# --------------------------------------------------------------------------

def load_exchanges():
    ex = pd.DataFrame(readgz('clarification-exchanges.json.gz'))
    ex['run_idx'] = ex.run_id.str.extract(r'_r(\d+)_')[0].astype(int)
    check('clarification exchange records = 1463', len(ex) == 1463, len(ex))
    return ex


CHR_RE = re.compile(r'\bchr(?:omosome)?\s*([0-9]{1,2}|X|Y|M)\b', re.I)
GSM_RE = re.compile(r'\bGSM\d{5,}\b')






# --------------------------------------------------------------------------
# Experts (Sec. 7)
# --------------------------------------------------------------------------

def load_experts(levels):
    h = pd.DataFrame(json.loads((DATA / 'expert-responses.json').read_text()))
    h['rating'] = h.rating.astype(int)
    h['anchor'] = h.anchor.map({'True': True, 'False': False})
    h['run_idx'] = h['repeat'].str[1:].astype(int)
    h['architecture'] = np.where(h.scheme.str.startswith('single'), 'Single', 'Multi')
    h['reviewer'] = h.scheme.str.endswith('-pg')
    for f, (code, _) in EXPERT_DIMS.items():
        h[code] = h.failure_dimensions.map(lambda z, f=f: int(z.get(f) == 'wrong'))
    h['issue_count'] = h[[c for c, _ in EXPERT_DIMS.values()]].sum(1)
    h = h.merge(levels, on='spec_id', how='left', validate='many_to_one')
    return h


def rmcorr(d, x='judge', y='rating', subject='participant'):
    """Repeated-measures correlation (Bakdash & Marusich): common within-subject slope."""
    xc = d[x] - d.groupby(subject)[x].transform('mean')
    yc = d[y] - d.groupby(subject)[y].transform('mean')
    r = float(np.corrcoef(xc, yc)[0, 1])
    df = len(d) - d[subject].nunique() - 1
    t = r * np.sqrt(df / (1 - r * r))
    p = 2 * stats.t.sf(abs(t), df)
    ci = np.tanh(np.arctanh(r) + np.array([-1, 1]) * stats.norm.ppf(.975) / np.sqrt(df - 1))
    return dict(N=len(d), subjects=d[subject].nunique(), r_rm=r, df=df, t=float(t), p=float(p),
                ci95_low=ci[0], ci95_high=ci[1])


# --------------------------------------------------------------------------
# Plot helpers
# --------------------------------------------------------------------------
COLORS = {'one-shot': '#454545', 'fixed-pipeline': '#AAAAAA', 'single-author': '#0072B2',
          'single-author-pg': '#0072B2', 'multi-author': '#D55E00', 'multi-author-pg': '#D55E00'}


def bar_by_scheme_scenario(ax, df, value, err=None, schemes=SC, ylabel='', ylim=None, scale=1.0):
    width = .8 / len(schemes)
    for i, s in enumerate(schemes):
        q = df[df.scheme == s].set_index('scenario').reindex(SN)
        xs = np.arange(3) + (i - (len(schemes) - 1) / 2) * width
        pg = s.endswith('-pg')
        ax.bar(xs, q[value] * scale, width * .95, color=COLORS[s], alpha=.45 if pg else 1,
               hatch='////' if pg else None, edgecolor=COLORS[s] if pg else 'none', linewidth=.5,
               yerr=None if err is None else q[err] * scale, error_kw=dict(lw=.7, capsize=1.5),
               label=SHORT[s])
    ax.set_xticks(range(3))
    ax.set_xticklabels(SN)
    ax.set_ylabel(ylabel)
    if ylim:
        ax.set_ylim(*ylim)
    ax.spines[['top', 'right']].set_visible(False)
    ax.grid(axis='y', color='#E7E7E7', lw=.6)
    ax.set_axisbelow(True)


def save_fig(fig, name):
    fig.savefig(FIGS / f'{name}.png', dpi=150, bbox_inches='tight')


def save_csv(df, name, index=False):
    df.to_csv(RESULTS / name, index=index)
