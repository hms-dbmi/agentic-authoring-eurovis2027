import puppeteer from "puppeteer";
import { freshData } from "./fresh-data.js";
import { goslingScript } from "./vendor.js";
import * as fs from "node:fs/promises";
import os from "node:os";
import path from "path";

/**
 * @param {string} spec
 * @returns {string}
 */
function html(spec, {
	ignoreValidation = false,
} = {}) {
	return `
<head>
${goslingScript()}
</head>
<div id="vis"></div>
<script type="module">
	const gosling = globalThis.gosling;
	// Collector for per-track render output. Declared BEFORE embed so nothing
	// that fires during mount is lost, and appended to by the subscriptions
	// below. The absence of a rawData event for a track is itself the signal
	// that the track drew nothing, so this is read once the render has settled
	// than waited on.
	// t0 before embed, so arrival times are measured from the start of loading
	// and not from whenever the subscription happened to attach.
	// GOSLING OWN VALIDATOR, not ours. embed() is permissive and will draw a
	// spec the library itself calls invalid: id 460 renders here while
	// validateGoslingSpec reports that tracks[0] should NOT have the additional
	// property "alignment". Our hand-written G1 subset passed it too, so without
	// this the gate is weaker than the editor a user would check the spec in.
	// (No backticks in this comment - it sits inside a template literal.)
	try {
		globalThis.__validation = gosling.validateGoslingSpec(
			JSON.parse(\`${spec}\`));
	} catch (e) {
		globalThis.__validation = { state: "unavailable", message: String(e).slice(0, 200) };
	}
	globalThis.__t0 = performance.now();
	globalThis.__trackLog = { mounted: [], data: [], views: [], subscribed: false };
	// REFUSE TO EMBED AN INVALID SPEC. The Gosling editor renders nothing on a
	// warn - the canvas keeps the previous spec's output - so a render obtained
	// from a permissive embed() is evidence no user could get. Skipping makes
	// "failing G1 implies failing G2" true at the measurement layer instead of
	// being asserted afterwards in gates.py.
	globalThis.__renderSkipped = false;
	const __ok = !globalThis.__validation
		|| globalThis.__validation.state === "success"
		|| ${ignoreValidation ? "true" : "false"};
	if (!__ok) {
		globalThis.__renderSkipped = true;
	} else {
	let api = await gosling.embed(document.getElementById("vis"), JSON.parse(\`${spec}\`))
	globalThis.api = api;
	try {
		api.subscribe("onNewTrack", (msg, d) => {
			globalThis.__trackLog.mounted.push(d && d.id);
		});
		api.subscribe("onNewView", (msg, d) => {
			globalThis.__trackLog.views.push(d && d.id);
		});
		// rawData carries the columnar data Gosling used to draw the track, so
		// rows === 0 is an empty track attributed to a track id — no inference
		// from pixels.
		api.subscribe("rawData", (msg, d) => {
			globalThis.__trackLog.data.push({
				id: d && d.id,
				rows: (d && d.data && d.data.length) || 0,
				// WHEN it arrived. A fixed settle window cannot tell a slow track
				// from an absent one, which made the verdict depend on network
				// luck: across two identical passes, 4 of 20 artifacts gave
				// different event counts and 2 flipped the gate. Recording arrival
				// times instead lets the CUTOFF be applied downstream, so it can be
				// chosen from the observed distribution and changed without
				// re-rendering anything.
				t_ms: Math.round(performance.now() - globalThis.__t0),
			});
		});
		globalThis.__trackLog.subscribed = true;
	} catch (e) {
		globalThis.__trackLog.error = String(e);
	}
	globalThis.__subscribed = true;  // releases data held by fresh-data.js
	}
</script>
</html>`
}

/**
 * @param {string} spec
 * @param {import("puppeteer").ScreenshotOptions} opts
 * @returns {Promise<Buffer>}
 */
// One browser for the whole batch, and one Chromium profile across processes
// (screenshot.py starts a new node per screenshot): the profile's HTTP cache
// keeps hosted data from being re-fetched every round. Safe to share: the
// screenshot lock lets one Puppeteer process at a time use it.
const _USER_DATA_DIR = path.join(os.tmpdir(), "gosling-screenshot-profile");

let _browser = null;

