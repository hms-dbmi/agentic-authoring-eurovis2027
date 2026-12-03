#!/usr/bin/env python3
"""Build the static data bundle for the scientific supplement (docs/).

Writes (docs-root-relative paths everywhere):
  docs/data/comparative/index.json            one row per authoring attempt (2,700)
  docs/data/comparative/records/rNNNN.json.gz full per-attempt record (gzip, mtime 0; the
                                              frontend decodes with DecompressionStream('gzip'))
  docs/data/expert/index.json                 200 expert responses, 164 stimuli
  docs/data/expert/stimuli/vNNN.json          the stimulus exactly as shown to experts
  docs/assets/images/<sha256>.{webp,png}      lossless images, named by SHA-256 of the
                                              original decoded image bytes
  docs/assets/expert-interface.png            screenshot of the rating interface

Scientific values come from the reproducibility bundle (selected judgments = original
judgments with the 22 clarification replacements applied, same as analysis.py), the raw
run case files (specs, traces, images) and the expert study config / responses.  Only
whitelisted fields are exported; every exported string is scrubbed for local paths,
localhost URLs, e-mail addresses, credential-like tokens and source-run identifiers.
Expert comments are kept verbatim unless a high-confidence PII pattern is found.

Python standard library only.  Usage:
  python3 scripts/build-supplement-data.py --workspace W --interface PNG [--report PATH]
                                           [--skip-image-copy]
(--report defaults to W/work/supplement-data/validation.json, which stays outside the repo.)
"""
from __future__ import annotations

import argparse
import base64
import collections
import gzip
import hashlib
import json
import math
import os
import re
import shutil
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DOCS = REPO / 'docs'

KEY = ('spec_id', 'scenario', 'scheme', 'run_idx')
SC = ['one-shot', 'fixed-pipeline', 'single-author', 'single-author-pg', 'multi-author', 'multi-author-pg']
SN = ['S1', 'S2', 'S3']
AGENTIC = set(SC[2:])
LABEL = dict(zip(SC, ['Direct Generation', 'Fixed Pipeline', 'Single Agent', 'Single Agent + Reviewer',
                      'Multi Agents', 'Multi Agents + Reviewer']))

EXPECT = dict(attempts=2700, judged=2693, replacements=22, no_spec=7, final_images=2675,
              reference_images=2700, agentic=1800, baseline=900, manifest_images=8651, webp=8650, png=1,
              image_bytes=636171922, responses=200, stimuli=164, anchors=4, experts=10)

FAILURES: list[str] = []
CHECKS: list[dict] = []


def check(name, ok, detail=''):
    CHECKS.append(dict(check=name, passed=bool(ok), detail=str(detail)))
    if not ok:
        FAILURES.append(f'{name}: {detail}')
        print('CHECK FAILED:', name, detail, file=sys.stderr)
    return bool(ok)


def readgz(p):
    with gzip.open(p, 'rt', encoding='utf-8') as f:
        return json.load(f)


def key(r):
    return tuple(r[k] for k in KEY)


