/*
 * Expert-study explorer (docs/evaluation/expert.html).
 * Buildless, dependency-free. All dataset text is inserted via textContent;
 * specifications, messages and logs are shown as plain text and never executed.
 */
(function () {
  'use strict';

  // ---------------------------------------------------------------- constants
  const DOCS_ROOT = new URL('../', document.baseURI); // docs/evaluation/ -> docs/
  const INDEX_PATH = 'data/expert/index.json';
  const MAX_CODE_CHARS = 400000;

  // Survey field -> manuscript D-code / label (from replication/scripts/analysis.py).
  const DIMENSIONS = [
    { code: 'D1', field: 'mark_encoding_appropriateness', label: 'Mark & encoding' },
    { code: 'D2', field: 'query_compliance', label: 'Query compliance' },
    { code: 'D3', field: 'layout_and_composition', label: 'Layout & composition' },
    { code: 'D4', field: 'interaction', label: 'Interaction & coordination' },
    { code: 'D5', field: 'axes_and_legends', label: 'Axes & legends' },
    { code: 'D6', field: 'proactive_enhancements', label: 'Proactive enhancements' },
    { code: 'D7', field: 'styling_and_visual_clarity', label: 'Styling & visual clarity' },
    { code: 'D8', field: 'data_compliance', label: 'Data compliance' }
  ];
  const DIM_BY_KEY = new Map();
  DIMENSIONS.forEach(function (d) {
    DIM_BY_KEY.set(d.code.toLowerCase(), d);
    DIM_BY_KEY.set(d.field, d);
    DIM_BY_KEY.set(d.label.toLowerCase(), d);
  });
  // Condition labels as used in the manuscript (analysis.py LABEL).
  const SCHEME_LABELS = {
    'one-shot': 'Direct Generation',
    'fixed-pipeline': 'Fixed Pipeline',
    'single-author': 'Single Agent',
    'single-author-pg': 'Single Agent + Reviewer',
    'multi-author': 'Multi Agents',
    'multi-author-pg': 'Multi Agents + Reviewer'
  };
  const SCHEME_ORDER = Object.keys(SCHEME_LABELS);
  const VALUE_LABELS = {
    wrong: 'Marked wrong',
    looks_fine: 'Looks fine',
    cannot_assess: 'Cannot assess',
    flagged: 'Flagged'
  };

  // ---------------------------------------------------------------- state
  const state = {
    data: null,
    records: [],
    filtered: [],
    stimById: new Map(),
    stimBySpec: new Map(),
    recById: new Map(),
    page: 1,
    pageSize: 25,
    selectedId: null,
    detailCache: new Map(),
    detailCtrl: null,
    indexCtrl: null,
    summary: {}
  };

  // ---------------------------------------------------------------- helpers
  const $ = function (id) { return document.getElementById(id); };

  function el(tag, attrs, children) {
    const node = document.createElement(tag);
    if (attrs) {
      Object.keys(attrs).forEach(function (k) {
        const v = attrs[k];
        if (v == null || v === false) return;
        if (k === 'text') node.textContent = String(v);
        else if (k === 'className') node.className = v;
        else if (k === 'hidden') node.hidden = true;
        else if (k.indexOf('on') === 0 && typeof v === 'function') node.addEventListener(k.slice(2), v);
        else node.setAttribute(k, v === true ? '' : String(v));
      });
    }
    (children || []).forEach(function (c) {
      if (c == null || c === false) return;
      node.appendChild(typeof c === 'string' ? document.createTextNode(c) : c);
    });
    return node;
  }

  function clear(node) { while (node.firstChild) node.removeChild(node.firstChild); }

  function isObj(v) { return v !== null && typeof v === 'object' && !Array.isArray(v); }

  /** Resolve a docs-root-relative path to a local URL; reject anything else. */
  function localUrl(p) {
    if (typeof p !== 'string') return null;
    let s = p.trim().replace(/\\/g, '/');
    if (!s) return null;
    if (/^[a-z][a-z0-9+.-]*:/i.test(s) || s.indexOf('//') === 0) return null;
    s = s.replace(/^\.\//, '').replace(/^\/+/, '');
    if (s.split('/').some(function (seg) { return seg === '..'; })) return null;
    if (!/^(assets|data)\//.test(s)) return null;
    try {
      const u = new URL(s, DOCS_ROOT);
      return u.origin === DOCS_ROOT.origin ? u.href : null;
    } catch (e) { return null; }
  }

  // Local data file restricted to .json or .json.gz (no other extensions are fetched as data).
  function jsonUrl(p) {
    const u = localUrl(p);
    if (!u) return null;
    const path = new URL(u).pathname.toLowerCase();
    return /\.json(\.gz)?$/.test(path) ? u : null;
  }

  // Parse a fetched response as JSON; transparently gunzips .json.gz in the browser.
  async function readJson(res, url, what) {
    const gz = /\.json\.gz$/i.test(new URL(url).pathname);
    if (!gz) {
      try { return await res.json(); } catch (e) { throw new Error('The ' + what + ' is not valid JSON.'); }
    }
    if (typeof DecompressionStream !== 'function') {
      throw new Error('The ' + what + ' is stored gzip-compressed (.json.gz), and this browser does not support DecompressionStream. Please use a current version of Chrome, Edge, Firefox or Safari, or download the file and decompress it locally.');
    }
    const buf = await res.arrayBuffer();
    const bytes = new Uint8Array(buf);
    // Some servers send Content-Encoding: gzip and the browser has already decoded it.
    if (!(bytes.length >= 2 && bytes[0] === 0x1f && bytes[1] === 0x8b)) {
      try { return JSON.parse(new TextDecoder('utf-8').decode(bytes)); } catch (e) { throw new Error('The ' + what + ' is not valid JSON.'); }
    }
    try {
      const stream = new Blob([buf]).stream().pipeThrough(new DecompressionStream('gzip'));
      return await new Response(stream).json();
    } catch (e) {
      throw new Error('The ' + what + ' could not be decompressed or is not valid JSON.');
    }
  }

  function enumKey(v) {
    if (v == null) return '';
    if (isObj(v)) {
      const k = v.id != null ? v.id : v.code != null ? v.code : v.key != null ? v.key : v.value != null ? v.value : v.name != null ? v.name : v.label;
      return k == null ? '' : String(k);
    }
    return String(v);
  }
  function enumLabel(v, map) {
    if (isObj(v)) {
      const l = v.label != null ? v.label : v.name != null ? v.name : v.title;
      if (l != null && String(l) !== '') return String(l);
    }
    const k = enumKey(v);
    return (map && map[k]) || k;
  }

  function normExpert(v) {
    const k = enumKey(v).trim();
    let key = k;
    if (/^\d+$/.test(k)) key = 'E' + Number(k);
    else if (/^[ep]\s*-?\s*\d+$/i.test(k)) key = 'E' + Number(k.replace(/\D/g, ''));
    const label = isObj(v) && (v.label || v.name) ? String(v.label || v.name) : key;
    return { key: key, label: label };
  }

  function normRating(v) {
    if (isObj(v)) v = v.value != null ? v.value : v.rating != null ? v.rating : v.score;
    if (v == null) return null;
    if (typeof v === 'number') return Number.isFinite(v) ? v : null;
    const s = String(v).trim();
    if (s === '' || /^(null|none|nan|n\/a)$/i.test(s)) return null;
    const n = Number(s);
    return Number.isFinite(n) ? n : s;
  }

  function normBool(v) {
    if (isObj(v)) v = v.value != null ? v.value : v.isAnchor != null ? v.isAnchor : v.anchor;
    if (typeof v === 'boolean') return v;
    if (typeof v === 'number') return v !== 0;
    if (typeof v === 'string') return /^(true|yes|1|anchor)$/i.test(v.trim());
    return false;
  }

  function normFlagValue(v) {
    if (isObj(v)) v = v.value != null ? v.value : v.status != null ? v.status : v.response != null ? v.response : v.label;
    if (v === true) return 'flagged';
    if (v == null || v === false) return '';
    const s = String(v).trim();
    if (!s) return '';
    return s.toLowerCase().replace(/[\s-]+/g, '_');
  }

  function lookupDim(k) {
    if (k == null) return null;
    const s = String(k).trim();
    return DIM_BY_KEY.get(s.toLowerCase()) || DIM_BY_KEY.get(s) || null;
  }

  /** Normalize failureDimensions (object or array) into entries with recorded values only. */
  function normDims(fd) {
    const out = { dims: [], overall: '', other: [] };
    if (fd == null) return out;
    function push(key, rawVal, explicitLabel) {
      const value = normFlagValue(rawVal);
      if (!value) return;
      const ks = String(key);
      if (/^_*overall$/i.test(ks)) { out.overall = value; return; }
      const d = lookupDim(ks);
      if (d) out.dims.push({ code: d.code, label: d.label, field: d.field, value: value });
      else out.other.push({ code: ks, label: explicitLabel || ks, value: value });
    }
    if (Array.isArray(fd)) {
      fd.forEach(function (item) {
        if (typeof item === 'string') push(item, 'flagged');
        else if (isObj(item)) {
          const key = item.code || item.dimension || item.field || item.id || item.key || item.name;
          const val = item.value != null || item.status != null || item.response != null ? item : 'flagged';
          if (key != null) push(key, val, item.label);
        }
      });
    } else if (isObj(fd)) {
      Object.keys(fd).forEach(function (k) { push(k, fd[k]); });
    }
    out.dims.sort(function (a, b) { return a.code.localeCompare(b.code, 'en', { numeric: true }); });
    return out;
  }

  function natCmp(a, b) { return String(a).localeCompare(String(b), 'en', { numeric: true, sensitivity: 'base' }); }

  function fmtRating(r) { return r === null ? 'Missing' : String(r); }

  function flagClass(v) {
    if (v === 'wrong' || v === 'flagged') return 'xp-badge flag-wrong';
    if (v === 'looks_fine') return 'xp-badge flag-fine';
    if (v === 'cannot_assess') return 'xp-badge flag-cannot';
    return 'xp-badge flag-other';
  }
  function valueLabel(v) { return VALUE_LABELS[v] || v.replace(/_/g, ' '); }

  function humanize(k) {
    return String(k).replace(/[_-]+/g, ' ').replace(/([a-z])([A-Z])/g, '$1 $2').replace(/^./, function (c) { return c.toUpperCase(); });
  }

  function toText(v) {
    if (v == null) return '';
    if (typeof v === 'string') return v;
    try { return JSON.stringify(v, null, 2); } catch (e) { return String(v); }
  }

  function stimulusFor(rec) {
    return (rec.stimulusKey && state.stimById.get(rec.stimulusKey)) ||
      (rec.raw.id != null && state.stimById.get('rec:' + rec.raw.id)) ||
      (rec.specId && state.stimBySpec.get(rec.specId)) || null;
  }

  // ---------------------------------------------------------------- loading
  function setIndexStatus(kind, message, retry) {
    const box = $('index-status');
    clear(box);
    box.className = 'xp-status' + (kind === 'error' ? ' is-error' : kind === 'loading' ? ' is-loading' : '');
    box.setAttribute('role', kind === 'error' ? 'alert' : 'status');
    if (!kind) { box.hidden = true; return; }
    box.hidden = false;
    message.forEach(function (m) { box.appendChild(el('p', { text: m })); });
    if (retry) box.appendChild(el('p', null, [el('button', { type: 'button', className: 'xp-btn primary', text: 'Retry', onclick: loadIndex })]));
  }

  async function loadIndex() {
    if (state.indexCtrl) state.indexCtrl.abort();
    const ctrl = new AbortController();
    state.indexCtrl = ctrl;
    $('explorer').hidden = true;
    $('filters').hidden = true;
    setIndexStatus('loading', ['Loading expert-study index…']);
    let json;
    try {
      const res = await fetch(new URL(INDEX_PATH, DOCS_ROOT), { signal: ctrl.signal, cache: 'no-cache', headers: { Accept: 'application/json' } });
      if (!res.ok) {
        throw new Error(res.status === 404
          ? 'The expert-study index (' + INDEX_PATH + ') was not found (HTTP 404). It may not be published yet.'
          : 'The server returned HTTP ' + res.status + ' for ' + INDEX_PATH + '.');
      }
      json = await readJson(res, new URL(INDEX_PATH, DOCS_ROOT).href, 'index file');
    } catch (err) {
      if (err && err.name === 'AbortError') return;
      setIndexStatus('error', ['Could not load the expert-study data.', (err && err.message) || String(err)], true);
      return;
    }
    if (!isObj(json) || !Array.isArray(json.records)) {
      setIndexStatus('error', ['The index has an unexpected format: a "records" array is required.'], true);
      return;
    }
    try {
      ingest(json);
    } catch (err) {
      setIndexStatus('error', ['The index could not be processed.', (err && err.message) || String(err)], true);
      return;
    }
    if (!state.records.length) {
      setIndexStatus('error', ['The expert-study index loaded but contains no records.'], true);
      renderMethod();
      return;
    }
    setIndexStatus(null);
    renderMethod();
    buildFilterOptions();
    $('filters').hidden = false;
    $('explorer').hidden = false;
    readHash();
    applyFilters(false);
  }

  function ingest(json) {
    state.data = json;
    state.summary = isObj(json.summary) ? json.summary : {};
    const schemeMap = Object.assign({}, SCHEME_LABELS, isObj(state.summary.schemeLabels) ? state.summary.schemeLabels : {});
    state.stimById.clear(); state.stimBySpec.clear(); state.recById.clear(); state.detailCache.clear();
    (Array.isArray(json.stimuli) ? json.stimuli : []).forEach(function (s) {
      if (!isObj(s)) return;
      if (s.id != null) state.stimById.set(String(s.id), s);
      if (s.recordId != null && !state.stimById.has('rec:' + s.recordId)) state.stimById.set('rec:' + s.recordId, s);
      if (s.specId != null && !state.stimBySpec.has(String(s.specId))) state.stimBySpec.set(String(s.specId), s);
    });
    state.records = json.records.filter(isObj).map(function (r, i) {
      const expert = normExpert(r.expert != null ? r.expert : r.participant);
      const fd = normDims(r.failureDimensions != null ? r.failureDimensions : r.failure_dimensions);
      const id = r.id != null ? String(r.id) : 'record-' + (i + 1);
      const rec = {
        raw: r,
        id: id,
        expertKey: expert.key,
        expertLabel: expert.label,
        order: Number.isFinite(Number(r.order)) ? Number(r.order) : null,
        stimulusKey: r.stimulusId != null ? String(r.stimulusId) : null,
        specId: r.specId != null ? String(r.specId) : r.spec_id != null ? String(r.spec_id) : '',
        schemeKey: enumKey(r.scheme),
        schemeLabel: enumLabel(r.scheme, schemeMap),
        scenarioKey: enumKey(r.scenario),
        scenarioLabel: enumLabel(r.scenario),
        repeat: enumLabel(r.repeat),
        anchor: normBool(r.anchor),
        rating: normRating(r.rating),
        comment: r.comment == null ? '' : String(r.comment),
        nothingToSay: r.nothingToSay != null ? normBool(r.nothingToSay) : r.nothing_to_say != null ? normBool(r.nothing_to_say) : null,
        dims: fd.dims,
        overall: fd.overall,
        otherDims: fd.other,
        renderStatus: enumLabel(r.renderStatus != null ? r.renderStatus : r.render_status)
      };
      rec.search = [rec.id, rec.specId, rec.stimulusKey, rec.expertKey, rec.expertLabel, rec.schemeKey, rec.schemeLabel,
        rec.scenarioKey, rec.scenarioLabel, rec.repeat, rec.comment].join(' \u0001 ').toLowerCase();
      state.recById.set(id, rec);
      return rec;
    });
    state.records.sort(function (a, b) {
      return natCmp(a.expertKey, b.expertKey) || ((a.order == null ? 1e9 : a.order) - (b.order == null ? 1e9 : b.order)) || natCmp(a.id, b.id);
    });
  }

  // ---------------------------------------------------------------- method / summary
  function pickShot(s) {
    const cands = [s.revisitScreenshot, s.screenshot, s.uiScreenshot, s.surveyScreenshot,
      isObj(s.method) ? s.method.screenshot : null, isObj(s.method) ? s.method.revisitScreenshot : null, isObj(s.revisit) ? s.revisit.screenshot : null,
      isObj(state.data) ? state.data.interfaceImage : null];
    for (let i = 0; i < cands.length; i++) {
      const c = cands[i];
      if (!c) continue;
      const path = typeof c === 'string' ? c : (c.src || c.path || c.image || c.url);
      const url = localUrl(path);
      if (url) return { url: url, alt: isObj(c) && c.alt ? String(c.alt) : 'Screenshot of the reVISit survey interface used in the expert study', caption: isObj(c) && c.caption ? String(c.caption) : '' };
    }
    return null;
  }

  function renderMethod() {
    const s = state.summary;
    const desc = $('method-desc');
    const m = s.method;
    const text = typeof m === 'string' ? m : isObj(m) ? (m.description || m.text || m.summary || '') : (s.description || '');
    clear(desc);
    if (text) {
      String(text).split(/\n\s*\n/).filter(function (p) { return p.trim(); })
        .forEach(function (p) { desc.appendChild(el('p', { text: p.trim() })); });
    } else {
      desc.appendChild(el('p', { text: 'Each expert rated a batch of generated stimuli for usefulness and flagged failure dimensions (D1–D8). Anchor stimuli were shown to every expert.' }));
    }

    // Facts computed from the loaded data (plus scalar summary fields provided by the index).
    const facts = $('method-facts');
    clear(facts);
    const experts = new Set(state.records.map(function (r) { return r.expertKey; }).filter(Boolean));
    const stimuli = Array.isArray(state.data.stimuli) ? state.data.stimuli.length : null;
    const perExpert = Number.isFinite(s.responsesPerExpert) ? s.responsesPerExpert : null;
    const list = [
      ['Responses', state.records.length],
      ['Experts', experts.size || null],
      ['Stimuli', stimuli],
      ['Anchor responses', state.records.filter(function (r) { return r.anchor; }).length],
      ['Responses per expert', perExpert]
    ];
    list.forEach(function (f) {
      if (f[1] == null) return;
      facts.appendChild(el('div', null, [el('dt', { text: f[0] }), el('dd', { text: String(f[1]) })]));
    });
    facts.hidden = !facts.childNodes.length;

    const shot = pickShot(s);
    const fig = $('method-shot');
    clear(fig);
    if (shot) {
      const img = el('img', { src: shot.url, alt: shot.alt, loading: 'lazy', decoding: 'async' });
      img.addEventListener('error', function () {
        clear(fig);
        fig.appendChild(el('div', { className: 'xp-placeholder', text: 'The reVISit interface screenshot listed in the index could not be loaded.' }));
      });
      fig.appendChild(el('a', { href: shot.url, title: 'Open screenshot at native resolution' }, [img]));
      fig.appendChild(el('figcaption', null, [shot.caption || 'The reVISit survey interface used by the experts. ', el('a', { href: shot.url, text: 'Open at native resolution' })]));
      fig.hidden = false;
      $('method-body').classList.add('has-shot');
    } else {
      fig.hidden = true;
      $('method-body').classList.remove('has-shot');
    }
  }

  // ---------------------------------------------------------------- filters
  function fillSelect(sel, items) {
    const keep = sel.options[0];
    clear(sel);
    sel.appendChild(keep);
    items.forEach(function (it) { sel.appendChild(el('option', { value: it[0], text: it[1] })); });
  }

  function countBy(fn) {
    const m = new Map();
    state.records.forEach(function (r) { const k = fn(r); m.set(k, (m.get(k) || 0) + 1); });
    return m;
  }

  function buildFilterOptions() {
    const ex = new Map(); state.records.forEach(function (r) { ex.set(r.expertKey, r.expertLabel); });
    const exCount = countBy(function (r) { return r.expertKey; });
    fillSelect($('f-expert'), Array.from(ex.keys()).sort(natCmp).map(function (k) { return [k, ex.get(k) + ' (' + exCount.get(k) + ')']; }));

    const sc = new Map(); state.records.forEach(function (r) { sc.set(r.schemeKey, r.schemeLabel); });
    const scCount = countBy(function (r) { return r.schemeKey; });
    fillSelect($('f-scheme'), Array.from(sc.keys()).sort(function (a, b) {
      const ia = SCHEME_ORDER.indexOf(a), ib = SCHEME_ORDER.indexOf(b);
      return (ia < 0 ? 99 : ia) - (ib < 0 ? 99 : ib) || natCmp(a, b);
    }).map(function (k) { return [k, (sc.get(k) || '(unspecified)') + (sc.get(k) !== k && k ? ' — ' + k : '') + ' (' + scCount.get(k) + ')']; }));

    const sn = new Map(); state.records.forEach(function (r) { sn.set(r.scenarioKey, r.scenarioLabel); });
    const snCount = countBy(function (r) { return r.scenarioKey; });
    fillSelect($('f-scenario'), Array.from(sn.keys()).sort(natCmp).map(function (k) { return [k, (sn.get(k) || '(unspecified)') + ' (' + snCount.get(k) + ')']; }));

    const rc = countBy(function (r) { return r.rating === null ? '__missing' : String(r.rating); });
    const rKeys = Array.from(rc.keys()).filter(function (k) { return k !== '__missing'; }).sort(function (a, b) {
      const na = Number(a), nb = Number(b);
      return (Number.isFinite(nb) && Number.isFinite(na)) ? nb - na : natCmp(a, b);
    });
    const rOpts = rKeys.map(function (k) { return [k, k + ' (' + rc.get(k) + ')']; });
    if (rc.has('__missing')) rOpts.push(['__missing', 'Missing (' + rc.get('__missing') + ')']);
    fillSelect($('f-rating'), rOpts);

    const dimCount = new Map();
    state.records.forEach(function (r) {
      r.dims.forEach(function (d) { if (d.value === 'wrong' || d.value === 'flagged') dimCount.set(d.code, (dimCount.get(d.code) || 0) + 1); });
    });
    fillSelect($('f-dim'), DIMENSIONS.map(function (d) { return [d.code, d.code + ' ' + d.label + ' (' + (dimCount.get(d.code) || 0) + ' marked wrong)']; }));

    const ac = state.records.filter(function (r) { return r.anchor; }).length;
    $('f-anchor').options[2].textContent = 'Anchors only (' + ac + ')';
    syncDimValState();
  }

  function syncDimValState() { $('f-dimval').disabled = !$('f-dim').value; }

  function readFilters() {
    return {
      expert: $('f-expert').value,
      scheme: $('f-scheme').value,
      scenario: $('f-scenario').value,
      rating: $('f-rating').value,
      anchor: $('f-anchor').value,
      dim: $('f-dim').value,
      dimval: $('f-dimval').value,
      q: $('f-search').value.trim().toLowerCase()
    };
  }

  function applyFilters(resetPage) {
    const f = readFilters();
    const terms = f.q ? f.q.split(/\s+/).filter(Boolean) : [];
    state.filtered = state.records.filter(function (r) {
      if (f.expert && r.expertKey !== f.expert) return false;
      if (f.scheme && r.schemeKey !== f.scheme) return false;
      if (f.scenario && r.scenarioKey !== f.scenario) return false;
      if (f.rating) {
        if (f.rating === '__missing') { if (r.rating !== null) return false; }
        else if (r.rating === null || String(r.rating) !== f.rating) return false;
      }
      if (f.anchor === 'only' && !r.anchor) return false;
      if (f.anchor === 'exclude' && r.anchor) return false;
      if (f.dim) {
        const d = r.dims.find(function (x) { return x.code === f.dim; });
        if (!d) return false;
        if (f.dimval === 'wrong' && !(d.value === 'wrong' || d.value === 'flagged')) return false;
        if (f.dimval !== '*' && f.dimval !== 'wrong' && d.value !== f.dimval) return false;
      }
      for (let i = 0; i < terms.length; i++) if (r.search.indexOf(terms[i]) === -1) return false;
      return true;
    });
    if (resetPage) state.page = 1;
    const pages = Math.max(1, Math.ceil(state.filtered.length / state.pageSize));
    if (state.page > pages) state.page = pages;
    renderTable();
  }

  // ---------------------------------------------------------------- table
  function renderTable() {
    const total = state.records.length;
    const n = state.filtered.length;
    const pages = Math.max(1, Math.ceil(n / state.pageSize));
    const start = (state.page - 1) * state.pageSize;
    const slice = state.filtered.slice(start, start + state.pageSize);

    $('result-count').textContent = n
      ? 'Showing ' + (start + 1) + '–' + (start + slice.length) + ' of ' + n + ' matching responses (' + total + ' total).'
      : '0 of ' + total + ' responses match.';
    $('no-results').hidden = n !== 0;
    $('results-wrap').hidden = n === 0;
    $('pager').hidden = n === 0;
    $('pg-info').textContent = 'Page ' + state.page + ' of ' + pages;
    $('pg-first').disabled = $('pg-prev').disabled = state.page <= 1;
    $('pg-next').disabled = $('pg-last').disabled = state.page >= pages;

    const body = $('results-body');
    clear(body);
    slice.forEach(function (r) {
      const selected = r.id === state.selectedId;
      const idCell = el('td', null, [
        el('button', {
          type: 'button', className: 'xp-rowbtn', text: r.id,
          'aria-label': 'View response ' + r.id + ' from ' + r.expertLabel,
          'aria-pressed': selected ? 'true' : 'false',
          onclick: function () { select(r.id, true); }
        })
      ]);
      if (r.anchor) { idCell.appendChild(document.createTextNode(' ')); idCell.appendChild(el('span', { className: 'xp-badge anchor', text: 'Anchor' })); }
      const wrongs = r.dims.filter(function (d) { return d.value === 'wrong' || d.value === 'flagged'; });
      const flags = el('td', null, [wrongs.length
        ? el('span', { className: 'xp-badges' }, wrongs.map(function (d) { return el('span', { className: flagClass(d.value), title: d.label + ': ' + valueLabel(d.value), text: d.code }); }))
        : el('span', { className: 'muted', text: '—', 'aria-label': 'No dimension marked wrong' })]);
      const cm = r.comment.trim()
        ? el('span', { className: 'xp-comment-cell', title: r.comment, text: r.comment })
        : el('span', { className: 'xp-empty-note', text: 'No comment' });
      const tr = el('tr', { className: selected ? 'is-selected' : null }, [
        idCell,
        el('td', { text: r.expertLabel }),
        el('td', { text: r.schemeLabel || '—' }),
        el('td', { text: r.scenarioLabel || '—' }),
        el('td', { className: 'num', text: fmtRating(r.rating) }),
        flags,
        el('td', null, [cm])
      ]);
      body.appendChild(tr);
    });
  }

  // ---------------------------------------------------------------- detail
  function select(id, focus) {
    const rec = state.recById.get(id);
    if (!rec) return;
    state.selectedId = id;
    try { history.replaceState(null, '', '#record=' + encodeURIComponent(id)); } catch (e) { /* file:// etc. */ }
    renderTable();
    renderDetail(rec);
    if (focus) $('detail-title').focus({ preventScroll: false });
  }

  function readHash() {
    const m = /^#record=(.+)$/.exec(location.hash || '');
    if (!m) return;
    let id;
    try { id = decodeURIComponent(m[1]); } catch (e) { return; }
    const rec = state.recById.get(id);
    if (!rec) return;
    state.selectedId = id;
    const idx = state.records.indexOf(rec);
    state.page = Math.floor(idx / state.pageSize) + 1;
    renderDetail(rec);
  }

  function kv(pairs) {
    const dl = el('dl', { className: 'xp-kv' });
    pairs.forEach(function (p) {
      if (p == null) return;
      dl.appendChild(el('dt', { text: p[0] }));
      const dd = el('dd');
      if (p[1] instanceof Node) dd.appendChild(p[1]); else dd.textContent = p[1] == null || p[1] === '' ? '—' : String(p[1]);
      dl.appendChild(dd);
    });
    return dl;
  }

  /** Expandable plain-text block; stringification is deferred until first opened. */
  function lazyCode(title, getValue, opts) {
    const d = el('details');
    const sum = el('summary', { text: title });
    const bodyEl = el('div', { className: 'xp-detail-body' });
    d.appendChild(sum); d.appendChild(bodyEl);
    let done = false;
    d.addEventListener('toggle', function () {
      if (!d.open || done) return;
      done = true;
      let text = toText(getValue());
      let note = null;
      if (text.length > MAX_CODE_CHARS) {
        note = el('p', { className: 'muted', text: 'Truncated to the first ' + MAX_CODE_CHARS.toLocaleString('en') + ' of ' + text.length.toLocaleString('en') + ' characters. Download the full stimulus JSON to see everything.' });
        text = text.slice(0, MAX_CODE_CHARS);
      }
      if (note) bodyEl.appendChild(note);
      bodyEl.appendChild(el('pre', { className: 'xp-code' + (opts && opts.wrap ? ' wrap' : ''), tabindex: '0', 'aria-label': title, text: text }));
    });
    return d;
  }

  function renderDetail(rec) {
    const host = $('detail-body');
    clear(host);
    const stim = stimulusFor(rec);
    $('detail-title').textContent = 'Response ' + rec.id;

    // Header badges
    const head = el('p', { className: 'xp-badges' });
    if (rec.anchor) head.appendChild(el('span', { className: 'xp-badge anchor', text: 'Anchor stimulus' }));
    head.appendChild(el('span', { className: 'xp-badge flag-other', text: rec.expertLabel }));
    if (rec.schemeLabel) head.appendChild(el('span', { className: 'xp-badge flag-other', text: rec.schemeLabel }));
    if (rec.scenarioLabel) head.appendChild(el('span', { className: 'xp-badge flag-other', text: rec.scenarioLabel }));
    host.appendChild(head);
    if (rec.anchor) {
      host.appendChild(el('p', { className: 'muted', style: 'font-size:.88rem', text: 'This is an anchor stimulus as flagged in the dataset. Anchor responses are kept separate from the main condition responses.' }));
    }

    // Rating
    const scale = state.summary.ratingScale;
    const scaleText = isObj(scale) && scale.max != null ? ' / ' + scale.max : typeof scale === 'string' ? ' (' + scale + ')' : '';
    const ratingNode = rec.rating === null
      ? el('span', { className: 'xp-rating' }, [el('small', { text: 'Missing — no rating recorded' })])
      : el('span', { className: 'xp-rating', text: String(rec.rating) }, [scaleText ? el('small', { text: scaleText }) : null]);
    host.appendChild(el('h3', { text: 'Rating' }));
    host.appendChild(ratingNode);

    // Comment
    host.appendChild(el('h3', { text: 'Verbatim comment' }));
    if (rec.comment.trim()) host.appendChild(el('blockquote', { className: 'xp-quote', text: rec.comment }));
    else host.appendChild(el('p', { className: 'xp-empty-note', text: 'No comment was recorded.' }));
    if (rec.nothingToSay === true) host.appendChild(el('p', { className: 'muted', text: 'The expert ticked “nothing to say” for this stimulus.' }));

    // Flags
    host.appendChild(el('h3', { text: 'Failure-dimension responses' }));
    if (rec.overall) host.appendChild(el('p', null, ['Overall: ', el('span', { className: flagClass(rec.overall), text: valueLabel(rec.overall) })]));
    const all = rec.dims.concat(rec.otherDims);
    if (all.length) {
      const t = el('table', { className: 'xp-flags' }, [
        el('caption', { className: 'xp-sr', text: 'Dimension responses recorded for this response' }),
        el('thead', null, [el('tr', null, [el('th', { scope: 'col', text: 'Dimension' }), el('th', { scope: 'col', text: 'Response' })])]),
        el('tbody', null, all.map(function (d) {
          return el('tr', null, [
            el('td', { text: (d.code !== d.label ? d.code + ' ' : '') + d.label }),
            el('td', null, [el('span', { className: flagClass(d.value), text: valueLabel(d.value) })])
          ]);
        }))
      ]);
      host.appendChild(t);
      host.appendChild(el('p', { className: 'muted', style: 'font-size:.85rem', text: 'Only dimensions with a recorded response are listed. Dimensions not listed were left blank.' }));
    } else {
      host.appendChild(el('p', { className: 'xp-empty-note', text: 'No dimension-level response was recorded.' }));
    }

    // Metadata
    host.appendChild(el('h3', { text: 'Record metadata' }));
    host.appendChild(kv([
      ['Record ID', rec.id],
      ['Expert', rec.expertLabel],
      ['Presentation order', rec.order],
      ['Condition', rec.schemeLabel + (rec.schemeKey && rec.schemeKey !== rec.schemeLabel ? ' (' + rec.schemeKey + ')' : '')],
      ['Scenario', rec.scenarioLabel],
      ['Repeat', rec.repeat],
      ['Anchor', rec.anchor ? 'Yes' : 'No'],
      ['Render status', rec.renderStatus],
      ['Spec ID', rec.specId],
      ['Stimulus ID', rec.stimulusKey || (stim && stim.id)]
    ]));

    // Image
    host.appendChild(el('h3', { text: 'Rendered stimulus' }));
    const imgPath = (stim && stim.image) || rec.raw.image;
    const imgUrl = localUrl(imgPath);
    if (imgUrl) {
      const fig = el('figure', { className: 'xp-figure' });
      const img = el('img', {
        src: imgUrl, loading: 'lazy', decoding: 'async',
        alt: 'Rendered stimulus shown to ' + rec.expertLabel + ' for response ' + rec.id + (rec.schemeLabel ? ', ' + rec.schemeLabel : '') + (rec.scenarioLabel ? ', ' + rec.scenarioLabel : '')
      });
      img.addEventListener('error', function () {
        clear(fig);
        fig.appendChild(el('div', { className: 'xp-placeholder', role: 'note' }, [
          'The image file listed for this stimulus could not be loaded. ',
          el('a', { href: imgUrl, text: 'Try opening it directly' })
        ]));
      });
      fig.appendChild(el('a', { href: imgUrl, title: 'Open image at native resolution' }, [img]));
      fig.appendChild(el('figcaption', null, [el('a', { href: imgUrl, target: '_blank', rel: 'noopener', text: 'Open image at native resolution' }), ' (opens in a new tab)']));
      host.appendChild(fig);
    } else {
      host.appendChild(el('div', { className: 'xp-placeholder', role: 'note', text: imgPath ? 'The image path in the index is not a local docs asset, so it is not shown.' : 'No rendered image is listed for this stimulus.' }));
    }

    // Stimulus specification (lazy)
    host.appendChild(el('h3', { text: 'Stimulus specification' }));
    const specHost = el('div', { id: 'spec-host' });
    host.appendChild(specHost);
    const recPath = (stim && stim.recordPath) || rec.raw.recordPath;
    const recUrl = jsonUrl(recPath);
    if (recUrl) {
      const btn = el('button', { type: 'button', className: 'xp-btn', text: 'Load specification, query and judge output' });
      btn.addEventListener('click', function () { loadDetail(rec, recUrl, specHost); });
      if (state.detailCache.has(recUrl)) renderSpec(specHost, state.detailCache.get(recUrl), recUrl);
      else specHost.appendChild(el('p', null, [btn, ' ', el('span', { className: 'muted', text: '(loaded only when requested)' })]));
    } else {
      specHost.appendChild(el('p', { className: 'xp-empty-note', text: recPath ? 'The stimulus record path is not a local .json or .json.gz data file, so it is not loaded.' : 'No stimulus record file is listed for this response.' }));
    }

    // Actions
    const actions = el('div', { className: 'xp-detail-actions' });
    actions.appendChild(el('button', { type: 'button', className: 'xp-btn primary', text: 'Export response JSON', onclick: function () { exportRecord(rec, stim); } }));
    if (recUrl) actions.appendChild(el('a', { className: 'xp-btn button', href: recUrl, download: '', text: /\.gz$/i.test(recUrl) ? 'Download stimulus JSON (gzip)' : 'Download stimulus JSON' }));
    const copyBtn = el('button', { type: 'button', className: 'xp-btn', text: 'Copy link' });
    copyBtn.addEventListener('click', function () {
      const url = location.href.split('#')[0] + '#record=' + encodeURIComponent(rec.id);
      const done = function (ok) { copyBtn.textContent = ok ? 'Link copied' : 'Copy failed'; setTimeout(function () { copyBtn.textContent = 'Copy link'; }, 2000); };
      if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(url).then(function () { done(true); }, function () { done(false); });
      else done(false);
    });
    actions.appendChild(copyBtn);
    host.appendChild(actions);
  }

  async function loadDetail(rec, url, hostEl) {
    if (state.detailCtrl) state.detailCtrl.abort();
    const ctrl = new AbortController();
    state.detailCtrl = ctrl;
    clear(hostEl);
    hostEl.appendChild(el('p', { className: 'xp-status is-loading', role: 'status', text: 'Loading stimulus record…' }));
    try {
      const res = await fetch(url, { signal: ctrl.signal, headers: { Accept: 'application/json' } });
      if (!res.ok) throw new Error(res.status === 404 ? 'Stimulus record not found (HTTP 404).' : 'HTTP ' + res.status + ' while loading the stimulus record.');
      const json = await readJson(res, url, 'stimulus record');
      state.detailCache.set(url, json);
      if (state.selectedId !== rec.id) return;
      renderSpec(hostEl, json, url);
    } catch (err) {
      if (err && err.name === 'AbortError') return;
      if (state.selectedId !== rec.id) return;
      clear(hostEl);
      hostEl.appendChild(el('div', { className: 'xp-status is-error', role: 'alert' }, [
        el('p', { text: (err && err.message) || String(err) }),
        el('p', null, [el('button', { type: 'button', className: 'xp-btn primary', text: 'Retry', onclick: function () { loadDetail(rec, url, hostEl); } })])
      ]));
    }
  }

  function renderSpec(hostEl, d, url) {
    clear(hostEl);
    if (!isObj(d)) {
      hostEl.appendChild(el('p', { className: 'xp-empty-note', text: 'The stimulus record has an unexpected format.' }));
      return;
    }
    if (d.query != null && d.query !== '') {
      const q = typeof d.query === 'string' ? d.query : isObj(d.query) && typeof d.query.text === 'string' ? d.query.text : null;
      hostEl.appendChild(el('p', { style: 'font-weight:600;margin:.25rem 0', text: 'Authoring query' }));
      if (q != null) hostEl.appendChild(el('blockquote', { className: 'xp-quote', text: q }));
      else hostEl.appendChild(lazyCode('Query (JSON)', function () { return d.query; }, { wrap: true }));
    }
    const notes = el('p', { className: 'muted', style: 'font-size:.85rem', text: 'Shown as plain text only. Nothing in these blocks is executed or rendered.' });
    hostEl.appendChild(notes);
    const has = function (k) { return d[k] != null; };
    if (has('spec')) hostEl.appendChild(lazyCode('Generated specification', function () { return d.spec; }));
    else hostEl.appendChild(el('p', { className: 'xp-empty-note', text: 'This record has no generated specification.' }));
    if (has('referenceSpec')) hostEl.appendChild(lazyCode('Reference specification', function () { return d.referenceSpec; }));
    if (has('judge')) hostEl.appendChild(lazyCode('LLM judge output', function () { return d.judge; }, { wrap: true }));
    if (has('messages')) hostEl.appendChild(lazyCode('Agent messages' + (Array.isArray(d.messages) ? ' (' + d.messages.length + ')' : ''), function () { return d.messages; }, { wrap: true }));
    if (has('eventLog')) hostEl.appendChild(lazyCode('Event log' + (Array.isArray(d.eventLog) ? ' (' + d.eventLog.length + ' events)' : ''), function () { return d.eventLog; }, { wrap: true }));
    hostEl.appendChild(el('p', null, [el('a', { href: url, target: '_blank', rel: 'noopener', text: 'Open raw stimulus JSON' })]));
  }

  function exportRecord(rec, stim) {
    const payload = {
      source: INDEX_PATH,
      exportedAt: new Date().toISOString(),
      record: rec.raw,
      stimulus: stim || null
    };
    const blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' });
    const href = URL.createObjectURL(blob);
    const a = el('a', { href: href, download: 'expert-response-' + rec.id.replace(/[^A-Za-z0-9._-]+/g, '_') + '.json' });
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(function () { URL.revokeObjectURL(href); }, 1000);
  }

  // ---------------------------------------------------------------- wiring
  function debounce(fn, ms) { let t; return function () { clearTimeout(t); t = setTimeout(fn, ms); }; }

  function init() {
    ['f-expert', 'f-scheme', 'f-scenario', 'f-rating', 'f-anchor', 'f-dim', 'f-dimval'].forEach(function (id) {
      $(id).addEventListener('change', function () { syncDimValState(); applyFilters(true); });
    });
    $('f-search').addEventListener('input', debounce(function () { applyFilters(true); }, 150));
    $('filters').addEventListener('submit', function (e) { e.preventDefault(); applyFilters(true); });
    $('filters').addEventListener('reset', function () { setTimeout(function () { syncDimValState(); applyFilters(true); }, 0); });
    $('no-results-reset').addEventListener('click', function () { $('filters').reset(); });
    const pages = function () { return Math.max(1, Math.ceil(state.filtered.length / state.pageSize)); };
    const go = function (p) { state.page = Math.min(Math.max(1, p), pages()); renderTable(); $('result-count').scrollIntoView({ block: 'nearest' }); };
    $('pg-first').addEventListener('click', function () { go(1); });
    $('pg-prev').addEventListener('click', function () { go(state.page - 1); });
    $('pg-next').addEventListener('click', function () { go(state.page + 1); });
    $('pg-last').addEventListener('click', function () { go(pages()); });
    $('pg-size').addEventListener('change', function () { state.pageSize = Number($('pg-size').value) || 25; applyFilters(true); });
    window.addEventListener('hashchange', function () {
      const m = /^#record=(.+)$/.exec(location.hash || '');
      if (!m) return;
      let id; try { id = decodeURIComponent(m[1]); } catch (e) { return; }
      if (state.recById.has(id) && id !== state.selectedId) select(id, true);
    });
    loadIndex();
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
