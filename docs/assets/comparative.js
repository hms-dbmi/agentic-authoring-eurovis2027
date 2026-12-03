// Comparative explorer. Reads data/comparative/index.json and lazily fetches per-record JSON.
// Data is rendered strictly as text; specifications, tool code and HTML in records are never executed.

import {
  el, clear, appendAll, missing, isMissing, badge, statusLoading, statusEmpty, statusError,
  fetchJSON, safeJSONPath, safeImagePath, isDataURI, describeOmittedBlob, stripInlineBlobs, findImageRefs,
  imageFigure, thumbnail, formatNumber, formatDuration, humanizeKey, scalarNode, normalizeEntries,
  kvList, codeBlock, downloadJSON, safeFilename, jsonTree, panel, markCurrentNav,
} from './common.js';

markCurrentNav();

const INDEX_PATH = 'data/comparative/index.json';
const MAX_SELECT = 3;

// Display names for scheme identifiers used in the released code (authoring/README).
// Used only when the index does not provide its own labels.
const SCHEME_FALLBACK = [
  ['one-shot', 'Direct Generation'],
  ['fixed-pipeline', 'Fixed Pipeline'],
  ['single-author', 'Single Agent'],
  ['multi-author', 'Multi Agents'],
  ['single-author-pg', 'Single Agent + Reviewer'],
  ['multi-author-pg', 'Multi Agents + Reviewer'],
];

const $ = (id) => document.getElementById(id);
const dom = {
  form: $('filter-form'), q: $('f-q'), scenario: $('f-scenario'), scheme: $('f-scheme'), repeat: $('f-repeat'),
  spec: $('f-spec'), level: $('f-level'), sort: $('f-sort'), pageSize: $('f-pagesize'),
  summary: $('summary'), count: $('result-count'), results: $('results-root'), pagination: $('pagination'),
  tray: $('selection-tray'), compareSection: $('compare-section'), compareRoot: $('compare-root'),
  closeCompare: $('close-compare'), dialog: $('record-dialog'), dialogTitle: $('dialog-title'),
  dialogBody: $('dialog-body'), dialogToc: $('dialog-toc'), dialogExport: $('dialog-export'), dialogClose: $('dialog-close'),
};

const FILTER_KEYS = ['scenario', 'scheme', 'repeat', 'spec', 'level'];

const state = {
  records: [],
  byId: new Map(),
  labels: { scenario: new Map(), scheme: new Map() },
  hasQueryText: false,
  filters: { q: '', scenario: '', scheme: '', repeat: '', spec: '', level: '' },
  sort: 'default',
  pageSize: 25,
  page: 1,
  selected: [],
  compareOpen: false,
  openId: null,
};

const detailCache = new Map(); // id -> Promise<detail>
let dialogToken = 0;
let compareToken = 0;
let currentDetail = null;
let returnFocus = null;

/* ------------------------------------------------------------------ */
/* Normalisation                                                        */
/* ------------------------------------------------------------------ */

function str(v) {
  return v === undefined || v === null ? '' : String(v);
}

function num(v) {
  if (typeof v === 'number' && Number.isFinite(v)) return v;
  if (typeof v === 'string' && v.trim() !== '' && Number.isFinite(Number(v))) return Number(v);
  return null;
}

function bool(v) {
  if (typeof v === 'boolean') return v;
  if (v === 1 || v === '1' || v === 'true') return true;
  if (v === 0 || v === '0' || v === 'false') return false;
  return null;
}

function normalizeRecord(r, i) {
  if (!r || typeof r !== 'object') return null;
  const id = str(r.id ?? r.recordId ?? r.record_id) || `record-${i + 1}`;
  const gate = bool(r.gate ?? r.gatePass ?? r.gatesPassed ?? r.gate_pass ?? (r.gates && typeof r.gates === 'object' ? r.gates.gate : undefined));
  const rec = {
    raw: r,
    order: i,
    id,
    specId: str(r.specId ?? r.spec_id),
    scenario: str(r.scenario),
    level: str(r.level),
    scheme: str(r.scheme),
    repeat: str(r.repeat ?? r.run_idx ?? r.runIdx),
    hasSpec: bool(r.hasSpec ?? r.has_spec),
    composite: num(r.composite ?? r.score),
    gate,
    finalImage: r.finalImage ?? null,
    referenceImage: r.referenceImage ?? null,
    recordPath: r.recordPath ?? null,
    query: typeof r.query === 'string' ? r.query : null,
    traceAvailable: bool(r.traceAvailable),
    judgeReplaced: bool(r.judgeReplaced),
    clarificationCount: num(r.clarificationCount),
  };
  return rec;
}

function schemeLabel(id) {
  return state.labels.scheme.get(id) || id || 'Not recorded';
}
function scenarioLabel(id) {
  return state.labels.scenario.get(id) || id || 'Not recorded';
}

function buildIndex(data) {
  const rawRecords = Array.isArray(data) ? data : Array.isArray(data?.records) ? data.records : null;
  if (!rawRecords) throw new Error('The record index does not contain a list of records.');
  const records = [];
  const seen = new Set();
  rawRecords.forEach((r, i) => {
    const rec = normalizeRecord(r, i);
    if (!rec || seen.has(rec.id)) return;
    seen.add(rec.id);
    records.push(rec);
  });

  const meta = Array.isArray(data) ? {} : data;
  const schemeEntries = normalizeEntries(meta.schemes);
  const scenarioEntries = normalizeEntries(meta.scenarios);
  const labelMaps = [meta.summary?.schemeLabels, meta.schemeLabels];
  for (const m of labelMaps) {
    if (m && typeof m === 'object' && !Array.isArray(m)) {
      for (const [k, v] of Object.entries(m)) if (typeof v === 'string' && v && !state.labels.scheme.has(k)) state.labels.scheme.set(k, v);
    }
  }
  for (const e of schemeEntries) if (e.label !== e.id && !state.labels.scheme.has(e.id)) state.labels.scheme.set(e.id, e.label);
  for (const e of scenarioEntries) if (e.label !== e.id) state.labels.scenario.set(e.id, e.label);
  for (const [id, label] of SCHEME_FALLBACK) if (!state.labels.scheme.has(id)) state.labels.scheme.set(id, label);

  for (const rec of records) {
    rec.search = [rec.id, rec.specId, rec.scheme, schemeLabel(rec.scheme), rec.scenario, scenarioLabel(rec.scenario), rec.level, rec.query]
      .filter(Boolean).join(' \u0001 ').toLowerCase();
  }
  state.records = records;
  state.byId = new Map(records.map((r) => [r.id, r]));
  state.hasQueryText = records.some((r) => r.query);
  state.schemeOrder = [...schemeEntries.map((e) => e.id), ...SCHEME_FALLBACK.map(([id]) => id)];
  state.scenarioOrder = scenarioEntries.map((e) => e.id);
  return meta;
}

/* ------------------------------------------------------------------ */
/* Filter controls                                                      */
/* ------------------------------------------------------------------ */

const collator = new Intl.Collator('en', { numeric: true, sensitivity: 'base' });

function orderedValues(field, preferred = []) {
  const counts = new Map();
  for (const r of state.records) {
    const v = r[field];
    if (v === '') continue;
    counts.set(v, (counts.get(v) || 0) + 1);
  }
  const vals = [...counts.keys()];
  const rank = (v) => { const i = preferred.indexOf(v); return i === -1 ? Infinity : i; };
  vals.sort((a, b) => (rank(a) - rank(b)) || collator.compare(a, b));
  return vals.map((v) => ({ value: v, count: counts.get(v) }));
}