async function getBrowser() {
	if (_browser && _browser.connected) return _browser;
	// A disconnected Chrome can still be running: kill it, or it holds the
	// shared profile and keeps node alive after the batch ends.
	if (_browser) { try { _browser.process()?.kill("SIGKILL"); } catch {} }
	try {
		_browser = await launch(_USER_DATA_DIR);
	} catch (e) {
		// A Chrome that outlived its node process (killed parent, timeout) keeps
		// the shared profile locked, and every later render failed on it until
		// someone killed it by hand. Render on a throwaway profile instead: a
		// cold cache costs seconds, a locked one cost the whole render.
		if (!String(e).includes("already running")) throw e;
		console.error(`shared profile locked, using a fresh one: ${e}`);
		_browser = await launch(await fs.mkdtemp(path.join(os.tmpdir(), "gosling-screenshot-")));
	}
	return _browser;
}

function launch(userDataDir) {
	return puppeteer.launch({
		headless: true,
		userDataDir,
		args: [
			// Gosling draws through PIXI/WebGL, so a context is required, not
			// optional. `--use-gl=swiftshader` was accepted by the Chromium
			// bundled with puppeteer 13.7 but is ignored by current Chrome, which
			// then reports "This browser does not support WebGL" and renders an
			// empty canvas. The ANGLE form is the current spelling for software
			// rendering, which is what makes output consistent across machines.
			"--use-gl=angle",
			"--use-angle=swiftshader",
			"--enable-unsafe-swiftshader",  // else software WebGL is refused
			"--disable-web-security",  // disable CORS
			"--allow-file-access-from-files",  // allow access to local files
			"--disable-features=IsolateOrigins,site-per-process"  // improve worker communication
		],
	});
}

async function closeBrowser() {
	if (_browser) { try { await _browser.close(); } catch {} _browser = null; }
}

