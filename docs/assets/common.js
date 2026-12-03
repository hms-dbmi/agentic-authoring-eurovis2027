// Shared utilities for the supplementary materials site.
// All rendering uses DOM APIs and textContent; data is never interpreted as HTML or code.

/** Site root (docs/), resolved from this module's own location so links work under any base path. */
export const ROOT = new URL('../', import.meta.url);

export const LINKS = {
  repo: 'https://github.com/hms-dbmi/agentic-authoring-eurovis2027',
  authoring: 'https://github.com/hms-dbmi/agentic-authoring-eurovis2027/tree/main/authoring',
  revisit: 'https://github.com/hms-dbmi/agentic-authoring-eurovis2027/tree/main/revisit',
  replication: 'https://github.com/hms-dbmi/agentic-authoring-eurovis2027/tree/main/replication',
  notebook: 'https://github.com/hms-dbmi/agentic-authoring-eurovis2027/blob/main/replication/manuscript-reproduction.ipynb',
};

/** Resolve a docs-root-relative path into an absolute URL string. */
export function siteURL(path) {
  return new URL(path, ROOT).href;
}

/* ------------------------------------------------------------------ */
/* DOM helpers                                                          */
/* ------------------------------------------------------------------ */

/**
 * Create an element. `props` supports: class, text, attrs, dataset, on (events), hidden.
 * Children may be Nodes, strings (inserted as text) or null/undefined (ignored).
 */
export function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  if (props.class) node.className = props.class;
  if (props.text !== undefined && props.text !== null) node.textContent = String(props.text);
  if (props.attrs) {
    for (const [k, v] of Object.entries(props.attrs)) {
      if (v === false || v === null || v === undefined) continue;
      node.setAttribute(k, v === true ? '' : String(v));
    }
  }
  if (props.dataset) Object.assign(node.dataset, props.dataset);
  if (props.on) for (const [evt, fn] of Object.entries(props.on)) node.addEventListener(evt, fn);
  if (props.hidden) node.hidden = true;
  appendAll(node, children);
  return node;
}