def dump(obj, path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    s = json.dumps(obj, ensure_ascii=False, separators=(',', ':'), allow_nan=False)
    path.write_text(s, encoding='utf-8')
    return len(s.encode('utf-8'))


def dump_gz(obj, path: Path):
    """Losslessly gzip one JSON record (deterministic: mtime 0, no file name). Returns
    (compressed_bytes, decoded_bytes, decode_ok)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(obj, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode('utf-8')
    gz = gzip.compress(raw, compresslevel=9, mtime=0)
    path.write_bytes(gz)
    ok = gzip.decompress(path.read_bytes()) == raw and canon(json.loads(raw)) == canon(obj)
    return len(gz), len(raw), ok


def strip_keys(x, names, counter):
    """Recursively drop dict keys in `names` (order of all remaining content preserved)."""
    if isinstance(x, dict):
        out = {}
        for k, v in x.items():
            if k in names:
                counter[k] += 1
                continue
            out[k] = strip_keys(v, names, counter)
        return out
    if isinstance(x, list):
        return [strip_keys(v, names, counter) for v in x]
    return x


# --------------------------------------------------------------------------
# Image references
# --------------------------------------------------------------------------
DATA_URI = re.compile(r'data:image/[A-Za-z0-9.+-]+;base64,([A-Za-z0-9+/=\r\n]+)')


class Images:
    def __init__(self, manifest):
        self.by_sha = {}
        for m in manifest:
            self.by_sha[m['sourceSha256']] = 'assets/' + m['path']
        self.used = set()
        self.occurrences = 0
        self.unmatched = 0

    def ref(self, b64: str):
        sha = hashlib.sha256(base64.b64decode(b64)).hexdigest()
        p = self.by_sha.get(sha)
        if p is None:
            self.unmatched += 1
            return None
        self.used.add(sha)
        self.occurrences += 1
        return p

    def replace_in_string(self, s: str):
        if 'base64,' not in s:
            return s
        m = DATA_URI.fullmatch(s)
        if m:
            p = self.ref(m.group(1))
            return p if p else '[image unavailable]'
        return DATA_URI.sub(lambda mm: self.ref(mm.group(1)) or '[image unavailable]', s)

    def walk(self, x):
        if isinstance(x, str):
            return self.replace_in_string(x)
        if isinstance(x, list):
            return [self.walk(v) for v in x]
        if isinstance(x, dict):
            return {k: self.walk(v) for k, v in x.items()}
        return x


# --------------------------------------------------------------------------
# Sanitisation (strings only; numbers/bools are never touched)
# --------------------------------------------------------------------------
R = '[redacted]'
_PATH_CHARS = r'[^\s"\'`<>()\[\]{},;|]*'
SANITIZE = [
    ('source_run_id', re.compile(r'\b\d{8}_\d{6}_main_[A-Za-z0-9_.-]+')),
    ('file_url', re.compile(r'file://' + _PATH_CHARS)),
    ('local_path', re.compile(r'(?<![\w.:/~-])(?:~|/Users|/home|/private|/var/folders|/tmp|/Volumes|/root|/mnt)/'
                              + _PATH_CHARS)),
    ('windows_path', re.compile(r'\b[A-Za-z]:\\\\?(?:Users|Documents and Settings)\\' + _PATH_CHARS)),
    ('localhost', re.compile(r'(?:https?://)?(?:localhost|127\.0\.0\.1|0\.0\.0\.0)(?::\d+)?' + _PATH_CHARS,
                             re.I)),
    ('email', re.compile(r'(?<![\w.+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}\b')),
    ('token', re.compile(r'\bsk-(?:proj-|ant-)?[A-Za-z0-9_-]{20,}|\bgh[pousr]_[A-Za-z0-9]{30,}'
                         r'|\bgithub_pat_[A-Za-z0-9_]{20,}|\bAKIA[0-9A-Z]{16}\b|\bAIza[0-9A-Za-z_-]{35}'
                         r'|\bxox[abprs]-[A-Za-z0-9-]{10,}|\bya29\.[A-Za-z0-9_-]{20,}'
                         r'|\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}')),
    ('bearer', re.compile(r'(?i)\bBearer\s+[A-Za-z0-9._~+/-]{16,}=*')),
]
# key=value style credentials: keep the key, redact the value
CRED_KV = re.compile(r'(?i)\b((?:api[_-]?key|access[_-]?token|auth[_-]?token|refresh[_-]?token|client[_-]?secret'
                     r'|secret[_-]?key|password|passwd|invite[_-]?token)\b["\']?\s*[:=]\s*["\']?)'
                     r'([^\s"\',}]{6,})')


class Sanitizer:
    def __init__(self):
        self.counts = collections.Counter()

    def s(self, x: str):
        for name, rx in SANITIZE:
            x, n = rx.subn(R, x)
            if n:
                self.counts[name] += n
        x, n = CRED_KV.subn(lambda m: m.group(1) + R, x)
        if n:
            self.counts['credential_kv'] += n
        return x

    def walk(self, x):
        if isinstance(x, str):
            return self.s(x)
        if isinstance(x, list):
            return [self.walk(v) for v in x]
        if isinstance(x, dict):
            return {self.s(k) if isinstance(k, str) else k: self.walk(v) for k, v in x.items()}
        if isinstance(x, float) and not math.isfinite(x):
            self.counts['nonfinite_number_to_null'] += 1
            return None
        return x


# Post-build scan: anything matching here in public data is reported (counts only).
SCAN = {
    'base64_data_uri': re.compile(r'data:[a-z]+/[A-Za-z0-9.+-]+;base64,'),
    'local_path': SANITIZE[2][1],
    'localhost': SANITIZE[4][1],
    'email': SANITIZE[5][1],
    'token': SANITIZE[6][1],
    'bearer': SANITIZE[7][1],
    'credential_kv': CRED_KV,
    'source_run_id': SANITIZE[0][1],
    'user_home_name': re.compile(re.escape(Path.home().name), re.I),
    'firebase_invite': re.compile(r'preliminary-invites/[A-Za-z0-9]'),
}
FORBIDDEN_KEYS = {'run_id', 'source_experiment', 'source_run', 'original_id', 'replacement_id', 'case_id',
                  'case_sha256', 'source_case_sha256', 'participant', 'participantId', 'invite', 'token',
                  'email', 'output_dir', 'timestamp', 'createdAt', 'updatedAt', 'config_git_hash'}


def numeric_leaves(x, p=''):
    """All non-string leaves (numbers/bools/None) with their paths, for value-identity checks."""
    if isinstance(x, dict):
        for k, v in x.items():
            yield from numeric_leaves(v, p + '/' + str(k))
    elif isinstance(x, list):
        for i, v in enumerate(x):
            yield from numeric_leaves(v, f'{p}/{i}')
    elif not isinstance(x, str):
        yield p, x


def same_numbers(a, b):
    la, lb = list(numeric_leaves(a)), list(numeric_leaves(b))
    if len(la) != len(lb):
        return False
    for (pa, va), (pb, vb) in zip(la, lb):
        if pa != pb or type(va) is not type(vb):
            return False
        if isinstance(va, float) and math.isnan(va):
            if not (isinstance(vb, float) and math.isnan(vb)):
                return False
        elif va != vb:
            return False
    return True


def canon(x):
    return json.dumps(x, sort_keys=True, ensure_ascii=False, separators=(',', ':'))


# --------------------------------------------------------------------------
# Main build
# --------------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--workspace', type=Path, required=True)
    ap.add_argument('--interface', type=Path, required=True)
    ap.add_argument('--report', type=Path, default=None)
    ap.add_argument('--skip-image-copy', action='store_true', help='reuse already-copied images (still verified)')
    a = ap.parse_args()
    W = a.workspace
    DATA = W / 'outputs/authoring-reproducibility/data'
    WEBP = W / 'outputs/current-experiment-webp'
    report_path = a.report or (W / 'work/supplement-data/validation.json')
    STUDY = REPO / 'revisit/public/prelim-assigned'

    san = Sanitizer()
    report = collections.OrderedDict()

    # ---------------- scientific inputs ----------------
    ledger = readgz(DATA / 'run-ledger.json.gz')
    original = readgz(DATA / 'original-judge.json.gz')
    repl = readgz(DATA / 'clarification-replacements.json.gz')
    exchanges = readgz(DATA / 'clarification-exchanges.json.gz')
    authoring = readgz(DATA / 'authoring-records.json.gz')
    experts = json.loads((DATA / 'expert-responses.json').read_text())
    check('ledger attempts', len(ledger) == EXPECT['attempts'], len(ledger))
    check('original judgments', len(original) == EXPECT['judged'], len(original))
    check('replacement judgments', len(repl) == EXPECT['replacements'], len(repl))
    check('authoring records', len(authoring) == EXPECT['judged'], len(authoring))

    L = {key(r): r for r in ledger}
    check('ledger keys unique', len(L) == len(ledger))
    specs = {k[0] for k in L}
    grid = {(sp, sn, sc, ri) for sp in specs for sn in SN for sc in SC for ri in range(3)}
    check('ledger grid 50 specs x 6 schemes x 3 scenarios x 3 repetitions',
          len(specs) == 50 and set(L) == grid and len(grid) == EXPECT['attempts'],
          f'specs={len(specs)} scenarios={sorted({k[1] for k in L})} schemes={len({k[2] for k in L})} '
          f'runs={sorted({k[3] for k in L})} grid_match={set(L) == grid}')
    by_run = {r['run_id']: key(r) for r in ledger}
    check('ledger run ids unique', len(by_run) == len(ledger))

    # selected judgments, identical to analysis.load_selected_judge
    sel = {key(r): r for r in original}
    check('original judge keys unique', len(sel) == EXPECT['judged'])
    rkeys = [key(r) for r in repl]
    check('replacement keys unique and matched', len(set(rkeys)) == 22 and all(k in sel for k in rkeys))
    for r in repl:
        sel[key(r)] = r
    replaced = set(rkeys)
    check('judged keys == ledger has_spec keys', set(sel) == {k for k, r in L.items() if r['has_spec']})

    auth = {key(r): r for r in authoring}
    check('authoring keys == judged keys', set(auth) == set(sel))

    ex_by_key = collections.defaultdict(list)
    ex_unmatched = 0
    for e in exchanges:
        k = by_run.get(e['run_id'])
        if k is None:
            ex_unmatched += 1
            continue
        check_ok = (e['spec_id'], e['scenario'], e['scheme']) == k[:3]
        if not check_ok:
            ex_unmatched += 1
            continue
        ex_by_key[k].append(e)
    check('clarification exchanges all matched to ledger keys', ex_unmatched == 0, ex_unmatched)

    # ---------------- images ----------------
    manifest = json.loads((WEBP / 'manifest.json').read_text())
    shas = [m['sourceSha256'] for m in manifest]
    check('manifest unique images', len(manifest) == EXPECT['manifest_images'] and len(set(shas)) == len(shas),
          len(manifest))
    exts = collections.Counter(Path(m['path']).suffix for m in manifest)
    check('manifest formats 8650 webp + 1 png', exts == {'.webp': 8650, '.png': 1}, dict(exts))
    for m in manifest:
        check_name = Path(m['path']).stem == m['sourceSha256']
        if not check_name:
            check('manifest path is named by source sha', False, 'mismatch')
            break
    img_dir = DOCS / 'assets/images'
    img_dir.mkdir(parents=True, exist_ok=True)
    total = 0
    bad_hash = 0
    wanted = set()
    for m in manifest:
        src = WEBP / m['path']
        dst = img_dir / Path(m['path']).name
        wanted.add(dst.name)
        expect_bytes = m.get('webpBytes', m.get('outputBytes'))
        if not a.skip_image_copy or not dst.exists() or dst.stat().st_size != expect_bytes:
            shutil.copyfile(src, dst)
        data = dst.read_bytes()
        total += len(data)
        expect_sha = m.get('webpSha256') or m['sourceSha256']
        if hashlib.sha256(data).hexdigest() != expect_sha or len(data) != expect_bytes:
            bad_hash += 1
    stale = [p for p in img_dir.iterdir() if p.name not in wanted]
    for p in stale:
        p.unlink()
    check('image files copied with exact hashes', bad_hash == 0, bad_hash)
    check('image bytes total', total == EXPECT['image_bytes'], total)
    report['images'] = dict(files=len(wanted), bytes=total, webp=exts['.webp'], png=exts['.png'],
                            hash_mismatches=bad_hash, stale_removed=len(stale))
    images = Images(manifest)

    iface = DOCS / 'assets/expert-interface.png'
    shutil.copyfile(a.interface, iface)
    check('interface image copied', iface.read_bytes() == a.interface.read_bytes())

    # ---------------- comparative records ----------------
    inv = json.loads((W / 'work/suppl-audit-content/current-run-inventory.json').read_text())['runs']
    check('inventory runs', len(inv) == EXPECT['attempts'] and len(set(inv)) == len(inv), len(inv))
    run_dir_for = {}
    for d in inv:
        k = by_run.get(Path(d).name)
        if k is None:
            check('inventory run present in ledger', False, 'unmatched inventory directory')
            continue
        run_dir_for[k] = Path(d)
    check('inventory covers every ledger key', set(run_dir_for) == set(L), len(run_dir_for))

    order = sorted(L, key=lambda k: (k[0], SN.index(k[1]), SC.index(k[2]), k[3]))
    rid = {k: f'r{i + 1:04d}' for i, k in enumerate(order)}

    comp_dir = DOCS / 'data/comparative'
    if comp_dir.exists():
        shutil.rmtree(comp_dir)
    (comp_dir / 'records').mkdir(parents=True)

    rows = []
    rec_bytes = rec_raw_bytes = 0
    c = collections.Counter()
    final_spec_by_key, query_by_key, final_img_by_key = {}, {}, {}
    for k in order:
        lr = L[k]
        files = sorted((run_dir_for[k] / 'cases').glob('*.json'))
        if not check('one case file per run', len(files) == 1, f'{rid[k]}:{len(files)}'):
            continue
        raw = files[0].read_bytes()
        if hashlib.sha256(raw).hexdigest() != lr['case_sha256']:
            c['case_sha_mismatch'] += 1
        case = json.loads(raw)
        ent_list = case['schemes'].get(k[2])
        if not ent_list or len(case['schemes']) != 1 or len(ent_list) != 1:
            c['case_scheme_mismatch'] += 1
            continue
        e = ent_list[0]
        if (case['metadata']['spec_id'], case['scenario']) != k[:2] or case['level'] != lr['level']:
            c['case_key_mismatch'] += 1

        has_spec = e.get('spec') is not None
        if has_spec != bool(lr['has_spec']):
            c['has_spec_mismatch'] += 1
        if e.get('elapsed_seconds') != lr['elapsed_seconds']:
            c['elapsed_mismatch'] += 1
        if has_spec and canon(e['spec']) != canon(auth[k]['spec']):
            c['spec_vs_authoring_mismatch'] += 1

        final_img = images.replace_in_string(e['spec_img']) if e.get('spec_img') else None
        ref_img = images.replace_in_string(e['gt_img']) if e.get('gt_img') else None
        c['final_images'] += final_img is not None
        c['reference_images'] += ref_img is not None
        if has_spec and final_img is None:
            c['final_spec_without_image'] += 1
        if final_img is not None and not has_spec:
            c['image_without_spec'] += 1

        agentic = k[2] in AGENTIC
        has_trace = 'messages' in e and 'event_log' in e
        if has_trace != agentic:
            c['trace_presence_mismatch'] += 1
        messages = images.walk(e.get('messages') or []) if agentic else []
        event_log = images.walk(e.get('event_log') or []) if agentic else []

        j = sel.get(k)
        judge = j['result'] if j else None
        composite = j['result']['composite'] if j else None

        clar = [dict(index=x['exchange_index'], source=x['source'], askedBy=x.get('asked_by'),
                     question=x['question'], answer=x['answer'])
                for x in sorted(ex_by_key.get(k, []), key=lambda x: x['exchange_index'])]
        if len(clar) != lr['exchange_count']:
            c['exchange_count_mismatch'] += 1

        rec = collections.OrderedDict(
            id=rid[k], specId=k[0], scenario=k[1], level=lr['level'], scheme=k[2], repeat=k[3],
            hasSpec=has_spec, spec=e.get('spec'), referenceSpec=case['ground_truth_spec'], query=case['query'],
            traceAvailable=agentic, messages=messages, eventLog=event_log, clarifications=clar,
            judge=judge, judgeReplaced=k in replaced, composite=composite,
            usage=e.get('usage'), elapsedSeconds=e.get('elapsed_seconds'),
            finalImage=final_img, referenceImage=ref_img)
        # temporary local render directories (output location metadata, no scientific content)
        dropped = collections.Counter()
        rec = strip_keys(rec, {'output_dir'}, dropped)
        c['output_dir_fields_dropped'] += dropped['output_dir']
        rec = san.walk(rec)
        # value identity of judge/spec/usage after sanitisation
        if judge is not None and not same_numbers(rec['judge'], judge):
            c['judge_numeric_changed'] += 1
        if has_spec and not same_numbers(rec['spec'], e['spec']):
            c['spec_numeric_changed'] += 1
        if canon(rec['judge']) != canon(judge):
            c['judge_strings_sanitized_records'] += 1
        if has_spec and canon(rec['spec']) != canon(e['spec']):
            c['spec_strings_sanitized_records'] += 1
        path = f'data/comparative/records/{rid[k]}.json.gz'
        gz_n, raw_n, ok = dump_gz(rec, DOCS / path)
        rec_bytes += gz_n
        rec_raw_bytes += raw_n
        c['gzip_roundtrip_failures'] += not ok
        final_spec_by_key[k] = e.get('spec')
        query_by_key[k] = case['query']
        final_img_by_key[k] = rec['finalImage']
        c['agentic' if agentic else 'baseline'] += 1
        c['clarifications'] += len(clar)
        rows.append(collections.OrderedDict(
            id=rid[k], specId=k[0], scenario=k[1], level=lr['level'], scheme=k[2], repeat=k[3],
            hasSpec=has_spec, composite=composite, finalImage=rec['finalImage'],
            referenceImage=rec['referenceImage'], recordPath=path, elapsedSeconds=rec['elapsedSeconds'],
            traceAvailable=agentic, judgeReplaced=k in replaced, gatePass=(judge['gates']['gate'] if judge else None),
            clarificationCount=len(clar)))
        del case, e, messages, event_log, raw

    for name in ['case_sha_mismatch', 'case_scheme_mismatch', 'case_key_mismatch', 'has_spec_mismatch',
                 'elapsed_mismatch', 'spec_vs_authoring_mismatch', 'image_without_spec', 'trace_presence_mismatch',
                 'exchange_count_mismatch', 'judge_numeric_changed', 'spec_numeric_changed',
                 'gzip_roundtrip_failures']:
        check(f'comparative: {name} == 0', c[name] == 0, c[name])
    check('comparative records written', len(rows) == EXPECT['attempts'], len(rows))
    check('records with final spec', sum(r['hasSpec'] for r in rows) == EXPECT['judged'])
    check('final images 2675', c['final_images'] == EXPECT['final_images'], c['final_images'])
    check('final specs without image 18', c['final_spec_without_image'] == 18, c['final_spec_without_image'])
    check('reference images 2700', c['reference_images'] == EXPECT['reference_images'], c['reference_images'])
    check('agentic 1800 / baseline 900', (c['agentic'], c['baseline']) == (1800, 900), (c['agentic'], c['baseline']))
    check('clarification exchanges exported', c['clarifications'] == len(exchanges), c['clarifications'])
    check('composite null exactly for 7 no-spec attempts',
          sum(r['composite'] is None for r in rows) == EXPECT['no_spec']
          and all((r['composite'] is None) == (not r['hasSpec']) for r in rows))
    check('selected composites exact', all(r['composite'] == sel[(r['specId'], r['scenario'], r['scheme'],
                                                                   r['repeat'])]['result']['composite']
                                           for r in rows if r['hasSpec']))
    gate_fail = [r for r in rows if r['gatePass'] is False]
    check('gate failures keep composite 0', all(r['composite'] == 0 for r in gate_fail), len(gate_fail))

    comp_index = collections.OrderedDict(
        schemaVersion=1,
        summary=collections.OrderedDict(
            attempts=len(rows), withFinalSpec=sum(r['hasSpec'] for r in rows),
            withoutFinalSpec=sum(not r['hasSpec'] for r in rows), judged=sum(r['composite'] is not None for r in rows),
            judgeReplacementsApplied=len(replaced), gateFailures=len(gate_fail),
            finalImages=c['final_images'], finalSpecsWithoutImage=c['final_spec_without_image'],
            referenceImages=c['reference_images'], agenticTraces=c['agentic'], baselineWithoutTrace=c['baseline'],
            clarificationExchanges=c['clarifications'], specifications=len({k[0] for k in L}),
            repeatsPerCell=3, schemeLabels=LABEL,
            notes=['Composite is null for attempts without a final specification (excluded from output analyses).',
                   'Gate failures are scored 0, as in the original analysis.',
                   'Selected judgment = original judgment, replaced by the clarification re-judgment for 22 attempts.',
                   'Baseline schemes (one-shot, fixed-pipeline) have no agent trace; messages/eventLog are empty.',
                   'Record ids are assigned by sorting (specId, scenario, scheme order, repeat).']),
        schemes=SC, scenarios=SN, records=rows)
    comp_index = san.walk(comp_index)
    idx_bytes = dump(comp_index, comp_dir / 'index.json')
    report['comparative'] = dict(records=len(rows), record_gz_bytes=rec_bytes, record_decoded_bytes=rec_raw_bytes,
                                 index_bytes=idx_bytes,
                                 counts={k: v for k, v in c.items()})

    # ---------------- expert study ----------------
    cfg = json.loads((STUDY / 'config.json').read_text())
    batches = {b['id']: [x.removeprefix('item_') for x in b['components']]
               for b in cfg['sequence']['components'] if isinstance(b, dict)}
    check('ten batches of 20', len(batches) == 10 and all(len(v) == 20 for v in batches.values()))
    item_counts = collections.Counter(i for v in batches.values() for i in v)
    anchors_cfg = {i for i, n in item_counts.items() if n > 1}
    check('164 distinct stimuli, 4 shared anchors', len(item_counts) == 164 and len(anchors_cfg) == 4,
          (len(item_counts), len(anchors_cfg)))
    stim_files = sorted((STUDY / 'items').glob('v*.json'))
    check('164 stimulus files', len(stim_files) == 164 and {p.stem for p in stim_files} == set(item_counts))
    stim = {p.stem: json.loads(p.read_text()) for p in stim_files}

    check('200 expert responses', len(experts) == EXPECT['responses'], len(experts))
    resp_keys = collections.Counter((r['participant'], r['order']) for r in experts)
    check('participant/order unique', all(v == 1 for v in resp_keys.values()) and len(resp_keys) == 200)

    stim_key = {}
    mismatch = collections.Counter()
    exp_rows = []
    for r in sorted(experts, key=lambda r: (r['participant'], r['order'])):
        b = f"batch{r['participant']}"
        vid = batches[b][r['order'] - 1]
        run_idx = int(str(r['repeat']).lstrip('r'))
        k = (r['spec_id'], r['scenario'], r['scheme'], run_idx)
        if k not in L:
            mismatch['response_key_not_in_ledger'] += 1
        if stim_key.setdefault(vid, k) != k:
            mismatch['stimulus_maps_to_multiple_keys'] += 1
        anchor = {'True': True, 'False': False}.get(r['anchor'], r['anchor'])
        if anchor != (vid in anchors_cfg):
            mismatch['anchor_flag_vs_config'] += 1
        exp_rows.append((r, vid, k, anchor))

    for vid, k in stim_key.items():
        s = stim[vid]
        if s.get('recordId') != vid:
            mismatch['stimulus_recordId'] += 1
        if canon(s.get('spec')) != canon(final_spec_by_key.get(k)):
            mismatch['stimulus_spec_vs_final_spec'] += 1
        if s.get('query') != query_by_key.get(k):
            mismatch['stimulus_query_vs_case_query'] += 1
        instr = cfg['components'].get('item_' + vid, {}).get('instruction')
        if instr is not None and instr != s.get('query'):
            mismatch['config_instruction_vs_stimulus_query'] += 1
    check('every config stimulus used by a response', set(stim_key) == set(item_counts),
          len(set(item_counts) - set(stim_key)))
    for name in ['response_key_not_in_ledger', 'stimulus_maps_to_multiple_keys', 'anchor_flag_vs_config',
                 'stimulus_recordId', 'stimulus_spec_vs_final_spec', 'stimulus_query_vs_case_query',
                 'config_instruction_vs_stimulus_query']:
        check(f'expert: {name} == 0', mismatch[name] == 0, mismatch[name])
    mapping_verified = not any(mismatch.values())

    # comments: verbatim, PII only flagged (and redacted for high-confidence patterns)
    pii_flags = collections.Counter()
    pii_records = []
    PHONE = re.compile(r'(?<![\w:,.-])\+?\(?\d{3}\)?[\s.-]\d{3}[\s.-]\d{4}(?![\w,])')
    NAMEISH = re.compile(r"(?i)\b(my name is|i am dr\.?|i'm dr\.?|contact me|reach me at)\b")
    URL = re.compile(r'https?://\S+')

    exp_dir = DOCS / 'data/expert'
    if exp_dir.exists():
        shutil.rmtree(exp_dir)
    (exp_dir / 'stimuli').mkdir(parents=True)
    records = []
    for i, (r, vid, k, anchor) in enumerate(exp_rows):
        eid = f'x{i + 1:03d}'
        comment = r['comment']
        if isinstance(comment, str):
            flagged = []
            for nm, rx in [('phone', PHONE), ('self_identification', NAMEISH), ('url', URL)]:
                if rx.search(comment):
                    flagged.append(nm)
            before = comment
            comment = san.s(comment)  # redacts only e-mails/tokens/paths/localhost if present
            if comment != before:
                flagged.append('redacted_pattern')
            for f in flagged:
                pii_flags[f] += 1
            if flagged:
                pii_records.append(dict(id=eid, flags=flagged))
        rating = int(r['rating'])
        if str(rating) != str(r['rating']):
            mismatch['rating_not_integer'] += 1
        records.append(collections.OrderedDict(
            id=eid, expert=f"E{r['participant']}", order=r['order'], stimulusId=vid, specId=k[0], scenario=k[1],
            scheme=k[2], repeat=k[3], anchor=anchor, rating=rating, comment=comment,
            nothingToSay=r.get('nothing_to_say'), failureDimensions=r['failure_dimensions'],
            renderStatus=r['render_status'], recordId=rid.get(k)))
    check('expert ratings integer-valued', mismatch['rating_not_integer'] == 0)
    stimuli = []
    stim_bytes = 0
    for vid in sorted(stim_key):
        k = stim_key[vid]
        s = stim[vid]
        out = collections.OrderedDict((f, s[f]) for f in ('recordId', 'query', 'spec', 'dataPreviews') if f in s)
        out = san.walk(out)
        stim_bytes += dump(out, exp_dir / 'stimuli' / f'{vid}.json')
        stimuli.append(collections.OrderedDict(
            id=vid, recordId=rid.get(k), specId=k[0], scenario=k[1], scheme=k[2], repeat=k[3],
            anchor=vid in anchors_cfg, image=final_img_by_key.get(k),
            recordPath=f'data/comparative/records/{rid[k]}.json.gz' if k in rid else None,
            stimulusPath=f'data/expert/stimuli/{vid}.json',
            specMatchesRecord=canon(s.get('spec')) == canon(final_spec_by_key.get(k))))
    check('every stimulus has a rendered final image', all(s['image'] for s in stimuli),
          sum(not s['image'] for s in stimuli))
    exp_index = collections.OrderedDict(
        schemaVersion=1,
        summary=collections.OrderedDict(
            responses=len(records), experts=len({r['expert'] for r in records}), stimuli=len(stimuli),
            anchors=len(anchors_cfg), responsesPerExpert=20, mappingVerified=mapping_verified,
            notes=['Expert k (E1..E10) received study batch k; order is the presentation position (1-20).',
                   'Four anchor stimuli were shown to every expert; the remaining 160 were each shown once.',
                   'Stimulus files are the exact request, specification and data previews shown to experts.',
                   'Comments are reproduced verbatim.']),
        experts=[f'E{i}' for i in range(1, 11)], interfaceImage='assets/expert-interface.png',
        records=records, stimuli=stimuli)
    exp_index = san.walk(exp_index)
    # comments were already processed above; make sure the walk did not alter them further
    exp_idx_bytes = dump(exp_index, exp_dir / 'index.json')
    check('expert anchors 4 / responses 40 anchor rows',
          sum(r['anchor'] for r in records) == 40 and len({r['stimulusId'] for r in records if r['anchor']}) == 4)
    report['expert'] = dict(responses=len(records), stimuli=len(stimuli), anchors=len(anchors_cfg),
                            index_bytes=exp_idx_bytes, stimuli_bytes=stim_bytes,
                            mapping_mismatches={k: v for k, v in mismatch.items()},
                            comment_pii_flags=dict(pii_flags), comment_pii_flagged_records=pii_records)

    # ---------------- image reference integrity ----------------
    check('no unmatched embedded images', images.unmatched == 0, images.unmatched)
    report['image_references'] = dict(occurrences_replaced=images.occurrences, unique_referenced=len(images.used),
                                      unmatched=images.unmatched)

    # ---------------- post-build scan of all public data ----------------
    scan = collections.Counter()
    key_hits = collections.Counter()
    missing_refs = set()
    data_bytes = 0
    files = 0
    ref_rx = re.compile(r'assets/images/[0-9a-f]{64}\.(?:webp|png)')

    def scan_obj(x):
        if isinstance(x, dict):
            for kk, v in x.items():
                if kk in FORBIDDEN_KEYS:
                    key_hits[kk] += 1
                scan_obj(kk)
                scan_obj(v)
        elif isinstance(x, list):
            for v in x:
                scan_obj(v)
        elif isinstance(x, str):
            for nm, rx in SCAN.items():
                n = len(rx.findall(x))
                if n:
                    scan[nm] += n
            for lit in private_literals:
                if lit in x:
                    scan['source_absolute_path'] += 1
            for m in ref_rx.findall(x):
                if not (DOCS / m).exists():
                    missing_refs.add(m)
            if x.startswith('data/comparative/records/') and not (DOCS / x).exists():
                missing_refs.add(x)

    private_literals = {str(W.resolve()), str(W), str(a.interface), str(a.interface.resolve()), str(Path.home())}
    decoded_bytes = 0
    stale_plain = sorted((DOCS / 'data/comparative/records').glob('*.json'))
    check('no stale plain-JSON records', not stale_plain, len(stale_plain))
    gz_files = sorted((DOCS / 'data/comparative/records').glob('r*.json.gz'))
    check('2700 gzip records on disk', len(gz_files) == EXPECT['attempts'], len(gz_files))
    for p in sorted((DOCS / 'data').rglob('*')):
        if not p.is_file():
            continue
        b = p.read_bytes()
        data_bytes += len(b)
        files += 1
        if p.name.endswith('.json.gz'):
            check_hdr = b[:2] == b'\x1f\x8b' and b[4:8] == b'\0\0\0\0'
            if not check_hdr:
                scan['gzip_header_not_deterministic'] += 1
            b = gzip.decompress(b)
        elif not p.name.endswith('.json'):
            scan['unexpected_data_file'] += 1
            continue
        decoded_bytes += len(b)
        scan_obj(json.loads(b))
    for nm in list(SCAN) + ['source_absolute_path', 'gzip_header_not_deterministic', 'unexpected_data_file']:
        check(f'public scan: {nm} == 0', scan[nm] == 0, scan[nm])
    check('public scan: no forbidden keys', not key_hits, dict(key_hits))
    check('all referenced images exist', not missing_refs, len(missing_refs))
    docs_bytes = sum(p.stat().st_size for p in DOCS.rglob('*') if p.is_file())
    my_bytes = data_bytes + total + iface.stat().st_size
    check('pipeline outputs below 950 MB', my_bytes < 950 * 10 ** 6, my_bytes)
    check('whole site (docs/, incl. downloads) below 950,000,000 bytes', docs_bytes < 950 * 10 ** 6, docs_bytes)
    report['public_scan'] = dict(files=files, data_bytes=data_bytes, decoded_data_bytes=decoded_bytes,
                                 pattern_hits=dict(scan),
                                 forbidden_keys=dict(key_hits), missing_image_refs=len(missing_refs))
    report['sanitization_counts'] = dict(san.counts)
    report['sizes'] = dict(data_bytes=data_bytes, image_bytes=total, interface_bytes=iface.stat().st_size,
                           pipeline_bytes=my_bytes, docs_total_bytes=docs_bytes)
    report['checks'] = CHECKS
    report['failures'] = FAILURES
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=1))
    print(json.dumps({k: report[k] for k in report if k not in ('checks',)}, indent=1))
    print(f'{sum(c["passed"] for c in CHECKS)}/{len(CHECKS)} checks passed')
    return 1 if FAILURES else 0


if __name__ == '__main__':
    sys.exit(main())