async function screenshot(spec, opts, onPage, onValidation) {
	let browser = await getBrowser();
	let page = await browser.newPage();
	await freshData(page, spec);
	if (onPage) onPage(page);

	// Registered BEFORE setContent, or messages emitted during load are missed.
	// These separate a spec that is wrong for its data from one whose data failed
	// to load — causes a screenshot alone cannot tell apart.
	let consoleMessages = [];
	let pageErrors = [];
	page.on("console", (m) => {
		if (m.type() === "error" || m.type() === "warning") {
			consoleMessages.push({ type: m.type(), text: m.text().slice(0, 500) });
		}
	});
	page.on("pageerror", (e) => pageErrors.push(String(e).slice(0, 500)));
	// data workers (VCF, BAM, BED, GFF) report errors to their own console, not the page's
	page.on("workercreated", (w) => {
		consoleMessages.push({ type: "worker", text: `created ${w.url().slice(0, 120)}` });
		w.on("console", (m) => {
			if (m.type() === "error" || m.type() === "warning") {
				consoleMessages.push({ type: `worker-${m.type()}`, text: m.text().slice(0, 500) });
			}
		});
	});
	page.on("workerdestroyed", (w) => consoleMessages.push({ type: "worker", text: `destroyed ${w.url().slice(0, 120)}` }));
	page.on("requestfailed", (r) => {
		consoleMessages.push({
			type: "requestfailed",
			text: `${r.url().slice(0, 200)} :: ${r.failure()?.errorText}`,
		});
	});

	// networkidle0 with no cap is a hang: a spec whose tiles never settle (a BAM
	// fetch that retries, a URL that never resolves) waits forever. Capped, and a
	// timeout here is DEMOTED to a warning rather than thrown — a spec that never
	// reaches network idle can still have mounted and drawn, and the track log
	// below is the evidence that matters.
	// RENDER_IGNORE_VALIDATION=1 draws an invalid spec anyway, which answers the
	// separate diagnostic question "would it have drawn?" without letting that
	// answer masquerade as a user-visible render.
	const IGNORE_VALIDATION = process.env.RENDER_IGNORE_VALIDATION === "1";
	const pageHtml = html(spec, { ignoreValidation: IGNORE_VALIDATION });
	try {
		// 10 s, not longer: the rawData settle below is the real wait, and tiles that
		// keep requesting (a 45 s cap here pushed a 17 s render past Evaluate's 60 s)
		await page.setContent(pageHtml, { waitUntil: "networkidle0", timeout: 10000 });
	} catch (e) {
		consoleMessages.push({ type: "requestfailed", text: `setContent: ${String(e).slice(0, 200)}` });
		await page.setContent(pageHtml, { waitUntil: "domcontentloaded", timeout: 20000 });
	}

	// COLLECT VALIDATION FIRST. validateGoslingSpec is a pure function of the
	// spec and the library — no canvas, no data, no WebGL — so it must not be
	// hostage to the render succeeding. Reading it after waitForSelector meant
	// id 37, whose component never mounts, reported "validator did not run"
	// when the verdict was sitting in the page the whole time. An unrenderable
	// spec is precisely the one whose validity you want to know.
	let validation = null;
	try {
		validation = await page.evaluate(() => globalThis.__validation || null);
	} catch (e) { /* page unusable; stays null */ }
	if (onValidation) onValidation(validation);

	let skipped = await page.evaluate(() => !!globalThis.__renderSkipped);
	if (skipped) {
		let log = buildRenderLog({ subscribed: false, mounted: [], data: [], views: [],
			tracks: null, validation }, consoleMessages, pageErrors);
		log.renders.render_skipped = true;
		log.renders.skip_reason = "spec invalid per validateGoslingSpec; the editor "
			+ "would show a stale canvas, so nothing was rendered";
		await page.close();
		return { buffer: null, render: log };
	}

	// Explicitly wait for the Gosling component to appear
	await page.waitForSelector(".gosling-component", { timeout: 10000 });

	// Wait until rawData has SETTLED rather than for a fixed delay: poll until no
	// new event has arrived for SETTLE_MS, capped at CEILING_MS. The ceiling is
	// deliberately generous — it is a measurement bound, not the pass/fail
	// cutoff. The cutoff is applied by the gate from `t_ms`, so this run records
	// the full distribution once and the threshold can be revisited offline.
	// SETTLE_MS starts only after the FIRST event, and a floor applies when none
	// has arrived. Without those two guards the loop stopped early on exactly the
	// artifacts it needed to wait for: id 2318 saw zero events, read "count
	// unchanged" as "settled", gave up at 4.0s, and reported 2 tracks missing that
	// a longer wait finds. And because stopping early also truncates what gets
	// MEASURED, the arrival-time distribution it produced was censored by its own
	// stopping rule — p100 looked like 3.5s while id 98 was still receiving
	// events after 5s.
	//
	// RENDER_FULL_WAIT=1 disables early stopping entirely: it waits the whole
	// ceiling and records everything, which is the only way to observe an
	// UNCENSORED distribution. Use it to choose the thresholds; leave it off for
	// production runs.
	// Sized from the uncensored pass, not from caution: max gap between
	// consecutive first-arrivals was 2029 ms, so 4000 is a 2x margin. The
	// previous 6000 was 3x and cost ~2s on every spec for nothing.
	// RENDER_QUIET_MS kept as the env name for compatibility with existing runs
	const SETTLE_MS = Number(process.env.RENDER_SETTLE_MS
		|| process.env.RENDER_QUIET_MS || 4000);
	// Max time to a track's last first-arrival was 3544 ms, so 10000 is a 2.8x
	// margin on "nothing more is coming". The previous 20000 was 5.6x and was the
	// single biggest cost on specs whose data never loads.
	const NO_EVENT_FLOOR_MS = Number(process.env.RENDER_FLOOR_MS || 10000);
	const CEILING_MS = Number(process.env.RENDER_CEILING_MS || 60000);
	// Indexed files (VCF, BAM, BED, GFF) can take longer than the settle window,
	// even after other tracks have loaded: wait up to this long while a track that
	// should load data has received none.
	const PENDING_MS = Number(process.env.RENDER_PENDING_MS || 30000);
	const FULL_WAIT = process.env.RENDER_FULL_WAIT === "1";
	let waitStart = Date.now();
	while (Date.now() - waitStart < CEILING_MS) {
		// Idle is measured from the last arrival's own t_ms, not from when this
		// loop first saw it: data that arrived during setContent's networkidle0
		// has already been quiet that long, and counting from first sight added
		// a full SETTLE_MS on top of it on every spec.
		let { n, idle, pending } = await page.evaluate(() => {
			const d = (globalThis.__trackLog && globalThis.__trackLog.data) || [];
			const now = Math.round(performance.now() - (globalThis.__t0 || 0));
			// tracks that should load data and have no event yet, as counted after the shot
			let pending = 0;
			try {
				const got = new Set(d.map((e) => e.id));
				for (const t of globalThis.api.getTracks()) {
					const sp = t.spec || {};
					const layers = [].concat(sp._overlay || [], sp.tracks || []);
					const marks = [sp.mark, ...layers.map((o) => o && o.mark)].filter(Boolean);
					const datas = [sp.data, ...layers.map((o) => o && o.data)].filter(Boolean);
					const pseudo = typeof sp.mark === "string" && sp.mark.startsWith("_");
					const inlineOnly = datas.length > 0 && datas.every((x) => x && (x.values !== undefined || x.type === "matrix"));
					const brushOnly = marks.length > 0 && marks.every((m) => m === "brush");
					if (!pseudo && (datas.length || marks.length) && !inlineOnly && !brushOnly && !got.has(t.id)) pending++;
				}
			} catch (e) { /* no track list: settle as before */ }
			return { n: d.length, idle: d.length ? now - d[d.length - 1].t_ms : 0, pending };
		});
		if (!FULL_WAIT) {
			const elapsed = Date.now() - waitStart;
			// nothing yet: a floor must pass before "nothing is coming" is claimed
			const quiet = n === 0 ? elapsed >= NO_EVENT_FLOOR_MS : idle >= SETTLE_MS;
			if (quiet && (pending === 0 || elapsed >= PENDING_MS)) break;
		}
		await new Promise(r => setTimeout(r, 500));
	}
	let waitedMs = Date.now() - waitStart;
	let hitCeiling = waitedMs >= CEILING_MS - 600;

	// Capture screenshot. Stamped on the SAME clock as the rawData arrivals, so
	// the margin between the last data arriving and the shutter is a recorded
	// number rather than an assumption. A screenshot taken mid-fetch is the
	// worst kind of evidence: it looks like an empty chart.
	let shotAtMs = await page.evaluate(
		() => Math.round(performance.now() - (globalThis.__t0 || 0)));
	let component = await page.waitForSelector(".gosling-component", { timeout: 10000 });
	let buffer = await component.screenshot(opts);

	// Read the collector after the same settle window the screenshot used. A track
	// that never emitted rawData is reported as such rather than as zero rows:
	// "no event" and "an event carrying nothing" are different observations, and
	// only the second is definitely an empty track.
	// TRACK IDENTITY, from the API rather than inferred from the spec. This
	// replaces comparing the event count against a count derived from the spec,
	// which agreed with reality on only 9 of 20 artifacts and on id 103 was
	// EXCEEDED (12 events, 7 spec tracks). The reason is visible here: Gosling
	// creates tracks the spec never declares — `mark: "_header"` for the
	// title/subtitle — and collapses overlay layers into one track carrying an
	// `_overlay` array. With ids in hand, "which mounted track never received
	// data" needs no arithmetic at all.
	let tracks = await page.evaluate(() => {
		try {
			const api = globalThis.api;
			if (!api || typeof api.getTracks !== "function") return null;
			// the x range each HiGlass view shows now, in genome offsets, keyed by the Gosling
			// track id (the view's uid). Asked of HiGlass at shot time, not taken from Gosling's
			// "location" event, which fires during embed (before a subscription) when the
			// data is cached.
			const drawnX = {};
			try {
				const hg = api._hgApi && api._hgApi.api;
				for (const v of (hg && hg.getViewConfig().views) || []) {
					const loc = hg.getLocation(v.uid);
					// a Gosling track is one HiGlass view, under its own id
					const ids = [v.uid, ...Object.values(v.tracks || {}).flat()
						.flatMap((t) => [t.uid, ...((t.contents || []).map((c) => c.uid))])];
					for (const id of ids) if (id && loc && loc.xDomain) drawnX[id] = loc.xDomain;
				}
			} catch (e) { /* no HiGlass handle: ranges stay unreported */ }
			return api.getTracks().map((t) => {
				const sp = t.spec || {};
				// Overlay tracks appear two ways: `_overlay` (Gosling's processed form)
				// and a `tracks` array (`alignment: overlay` as authored). Reading only
				// the first left tracks with NO extractable mark that had nonetheless
				// received data, and excluding those left id 1367 with zero tracks
				// checked — a gate passing on nothing at all.
				const layers = [].concat(sp._overlay || [], sp.tracks || []);
				const marks = [sp.mark, ...layers.map((o) => o && o.mark)].filter(Boolean);
				const datas = [sp.data, ...layers.map((o) => o && o.data)].filter(Boolean);
				return {
					id: t.id,
					marks,
					hasData: datas.length > 0,
					// A track whose data is written inline NEVER emits rawData: verified
					// on id 848, whose two `rule` tracks both carry 3 inline rows and
					// produced no event. Counting them as expected would fail every spec
					// carrying a highlight-region annotation.
					// Matrix tracks draw but emit no rawData either (HFFc6 Micro-C and Hi-C,
					// gray_heatmap), so they cannot be counted as expected.
					inlineOnly: datas.length > 0
						&& datas.every((d) => d && (d.values !== undefined || d.type === "matrix")),
					// `_header` and friends are Gosling's own furniture, not tracks the
					// spec asked for, and they load nothing
					pseudo: typeof sp.mark === "string" && sp.mark.startsWith("_"),
					// rendered geometry {x, y, width, height}: declared widths can
					// agree while the drawn ones do not (id 36: two views at 900,
					// the overlaid top one drawn at ~600)
					shape: t.shape || null,
					// the range its view declares (inherited by Gosling), to set against the drawn one
					x_domain: sp.xDomain || null,
					assembly: sp.assembly || null,
					title: sp.title || null,
					drawn_x_domain: drawnX[t.id] || null,
				};
			});
		} catch (e) { return null; }
	});
	let trackLog = await page.evaluate(() => globalThis.__trackLog || null);
	if (trackLog) {
		trackLog.validation = validation;
		trackLog.tracks = tracks;
		trackLog.waited_ms = waitedMs;
		trackLog.shot_at_ms = shotAtMs;
		trackLog.hit_ceiling = hitCeiling;
		trackLog.settle_ms = SETTLE_MS;
		trackLog.full_wait = FULL_WAIT;
		trackLog.ceiling_ms = CEILING_MS;
		trackLog.pending_ms = PENDING_MS;
	}
	await page.close();
	return { buffer, render: buildRenderLog(trackLog, consoleMessages, pageErrors) };
}