export function appendAll(node, children) {
  for (const c of children.flat(Infinity)) {
    if (c === null || c === undefined || c === false) continue;
    node.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return node;
}

export function clear(node) {
  while (node.firstChild) node.removeChild(node.firstChild);
  return node;
}

/** Italic "Not recorded" style placeholder. */
export function missing(label = 'Not recorded') {
  return el('span', { class: 'missing', text: label });
}

export function isMissing(v) {
  return v === undefined || v === null || (typeof v === 'string' && v.trim() === '') ||
    (Array.isArray(v) && v.length === 0) ||
    (typeof v === 'object' && !Array.isArray(v) && Object.keys(v).length === 0);
}

export function badge(text, kind = '') {
  return el('span', { class: `badge ${kind}`.trim(), text });
}

/* ------------------------------------------------------------------ */
/* Status states                                                        */
/* ------------------------------------------------------------------ */

export function statusLoading(message = 'Loading…') {
  return el('div', { class: 'status loading', attrs: { role: 'status', 'aria-live': 'polite' }, text: message });
}

export function statusEmpty(message) {
  return el('div', { class: 'status empty', attrs: { role: 'status' }, text: message });
}

export function statusError(message, onRetry) {
  const box = el('div', { class: 'status error', attrs: { role: 'alert' } },
    el('strong', { text: 'Could not load data. ' }), el('span', { text: message }));
  if (onRetry) {
    box.append(el('div', {}, el('button', { class: 'button small', attrs: { type: 'button' }, text: 'Try again', on: { click: onRetry } })));
  }
  return box;
}

/* ------------------------------------------------------------------ */
/* Data loading                                                         */
/* ------------------------------------------------------------------ */

export class FetchError extends Error {
  constructor(message, status) { super(message); this.status = status; }
}

/** Fetch JSON from a docs-root-relative path. Throws FetchError with a readable message. */
export async function fetchJSON(path, { signal } = {}) {
  let res;
  try {
    res = await fetch(siteURL(path), { signal });
  } catch (err) {
    if (err && err.name === 'AbortError') throw err;
    throw new FetchError('The network request failed. Check your connection and try again.', 0);
  }
  if (!res.ok) {
    const msg = res.status === 404 ? 'The requested file is not available in this release.' : `The server responded with status ${res.status}.`;
    throw new FetchError(msg, res.status);
  }
  const text = await readBodyText(res);
  try {
    return JSON.parse(text);
  } catch {
    throw new FetchError('The file could not be read as JSON.', res.status);
  }
}

/** Read a response body as text, transparently decompressing gzip payloads (e.g. *.json.gz on static hosts). */
async function readBodyText(res) {
  const buf = new Uint8Array(await res.arrayBuffer());
  const isGzip = buf.length > 2 && buf[0] === 0x1f && buf[1] === 0x8b;
  if (!isGzip) return new TextDecoder('utf-8').decode(buf);
  if (typeof DecompressionStream === 'undefined') {
    throw new FetchError('This browser cannot decompress the record file. Please use a current version of Chrome, Edge, Firefox or Safari.', res.status);
  }
  try {
    const stream = new Response(buf).body.pipeThrough(new DecompressionStream('gzip'));
    return await new Response(stream).text();
  } catch {
    throw new FetchError('The compressed record file could not be decompressed.', res.status);
  }
}

/* ------------------------------------------------------------------ */
/* Safe paths & images                                                  */
/* ------------------------------------------------------------------ */

const SAFE_IMAGE = /^(?:assets|data)\/[A-Za-z0-9._\-/]+\.(?:webp|png|jpe?g|gif|avif)$/i;
const SAFE_JSON = /^data\/[A-Za-z0-9._\-/]+\.json(?:\.gz)?$/i;

function cleanRel(p) {
  if (typeof p !== 'string') return null;
  const s = p.trim().replace(/^\.\//, '');
  if (!s || s.includes('..') || s.includes('//') || s.includes('\\')) return null;
  return s;
}

/** Returns a cleaned docs-relative image path, or null if it is not a local site asset. */
export function safeImagePath(p) {
  const s = cleanRel(p);
  return s && SAFE_IMAGE.test(s) ? s : null;
}

export function safeJSONPath(p) {
  const s = cleanRel(p);
  return s && SAFE_JSON.test(s) ? s : null;
}

export function isDataURI(s) {
  return typeof s === 'string' && /^data:[^,]{0,100},/i.test(s.trim());
}

/** Heuristic for large opaque base64 payloads that should not be displayed as text. */
export function looksLikeBase64Blob(s) {
  return typeof s === 'string' && s.length > 1500 && /^[A-Za-z0-9+/=\s]+$/.test(s.slice(0, 4000));
}

export function describeOmittedBlob(s) {
  const kb = Math.max(1, Math.round((s.length * 0.75) / 1024));
  const mime = (/^data:([^;,]+)/i.exec(s) || [])[1];
  return `Embedded ${mime && mime.startsWith('image/') ? 'image' : 'binary'} data omitted (about ${kb} KB)${mime ? `, ${mime}` : ''}`;
}

/** Replace inline data URIs inside free text so huge blobs are not rendered. */
export function stripInlineBlobs(text) {
  if (typeof text !== 'string') return text;
  return text.replace(/data:[a-z0-9.+\-/]+;base64,[A-Za-z0-9+/=]{200,}/gi, (m) => `[${describeOmittedBlob(m)}]`);
}

/** Find local image asset references within free text. */
export function findImageRefs(text) {
  if (typeof text !== 'string') return [];
  const out = new Set();
  const re = /(?:^|[\s"'(=])((?:\.\/)?(?:assets|data)\/[A-Za-z0-9._\-/]+\.(?:webp|png|jpe?g|gif|avif))/gi;
  let m;
  while ((m = re.exec(text)) && out.size < 20) {
    const p = safeImagePath(m[1]);
    if (p) out.add(p);
  }
  return [...out];
}

/**
 * Figure for a local image asset. Shows a clear placeholder when the path is absent or not local.
 * opts: { alt, caption, lazy=true, missingText }
 */
export function imageFigure(path, opts = {}) {
  const { alt = '', caption = '', lazy = true, missingText = 'Image not recorded' } = opts;
  const safe = safeImagePath(path);
  const fig = el('figure', { class: 'figure' });
  if (!safe) {
    const note = path && typeof path === 'string' && !isDataURI(path)
      ? 'Image reference is not a local asset and is not displayed'
      : missingText;
    fig.append(el('div', { class: 'image-missing', text: note }));
    if (caption) fig.append(el('figcaption', {}, el('span', { text: caption })));
    return fig;
  }
  const href = siteURL(safe);
  const img = el('img', { attrs: { src: href, alt, loading: lazy ? 'lazy' : 'eager', decoding: 'async' } });
  img.addEventListener('error', () => {
    img.replaceWith(el('div', { class: 'image-missing', text: 'Image file could not be loaded' }));
  }, { once: true });
  const link = el('a', { attrs: { href, target: '_blank', rel: 'noopener', 'aria-label': `${alt || 'Image'} (open full size in new tab)` } }, img);
  fig.append(link);
  fig.append(el('figcaption', {},
    el('span', { text: caption }),
    el('a', { attrs: { href, target: '_blank', rel: 'noopener' }, text: 'Full size' })));
  return fig;
}

/** Small thumbnail cell for tables. */
export function thumbnail(path, alt) {
  const safe = safeImagePath(path);
  if (!safe) return el('div', { class: 'thumb-missing', text: 'No image' });
  const href = siteURL(safe);
  const img = el('img', { class: 'thumb', attrs: { src: href, alt, loading: 'lazy', decoding: 'async', width: 96, height: 64 } });
  img.addEventListener('error', () => img.replaceWith(el('div', { class: 'thumb-missing', text: 'Unavailable' })), { once: true });
  return el('a', { attrs: { href, target: '_blank', rel: 'noopener', title: 'Open full-size image' } }, img);
}

/* ------------------------------------------------------------------ */
/* Formatting                                                           */
/* ------------------------------------------------------------------ */

export function formatNumber(v, digits = 2) {
  if (typeof v !== 'number' || !Number.isFinite(v)) return null;
  if (Number.isInteger(v)) return v.toLocaleString('en-US');
  return v.toLocaleString('en-US', { maximumFractionDigits: digits, minimumFractionDigits: 0 });
}

export function formatDuration(sec) {
  if (typeof sec !== 'number' || !Number.isFinite(sec)) return null;
  if (sec < 60) return `${sec.toFixed(1)} s`;
  const m = Math.floor(sec / 60);
  const s = Math.round(sec % 60);
  return `${m} min ${s} s (${sec.toFixed(1)} s)`;
}

/** Convert a key such as "elapsed_seconds" or "nProblems" into "Elapsed seconds" / "N problems". */
export function humanizeKey(k) {
  const s = String(k).replace(/[_-]+/g, ' ').replace(/([a-z])([A-Z])/g, '$1 $2').trim();
  return s ? s.charAt(0).toUpperCase() + s.slice(1) : String(k);
}

/** Display text for a scalar value; returns a Node. */
export function scalarNode(v) {
  if (v === null || v === undefined || v === '') return missing();
  if (typeof v === 'boolean') return badge(v ? 'Yes' : 'No', v ? 'ok' : '');
  if (typeof v === 'number') return document.createTextNode(formatNumber(v, 4) ?? String(v));
  if (typeof v === 'string') {
    if (isDataURI(v) || looksLikeBase64Blob(v)) return el('span', { class: 'placeholder-note', text: describeOmittedBlob(v) });
    return document.createTextNode(v);
  }
  return document.createTextNode(JSON.stringify(v));
}

/**
 * Normalise an enum-like collection (array of strings / {id,label} objects, or an object map)
 * into [{id, label, raw}].
 */
export function normalizeEntries(x) {
  const out = [];
  const push = (id, label, raw) => {
    if (id === undefined || id === null || id === '') return;
    out.push({ id: String(id), label: label ? String(label) : String(id), raw });
  };
  if (Array.isArray(x)) {
    for (const e of x) {
      if (e === null || e === undefined) continue;
      if (typeof e === 'object') push(e.id ?? e.key ?? e.value ?? e.name, e.label ?? e.name ?? e.title, e);
      else push(e, null, e);
    }
  } else if (x && typeof x === 'object') {
    for (const [k, v] of Object.entries(x)) {
      if (v && typeof v === 'object') push(v.id ?? k, v.label ?? v.name ?? v.title, v);
      else push(k, typeof v === 'string' ? v : null, v);
    }
  }
  return out;
}

/** Key-value definition list from an object (scalars rendered inline, nested values as JSON tree). */
export function kvList(obj, { order = [], skip = [] } = {}) {
  const dl = el('dl', { class: 'kv' });
  const keys = [...order.filter((k) => k in obj), ...Object.keys(obj).filter((k) => !order.includes(k))]
    .filter((k) => !skip.includes(k));
  for (const k of keys) {
    const v = obj[k];
    const dd = el('dd');
    if (v !== null && typeof v === 'object') dd.append(jsonTree(v, { openDepth: 0 }));
    else dd.append(scalarNode(v));
    dl.append(el('dt', { text: humanizeKey(k) }), dd);
  }
  return dl;
}

/** Pretty JSON code block with copy / download controls. Accepts objects or strings. */
export function codeBlock(value, { filename = 'data.json', label = 'JSON' } = {}) {
  let text;
  if (typeof value === 'string') {
    const t = value.trim();
    if (t.startsWith('{') || t.startsWith('[')) {
      try { text = JSON.stringify(JSON.parse(t), null, 2); } catch { text = value; }
    } else text = value;
  } else {
    text = JSON.stringify(value, null, 2);
  }
  text = stripInlineBlobs(text);
  const pre = el('pre', { attrs: { tabindex: 0, 'aria-label': label } }, el('code', { text }));
  const copyBtn = el('button', { class: 'button ghost small', attrs: { type: 'button' }, text: 'Copy' });
  copyBtn.addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText(text);
      copyBtn.textContent = 'Copied';
    } catch {
      copyBtn.textContent = 'Copy unavailable';
    }
    setTimeout(() => { copyBtn.textContent = 'Copy'; }, 1800);
  });
  const dlBtn = el('button', { class: 'button ghost small', attrs: { type: 'button' }, text: 'Download',
    on: { click: () => downloadText(text, filename) } });
  return el('div', { class: 'code-block' }, el('div', { class: 'code-actions' }, copyBtn, dlBtn), pre);
}

export function downloadText(text, filename, type = 'application/json') {
  const blob = new Blob([text], { type });
  const a = el('a', { attrs: { href: URL.createObjectURL(blob), download: filename } });
  document.body.append(a);
  a.click();
  setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 0);
}

