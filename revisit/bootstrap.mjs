#!/usr/bin/env node
// revisit/bootstrap.mjs -- portable campaign bootstrap for the prelim-assigned study.
// Adapted from the original seed script. The Storage config/_sequenceArray object names,
// the configHash document and the modes payload are unchanged. Project, bucket, base URL
// and the verified admin email come from required environment variables.
// Usage: node bootstrap.mjs --dry-run   (validate inputs and print the plan; no cloud calls, no credentials)
//        node bootstrap.mjs             (execute; run manually by the study owner)
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import {randomBytes} from 'node:crypto';

const args = process.argv.slice(2);
const unsupported = args.filter((a) => a !== '--dry-run');
if (unsupported.length) { console.error('ERROR: unsupported argument(s): ' + unsupported.join(' ') + '. Only --dry-run is supported.'); process.exit(2); }
const DRY = args.includes('--dry-run');

const STUDY = 'prelim-assigned', PREFIX = 'prod-' + STUDY;
const N_BATCHES = 10, SLOTS = 20, DISTINCT = 164, ANCHORS = 4;
const PRIVATE_DIR = new URL('./private/', import.meta.url);
const BOOT_FILE = new URL('./private/assigned-bootstrap.json', import.meta.url);
const OUT_FILE = new URL('./private/invitations.json', import.meta.url);
const RULES_FILE = new URL('./firebase/firestore.rules', import.meta.url);

function fail(msg) { console.error('ERROR: ' + msg); process.exit(1); }
function reqEnv(name) { const v = (process.env[name] || '').trim(); if (!v) fail('missing required environment variable ' + name); return v; }
async function exists(u) { try { await fs.access(u); return true; } catch { return false; } }

// ---- environment ----
const project = reqEnv('FIREBASE_PROJECT_ID');
const bucket = reqEnv('FIREBASE_STORAGE_BUCKET');
let baseUrl = reqEnv('REVISIT_BASE_URL');
while (baseUrl.endsWith('/')) baseUrl = baseUrl.slice(0, -1);
const adminEmail = reqEnv('ADMIN_VERIFIED_EMAIL');
const adminUid = reqEnv('ADMIN_UID');

if (!/^[a-z][a-z0-9-]{4,28}[a-z0-9]$/.test(project)) fail('FIREBASE_PROJECT_ID is not a valid Firebase project id');
if (bucket.startsWith('gs:') || bucket.includes('/')) fail('FIREBASE_STORAGE_BUCKET must be a bare bucket name, e.g. my-project.firebasestorage.app');
try { const u = new URL(baseUrl); if (u.protocol !== 'https:') fail('REVISIT_BASE_URL must use https'); } catch { fail('REVISIT_BASE_URL is not a valid URL'); }
if (!/^[^@ ]+@[^@ ]+[.][^@ ]+$/.test(adminEmail) || adminEmail === 'YOUR_VERIFIED_ADMIN_EMAIL') fail('ADMIN_VERIFIED_EMAIL must be a real verified email address');

// ---- bootstrap file (written by src/utils/tests/assigned-bootstrap.spec.ts) ----
if (!(await exists(BOOT_FILE))) fail('private/assigned-bootstrap.json not found; run the bootstrap spec export first (see README)');
let boot;
try { boot = JSON.parse(await fs.readFile(BOOT_FILE, 'utf8')); } catch (e) { fail('private/assigned-bootstrap.json is not valid JSON: ' + e.message); }
if (typeof boot.configHash !== 'string' || !boot.configHash) fail('bootstrap: configHash missing');
if (!boot.config || typeof boot.config !== 'object' || Array.isArray(boot.config)) fail('bootstrap: config must be an object');
if (!Array.isArray(boot.sequenceArray) || boot.sequenceArray.length === 0) fail('bootstrap: sequenceArray must be a non-empty array');