/**
 * The library's verdict on a spec, with no render attempted.
 *
 * Separate from the render path on purpose: validity is a property of the spec
 * and the library alone, so it stays available for specs that cannot draw.
 */
async function validateOnly(spec) {
	let page = null;
	try {
		const browser = await getBrowser();
		page = await browser.newPage();
		await page.setContent(html(spec), { waitUntil: "domcontentloaded", timeout: 30000 });
		for (let i = 0; i < 40; i++) {
			const v = await page.evaluate(() => globalThis.__validation || null);
			if (v) return v;
			await new Promise(r => setTimeout(r, 500));
		}
		return { state: "unavailable", message: "module did not evaluate in time" };
	} catch (e) {
		return { state: "unavailable", message: String(e).slice(0, 200) };
	} finally {
		if (page && !page.isClosed()) { try { await page.close(); } catch {} }
	}
}

/** Hard per-spec cap, so one pathological spec cannot block a whole batch. */
const SPEC_TIMEOUT_MS = 120000;

async function screenshotCapped(spec, opts, onValidation) {
	let page = null;
	const capture = (p) => { page = p; };
	let timer;
	const timeout = new Promise((_, rej) => {
		timer = setTimeout(() => rej(new Error(`spec timed out after ${SPEC_TIMEOUT_MS}ms`)),
			SPEC_TIMEOUT_MS);
	});
	try {
		return await Promise.race([screenshot(spec, opts, capture, onValidation), timeout]);
	} finally {
		clearTimeout(timer);
		// close the PAGE, not the shared browser: a timed-out spec must not take
		// the rest of the batch down with it
		if (page && !page.isClosed()) { try { await page.close(); } catch {} }
	}
}