export function downloadJSON(obj, filename) {
  downloadText(JSON.stringify(obj, null, 2), filename);
}

export function safeFilename(s) {
  return String(s).replace(/[^A-Za-z0-9._-]+/g, '_').slice(0, 120) || 'record';
}

/* ------------------------------------------------------------------ */
/* Lazy JSON tree                                                       */
/* ------------------------------------------------------------------ */

const STRING_PREVIEW = 600;
const CHUNK = 100;

function stringNode(s) {
  if (isDataURI(s) || looksLikeBase64Blob(s)) {
    return el('span', { class: 'placeholder-note', text: describeOmittedBlob(s) });
  }
  const img = safeImagePath(s);
  if (img) {
    return el('span', {},
      el('span', { class: 'jt-string', text: JSON.stringify(s) }), ' ',
      el('a', { attrs: { href: siteURL(img), target: '_blank', rel: 'noopener' }, text: 'view image' }));
  }
  const clean = stripInlineBlobs(s);
  if (clean.length <= STRING_PREVIEW) return el('span', { class: 'jt-string', text: JSON.stringify(clean) });
  const wrap = el('span');
  const span = el('span', { class: 'jt-string', text: JSON.stringify(clean.slice(0, STRING_PREVIEW)) + '…' });
  const btn = el('button', { class: 'button ghost small', attrs: { type: 'button' }, text: `Show full text (${clean.length.toLocaleString('en-US')} characters)` });
  btn.addEventListener('click', () => { span.textContent = JSON.stringify(clean); btn.remove(); });
  wrap.append(span, ' ', btn);
  return wrap;
}