// Validate the actual normalized reVISit config, the same object exported by the parser test.
const blocks = boot.config.sequence?.components;
const rawBatches = Array.isArray(blocks) ? Object.fromEntries(blocks.map(b => [b.id, b.components])) : null;
if (!rawBatches) fail('bootstrap: no batches/batchAssignments field; cannot validate batch counts');
const batches = Array.isArray(rawBatches) ? Object.fromEntries(rawBatches.map((b, i) => ['batch' + (i + 1), b])) : rawBatches;
const expectedKeys = Array.from({length: N_BATCHES}, (_, i) => 'batch' + (i + 1));
const keys = Object.keys(batches).sort();
if (keys.length !== N_BATCHES || !expectedKeys.every((k) => keys.includes(k))) fail('bootstrap: expected exactly batch1..batch' + N_BATCHES + ', got ' + keys.join(','));
const counts = new Map();
let slots = 0;
for (const k of expectedKeys) {
  const b = batches[k];
  if (!Array.isArray(b) || b.length !== SLOTS) fail('bootstrap: ' + k + ' must have exactly ' + SLOTS + ' slots');
  if (b.some((id) => typeof id !== 'string' || !id)) fail('bootstrap: ' + k + ' contains a non-string stimulus id');
  if (new Set(b).size !== b.length) fail('bootstrap: ' + k + ' repeats a stimulus');
  for (const id of b) counts.set(id, (counts.get(id) || 0) + 1);
  slots += b.length;
}
const anchors = [...counts].filter(([, c]) => c === N_BATCHES).map(([id]) => id);
if (slots !== N_BATCHES * SLOTS) fail('bootstrap: expected ' + N_BATCHES * SLOTS + ' slots, got ' + slots);
if (counts.size !== DISTINCT) fail('bootstrap: expected ' + DISTINCT + ' distinct stimuli, got ' + counts.size);
if (anchors.length !== ANCHORS) fail('bootstrap: expected ' + ANCHORS + ' common anchors, got ' + anchors.length);

// ---- rules sanity (local file only) ----
if (await exists(RULES_FILE)) {
  const rules = await fs.readFile(RULES_FILE, 'utf8');
  if (!DRY && rules.includes('YOUR_VERIFIED_ADMIN_EMAIL')) fail('firestore.rules still contains YOUR_VERIFIED_ADMIN_EMAIL; replace it before deploying');
  if (!DRY && !rules.includes(adminEmail)) console.warn('WARNING: firestore.rules does not mention ADMIN_VERIFIED_EMAIL');
}
if (await exists(OUT_FILE)) fail('private/invitations.json already exists; refusing to overwrite existing invitation links');

// ---- plan ----
const plan = [
  'Project ' + project + ', bucket ' + bucket + ', invite base ' + baseUrl + '/' + STUDY,
  'Validated: ' + N_BATCHES + ' batches x ' + SLOTS + ' slots = ' + slots + ', ' + counts.size + ' distinct stimuli, ' + anchors.length + ' common anchors; configHash ' + boot.configHash,
  'Refuse if Firestore ' + PREFIX + '/configHash exists',
  'Upload Storage ' + PREFIX + '/configs/' + boot.configHash + '_config and ' + PREFIX + '/_sequenceArray',
  'Create ' + PREFIX + '/configHash and ' + PREFIX + '/modes (dataCollectionEnabled=true, developmentModeEnabled=false, dataSharingEnabled=false, stage PRELIMINARY)',
  'Create user-management/authentication {isEnabled:true} only if absent',
  adminUid ? 'Create user-management/adminUsers {adminUsersList:[{email: ADMIN_VERIFIED_EMAIL, uid: ADMIN_UID}]} only if absent' : 'Skip user-management/adminUsers (ADMIN_UID not set)',
  'Create ' + N_BATCHES + ' new invitations preliminary-invites/<random> for batch1..batch' + N_BATCHES + ' (no test/review invitations)',
  'Write private/invitations.json (dir 0700, file 0600)',
];
console.log((DRY ? 'DRY RUN -- no credentials read, no cloud calls.' : 'Plan:') + '\n' + plan.map((s, i) => '  ' + (i + 1) + '. ' + s).join('\n'));
if (DRY) process.exit(0);