/**
 * Render with retries, unioning the evidence across attempts.
 *
 * WHY. Load success is intermittent: over four passes, 6 of 21 artifacts gave
 * different event counts and the gate verdict flipped on 3. Waiting is NOT the
 * remedy — a 45s observation returned the same low counts as a 5s one (id 2318:
 * 0 events in 45s, 2 in an earlier short pass), so the fetches fail rather than
 * lag.
 *
 * The claim "this track never renders" therefore requires that it failed EVERY
 * attempt. Union is the right combiner because the evidence is one-sided: a
 * track that delivered data once has proved it can, while a track that
 * delivered nothing has proved nothing. So retries can only ever REMOVE
 * failures, never add them — the gate cannot be made harsher by luck.
 *
 * Adaptive, because retrying everything would triple the cost of a corpus run
 * for no benefit: only artifacts still showing a missing track are re-attempted.
 */
const RENDER_ATTEMPTS = Number(process.env.RENDER_ATTEMPTS || 3);

function mergeRenders(a, b) {
	if (!a) return b;
	const A = a.renders, B = b.renders;
	const ta = A.tracks_by_index || [], tb = B.tracks_by_index || [];
	// keep the longer list: a truncated attempt must not shrink what is expected
	const n = Math.max(ta.length, tb.length);
	const merged = [];
	for (let i = 0; i < n; i++) {
		const x = ta[i], y = tb[i];
		const base = (x && x.marks && x.marks.length) ? x : (y || x);
		if (!base) continue;
		merged.push({
			marks: base.marks,
			pseudo: base.pseudo,
			shape: base.shape ?? null,
			// whether a track is expected to load is a property of the SPEC, so
			// either attempt seeing it counts
			expected: !!((x && x.expected) || (y && y.expected)),
			// one-sided evidence: delivering data once PROVES the track can, while
			// delivering nothing proves nothing. So OR, and retries can only ever
			// remove failures — the gate cannot be made harsher by bad luck.
			got_data: !!((x && x.got_data) || (y && y.got_data)),
			rows: Math.max(x && x.rows || 0, y && y.rows || 0) || null,
			first_ms: Math.min(
				(x && x.first_ms) ?? Infinity, (y && y.first_ms) ?? Infinity),
			x_domain: base.x_domain ?? null,
			assembly: base.assembly ?? null,
			title: base.title ?? null,
			drawn_x_domain: (y && y.drawn_x_domain) ?? (x && x.drawn_x_domain) ?? null,
		});
	}
	for (const t of merged) {
		if (!isFinite(t.first_ms)) t.first_ms = null;
	}
	const expectedTracks = merged.filter((t) => t.expected);
	const missing = expectedTracks.filter((t) => !t.got_data);
	const anyEnumerated = A.n_tracks_expected !== null || B.n_tracks_expected !== null;
	return {
		renders: {
			...A,
			tracks_by_index: merged,
			spec_validation: A.spec_validation || B.spec_validation,
			n_tracks_expected: anyEnumerated ? expectedTracks.length : null,
			n_without_data: anyEnumerated ? missing.length : null,
			// ids are per-render and cannot be unioned; the last attempt's are kept
			// for display only
			tracks_expected: B.tracks_expected,
			rows_by_track: B.rows_by_track,
			first_event_ms_by_track: B.first_event_ms_by_track,
			data_events_received: expectedTracks.filter((t) => t.got_data).length,
			empty_tracks: [],
			tracks_without_data_event: missing.map((t, k) => `#${k}:${t.marks.join("+")}`),
			slowest_first_ms: merged.reduce(
				(m, t) => Math.max(m, t.first_ms || 0), 0),
			attempts: (A.attempts || 1) + 1,
			hit_ceiling: A.hit_ceiling && B.hit_ceiling,
		},
		render_errors: {
			console: a.render_errors?.console || [],
			page_errors: a.render_errors?.page_errors || [],
			// an error on ONE attempt is not an error of the artifact
			any: !!(a.render_errors?.any && b.render_errors?.any),
		},
	};
}