function primitiveNode(v) {
  if (v === null) return el('span', { class: 'jt-null', text: 'null' });
  switch (typeof v) {
    case 'string': return stringNode(v);
    case 'number': return el('span', { class: 'jt-number', text: String(v) });
    case 'boolean': return el('span', { class: 'jt-bool', text: String(v) });
    default: return el('span', { class: 'jt-meta', text: String(v) });
  }
}

function treeNode(key, value, depth, openDepth) {
  const keyNode = key === null ? null : el('span', { class: 'jt-key', text: `${key}: ` });
  if (value === null || typeof value !== 'object') {
    return el('div', { class: 'jt-row' }, keyNode, primitiveNode(value));
  }
  const isArr = Array.isArray(value);
  const entries = isArr ? value.map((v, i) => [i, v]) : Object.entries(value);
  const meta = isArr ? `Array [${entries.length}]` : `Object {${entries.length} ${entries.length === 1 ? 'key' : 'keys'}}`;
  if (entries.length === 0) {
    return el('div', { class: 'jt-row' }, keyNode, el('span', { class: 'jt-meta', text: isArr ? '[] (empty)' : '{} (empty)' }));
  }
  const details = el('details');
  details.append(el('summary', {}, keyNode, el('span', { class: 'jt-meta', text: meta })));
  const children = el('div', { class: 'jt-children' });
  details.append(children);
  let rendered = 0;
  const renderMore = () => {
    const end = Math.min(entries.length, rendered + CHUNK);
    const frag = document.createDocumentFragment();
    for (let i = rendered; i < end; i++) frag.append(treeNode(entries[i][0], entries[i][1], depth + 1, openDepth));
    rendered = end;
    const old = children.querySelector(':scope > .jt-more');
    if (old) old.remove();
    children.append(frag);
    if (rendered < entries.length) {
      const btn = el('button', { class: 'button ghost small jt-more', attrs: { type: 'button' },
        text: `Show ${Math.min(CHUNK, entries.length - rendered)} more of ${(entries.length - rendered).toLocaleString('en-US')} remaining` });
      btn.addEventListener('click', renderMore);
      children.append(btn);
    }
  };
  details.addEventListener('toggle', () => { if (details.open && rendered === 0) renderMore(); });
  if (depth < openDepth) { details.open = true; renderMore(); }
  return details;
}