function fillSelect(select, values, labelFn) {
  const first = select.options[0];
  clear(select).append(first);
  for (const { value, count } of values) {
    const label = labelFn ? labelFn(value) : value;
    const text = label !== value && labelFn ? `${label} (${value})` : label;
    select.append(el('option', { attrs: { value }, text: `${text} — ${count.toLocaleString('en-US')}` }));
  }
  select.disabled = values.length === 0;
}

function setupControls() {
  fillSelect(dom.scenario, orderedValues('scenario', state.scenarioOrder), (v) => scenarioLabel(v));
  fillSelect(dom.scheme, orderedValues('scheme', state.schemeOrder), (v) => schemeLabel(v));
  fillSelect(dom.repeat, orderedValues('repeat'), (v) => (/^\d+$/.test(v) ? `Repetition ${v}` : v));
  fillSelect(dom.spec, orderedValues('specId'));
  fillSelect(dom.level, orderedValues('level'));
  dom.q.placeholder = state.hasQueryText ? 'Query text, record ID, specification or scheme' : 'Record ID, specification or scheme';
}

function readControls() {
  state.filters.q = dom.q.value.trim();
  for (const k of FILTER_KEYS) state.filters[k] = dom[k].value;
  state.sort = dom.sort.value;
  state.pageSize = Number(dom.pageSize.value) || 25;
}

function writeControls() {
  dom.q.value = state.filters.q;
  for (const k of FILTER_KEYS) {
    const sel = dom[k];
    sel.value = state.filters[k];
    if (sel.value !== state.filters[k]) { sel.value = ''; state.filters[k] = ''; }
  }
  dom.sort.value = state.sort;
  if (dom.sort.value !== state.sort) { dom.sort.value = 'default'; state.sort = 'default'; }
  dom.pageSize.value = String(state.pageSize);
  if (dom.pageSize.value !== String(state.pageSize)) { dom.pageSize.value = '25'; state.pageSize = 25; }
}

/* ------------------------------------------------------------------ */
/* URL state                                                            */
/* ------------------------------------------------------------------ */

function readURL() {
  const p = new URLSearchParams(location.search);
  state.filters.q = p.get('q') || '';
  for (const k of FILTER_KEYS) state.filters[k] = p.get(k) || '';
  state.sort = p.get('sort') || 'default';
  state.pageSize = Number(p.get('size')) || 25;
  state.page = Math.max(1, Number(p.get('page')) || 1);
  state.selected = (p.get('sel') || '').split(',').filter((id) => id && state.byId.has(id)).slice(0, MAX_SELECT);
  state.selected = [...new Set(state.selected)];
  state.compareOpen = p.get('compare') === '1' && state.selected.length > 0;
  state.openId = p.get('record') || null;
}

function writeURL() {
  const p = new URLSearchParams();
  if (state.filters.q) p.set('q', state.filters.q);
  for (const k of FILTER_KEYS) if (state.filters[k]) p.set(k, state.filters[k]);
  if (state.sort !== 'default') p.set('sort', state.sort);
  if (state.pageSize !== 25) p.set('size', String(state.pageSize));
  if (state.page > 1) p.set('page', String(state.page));
  if (state.selected.length) p.set('sel', state.selected.join(','));
  if (state.compareOpen && state.selected.length) p.set('compare', '1');
  if (state.openId) p.set('record', state.openId);
  const qs = p.toString();
  const url = `${location.pathname}${qs ? `?${qs}` : ''}`;
  if (url !== `${location.pathname}${location.search}`) history.replaceState(null, '', url);
}

/* ------------------------------------------------------------------ */
/* Filtering & list                                                     */
/* ------------------------------------------------------------------ */

function filtered() {
  const f = state.filters;
  const terms = f.q.toLowerCase().split(/\s+/).filter(Boolean);
  const out = state.records.filter((r) =>
    (!f.scenario || r.scenario === f.scenario) &&
    (!f.scheme || r.scheme === f.scheme) &&
    (!f.repeat || r.repeat === f.repeat) &&
    (!f.spec || r.specId === f.spec) &&
    (!f.level || r.level === f.level) &&
    terms.every((t) => r.search.includes(t)));
  const scoreKey = (r, dir) => (r.composite === null ? (dir > 0 ? Infinity : -Infinity) : r.composite);
  if (state.sort === 'score-desc') out.sort((a, b) => (scoreKey(b, -1) - scoreKey(a, -1)) || a.order - b.order);
  else if (state.sort === 'score-asc') out.sort((a, b) => (scoreKey(a, 1) - scoreKey(b, 1)) || a.order - b.order);
  else if (state.sort === 'id') out.sort((a, b) => collator.compare(a.id, b.id));
  return out;
}

function stateBadges(r) {
  const out = [];
  if (r.hasSpec === false) out.push(badge('No specification produced', 'warn'));
  if (r.gate === true) out.push(badge('Gates passed', 'ok'));
  else if (r.gate === false) out.push(badge('Gate not passed', 'bad'));
  if (r.composite === null && r.hasSpec !== false) out.push(badge('Score not recorded'));
  if (r.clarificationCount) out.push(badge(`${r.clarificationCount} clarification${r.clarificationCount === 1 ? '' : 's'}`, 'info'));
  if (r.judgeReplaced) out.push(badge('Re-judged after clarification', 'info'));
  if (!out.length) out.push(el('span', { class: 'muted small', text: '—' }));
  return out;
}

function scoreText(v) {
  const s = formatNumber(v, 2);
  return s === null ? missing('—') : document.createTextNode(s);
}

function renderList() {
  const rows = filtered();
  const total = rows.length;
  const pages = Math.max(1, Math.ceil(total / state.pageSize));
  if (state.page > pages) state.page = pages;
  const start = (state.page - 1) * state.pageSize;
  const pageRows = rows.slice(start, start + state.pageSize);

  dom.count.textContent = total === 0
    ? 'No matching records'
    : `Showing ${(start + 1).toLocaleString('en-US')}–${(start + pageRows.length).toLocaleString('en-US')} of ${total.toLocaleString('en-US')} matching records`;

  clear(dom.results);
  if (total === 0) {
    const reset = el('button', { class: 'button small', attrs: { type: 'button' }, text: 'Reset filters', on: { click: resetFilters } });
    dom.results.append(el('div', { class: 'status empty', attrs: { role: 'status' } },
      el('p', { text: 'No records match the current filters.' }), reset));
    dom.pagination.hidden = true;
    writeURL();
    return;
  }

  const full = state.selected.length >= MAX_SELECT;
  const tbody = el('tbody');
  for (const r of pageRows) {
    const checked = state.selected.includes(r.id);
    const cb = el('input', { attrs: {
      type: 'checkbox', checked, disabled: !checked && full,
      'aria-label': `Select ${r.id} for comparison`,
      title: !checked && full ? `Up to ${MAX_SELECT} records can be compared` : 'Select for comparison',
    } });
    cb.addEventListener('change', () => toggleSelect(r.id, cb.checked));
    const detailsBtn = el('button', { class: 'button secondary small', attrs: { type: 'button', 'aria-label': `Open details for ${r.id}` }, text: 'Details' });
    detailsBtn.addEventListener('click', () => openRecord(r.id, detailsBtn));
    tbody.append(el('tr', { class: checked ? 'is-selected' : '' },
      el('td', { class: 'select-cell' }, cb),
      el('td', {}, thumbnail(r.finalImage, `Final visualization for ${r.id}`)),
      el('td', { class: 'id-cell' }, el('div', { class: 'cell-stack' }, el('span', { text: r.id }), r.specId ? el('span', { class: 'muted', text: `Spec ${r.specId}` }) : null)),
      el('td', { text: scenarioLabel(r.scenario) }),
      el('td', {}, r.level ? r.level : missing('—')),
      el('td', { text: schemeLabel(r.scheme) }),
      el('td', { class: 'num' }, r.repeat !== '' ? r.repeat : missing('—')),
      el('td', { class: 'num' }, scoreText(r.composite)),
      el('td', {}, el('div', { class: 'cell-stack' }, stateBadges(r))),
      el('td', {}, detailsBtn)));
  }
  const thead = el('thead', {}, el('tr', {},
    el('th', { class: 'select-cell', attrs: { scope: 'col' } }, el('span', { class: 'visually-hidden', text: 'Compare' }), el('span', { attrs: { 'aria-hidden': 'true' }, text: '✓' })),
    el('th', { attrs: { scope: 'col' }, text: 'Final' }),
    el('th', { attrs: { scope: 'col' }, text: 'Record' }),
    el('th', { attrs: { scope: 'col' }, text: 'Scenario' }),
    el('th', { attrs: { scope: 'col' }, text: 'Level' }),
    el('th', { attrs: { scope: 'col' }, text: 'Scheme' }),
    el('th', { class: 'num', attrs: { scope: 'col' }, text: 'Rep.' }),
    el('th', { class: 'num', attrs: { scope: 'col' }, text: 'Score' }),
    el('th', { attrs: { scope: 'col' }, text: 'State' }),
    el('th', { attrs: { scope: 'col' } }, el('span', { class: 'visually-hidden', text: 'Actions' }))));
  dom.results.append(el('div', { class: 'table-wrap' },
    el('table', { class: 'record-table' }, el('caption', { class: 'visually-hidden', text: 'Authoring records' }), thead, tbody)));

  renderPagination(pages);
  writeURL();
}