async function screenshotRetrying(spec, opts) {
	let render = null, buffer = null;
	let validation = null;
	const keepValidation = (v) => { if (v && !validation) validation = v; };
	for (let attempt = 1; attempt <= RENDER_ATTEMPTS; attempt++) {
		const out = await screenshotCapped(spec, opts, keepValidation);
		// keep the LAST screenshot written; opts.path means the file is already
		// overwritten each attempt, and the last one corresponds to the most
		// complete render
		buffer = out.buffer;
		render = render ? mergeRenders(render, out.render) : out.render;
		if (!render.renders.attempts) render.renders.attempts = 1;
		const nMissing = render.renders.n_without_data;
		// nothing outstanding, or nothing to check: stop paying for attempts
		if (nMissing === null || nMissing === 0) break;
		const missing = { length: nMissing };
		if (attempt < RENDER_ATTEMPTS) {
			console.log(`  retry ${attempt + 1}/${RENDER_ATTEMPTS}: `
				+ `${missing.length} track(s) still without data`);
		}
	}
	if (render && render.renders && !render.renders.spec_validation) {
		render.renders.spec_validation = validation;
	}
	return { buffer, render, validation };
}

/**
 * Shape the collected page state into judge_inputs.render_observed.
 * @returns {{renders: object, render_errors: object}}
 */