// ---- credentials (never logged) ----
async function getToken() {
  const t = (process.env.FIREBASE_ACCESS_TOKEN || '').trim();
  if (t) return t;
  const p = path.join(os.homedir(), '.config', 'configstore', 'firebase-tools.json');
  try { const tok = JSON.parse(await fs.readFile(p, 'utf8'))?.tokens?.access_token; if (tok) return tok; } catch {}
  fail('no access token: set FIREBASE_ACCESS_TOKEN or run `firebase login` (CLI tokens expire after ~1h; run any firebase command to refresh)');
}
const h = {Authorization: 'Bearer ' + (await getToken()), 'Content-Type': 'application/json'};
const base = 'https://firestore.googleapis.com/v1/projects/' + project + '/databases/(default)/documents';

const enc = (v) => v === null ? {nullValue: null}
  : typeof v === 'string' ? {stringValue: v}
  : typeof v === 'boolean' ? {booleanValue: v}
  : typeof v === 'number' ? (Number.isInteger(v) ? {integerValue: String(v)} : {doubleValue: v})
  : Array.isArray(v) ? {arrayValue: {values: v.map(enc)}}
  : {mapValue: {fields: Object.fromEntries(Object.entries(v).map(([k, x]) => [k, enc(x)]))}};

async function docExists(p) {
  const r = await fetch(base + '/' + p, {headers: h});
  if (r.ok) return true;
  if (r.status === 404) return false;
  throw Error('GET ' + p + ' failed (' + r.status + '): ' + await r.text());
}
// Create-only write: fails if the document already exists.
async function create(p, obj) {
  const r = await fetch(base + '/' + p + '?currentDocument.exists=false', {method: 'PATCH', headers: h, body: JSON.stringify({fields: enc(obj).mapValue.fields})});
  if (!r.ok) throw Error('Document creation failed (' + r.status + '). Check project permissions; invitation identifiers are not logged.');
}

if (await docExists(PREFIX + '/configHash')) fail('campaign already exists (' + PREFIX + '/configHash); do not overwrite');
const haveAuthDoc = await docExists('user-management/authentication');
const haveAdminDoc = adminUid ? await docExists('user-management/adminUsers') : false;

for (const [name, data] of [[PREFIX + '/configs/' + boot.configHash + '_config', boot.config], [PREFIX + '/_sequenceArray', boot.sequenceArray]]) {
  const r = await fetch('https://storage.googleapis.com/upload/storage/v1/b/' + encodeURIComponent(bucket) + '/o?uploadType=media&ifGenerationMatch=0&name=' + encodeURIComponent(name), {method: 'POST', headers: h, body: JSON.stringify(data)});
  if (!r.ok) throw Error('upload ' + name + ' failed (' + r.status + '): ' + await r.text());
}
await create(PREFIX + '/configHash', {configHash: boot.configHash});
await create(PREFIX + '/modes', {dataCollectionEnabled: true, developmentModeEnabled: false, dataSharingEnabled: false, stage: {currentStage: {stageName: 'PRELIMINARY', color: '#3b5bdb'}, allStages: [{stageName: 'PRELIMINARY', color: '#3b5bdb'}]}});

if (haveAuthDoc) console.log('user-management/authentication exists; left unchanged.');
else await create('user-management/authentication', {isEnabled: true});
if (adminUid) {
  if (haveAdminDoc) console.log('user-management/adminUsers exists; left unchanged.');
  else await create('user-management/adminUsers', {adminUsersList: [{email: adminEmail, uid: adminUid}]});
}

await fs.mkdir(PRIVATE_DIR, {recursive: true, mode: 0o700});
await fs.chmod(PRIVATE_DIR, 0o700);
const links = [];
for (let rater = 1; rater <= N_BATCHES; rater++) {
  const token = randomBytes(24).toString('hex');
  const label = 'Participant ' + rater;
  await create('preliminary-invites/' + token, {studyId: STUDY, conditions: ['batch' + rater], ownerUid: null, allowedUids: [], reviewOnly: false, testOnly: false, label});
  links.push({label, rater, testOnly: false, token, url: baseUrl + '/' + STUDY + '?invite=' + token});
  await fs.writeFile(OUT_FILE, JSON.stringify(links, null, 2), {mode: 0o600});
  await fs.chmod(OUT_FILE, 0o600);
}
console.log('Created campaign ' + PREFIX + ' and ' + links.length + ' participant invitations. Links written to private/invitations.json (not printed).');