function renderPagination(pages) {
  clear(dom.pagination);
  dom.pagination.hidden = pages <= 1;
  if (pages <= 1) return;
  const go = (p, aria) => () => {
    state.page = p;
    renderList();
    dom.count.scrollIntoView({ block: 'start' });
    const btns = [...dom.pagination.querySelectorAll('button')];
    (btns.find((b) => b.getAttribute('aria-label') === aria && !b.disabled) || btns.find((b) => !b.disabled))?.focus({ preventScroll: true });
  };
  const mk = (label, p, disabled, aria) => el('button', {
    class: 'button ghost small', attrs: { type: 'button', disabled, 'aria-label': aria },
    text: label, on: { click: go(p, aria) } });
  dom.pagination.append(
    mk('« First', 1, state.page === 1, 'First page'),
    mk('‹ Previous', state.page - 1, state.page === 1, 'Previous page'),
    el('span', { class: 'page-info', text: `Page ${state.page} of ${pages}` }),
    mk('Next ›', state.page + 1, state.page === pages, 'Next page'),
    mk('Last »', pages, state.page === pages, 'Last page'));
}

function resetFilters() {
  dom.form.reset();
  readControls();
  state.page = 1;
  renderList();
  dom.q.focus();
}

/* ------------------------------------------------------------------ */
/* Selection & comparison                                               */
/* ------------------------------------------------------------------ */

function toggleSelect(id, on) {
  if (on && !state.selected.includes(id)) {
    if (state.selected.length >= MAX_SELECT) return;
    state.selected.push(id);
  } else if (!on) {
    state.selected = state.selected.filter((x) => x !== id);
  }
  if (!state.selected.length) state.compareOpen = false;
  renderTray();
  renderList();
  if (state.compareOpen) renderCompare();
}

function renderTray() {
  clear(dom.tray);
  dom.tray.hidden = state.selected.length === 0;
  if (!state.selected.length) return;
  dom.tray.append(el('span', { class: 'tray-label', text: `Selected for comparison (${state.selected.length} of ${MAX_SELECT})` }));
  for (const id of state.selected) {
    const r = state.byId.get(id);
    const label = r ? `${schemeLabel(r.scheme)} · ${r.specId || r.id}${r.repeat !== '' ? ` · rep. ${r.repeat}` : ''}` : id;
    dom.tray.append(el('span', { class: 'chip', attrs: { title: id } },
      el('span', { text: label }),
      el('button', { attrs: { type: 'button', 'aria-label': `Remove ${id} from comparison` }, text: '×', on: { click: () => toggleSelect(id, false) } })));
  }
  const compareBtn = el('button', { class: 'button small', attrs: { type: 'button' },
    text: state.compareOpen ? 'Update comparison' : 'Compare selected', on: { click: () => {
      state.compareOpen = true; renderTray(); renderCompare(); writeURL(); dom.compareSection.focus();
    } } });
  const clearBtn = el('button', { class: 'button ghost small', attrs: { type: 'button' }, text: 'Clear selection', on: { click: () => {
    state.selected = []; state.compareOpen = false; renderTray(); renderCompare(); renderList();
  } } });
  dom.tray.append(el('span', { class: 'button-row' }, compareBtn, clearBtn));
  if (state.selected.length === 1) dom.tray.append(el('span', { class: 'muted small', text: 'Select at least one more record to compare.' }));
}

function loadDetail(rec) {
  if (detailCache.has(rec.id)) return detailCache.get(rec.id);
  const path = safeJSONPath(rec.recordPath);
  const p = path
    ? fetchJSON(path)
    : Promise.reject(Object.assign(new Error(rec.recordPath ? 'The record file path is not a valid local data path.' : 'This record has no detail file.'), { status: 0 }));
  detailCache.set(rec.id, p);
  p.catch(() => detailCache.delete(rec.id)); // allow retry
  return p;
}

function judgeComposite(detail, rec) {
  const j = detail?.judge;
  const c = num(j?.composite ?? j?.result?.composite);
  return c ?? rec.composite;
}

const passOf = (v) => bool(v) ?? (v && typeof v === 'object' && !Array.isArray(v) ? bool(v.pass ?? v.passed ?? v.ok) : null);

function gateEntries(judge) {
  // Gate results: entries of a `gates` object (e.g. G1_…, G2_…, overall `gate`) and top-level gate-like booleans.
  if (!judge || typeof judge !== 'object' || Array.isArray(judge)) return [];
  const out = [];
  const holders = [judge, judge.result].filter((x) => x && typeof x === 'object' && !Array.isArray(x));
  for (const h of holders) {
    if (h.gates && typeof h.gates === 'object' && !Array.isArray(h.gates)) {
      const entries = Object.entries(h.gates);
      // Overall gate first, then individual gates.
      entries.sort(([a], [b]) => (a === 'gate' ? -1 : b === 'gate' ? 1 : 0));
      for (const [k, v] of entries) {
        const b = passOf(v);
        if (b !== null && /gate|^g\d/i.test(k)) out.push([k === 'gate' ? 'All gates' : k, b]);
      }
    }
    for (const [k, v] of Object.entries(h)) {
      if (k === 'gates' || !/gate/i.test(k)) continue;
      const b = passOf(v);
      if (b !== null) out.push([k, b]);
    }
  }
  const seen = new Set();
  return out.filter(([k]) => (seen.has(k) ? false : seen.add(k)));
}

function gateLabel(k) {
  return humanizeKey(k);
}

function gateBadges(judge, rec) {
  const entries = gateEntries(judge);
  if (!entries.length && rec?.gate !== null && rec?.gate !== undefined) entries.push(['All gates', rec.gate]);
  if (!entries.length) return [missing('Gate results not recorded')];
  return entries.map(([k, v]) => badge(`${gateLabel(k)}: ${v ? 'passed' : 'not passed'}`, v ? 'ok' : 'bad'));
}