function buildRenderLog(trackLog, consoleMessages, pageErrors) {
	let mounted = (trackLog && trackLog.mounted || []).filter(Boolean);
	let data = (trackLog && trackLog.data || []);
	let byId = new Map();
	let firstAt = new Map();
	for (const d of data) {
		if (!d || !d.id) continue;
		// a track can emit more than once as tiles arrive; keep the largest
		byId.set(d.id, Math.max(byId.get(d.id) || 0, d.rows || 0));
		// but the FIRST arrival is what a cutoff should be applied to
		if (!firstAt.has(d.id) || d.t_ms < firstAt.get(d.id)) {
			firstAt.set(d.id, d.t_ms);
		}
	}
	let emptyTracks = [...byId.entries()].filter(([, n]) => n === 0).map(([id]) => id);

	// Tracks the API reports that should load data, i.e. minus the ones that
	// draw none of their own:
	// Gosling's `_header` furniture, and `brush` (a linked selection rectangle
	// painted over another view's domain).
	const NO_DATA_MARKS = new Set(["brush"]);
	let apiTracks = (trackLog && trackLog.tracks) || null;
	let expected = apiTracks
		? apiTracks.filter((t) => !t.pseudo
			// keyed on hasData, not on marks: a track can have no extractable
			// mark and still load
			&& (t.hasData || t.marks.length)
			&& !t.inlineOnly
			&& !(t.marks.length && t.marks.every((m) => NO_DATA_MARKS.has(m))))
		: null;
	let noEvent = expected
		? expected.filter((t) => !byId.has(t.id)).map((t) => t.id)
		: mounted.filter((id) => !byId.has(id));
	let nExpected = expected ? expected.length : null;
	// NO all_tracks_populated VERDICT HERE. This function does not know how many
	// tracks the spec declares, so "nothing reported empty" cannot mean "all
	// populated" — a spec whose data never loads emits no rawData at all, which
	// would read as success. Verified against a fixed-pipeline spec whose
	// data.url was a catalog identifier: it rendered titles and axes with zero
	// marks and produced zero events. The gate compares `data_events_received`
	// against the spec's own track count, because only it has the spec.
	//
	// `mounted` is empirically empty: probed every plausible event name against
	// gosling.js 1.0.7 and ONLY `rawData` ever fires — onNewTrack and onNewView
	// are dead. `api.getTracks()` is the working source of track identity, so
	// `tracks_without_data_event` is derived from it and is now meaningful.
	return {
		renders: {
			subscribed: !!(trackLog && trackLog.subscribed),
			mounted_tracks: mounted,
			mounted_views: (trackLog && trackLog.views || []).filter(Boolean),
			// null when the API could not be read, which the gate must treat as
			// unknown rather than as "nothing missing"
			api_tracks: apiTracks,
			tracks_expected: expected ? expected.map((t) => t.id) : null,
			n_tracks_expected: nExpected,
			n_without_data: expected ? noEvent.length : null,
			rows_by_track: Object.fromEntries(byId),
			first_event_ms_by_track: Object.fromEntries(firstAt),
			// POSITIONAL view. Track ids are regenerated on every render
			// (`s0hxg56u` one pass, `8oeqvvdv` the next), so ids cannot join
			// attempts: unioning by id accumulated disjoint sets and reported 30+
			// events for a 14-track spec. getTracks() ORDER was verified stable
			// across independent renders, so index is the join key.
			tracks_by_index: (apiTracks || []).map((t) => ({
				marks: t.marks,
				pseudo: t.pseudo,
				shape: t.shape ?? null,
				expected: !!(expected || []).find((d) => d.id === t.id),
				got_data: byId.has(t.id),
				rows: byId.get(t.id) ?? null,
				first_ms: firstAt.has(t.id) ? firstAt.get(t.id) : null,
				x_domain: t.x_domain ?? null,
				assembly: t.assembly ?? null,
				title: t.title ?? null,
				// [start, end] in genome offsets as drawn; null when HiGlass could not be asked
				drawn_x_domain: t.drawn_x_domain ?? null,
			})),
			waited_ms: (trackLog && trackLog.waited_ms) ?? null,
			shot_at_ms: (trackLog && trackLog.shot_at_ms) ?? null,
			// negative or tiny means the shutter beat the data
			shot_margin_ms: (() => {
				const t = (trackLog && trackLog.shot_at_ms);
				const last = Math.max(0, ...[...firstAt.values()]);
				return (t == null || !firstAt.size) ? null : t - last;
			})(),
			hit_ceiling: !!(trackLog && trackLog.hit_ceiling),
			settle_ms: (trackLog && trackLog.settle_ms) ?? null,
			full_wait: (trackLog && trackLog.full_wait) ?? null,
			ceiling_ms: (trackLog && trackLog.ceiling_ms) ?? null,
			pending_ms: (trackLog && trackLog.pending_ms) ?? null,
			data_events_received: byId.size,
			empty_tracks: emptyTracks,
			tracks_without_data_event: noEvent,
			collector_error: (trackLog && trackLog.error) || null,
			spec_validation: (trackLog && trackLog.validation) || null,
		},
		render_errors: {
			console: consoleMessages.slice(0, 40),
			page_errors: pageErrors.slice(0, 20),
			// worker lifecycle lines are notes, not errors
			any: consoleMessages.some((m) => m.type !== "worker") || pageErrors.length > 0,
		},
	};
}