/** Collapsible, lazily rendered JSON viewer. All values rendered as text. */
export function jsonTree(value, { label = null, openDepth = 1 } = {}) {
  return el('div', { class: 'json-tree' }, treeNode(label, value, 0, openDepth));
}

/** <details class="panel"> with lazy body rendering. */
export function panel(title, meta, renderBody, { open = false, id } = {}) {
  const details = el('details', { class: 'panel', attrs: { id } });
  details.append(el('summary', {}, el('span', { text: title }), meta ? el('span', { class: 'muted', text: meta }) : null));
  const body = el('div', { class: 'panel-body' });
  details.append(body);
  let done = false;
  const render = () => {
    if (done) return;
    done = true;
    try { appendAll(body, [renderBody()]); } catch (err) {
      body.append(statusError('This section could not be displayed.'));
      console.error(err);
    }
  };
  details.addEventListener('toggle', () => { if (details.open) render(); });
  if (open) { details.open = true; render(); }
  return details;
}

/** Mark the current navigation link based on data-nav attribute on <body>. */
export function markCurrentNav() {
  const cur = document.body.dataset.nav;
  if (!cur) return;
  for (const a of document.querySelectorAll('.nav-links a[data-nav]')) {
    if (a.dataset.nav === cur) a.setAttribute('aria-current', 'page');
  }
}