function renderCompare() {
  const token = ++compareToken;
  clear(dom.compareRoot);
  dom.compareSection.hidden = !state.compareOpen || state.selected.length === 0;
  if (dom.compareSection.hidden) return;
  if (state.selected.length < 2) {
    dom.compareRoot.append(statusEmpty('Select at least two records to compare them side by side.'));
  }
  const grid = el('div', { class: 'compare-grid' });
  dom.compareRoot.append(grid);
  for (const id of state.selected) {
    const rec = state.byId.get(id);
    if (!rec) continue;
    const scoreSlot = el('div', {}, el('p', { class: 'label', text: 'Judge score' }), el('div', { class: 'score-big' }, scoreText(rec.composite)));
    const gateSlot = el('div', { class: 'button-row' }, gateBadges(null, rec));
    const querySlot = el('div', {}, el('p', { class: 'label', text: 'Query' }),
      rec.query ? el('p', { class: 'query-text', text: rec.query }) : statusLoading('Loading record…'));
    const specSlot = el('div');
    const openBtn = el('button', { class: 'button secondary small', attrs: { type: 'button' }, text: 'Open details' });
    openBtn.addEventListener('click', () => openRecord(rec.id, openBtn));
    const removeBtn = el('button', { class: 'button ghost small', attrs: { type: 'button', 'aria-label': `Remove ${rec.id} from comparison` }, text: 'Remove',
      on: { click: () => toggleSelect(rec.id, false) } });
    const col = el('article', { class: 'compare-col', attrs: { 'aria-label': `${schemeLabel(rec.scheme)}, ${rec.id}` } },
      el('div', {},
        el('h3', { text: schemeLabel(rec.scheme) }),
        el('p', { class: 'muted small', text: rec.id })),
      el('div', { class: 'button-row' },
        badge(scenarioLabel(rec.scenario), 'info'),
        rec.level ? badge(`Level ${rec.level}`) : null,
        rec.specId ? badge(`Spec ${rec.specId}`) : null,
        rec.repeat !== '' ? badge(`Rep. ${rec.repeat}`) : null,
        rec.hasSpec === false ? badge('No specification produced', 'warn') : null),
      scoreSlot, gateSlot,
      el('div', {}, el('p', { class: 'label', text: 'Final visualization' }), imageFigure(rec.finalImage, { alt: `Final visualization for ${rec.id}`, missingText: rec.hasSpec === false ? 'No visualization produced' : 'Image not recorded' })),
      el('div', {}, el('p', { class: 'label', text: 'Reference visualization' }), imageFigure(rec.referenceImage, { alt: `Reference visualization for ${rec.specId || rec.id}` })),
      querySlot, specSlot,
      el('div', { class: 'button-row' }, openBtn, removeBtn));
    grid.append(col);

    loadDetail(rec).then((d) => {
      if (token !== compareToken) return;
      const c = judgeComposite(d, rec);
      clear(scoreSlot).append(el('p', { class: 'label', text: 'Judge score' }), el('div', { class: 'score-big' }, scoreText(c)));
      clear(gateSlot).append(...gateBadges(d?.judge, rec));
      const q = typeof d?.query === 'string' ? d.query : rec.query;
      clear(querySlot).append(el('p', { class: 'label', text: 'Query' }), q ? el('p', { class: 'query-text', text: q }) : missing());
      clear(specSlot).append(panel('Final specification', null, () => specView(d?.spec, rec, 'final')));
    }).catch((err) => {
      if (token !== compareToken) return;
      appendAll(clear(querySlot), [el('p', { class: 'label', text: 'Query' }),
        rec.query ? el('p', { class: 'query-text', text: rec.query }) : null,
        el('p', { class: 'missing small', text: `Record details unavailable: ${err.message}` })]);
    });
  }
}

/* ------------------------------------------------------------------ */
/* Detail rendering helpers                                             */
/* ------------------------------------------------------------------ */

const TEXT_PREVIEW = 5000;

function textBlock(s, cls = 'msg-text') {
  const clean = stripInlineBlobs(String(s));
  const frag = document.createDocumentFragment();
  if (clean.length <= TEXT_PREVIEW) {
    frag.append(el('p', { class: cls, text: clean }));
  } else {
    const p = el('p', { class: cls, text: `${clean.slice(0, TEXT_PREVIEW)}…` });
    const btn = el('button', { class: 'button ghost small', attrs: { type: 'button' }, text: `Show full text (${clean.length.toLocaleString('en-US')} characters)` });
    btn.addEventListener('click', () => { p.textContent = clean; btn.remove(); });
    frag.append(p, btn);
  }
  const refs = findImageRefs(clean);
  if (refs.length) frag.append(el('div', { class: 'msg-images' }, refs.map((r) => imageFigure(r, { alt: 'Image referenced in trace', caption: r.split('/').pop() }))));
  return frag;
}

function findImagePathIn(obj) {
  if (typeof obj === 'string') return obj;
  if (!obj || typeof obj !== 'object') return null;
  for (const k of ['asset', 'path', 'src', 'imageRef', 'image_ref', 'ref', 'file', 'url', 'image', 'image_url']) {
    const v = obj[k];
    if (typeof v === 'string') return v;
    if (v && typeof v === 'object') { const inner = findImagePathIn(v); if (inner) return inner; }
  }
  return null;
}

function imageRef(ref, raw) {
  const src = findImagePathIn(ref);
  const hasInlineData = raw && typeof raw === 'object' && (raw.source?.type === 'base64' || typeof raw.source?.data === 'string' || typeof raw.data === 'string');
  if (src && safeImagePath(src)) return el('div', { class: 'msg-images' }, imageFigure(src, { alt: 'Image in authoring trace', caption: src.split('/').pop() }));
  if (src && isDataURI(src)) return el('span', { class: 'placeholder-note', text: `${describeOmittedBlob(src)}; not included in this release` });
  if (hasInlineData) return el('span', { class: 'placeholder-note', text: 'Embedded image data omitted; not included in this release' });
  if (src) return el('span', { class: 'placeholder-note', text: `Image reference (not loaded): ${src.slice(0, 200)}` });
  return el('span', { class: 'placeholder-note', text: 'Image reference not recorded' });
}

function prettyArgs(args) {
  if (args === undefined || args === null || args === '') return null;
  if (typeof args === 'string') {
    const t = args.trim();
    if (t.startsWith('{') || t.startsWith('[')) {
      try { return JSON.stringify(JSON.parse(t), null, 2); } catch { /* keep raw */ }
    }
    return args;
  }
  return JSON.stringify(args, null, 2);
}

function toolCallNode(name, args, id, kind = 'Tool call') {
  const box = el('div', { class: 'tool-call' },
    el('div', {}, el('span', { class: 'muted small', text: `${kind}: ` }), el('span', { class: 'tool-name', text: name || 'unnamed tool' }),
      id ? el('span', { class: 'muted small', text: `  ·  ${id}` }) : null));
  const text = prettyArgs(args);
  if (text === null) box.append(el('div', { class: 'missing small', text: 'No arguments recorded' }));
  else {
    const clean = stripInlineBlobs(text);
    box.append(el('pre', { attrs: { tabindex: 0 } }, el('code', { text: clean })));
    const refs = findImageRefs(clean);
    if (refs.length) box.append(el('div', { class: 'msg-images' }, refs.map((r) => imageFigure(r, { alt: 'Image referenced in tool call', caption: r.split('/').pop() }))));
  }
  return box;
}

function toolResultNode(content, id, extra) {
  const box = el('div', { class: 'tool-call' },
    el('div', {}, el('span', { class: 'muted small', text: 'Tool result' }), id ? el('span', { class: 'muted small', text: `  ·  ${id}` }) : null));
  if (isMissing(content)) box.append(el('div', { class: 'missing small', text: 'No output recorded' }));
  else box.append(renderContent(content));
  if (extra) box.append(extra);
  return box;
}

function reasoningNode(p) {
  const body = p.thinking ?? p.text ?? p.summary ?? p.content;
  return panel('Reasoning', null, () => {
    if (typeof body === 'string') return textBlock(body);
    if (Array.isArray(body)) return renderContent(body);
    return jsonTree(p, { openDepth: 1 });
  });
}