async function processFiles(inputDir, outputDir, fileType) {
	try {
		// Create output directory if it doesn't exist
		await fs.mkdir(outputDir, { recursive: true });

		// Read all files from input directory
		const files = await fs.readdir(inputDir);

		// Process each JSON file
		for (const file of files) {
			if (path.extname(file).toLowerCase() === '.json') {
				const inputPath = path.join(inputDir, file);
				const outputPath = path.join(outputDir, `${path.parse(file).name}.${fileType}`);

				// declared OUTSIDE the try so the failure path can still validate it
				let spec = null;
				try {
					spec = await fs.readFile(inputPath, "utf8");
					// to use escape characters as pure text (e.g., separator: '\t') in `.setContent()`
					spec = spec.replaceAll('\\', '\\\\');
					const { render } = await screenshotRetrying(spec, { path: outputPath });
					// metadata file carrying judge_inputs.render_observed
					const renderPath = path.join(
						outputDir, `${path.parse(file).name}.render.json`);
					await fs.writeFile(renderPath, JSON.stringify(render, null, 1));
					console.log(`Generated ${outputPath}`);
					console.log(`Generated ${renderPath}`);
				} catch (err) {
					// A failed render is EVIDENCE, not a gap to skip over: write a
					// metadata file saying so, or the judge falls back to "unknown" and the
					// gate passes on absent evidence — the exact bug this replaces.
					const renderPath = path.join(
						outputDir, `${path.parse(file).name}.render.json`);
					await fs.writeFile(renderPath, JSON.stringify({
						renders: {
							subscribed: false, mounted_tracks: [], mounted_views: [],
							rows_by_track: {}, data_events_received: 0,
							empty_tracks: [], tracks_without_data_event: [],
							collector_error: String(err).slice(0, 300),
							// a render failure does not make the spec unvalidatable
							spec_validation: spec ? await validateOnly(spec) : null,
						},
						render_errors: {
							console: [], page_errors: [String(err).slice(0, 300)], any: true,
						},
						render_failed: true,
					}, null, 1));
					console.error(`FAILED ${file}: ${String(err).slice(0, 160)}`);
				}
			}
		}
	} catch (err) {
		console.error("Error:", err);
		process.exit(1);
	}
}

// Command line argument parsing
const args = process.argv.slice(2);

if (args.length < 2) {
	console.error(
		"Usage: node gosling-screenshot.js <input-directory> <output-directory> [file-type]"
	);
	console.error("file-type options: png, jpeg, webp (default: png)");
	process.exit(1);
}

const inputDir = args[0];
const outputDir = args[1];
const fileType = args[2]?.toLowerCase() || 'png';

// Validate file type
const validFileTypes = ['png', 'jpeg', 'webp'];
if (!validFileTypes.includes(fileType)) {
	console.error(`Invalid file type. Supported types are: ${validFileTypes.join(', ')}`);
	process.exit(1);
}

// Process the files
processFiles(inputDir, outputDir, fileType)
	.then(async () => { await closeBrowser(); console.log('Processing complete!'); })
	.catch(async err => {
		await closeBrowser();
		console.error('Error:', err);
		process.exit(1);
	});