function renderPart(p) {
  if (p === null || p === undefined) return null;
  if (typeof p === 'string') return textBlock(p);
  if (typeof p !== 'object') return textBlock(String(p));
  const type = String(p.type || '');
  switch (type) {
    case 'text': case 'input_text': case 'output_text':
      return typeof p.text === 'string' ? textBlock(p.text) : jsonTree(p, { openDepth: 1 });
    case 'image_url': case 'input_image': case 'image': case 'image_ref': case 'imageRef':
      return imageRef(p.image_url ?? p.imageRef ?? p.image_ref ?? p.path ?? p.url ?? p.asset ?? p.source ?? p, p);
    case 'tool_use': case 'function_call': case 'tool_call':
      return toolCallNode(p.name ?? p.function?.name, p.input ?? p.arguments ?? p.function?.arguments, p.id ?? p.call_id);
    case 'tool_result': case 'function_call_output': case 'tool_output':
      return toolResultNode(p.content ?? p.output, p.tool_use_id ?? p.call_id,
        p.is_error ? badge('Reported as error', 'bad') : null);
    case 'thinking': case 'reasoning': case 'redacted_thinking':
      return reasoningNode(p);
    default:
      if (typeof p.text === 'string' && Object.keys(p).length <= 2) return textBlock(p.text);
      return jsonTree(p, { openDepth: 1 });
  }
}

function renderContent(c) {
  if (c === null || c === undefined) return missing();
  if (typeof c === 'string') return textBlock(c);
  if (Array.isArray(c)) {
    const frag = document.createDocumentFragment();
    c.forEach((p) => appendAll(frag, [renderPart(p)]));
    return frag;
  }
  if (typeof c === 'object') return renderPart(c);
  return textBlock(String(c));
}

const MSG_HANDLED = new Set(['role', 'type', 'content', 'name', 'source', 'agent', 'author', 'sender', 'timestamp', 'time', 'ts',
  'created_at', 'tool_calls', 'function_call', 'tool_call_id', 'text', 'images', 'image']);

/** Structured agent output (e.g. assessment / action / question): short fields inline, long text as blocks. */
function structuredView(obj) {
  const dl = el('dl', { class: 'kv' });
  for (const [k, v] of Object.entries(obj)) {
    let dd;
    if (v === null || v === undefined || v === '' || (Array.isArray(v) && !v.length)) dd = el('dd', {}, missing(Array.isArray(v) ? 'None' : 'Empty'));
    else if (typeof v === 'string') dd = el('dd', {}, k === 'action' ? badge(v, 'info') : textBlock(v));
    else if (Array.isArray(v) && v.every((x) => typeof x === 'string')) dd = el('dd', {}, el('ul', {}, v.map((x) => el('li', { text: stripInlineBlobs(x) }))));
    else if (typeof v === 'object') dd = el('dd', {}, jsonTree(v, { openDepth: 1 }));
    else dd = el('dd', {}, scalarNode(v));
    dl.append(el('dt', { text: humanizeKey(k) }), dd);
  }
  return dl;
}

function renderMessage(m, i) {
  if (m === null || typeof m !== 'object' || Array.isArray(m)) {
    return el('div', { class: 'msg' }, el('div', { class: 'msg-head' }, el('span', { class: 'idx', text: `#${i + 1}` })),
      typeof m === 'string' ? textBlock(m) : jsonTree(m, { openDepth: 1 }));
  }
  const type = str(m.type);
  const who = m.source ?? m.agent ?? m.author ?? m.sender ?? (m.role ? m.name : undefined);
  const whoStr = who !== undefined && who !== null && typeof who !== 'object' ? String(who) : '';
  const role = str(m.role);
  // Visual class: explicit role, else derived from item type / source.
  let roleClass = role;
  if (!roleClass) {
    if (/result|output/i.test(type)) roleClass = 'tool';
    else if (/user/i.test(whoStr)) roleClass = 'user';
    else if (/orchestrator|system/i.test(whoStr)) roleClass = 'system';
    else roleClass = 'assistant';
  }
  const when = m.timestamp ?? m.time ?? m.ts ?? m.created_at;
  const box = el('div', { class: `msg role-${roleClass.toLowerCase().replace(/[^a-z]/g, '')}` });
  box.append(el('div', { class: 'msg-head' },
    el('span', { class: 'idx', text: `#${i + 1}` }),
    whoStr ? badge(whoStr, 'info') : null,
    role ? badge(humanizeKey(role)) : null,
    type ? badge(humanizeKey(type)) : null,
    m.tool_call_id ? el('span', { class: 'muted small', text: `responds to ${m.tool_call_id}` }) : null,
    when !== undefined && when !== null && typeof when !== 'object' ? el('span', { class: 'muted small', text: String(when) }) : null));

  // Trace items typed by `type` without a chat role (source/type/content records).
  if (!role && type) {
    let node;
    switch (type) {
      case 'text':
        node = m.content === undefined ? missing('No text recorded') : renderContent(m.content); break;
      case 'tool_call': case 'function_call': case 'tool_use':
        node = toolCallNode(m.name ?? m.tool, m.arguments ?? m.input, m.id ?? m.call_id); break;
      case 'tool_result': case 'function_call_output':
        node = toolResultNode(m.content ?? m.output, m.name ?? m.tool ?? m.call_id); break;
      case 'image': case 'image_url': case 'input_image':
        node = imageRef(m.content ?? m.image_url ?? m.path ?? m.url ?? m, m); break;
      case 'structured':
        node = m.content && typeof m.content === 'object' && !Array.isArray(m.content)
          ? structuredView(m.content) : renderContent(m.content);
        break;
      default:
        node = m.content !== undefined ? renderContent(m.content) : renderPart(m);
    }
    appendAll(box, [node]);
    const rest = Object.fromEntries(Object.entries(m).filter(([k]) =>
      !['source', 'type', 'content', 'name', 'tool', 'arguments', 'input', 'id', 'call_id', 'output', 'timestamp', 'time', 'ts', 'created_at'].includes(k)));
    if (Object.keys(rest).length) box.append(jsonTree(rest, { label: 'Other fields', openDepth: 0 }));
    return box;
  }
  if (m.content !== undefined) appendAll(box, [renderContent(m.content)]);
  else if (typeof m.text === 'string') box.append(textBlock(m.text));
  for (const imgKey of ['images', 'image']) {
    const v = m[imgKey];
    if (v === undefined || v === null) continue;
    for (const ref of Array.isArray(v) ? v : [v]) box.append(imageRef(ref, ref));
  }
  if (Array.isArray(m.tool_calls)) {
    for (const tc of m.tool_calls) {
      box.append(toolCallNode(tc?.function?.name ?? tc?.name, tc?.function?.arguments ?? tc?.arguments ?? tc?.input, tc?.id));
    }
  } else if (m.tool_calls) box.append(jsonTree(m.tool_calls, { label: 'tool_calls', openDepth: 1 }));
  if (m.function_call) box.append(toolCallNode(m.function_call.name, m.function_call.arguments, null, 'Function call'));
  if (m.content === undefined && m.text === undefined && !m.tool_calls && !m.function_call) {
    box.append(el('p', { class: 'missing small', text: 'No message content recorded' }));
  }
  const rest = Object.fromEntries(Object.entries(m).filter(([k]) => !MSG_HANDLED.has(k)));
  if (Object.keys(rest).length) box.append(jsonTree(rest, { label: 'Other fields', openDepth: 0 }));
  return box;
}

/** Render a long list in pages to avoid creating thousands of nodes at once. */
function pagedList(items, renderItem, { step = 40, cls = 'trace-list', noun = 'items' } = {}) {
  const list = el('div', { class: cls });
  const wrap = el('div', {}, list);
  let shown = 0;
  const more = el('button', { class: 'button ghost small', attrs: { type: 'button' } });
  const showMore = () => {
    const end = Math.min(items.length, shown + step);
    const frag = document.createDocumentFragment();
    for (let i = shown; i < end; i++) {
      try { appendAll(frag, [renderItem(items[i], i)]); } catch (err) {
        console.error(err);
        frag.append(el('div', { class: 'msg' }, jsonTree(items[i], { label: `#${i + 1}`, openDepth: 0 })));
      }
    }
    shown = end;
    list.append(frag);
    if (shown < items.length) {
      more.textContent = `Show ${Math.min(step, items.length - shown)} more (${(items.length - shown).toLocaleString('en-US')} ${noun} remaining)`;
      if (!more.isConnected) wrap.append(more);
    } else more.remove();
  };
  more.addEventListener('click', showMore);
  showMore();
  return wrap;
}

function renderTrace(messages) {
  if (isMissing(messages)) return missing('Interaction trace not recorded');
  if (typeof messages === 'string') return textBlock(messages);
  if (Array.isArray(messages)) return pagedList(messages, renderMessage, { noun: 'messages' });
  if (typeof messages === 'object') {
    const entries = Object.entries(messages);
    if (entries.length && entries.every(([, v]) => Array.isArray(v))) {
      return el('div', {}, entries.map(([k, v], idx) =>
        panel(humanizeKey(k), `${v.length} ${v.length === 1 ? 'message' : 'messages'}`, () => pagedList(v, renderMessage, { noun: 'messages' }), { open: idx === 0 })));
    }
  }
  return jsonTree(messages, { openDepth: 1 });
}

function eventSummary(e, i) {
  if (!e || typeof e !== 'object') return `#${i + 1}`;
  const type = e.type ?? e.event ?? e.kind ?? e.action;
  const who = e.agent ?? e.role ?? e.actor;
  const tool = typeof e.tool === 'string' && !/^call_/.test(e.tool) ? e.tool : null;
  const t = e.t ?? e.time ?? e.timestamp ?? e.ts;
  return [`#${i + 1}`, typeof t === 'number' ? `t = ${t} s` : t, type, tool, who]
    .filter((x) => x !== undefined && x !== null && x !== '' && typeof x !== 'object').join(' · ');
}

function eventRow(e, i) {
  if (e === null || typeof e !== 'object') return el('div', { class: 'jt-row json-tree', text: `#${i + 1}: ${typeof e === 'string' ? stripInlineBlobs(e) : JSON.stringify(e)}` });
  return el('div', { class: 'msg' }, jsonTree(e, { label: eventSummary(e, i), openDepth: 0 }));
}

function renderEventLog(log) {
  if (isMissing(log)) return missing('Event log not recorded');
  if (!Array.isArray(log)) return jsonTree(log, { openDepth: 1 });
  // Rounds of the form {agent, round, elapsed, events: [...]} are grouped; anything else is listed directly.
  if (log.every((g) => g && typeof g === 'object' && Array.isArray(g.events))) {
    return el('div', {}, log.map((g, gi) => {
      const title = [g.round !== undefined ? `Round ${g.round}` : `Group ${gi + 1}`, typeof g.agent === 'string' ? g.agent : null].filter(Boolean).join(' · ');
      const meta = [`${g.events.length} ${g.events.length === 1 ? 'event' : 'events'}`,
        typeof g.elapsed === 'number' ? `elapsed ${formatNumber(g.elapsed, 2)} s` : null].filter(Boolean).join(' · ');
      return panel(title, meta, () => {
        const rest = Object.fromEntries(Object.entries(g).filter(([k]) => !['events', 'agent', 'round', 'elapsed'].includes(k)));
        return el('div', {},
          Object.keys(rest).length ? jsonTree(rest, { label: 'Round fields', openDepth: 0 }) : null,
          g.events.length ? pagedList(g.events, eventRow, { step: 50, noun: 'events' }) : missing('No events recorded'));
      });
    }));
  }
  return pagedList(log, eventRow, { step: 50, noun: 'events' });
}

function renderClarifications(c) {
  if (isMissing(c)) return missing('No clarifications recorded');
  if (typeof c === 'string') return textBlock(c);
  if (!Array.isArray(c)) return jsonTree(c, { openDepth: 2 });
  const ol = el('ol', { class: 'trace-list plain-list' });
  c.forEach((item, i) => {
    if (item && typeof item === 'object' && !Array.isArray(item)) {
      const q = item.question ?? item.q ?? item.prompt ?? item.ask;
      const a = item.answer ?? item.a ?? item.response ?? item.reply;
      const rest = Object.fromEntries(Object.entries(item).filter(([k]) => !['question', 'q', 'prompt', 'ask', 'answer', 'a', 'response', 'reply'].includes(k)));
      ol.append(el('li', { class: 'msg' },
        el('dl', { class: 'kv' },
          el('dt', { text: 'Question' }), el('dd', {}, typeof q === 'string' ? textBlock(q) : (q === undefined ? missing() : jsonTree(q, { openDepth: 1 }))),
          el('dt', { text: 'Answer' }), el('dd', {}, typeof a === 'string' ? textBlock(a) : (a === undefined ? missing() : jsonTree(a, { openDepth: 1 })))),
        Object.keys(rest).length ? jsonTree(rest, { label: 'Other fields', openDepth: 0 }) : null));
    } else {
      ol.append(el('li', { class: 'msg' }, typeof item === 'string' ? textBlock(item) : jsonTree(item, { label: `#${i + 1}`, openDepth: 1 })));
    }
  });
  return ol;
}

function itemTitle(o) {
  for (const k of ['title', 'summary', 'message', 'description', 'issue', 'problem', 'text', 'detail', 'details', 'reason', 'name', 'dimension', 'id', 'code']) {
    if (typeof o[k] === 'string' && o[k].trim()) return o[k];
  }
  return null;
}

function judgeList(arr) {
  if (!arr.length) return el('p', { class: 'muted small', text: 'None' });
  return pagedList(arr, (item, i) => {
    if (item === null || typeof item !== 'object') return el('div', { class: 'msg' }, typeof item === 'string' ? textBlock(item) : el('span', { text: JSON.stringify(item) }));
    const title = itemTitle(item);
    const tags = ['severity', 'category', 'dimension', 'kind', 'type', 'level', 'code']
      .filter((k) => typeof item[k] === 'string' || typeof item[k] === 'number')
      .map((k) => badge(`${humanizeKey(k)}: ${item[k]}`));
    return el('div', { class: 'msg' },
      el('div', { class: 'msg-head' }, el('span', { class: 'idx', text: `#${i + 1}` }), tags),
      title ? textBlock(title) : null,
      jsonTree(item, { label: 'All fields', openDepth: 0 }));
  }, { step: 30, noun: 'entries' });
}

function judgeObject(obj, depth) {
  const frag = document.createDocumentFragment();
  const scalars = {};
  const complex = [];
  for (const [k, v] of Object.entries(obj)) {
    if (v === null || typeof v !== 'object') scalars[k] = v;
    else complex.push([k, v]);
  }
  // Bulky judge inputs are listed last.
  complex.sort(([a], [b]) => (a === 'inputs') - (b === 'inputs'));
  if (Object.keys(scalars).length) {
    const dl = el('dl', { class: 'kv' });
    for (const [k, v] of Object.entries(scalars)) {
      const b = /gate|^g\d$/i.test(k) ? bool(v) : null;
      dl.append(el('dt', { text: humanizeKey(k) }),
        el('dd', {}, b !== null ? badge(b ? 'Passed' : 'Not passed', b ? 'ok' : 'bad')
          : (typeof v === 'string' && v.length > 300 ? textBlock(v) : scalarNode(v))));
    }
    frag.append(dl);
  }
  for (const [k, v] of complex) {
    const count = Array.isArray(v) ? `${v.length} ${v.length === 1 ? 'entry' : 'entries'}` : null;
    if (Array.isArray(v)) {
      frag.append(panel(humanizeKey(k), count, () => judgeList(v), { open: depth === 0 && v.length > 0 && v.length <= 20 }));
    } else if (depth < 1) {
      frag.append(panel(humanizeKey(k), null, () => judgeObject(v, depth + 1), { open: depth === 0 && /result|score|gate/i.test(k) }));
    } else {
      frag.append(panel(humanizeKey(k), null, () => jsonTree(v, { openDepth: 1 })));
    }
  }
  return frag;
}

function renderJudge(judge, rec) {
  if (isMissing(judge)) return missing('Judge output not recorded');
  const wrap = el('div');
  const c = num(judge?.composite ?? judge?.result?.composite) ?? rec.composite;
  wrap.append(el('div', { class: 'grid two' },
    el('div', { class: 'card soft' }, el('p', { class: 'label muted small', text: 'Composite score' }), el('div', { class: 'score-big' }, scoreText(c))),
    el('div', { class: 'card soft' }, el('p', { class: 'label muted small', text: 'Gates' }), el('div', { class: 'button-row' }, gateBadges(judge, rec)))));
  if (typeof judge === 'string') wrap.append(textBlock(judge));
  else if (Array.isArray(judge)) wrap.append(judgeList(judge));
  else wrap.append(judgeObject(judge, 0));
  wrap.append(panel('Full judge output (raw JSON)', null, () => jsonTree(judge, { openDepth: 1 })));
  return wrap;
}

function specView(spec, rec, which) {
  if (isMissing(spec)) {
    if (which === 'final' && rec?.hasSpec === false) return missing('No specification was produced for this record');
    return missing(which === 'final' ? 'Final specification not recorded' : 'Reference specification not recorded');
  }
  const name = which === 'final' ? `${safeFilename(rec.id)}.spec.json` : `${safeFilename(rec.specId || rec.id)}.reference.json`;
  return codeBlock(spec, { filename: name, label: which === 'final' ? 'Final specification' : 'Reference specification' });
}

/* ------------------------------------------------------------------ */
/* Record dialog                                                        */
/* ------------------------------------------------------------------ */

const DETAIL_KNOWN = new Set(['id', 'spec', 'referenceSpec', 'query', 'messages', 'eventLog', 'clarifications', 'judge',
  'usage', 'elapsedSeconds', 'finalImage', 'referenceImage', 'specId', 'scenario', 'level', 'scheme', 'repeat',
  'hasSpec', 'composite', 'traceAvailable', 'judgeReplaced']);
const INDEX_SHOWN = new Set(['id', 'specId', 'scenario', 'level', 'scheme', 'repeat', 'hasSpec', 'composite', 'finalImage',
  'referenceImage', 'recordPath', 'query', 'elapsedSeconds', 'traceAvailable', 'judgeReplaced', 'gatePass', 'clarificationCount']);

function yesNo(v, kindYes = 'ok', kindNo = '') {
  return v === null || v === undefined ? missing() : badge(v ? 'Yes' : 'No', v ? kindYes : kindNo);
}

function section(id, title, ...children) {
  return el('section', { attrs: { id, 'aria-labelledby': `${id}-h` } }, el('h3', { attrs: { id: `${id}-h`, tabindex: -1 }, text: title }), children);
}

function renderToc(items) {
  clear(dom.dialogToc);
  for (const [id, label] of items) {
    dom.dialogToc.append(el('a', { attrs: { href: `#${id}` }, text: label, on: { click: (e) => {
      e.preventDefault();
      const h = document.getElementById(`${id}-h`);
      if (h) { h.scrollIntoView({ block: 'start' }); h.focus({ preventScroll: true }); }
    } } }));
  }
}

function overviewSection(rec, d) {
  const dl = el('dl', { class: 'kv' });
  const row = (k, v) => dl.append(el('dt', { text: k }), el('dd', {}, v));
  row('Record ID', el('code', { text: rec.id }));
  row('Specification', rec.specId || d?.specId ? document.createTextNode(rec.specId || str(d.specId)) : missing());
  row('Scenario', rec.scenario ? document.createTextNode(`${scenarioLabel(rec.scenario)}${scenarioLabel(rec.scenario) !== rec.scenario ? ` (${rec.scenario})` : ''}`) : missing());
  row('Level', rec.level ? document.createTextNode(rec.level) : missing());
  row('Scheme', rec.scheme ? document.createTextNode(`${schemeLabel(rec.scheme)}${schemeLabel(rec.scheme) !== rec.scheme ? ` (${rec.scheme})` : ''}`) : missing());
  row('Repetition', rec.repeat !== '' ? document.createTextNode(rec.repeat) : missing());
  row('Specification produced', yesNo(rec.hasSpec, 'ok', 'warn'));
  row('Judge score', scoreText(judgeComposite(d, rec)));
  row('Gates passed', rec.gate === null ? missing() : badge(rec.gate ? 'Yes' : 'No', rec.gate ? 'ok' : 'bad'));
  row('Re-judged after clarification', yesNo(bool(d?.judgeReplaced) ?? rec.judgeReplaced, 'info'));
  row('Agent interaction trace', yesNo(bool(d?.traceAvailable) ?? rec.traceAvailable, 'ok'));
  row('Clarifications', rec.clarificationCount !== null ? document.createTextNode(String(rec.clarificationCount)) : missing());
  const dur = formatDuration(num(d?.elapsedSeconds ?? rec.raw.elapsedSeconds));
  row('Elapsed time', dur ? document.createTextNode(dur) : missing());
  const extra = Object.fromEntries(Object.entries(rec.raw).filter(([k]) => !INDEX_SHOWN.has(k)));
  return section('d-overview', 'Overview', dl,
    Object.keys(extra).length ? panel('Additional index fields', null, () => kvList(extra)) : null);
}

function renderDetail(rec, d) {
  const body = dom.dialogBody;
  clear(body);
  const toc = [];
  const add = (id, label, node) => { toc.push([id, label]); body.append(node); };

  add('d-overview', 'Overview', overviewSection(rec, d));

  const q = typeof d.query === 'string' ? d.query : rec.query;
  add('d-query', 'Query', section('d-query', 'Original query',
    q ? el('p', { class: 'query-text', text: q }) : (isMissing(d.query) ? missing() : jsonTree(d.query, { openDepth: 2 }))));

  add('d-vis', 'Visualizations', section('d-vis', 'Visualizations', el('div', { class: 'grid two' },
    el('div', {}, el('h4', { text: 'Final visualization' }),
      imageFigure(d.finalImage ?? rec.finalImage, { alt: `Final visualization for ${rec.id}`, caption: 'Final', missingText: rec.hasSpec === false ? 'No visualization produced' : 'Image not recorded' })),
    el('div', {}, el('h4', { text: 'Reference visualization' }),
      imageFigure(d.referenceImage ?? rec.referenceImage, { alt: `Reference visualization for ${rec.specId || rec.id}`, caption: 'Reference' })))));

  add('d-spec', 'Specifications', section('d-spec', 'Specifications',
    el('p', { class: 'muted small', text: 'Specifications are shown as text and are not rendered or executed in the browser.' }),
    panel('Final specification', null, () => specView(d.spec, rec, 'final'), { open: true }),
    panel('Reference specification', null, () => specView(d.referenceSpec, rec, 'reference'))));

  add('d-judge', 'Judge', section('d-judge', 'Judge score and gates', renderJudge(d.judge, rec)));

  const clarN = Array.isArray(d.clarifications) ? d.clarifications.length : null;
  add('d-clar', 'Clarifications', section('d-clar', `Clarifications${clarN !== null ? ` (${clarN})` : ''}`, renderClarifications(d.clarifications)));

  const msgN = Array.isArray(d.messages) ? d.messages.length
    : (d.messages && typeof d.messages === 'object' ? Object.values(d.messages).reduce((s, v) => s + (Array.isArray(v) ? v.length : 0), 0) : null);
  const noTrace = (bool(d.traceAvailable) ?? rec.traceAvailable) === false;
  add('d-trace', 'Interaction trace', section('d-trace', 'Authoring interaction trace',
    isMissing(d.messages) ? missing(noTrace ? 'No agent interaction trace is recorded for this record' : 'Interaction trace not recorded')
      : panel('Messages and tool calls', msgN !== null ? `${msgN.toLocaleString('en-US')} messages` : null, () => renderTrace(d.messages), { open: (msgN ?? 0) <= 60 })));

  const evN = Array.isArray(d.eventLog) ? d.eventLog.length : null;
  const grouped = evN !== null && d.eventLog.every((g) => g && typeof g === 'object' && Array.isArray(g.events));
  const evMeta = evN === null ? null : grouped
    ? `${evN} ${evN === 1 ? 'round' : 'rounds'}, ${d.eventLog.reduce((s, g) => s + g.events.length, 0).toLocaleString('en-US')} events`
    : `${evN.toLocaleString('en-US')} events`;
  add('d-events', 'Event log', section('d-events', 'Event log',
    isMissing(d.eventLog) ? missing(noTrace ? 'No agent event log is recorded for this record' : 'Event log not recorded')
      : panel(grouped ? 'Rounds' : 'Events', evMeta, () => renderEventLog(d.eventLog))));

  add('d-usage', 'Usage', section('d-usage', 'Usage',
    isMissing(d.usage) ? missing('Usage not recorded')
      : (typeof d.usage === 'object' ? kvList(d.usage) : el('p', {}, scalarNode(d.usage)))));

  const extra = Object.fromEntries(Object.entries(d).filter(([k]) => !DETAIL_KNOWN.has(k)));
  if (Object.keys(extra).length) add('d-extra', 'Other fields', section('d-extra', 'Other recorded fields', jsonTree(extra, { openDepth: 1 })));

  add('d-raw', 'Raw record', section('d-raw', 'Raw record',
    el('p', { class: 'muted small', text: 'The complete record as published, including fields shown above. Embedded binary data is summarised rather than displayed.' }),
    panel('Record JSON', null, () => jsonTree(d, { openDepth: 1 }))));

  renderToc(toc);
}

async function openRecord(id, opener) {
  const rec = state.byId.get(id);
  if (!rec) return;
  const token = ++dialogToken;
  currentDetail = null;
  dom.dialogExport.disabled = true;
  returnFocus = opener || document.activeElement;
  state.openId = id;
  writeURL();
  dom.dialogTitle.textContent = `${schemeLabel(rec.scheme)} · ${rec.id}`;
  clear(dom.dialogToc);
  clear(dom.dialogBody).append(statusLoading('Loading record details…'));
  if (!dom.dialog.open) dom.dialog.showModal();
  dom.dialogBody.scrollTop = 0;
  dom.dialogClose.focus();
  try {
    const d = await loadDetail(rec);
    if (token !== dialogToken || !dom.dialog.open) return;
    const detail = d && typeof d === 'object' && !Array.isArray(d) ? d : { value: d };
    currentDetail = { id: rec.id, data: d };
    dom.dialogExport.disabled = false;
    renderDetail(rec, detail);
  } catch (err) {
    if (token !== dialogToken || !dom.dialog.open) return;
    clear(dom.dialogBody).append(
      overviewSection(rec, null),
      statusError(err.message || 'Unknown error.', () => openRecord(id, returnFocus)));
  }
}

dom.dialogClose.addEventListener('click', () => dom.dialog.close());
dom.dialog.addEventListener('click', (e) => { if (e.target === dom.dialog) dom.dialog.close(); });
dom.dialog.addEventListener('close', () => {
  dialogToken++;
  currentDetail = null;
  dom.dialogExport.disabled = true;
  clear(dom.dialogBody);
  clear(dom.dialogToc);
  state.openId = null;
  writeURL();
  if (returnFocus && returnFocus.isConnected) returnFocus.focus();
  returnFocus = null;
});
dom.dialogExport.addEventListener('click', () => {
  if (currentDetail) downloadJSON(currentDetail.data, `${safeFilename(currentDetail.id)}.json`);
});

/* ------------------------------------------------------------------ */
/* Wiring                                                               */
/* ------------------------------------------------------------------ */

function onFilterChange() {
  readControls();
  state.page = 1;
  renderList();
}

let searchTimer = 0;
dom.q.addEventListener('input', () => { clearTimeout(searchTimer); searchTimer = setTimeout(onFilterChange, 180); });
dom.form.addEventListener('submit', (e) => { e.preventDefault(); onFilterChange(); });
for (const k of FILTER_KEYS) dom[k].addEventListener('change', onFilterChange);
dom.sort.addEventListener('change', onFilterChange);
dom.pageSize.addEventListener('change', onFilterChange);
dom.form.addEventListener('reset', () => setTimeout(onFilterChange, 0));
dom.closeCompare.addEventListener('click', () => {
  state.compareOpen = false;
  renderTray();
  renderCompare();
  writeURL();
  dom.tray.querySelector('button')?.focus();
});

function renderSummary(meta) {
  const n = state.records.length;
  const count = (f) => new Set(state.records.map((r) => r[f]).filter(Boolean)).size;
  const parts = [`${n.toLocaleString('en-US')} records`];
  const s = count('scheme'); if (s) parts.push(`${s} schemes`);
  const sc = count('scenario'); if (sc) parts.push(`${sc} scenarios`);
  const sp = count('specId'); if (sp) parts.push(`${sp} specifications`);
  const rp = count('repeat'); if (rp) parts.push(`${rp} repetitions`);
  dom.summary.textContent = parts.join(' · ');
  const summary = meta?.summary;
  if (!isMissing(summary)) {
    const render = () => {
      const frag = document.createDocumentFragment();
      if (typeof summary !== 'object' || Array.isArray(summary)) return frag;
      const keys = ['attempts', 'withFinalSpec', 'withoutFinalSpec', 'judged', 'gateFailures', 'finalImages', 'finalSpecsWithoutImage', 'referenceImages', 'agenticTraces', 'baselineWithoutTrace', 'clarificationExchanges', 'specifications', 'repeatsPerCell'];
      const counts = {};
      for (const k of keys) {
        const v = summary[k];
        if (v !== undefined && (v === null || typeof v !== 'object')) counts[k] = v;
      }
      if (Object.keys(counts).length) frag.append(kvList(counts));
      return frag;
    };
    dom.summary.after(panel('Dataset summary', null, render));
  }
}

async function init() {
  clear(dom.results).append(statusLoading('Loading records…'));
  dom.count.textContent = '';
  for (const c of [dom.q, ...FILTER_KEYS.map((k) => dom[k]), dom.sort, dom.pageSize]) c.disabled = true;
  let meta;
  try {
    const data = await fetchJSON(INDEX_PATH);
    meta = buildIndex(data);
  } catch (err) {
    clear(dom.results).append(statusError(err.message || 'Unknown error.', init));
    return;
  }
  for (const c of [dom.q, dom.sort, dom.pageSize]) c.disabled = false;
  if (!state.records.length) {
    clear(dom.results).append(statusEmpty('No records are available in this release.'));
    dom.summary.textContent = '0 records';
    return;
  }
  setupControls();
  renderSummary(meta);
  readURL();
  writeControls();
  renderTray();
  renderList();
  renderCompare();
  if (state.openId) {
    if (state.byId.has(state.openId)) openRecord(state.openId);
    else { state.openId = null; writeURL(); }
  }
}

init();
