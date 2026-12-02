import puppeteer from "puppeteer";
import { freshData } from "./fresh-data.js";
import { goslingScript } from "./vendor.js";
import * as fs from "node:fs/promises";

/**
 * Drives a live Gosling render and checks whether an interactive affordance
 * actually does what its declaration claims. Two checks so far:
 *
 *   brush       does panning the detail view move the brush indicator on the
 *               overview? (see runBrush's docstring)
 *   disclosure  does the rendered region actually change across a
 *               `visibility` condition's zoomLevel threshold? (see
 *               runDisclosure's docstring)
 *
 * `interaction_and_coordination` in rubrics_v2.yaml scores both from the
 * DECLARED spec alone, because "whether an interaction works when exercised
 * is not assessable from the artifacts" a screenshot produces. This is the
 * "new infrastructure... out of scope until it exists" the rubric names.
 *
 * Not wired into the corpus render pipeline — these are hand-verification
 * tools, run one spec at a time. Batch once checked against enough real
 * cases to trust.
 */

function html(spec) {
	return `
<head>
${goslingScript()}
</head>
<div id="vis"></div>
<script type="module">
	const gosling = globalThis.gosling;
	// Subscribed BEFORE embed, so the very first 'location' event per track
	// (its initial domain) is captured as the baseline any later interaction
	// is compared against, not just events that happen to fire after.
	// (No backticks in this comment - it sits inside a template literal.)
	globalThis.__log = { location: [], rows: {} };
	let api = await gosling.embed(document.getElementById("vis"), JSON.parse(\`${spec}\`));
	globalThis.api = api;
	api.subscribe("location", (msg, d) => {
		globalThis.__log.location.push({ id: d && d.id, genomicRange: d && d.genomicRange,
			t_ms: Math.round(performance.now()) });
	});
	api.subscribe("rawData", (msg, d) => {
		const n = (d && d.data || []).length;
		globalThis.__log.rows[d.id] = Math.max(globalThis.__log.rows[d.id] || 0, n);
	});
	globalThis.__subscribed = true;  // releases data held by fresh-data.js
</script>
</html>`;
}

async function launchPage(specText, browser = null) {
	browser ??= await puppeteer.launch({
		headless: true,
		args: [
			"--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader",
			"--disable-web-security",
		],
	});
	const page = await browser.newPage();
	await freshData(page, specText);
	await page.setViewport({ width: 1200, height: 1000 });
	// network idle capped at 10 s and not fatal: tiles that keep requesting made
	// this throw after 45 s; the settle below waits for the render itself
	try {
		await page.setContent(html(specText.replaceAll("\\", "\\\\")),
			{ waitUntil: "networkidle0", timeout: 10000 });
	} catch (e) {
		if (!String(e).includes("Timeout")) throw e;
	}
	await page.waitForSelector(".gosling-component", { timeout: 10000 });
	// Let the initial render settle so the baseline data and `location`
	// events have arrived before anything is driven.
	await new Promise((r) => setTimeout(r, 2500));
	return { browser, page };
}

async function canvasOrigin(page) {
	return page.evaluate(() => {
		const r = document.querySelector(".gosling-component canvas").getBoundingClientRect();
		return { left: r.left, top: r.top };
	});
}

// ── brush ──────────────────────────────────────────────────────────────────
//
// A brush shows the range of the track(s) carrying its linkingId; only those
// are draggable. So: drag each brush's linked track and check that the brush
// moved. A real mouse drag, since api.zoomTo does not move circular brushes.
// Brushes are SVG: `rect.selection` on linear tracks, `path.brush` on circular.

const brushShapes = (page) => page.evaluate(() => [...document.querySelectorAll(
	".gosling-component svg rect.selection, .gosling-component svg path.brush")]
	.map((el) => el.getAttribute("d") ?? `${el.getAttribute("x")},${el.getAttribute("width")}`));

const lastRange = (page, id) => page.evaluate((id) => JSON.stringify(
	globalThis.__log.location.filter((e) => e.id === id).at(-1)?.genomicRange ?? null), id);

// The other direction, for brushes whose linked views are all static: drag the
// brushes themselves and check that each pair's linked view changes region.
// Brushes cannot be told apart in the SVG, so one pass drags each brush shape
// once, largest first (bodies before edge pieces), and checks every pair after
// each drag, stopping once every pair has been seen to work.
const brushPoints = (page) => page.evaluate(() => [...document.querySelectorAll(
	".gosling-component svg rect.selection, .gosling-component svg path.brush")].map((el) => {
	const r = el.getBoundingClientRect();
	if (el.tagName === "rect") return { x: r.left + r.width / 2, y: r.top + r.height / 2, area: r.width * r.height };
	// a circular brush is an arc: grab it on the path, not at its bounding box centre
	const pt = el.getPointAtLength(el.getTotalLength() / 4).matrixTransform(el.getScreenCTM());
	return { x: pt.x, y: pt.y, area: r.width * r.height };
}).sort((a, b) => b.area - a.area));

async function dragStaticBrushes(page, pairs) {
	const ranges = (p) => Promise.all(p.detail.map((d) => lastRange(page, d.id)));
	const done = new Map();          // linking_id -> verdict
	let grabbed = false;
	for (const pt of await brushPoints(page)) {
		if (done.size === pairs.length) break;
		const before = await brushShapes(page);
		const r0 = new Map(await Promise.all(pairs.map(async (p) => [p.linking_id, await ranges(p)])));
		const o0 = new Map(await Promise.all(pairs.map(async (p) => [p.linking_id, await lastRange(page, p.overview_track_id)])));
		await page.mouse.move(pt.x, pt.y);
		await page.mouse.down();
		await page.mouse.move(pt.x + 30, pt.y + 8, { steps: 3 });   // each step redraws the view
		await page.mouse.up();
		await new Promise((r) => setTimeout(r, 1500));
		grabbed ||= (await brushShapes(page)).some((s, i) => s !== before[i]);
		for (const p of pairs) {
			if (done.has(p.linking_id)) continue;
			if ((await ranges(p)).some((r, i) => r !== r0.get(p.linking_id)[i])) {
				done.set(p.linking_id, (await lastRange(page, p.overview_track_id)) !== o0.get(p.linking_id)
					? "BROKEN: the brush's own track moved with the linked track"
					: "brush works: dragging the brush moved the static linked view");
			}
		}
	}
	return pairs.map((p) => ({ linking_id: p.linking_id, overview_track_id: p.overview_track_id, dragged: "brush",
		verdict: done.get(p.linking_id) ?? (grabbed ? "BROKEN: the brush moved but its static linked view did not follow"
			: "could not verify: the linked track is static and the brush could not be dragged") }));
}

async function runBrush(specText, { verbose = false } = {}) {
	const { browser, page } = await launchPage(specText);
	try {
		// one entry per brush linkingId, paired from the resolved specs (Gosling
		// has already copied view-level linkingIds onto each track's x)
		const pairs = await page.evaluate(() => {
			const tracks = globalThis.api.getTracks().filter((t) => !String(t.spec?.mark ?? "").startsWith("_"));
			const link = (sp) => sp?.x?.linkingId;
			// a track's id: its own x, or an overlaid (non-brush) child's
			const carries = (t, k) => link(t.spec) === k
				|| (t.spec._overlay || []).some((o) => o.mark !== "brush" && link(o) === k);
			const out = new Map();
			for (const t of tracks) {
				for (const o of [t.spec, ...(t.spec._overlay || [])]) {
					if (o?.mark !== "brush" || !link(o) || out.has(link(o))) continue;
					const k = link(o);
					out.set(k, { linking_id: k, overview_track_id: t.id,
						// the overview's own scale carrying the id moves with the brush
						self_linked: carries(t, k),
						detail: tracks.filter((d) => d.id !== t.id && d.spec.mark !== "brush" && carries(d, k))
							.map((d) => ({ id: d.id, shape: d.shape, static: d.spec.static === true })) });
				}
			}
			return [...out.values()];
		});
		if (!pairs.length) return { error: "spec has no brush with a linkingId" };

		// grow the window to the whole visualization, so no track is off-screen
		const size = await page.evaluate(() => {
			const r = document.querySelector(".gosling-component").getBoundingClientRect();
			return { width: Math.ceil(r.right) + 20, height: Math.ceil(r.bottom) + 20 };
		});
		await page.setViewport({ width: Math.max(1200, size.width), height: Math.max(1000, size.height) });
		await new Promise((r) => setTimeout(r, 500));
		const box = await canvasOrigin(page);
		const brushes = [];
		const drag = async (d) => {
			const y = box.top + d.shape.y + d.shape.height / 2;
			await page.mouse.move(box.left + d.shape.x + d.shape.width * 0.6, y);
			await page.mouse.down();
			await page.mouse.move(box.left + d.shape.x + d.shape.width * 0.3, y, { steps: 12 });
			await page.mouse.up();
			await new Promise((r) => setTimeout(r, 1500));
		};
		const staticPairs = [];
		for (const p of pairs) {
			const movable = p.detail.filter((d) => !d.static);
			if (!p.detail.length) {
				brushes.push({ linking_id: p.linking_id, verdict: "BROKEN: no other track carries its linkingId" });
				continue;
			}
			if (!movable.length) {
				// a static linked view cannot be dragged; the brush is how it moves
				staticPairs.push(p);
				continue;
			}
			let r = null;
			// up to three linked tracks: the first one a drag pans decides
			for (const d of movable.slice(0, 3)) {
				const before = await brushShapes(page);
				const r0 = await lastRange(page, d.id);
				const o0 = await lastRange(page, p.overview_track_id);
				await drag(d);
				const panned = (await lastRange(page, d.id)) !== r0;
				// a working brush moves over a still overview; if the overview moved
				// too, the brush only changed because everything moved together
				const overviewMoved = (await lastRange(page, p.overview_track_id)) !== o0;
				const moved = (await brushShapes(page)).some((s, i) => s !== before[i]);
				r = { linking_id: p.linking_id, overview_track_id: p.overview_track_id,
					detail_track_id: d.id, self_linked: p.self_linked, panned, overview_moved: overviewMoved,
					brush_moved: moved,
					verdict: !panned ? "could not verify: dragging the linked track did not pan it"
						: overviewMoved ? "BROKEN: the brush's own track moved with the linked track"
							: moved ? "brush works: panning the linked track moved the brush"
								: "BROKEN: the linked track panned but the brush did not move" };
				if (panned) break;
			}
			brushes.push(r);
		}
		if (staticPairs.length) brushes.push(...await dragStaticBrushes(page, staticPairs));
		const worst = brushes.find((b) => b.verdict.startsWith("BROKEN"))
			?? brushes.find((b) => b.verdict.startsWith("could not verify"));
		return {
			verdict: worst ? `${worst.verdict} (${worst.linking_id})`
				: `brush works: ${brushes.length === 1 ? "the brush follows" : `all ${brushes.length} brushes follow`} the linked track`,
			brushes,
			...(verbose ? { pairs } : {}),
		};
	} finally {
		await page.close();
		await browser.close();
	}
}

// ── disclosure ────────────────────────────────────────────────────────────
//
// MECHANISM: `visibility: [{measure: 'zoomLevel', operation, threshold}]` on
// a layer gates it by `zoomLevel`, which gosling-track.ts computes as the bp
// span the track's full pixel width currently shows (`_xScale.invert(width)
// - _xScale.invert(0)`) — i.e. the domain width, not a discrete "zoom level"
// integer. There is no public event for a layer's visibility toggling, so
// this drives the actual bp width across the threshold with `zoomTo` and
// diffs screenshots of the track's region — the same kind of evidence a
// human rater would look at, since visibility only ever changes what gets
// drawn.

/** Every zoomLevel-measured `visibility` condition on a compiled api track,
 * checked against the COMPILED `.spec` (root + `_overlay`/`tracks` layers)
 * rather than the raw JSON — this sidesteps every way Gosling's overlay
 * grammar can nest a track (root-is-a-track-with-overlay-children, or an
 * array of sibling tracks each possibly overlaid): by the time it reaches
 * api.getTracks(), all of those compile to the same per-track `.spec` shape
 * gosling-screenshot.js already relies on. */
function zoomLevelConditions(sp) {
	const layers = [sp, ...(sp._overlay || []), ...(sp.tracks || [])];
	const out = [];
	for (const l of layers) {
		if (!l || !Array.isArray(l.visibility)) continue;
		for (const v of l.visibility) {
			if (v && v.measure === "zoomLevel" && typeof v.threshold === "number") {
				out.push({ mark: l.mark, operation: v.operation, threshold: v.threshold, target: v.target });
			}
		}
	}
	return out;
}

/** Mean absolute per-channel pixel difference between two same-size PNGs,
 * normalized to [0, 1]. Decoding happens IN the page via Canvas2D — no image
 * library needed. A byte-level diff of the PNG buffers was tried first and
 * discarded: two screenshots of the SAME unchanging content, seconds apart,
 * differ in ~99% of their compressed bytes (WebGL sub-pixel jitter cascades
 * through PNG's filtering), which is statistically indistinguishable from a
 * genuine colour swap. Confirmed on a same-colour-both-sides negative
 * control that should read as broken and instead read as "works", at the
 * same ~0.99 ratio as the real, working case. A real pixel diff does not
 * have this problem: unrelated single-pixel jitter stays near 0, a flat
 * colour swap across the whole region reads near 1. */
async function pixelDiffRatio(page, base64A, base64B) {
	return page.evaluate(async (b64a, b64b) => {
		const load = (b64) => new Promise((resolve, reject) => {
			const img = new Image();
			img.onload = () => resolve(img);
			img.onerror = reject;
			img.src = "data:image/png;base64," + b64;
		});
		const [imgA, imgB] = await Promise.all([load(b64a), load(b64b)]);
		const w = Math.min(imgA.width, imgB.width), h = Math.min(imgA.height, imgB.height);
		const canvas = document.createElement("canvas");
		canvas.width = w; canvas.height = h;
		const ctx = canvas.getContext("2d");
		ctx.drawImage(imgA, 0, 0);
		const a = ctx.getImageData(0, 0, w, h).data;
		ctx.clearRect(0, 0, w, h);
		ctx.drawImage(imgB, 0, 0);
		const b = ctx.getImageData(0, 0, w, h).data;
		let sum = 0;
		for (let i = 0; i < a.length; i += 4) {
			sum += Math.abs(a[i] - b[i]) + Math.abs(a[i + 1] - b[i + 1]) + Math.abs(a[i + 2] - b[i + 2]);
		}
		return sum / ((a.length / 4) * 3 * 255);
	}, base64A, base64B);
}

async function runDisclosure(specText, { verbose = false } = {}) {
	const { browser, page } = await launchPage(specText);
	try {
		const found = await page.evaluate((computeConditions) => {
			const fn = new Function("sp", `return (${computeConditions})(sp);`);
			const api = globalThis.api;
			if (!api || typeof api.getTracks !== "function") return null;
			for (const t of api.getTracks()) {
				const sp = t.spec || {};
				const conditions = fn(sp);
				if (conditions.length > 0) {
					return { id: t.id, shape: t.shape, domain: (sp.x && sp.x.domain) || null, conditions };
				}
			}
			return null;
		}, zoomLevelConditions.toString());
		if (!found) {
			if (sizeConditioned(JSON.parse(specText))) return await runSizeDisclosure(specText);
			return { error: "spec has no zoomLevel-based `visibility` condition (checked the compiled spec)" };
		}

		const threshold = Math.min(...found.conditions.map((c) => c.threshold));
		const chrom = (found.domain && found.domain.chromosome) || "chr1";
		const iv = found.domain && found.domain.interval;
		// the narrow side: a quarter of the threshold inside the track's chromosome
		const half = threshold / 8;
		const mid = Array.isArray(iv) ? (iv[0] + iv[1]) / 2 : Math.max(half + 1, 10_000_000);
		const narrowDomain = `${chrom}:${Math.round(mid - half)}-${Math.round(mid + half)}`;
		const zoom = (fn, arg) => page.evaluate((fn, id, arg) =>
			fn === "extent" ? globalThis.api.zoomToExtent(id, 0) : globalThis.api.zoomTo(id, arg, 0, 0),
			fn, found.id, arg);
		const lastRange = () => page.evaluate((id) =>
			globalThis.__log.location.filter((e) => e.id === id).at(-1)?.genomicRange ?? null, found.id);
		const settle = () => new Promise((r) => setTimeout(r, 2500));

		const canvasBox = await canvasOrigin(page);
		const clip = { x: canvasBox.left + found.shape.x, y: canvasBox.top + found.shape.y,
			width: found.shape.width, height: found.shape.height };
		const base = { track_id: found.id, threshold_bp: threshold, narrow_domain: narrowDomain,
			...(verbose ? { conditions: found.conditions } : {}) };

		// the wide side: zoomed fully out. Its span: end - start on one
		// chromosome; across chromosomes the end is either an absolute genome
		// coordinate (longer than any chromosome) or a position in the last one,
		// which leaves the span unknown but larger
		await zoom("extent"); await settle();
		const w = await lastRange();
		const wideShot = await page.screenshot({ clip, encoding: "base64" });
		if (!w) return { ...base, verdict: "could not verify: no location after zooming out" };
		const genome = w[0].chromosome === w[1].chromosome ? w[1].position - w[0].position
			: w[1].position > 3e8 ? w[1].position : null;
		if (genome != null && genome <= threshold) {
			return { ...base, genome_bp: genome, verdict: "BROKEN: the threshold is wider than the "
				+ "whole genome, so the condition never switches" };
		}
		if (genome == null && threshold > w[1].position) {
			return { ...base, verdict: "could not verify: could not tell whether zooming out crosses the threshold" };
		}

		await zoom("to", narrowDomain); await settle();
		const r = await lastRange();
		const narrowSpan = r && r[0].chromosome === r[1].chromosome ? r[1].position - r[0].position : null;
		const narrowShot = await page.screenshot({ clip, encoding: "base64" });
		if (narrowSpan == null || narrowSpan >= threshold) {
			return { ...base, genome_bp: genome, narrow_span_bp: narrowSpan,
				verdict: "could not verify: could not zoom in below the threshold" };
		}
		if (!(await page.evaluate((id) => globalThis.__log.rows[id] || 0, found.id))) {
			return { ...base, genome_bp: genome, narrow_span_bp: narrowSpan,
				verdict: "could not verify: the track draws nothing at either zoom" };
		}

		// a real pixel diff (not PNG bytes, which differ on identical content):
		// same-colour control ~0.01, the six-band demo ~0.29
		const diffRatio = await pixelDiffRatio(page, wideShot, narrowShot);
		return {
			...base, genome_bp: genome, narrow_span_bp: narrowSpan, diff_ratio: diffRatio,
			verdict: diffRatio < 0.05
				? "BROKEN or NOT OBSERVABLE: the region looks the same wide vs narrow of the threshold"
				: "disclosure appears to work: the rendered region changed across the threshold",
			...(verbose ? { wide_png: wideShot, narrow_png: narrowShot } : {}),
		};
	} finally {
		await page.close();
		await browser.close();
	}
}

// ── size-based disclosure ─────────────────────────────────────────────────
//
// `visibility: [{measure: 'width'|'height', ...}]` compares a mark's size in
// pixels, so zooming changes what it sees but also the data drawn, and a wide
// vs narrow diff would always "change". Instead, at one deep zoom, compare the
// spec as written with the condition removed: a difference means the
// condition hides the layer even zoomed in.

const isSize = (v) => v && (v.measure === "width" || v.measure === "height");

/** The marks of the layers carrying a width/height condition, e.g. ["text"]. */
function sizeMarks(node, out = new Set()) {
	if (Array.isArray(node)) node.forEach((n) => sizeMarks(n, out));
	else if (node && typeof node === "object") {
		if (Array.isArray(node.visibility) && node.visibility.some(isSize)) out.add(node.mark ?? "conditioned");
		Object.values(node).forEach((v) => sizeMarks(v, out));
	}
	return [...out];
}

/** Whether a text mark has a width condition with a fixed pixel threshold. On a
 * text mark Gosling measures the label itself, not the space under it. */
function textFixedWidth(node) {
	if (Array.isArray(node)) return node.some(textFixedWidth);
	if (!node || typeof node !== "object") return false;
	if (node.mark === "text" && Array.isArray(node.visibility)
		&& node.visibility.some((v) => v?.measure === "width" && typeof v.threshold === "number")) return true;
	return Object.values(node).some(textFixedWidth);
}

/** Whether any node carries a width/height visibility condition. */
function sizeConditioned(node) {
	if (Array.isArray(node)) return node.some(sizeConditioned);
	if (!node || typeof node !== "object") return false;
	if (Array.isArray(node.visibility) && node.visibility.some(isSize)) return true;
	return Object.values(node).some(sizeConditioned);
}

/** A copy with every width/height condition dropped (`unconditioned`), or
 * with every layer carrying one dropped (`removed`). */
function variant(node, mode) {
	if (Array.isArray(node)) return node.map((n) => variant(n, mode));
	if (!node || typeof node !== "object") return node;
	const out = {};
	for (const [k, v] of Object.entries(node)) {
		if (k === "visibility" && mode === "unconditioned" && Array.isArray(v)) {
			const kept = v.filter((c) => !isSize(c));
			if (kept.length) out[k] = kept;
		} else if (k === "tracks" && mode === "removed" && Array.isArray(v)) {
			out[k] = v.filter((t) => !(Array.isArray(t?.visibility) && t.visibility.some(isSize)))
				.map((t) => variant(t, mode));
		} else {
			out[k] = variant(v, mode);
		}
	}
	return out;
}

/** Pixels whose colour differs by more than ~12% between two same-size PNGs;
 * single-pixel WebGL jitter stays far below that. */
async function changedPixels(page, base64A, base64B) {
	return page.evaluate(async (b64a, b64b) => {
		const load = (b64) => new Promise((resolve, reject) => {
			const img = new Image();
			img.onload = () => resolve(img);
			img.onerror = reject;
			img.src = "data:image/png;base64," + b64;
		});
		const [imgA, imgB] = await Promise.all([load(b64a), load(b64b)]);
		const w = Math.min(imgA.width, imgB.width), h = Math.min(imgA.height, imgB.height);
		const canvas = document.createElement("canvas");
		canvas.width = w; canvas.height = h;
		const ctx = canvas.getContext("2d");
		ctx.drawImage(imgA, 0, 0);
		const a = ctx.getImageData(0, 0, w, h).data;
		ctx.clearRect(0, 0, w, h);
		ctx.drawImage(imgB, 0, 0);
		const b = ctx.getImageData(0, 0, w, h).data;
		let n = 0;
		for (let i = 0; i < a.length; i += 4) {
			if (Math.abs(a[i] - b[i]) + Math.abs(a[i + 1] - b[i + 1]) + Math.abs(a[i + 2] - b[i + 2]) > 90) n++;
		}
		return n;
	}, base64A, base64B);
}

const MIN_CHANGED_PIXELS = 50;

/** A copy where every size-conditioned text layer is drawn centred in its
 * track (no `y`, no `style.dy`), so a misplaced label cannot hide whether the
 * condition itself works. Placement is judged separately, from the screenshot. */
function placed(node) {
	if (Array.isArray(node)) return node.map(placed);
	if (!node || typeof node !== "object") return node;
	const out = Object.fromEntries(Object.entries(node).map(([k, v]) => [k, placed(v)]));
	if (out.mark === "text" && Array.isArray(out.visibility) && out.visibility.some(isSize)) {
		delete out.y;
		if (out.style) { out.style = { ...out.style }; delete out.style.dy; }
	}
	return out;
}

/** ~20 bp around the centre of the first declared region (chr1:10 Mb if none). */
function deepDomain(spec) {
	let d = null;
	const find = (n) => {
		if (d || !n || typeof n !== "object") return;
		const own = n.xDomain ?? n.x?.domain;
		if (own?.chromosome) { d = own; return; }
		Object.values(n).forEach(find);
	};
	find(spec);
	const iv = d?.interval;
	if (Array.isArray(iv) && iv[1] - iv[0] <= 40) return d;
	const mid = Array.isArray(iv) ? Math.round((iv[0] + iv[1]) / 2) : 10_000_000;
	return { chromosome: d?.chromosome ?? "chr1", interval: [mid - 10, mid + 10] };
}

/** A copy drawn at `dom`: every xDomain and x.domain replaced, and set on the root. */
function atDomain(node, dom) {
	if (Array.isArray(node)) return node.map((n) => atDomain(n, dom));
	if (!node || typeof node !== "object") return node;
	const out = {};
	for (const [k, v] of Object.entries(node)) {
		if (k === "xDomain") out[k] = dom;
		else if (k === "x" && v && typeof v === "object" && v.domain) out[k] = { ...v, domain: dom };
		else out[k] = atDomain(v, dom);
	}
	return out;
}

async function runSizeDisclosure(specText) {
	const browser = await puppeteer.launch({ headless: true, args: [
		"--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--disable-web-security"] });
	try {
		// every variant drawn at the same deep domain, so only the condition differs
		const spec = placed(JSON.parse(specText));
		const dom = deepDomain(spec);
		const domain = `${dom.chromosome}:${dom.interval[0]}-${dom.interval[1]}`;
		const shot = async (s) => {
			const { page } = await launchPage(JSON.stringify({ ...atDomain(s, dom), xDomain: dom }), browser);
			const el = await page.$(".gosling-component");
			return { page, png: await el.screenshot({ encoding: "base64" }) };
		};
		const asIs = await shot(spec);
		const free = await shot(variant(spec, "unconditioned"));
		const hidden = await changedPixels(free.page, asIs.png, free.png);
		const base = { measure: "width/height", zoomed_to: domain, changed_without_condition: hidden };
		if (hidden >= MIN_CHANGED_PIXELS) {
			// the judge keeps 100 chars of a note, "live check: " included
			return { ...base, verdict: textFixedWidth(spec)
				? "BROKEN: text labels never show; their width is the label's own (use less-than \"|xe-x|\")"
				: `BROKEN: the ${sizeMarks(spec).join("/")} layer stays hidden even zoomed in to ${domain}` };
		}
		const gone = await shot(variant(spec, "removed"));
		const drawn = await changedPixels(gone.page, asIs.png, gone.png);
		return { ...base, changed_without_layer: drawn, verdict: drawn >= MIN_CHANGED_PIXELS
			? `disclosure appears to work: the conditioned layer draws when zoomed in to ${domain}`
			: "could not verify: the conditioned layer draws nothing, even without its condition" };
	} finally {
		await browser.close();
	}
}

// ── demos ─────────────────────────────────────────────────────────────────

const DEMO_BRUSH_SPEC = JSON.stringify({
	title: "Example: Brushing and Linking",
	layout: "linear",
	tracks: [
		{
			width: 800, height: 200,
			data: { url: "https://resgen.io/api/v1/tileset_info/?d=UvVPeLHuRDiYA3qwFlm7xQ",
				type: "multivec", row: "sample", column: "position", value: "peak",
				categories: ["sample 1"] },
			mark: "line",
			x: { field: "position", type: "genomic", domain: { chromosome: "chr1" }, axis: "top" },
			y: { field: "peak", type: "quantitative" },
			alignment: "overlay",
			tracks: [
				{},
				{ mark: "brush", x: { linkingId: "linking-with-brush" },
					color: { value: "steelBlue" } },
			],
		},
		{
			width: 800, height: 200,
			data: { url: "https://resgen.io/api/v1/tileset_info/?d=UvVPeLHuRDiYA3qwFlm7xQ",
				type: "multivec", row: "sample", column: "position", value: "peak",
				categories: ["sample 1"] },
			mark: "line",
			x: { field: "position", type: "genomic",
				domain: { chromosome: "chr1", interval: [200000000, 220000000] },
				axis: "top", linkingId: "linking-with-brush" },
			y: { field: "peak", type: "quantitative" },
			opacity: { value: 1 },
			style: { background: "steelBlue", backgroundOpacity: 0.1 },
		},
	],
});

// Gosling docs' "Basic Idea of Semantic Zoom": one track, six overlay layers,
// each a different flat colour, each visible only within its own zoomLevel
// band. Good for this check specifically because the coarse/fine difference
// is a colour swap, not a text glyph that also depends on font metrics.
const DEMO_DISCLOSURE_SPEC = JSON.stringify({
	title: "Basic Idea of Semantic Zoom",
	layout: "linear",
	alignment: "overlay",
	data: { type: "multivec", url: "https://server.gosling-lang.org/api/v1/tileset_info/?d=cistrome-multivec",
		value: "y", row: "_", column: "x", categories: ["_"], binSize: 12 },
	mark: "rect",
	x: { field: "start", type: "genomic" },
	xe: { field: "end", type: "genomic" },
	style: { outline: "black", outlineWidth: 1 },
	width: 720, height: 130,
	tracks: [
		{ color: { value: "#E79F00" }, visibility: [{ operation: "GT", target: "mark", threshold: 100000000, measure: "zoomLevel" }] },
		{ color: { value: "#57B4E9" }, visibility: [
			{ operation: "GT", target: "mark", threshold: 10000000, measure: "zoomLevel" },
			{ operation: "LT", target: "mark", threshold: 100000000, measure: "zoomLevel" }] },
		{ color: { value: "#029F73" }, visibility: [
			{ operation: "GT", target: "mark", threshold: 1000000, measure: "zoomLevel" },
			{ operation: "LT", target: "mark", threshold: 10000000, measure: "zoomLevel" }] },
		{ color: { value: "#0072B2" }, visibility: [
			{ operation: "GT", target: "mark", threshold: 100000, measure: "zoomLevel" },
			{ operation: "LT", target: "mark", threshold: 1000000, measure: "zoomLevel" }] },
		{ color: { value: "#D45E00" }, visibility: [
			{ operation: "GT", target: "mark", threshold: 10000, measure: "zoomLevel" },
			{ operation: "LT", target: "mark", threshold: 100000, measure: "zoomLevel" }] },
		{ color: { value: "#CB7AA7" }, visibility: [
			{ operation: "GT", target: "mark", threshold: 1000, measure: "zoomLevel" },
			{ operation: "LT", target: "mark", threshold: 10000, measure: "zoomLevel" }] },
	],
});

// ── selftest ─────────────────────────────────────────────────────────────
//
// Live: the demo brush works; the same spec with the overview's own x carrying
// the brush's linkingId is broken (the overview moves with the brush); with the
// linked view static, dragging the brush still moves it.

async function selftest() {
	const broken = JSON.parse(DEMO_BRUSH_SPEC);
	broken.tracks[0].x.linkingId = "linking-with-brush";
	const still = JSON.parse(DEMO_BRUSH_SPEC);
	still.static = true;   // as 138: nothing pans, the linked view moves only through the brush
	const ok = (await runBrush(DEMO_BRUSH_SPEC)).verdict ?? "";
	const bad = (await runBrush(JSON.stringify(broken))).verdict ?? "";
	const fixed = (await runBrush(JSON.stringify(still))).brushes?.[0]?.verdict ?? "";
	const pass = ok.startsWith("brush works") && bad.startsWith("BROKEN") && fixed.startsWith("brush works")
		&& fixed.includes("static");
	console.log(pass ? "selftest OK" : "selftest FAILED", "|", ok, "|", bad, "|", fixed);
	process.exit(pass ? 0 : 1);
}

// ── CLI ───────────────────────────────────────────────────────────────────

const CHECKS = { brush: { run: runBrush, demo: DEMO_BRUSH_SPEC },
	disclosure: { run: runDisclosure, demo: DEMO_DISCLOSURE_SPEC } };

async function main() {
	if (process.argv[2] === "selftest") return await selftest();
	const rest = process.argv.slice(2).filter((a) => a !== "--verbose");
	const verbose = process.argv.includes("--verbose");
	const check = CHECKS[rest[0]] ? rest.shift() : "brush";
	const arg = rest[0];
	const { run, demo } = CHECKS[check];
	const specText = (!arg || arg === "--demo") ? demo : await fs.readFile(arg, "utf8");
	const result = await run(specText, { verbose });
	console.log(JSON.stringify(result, null, 2));
	const failed = result.error || result.verdict?.startsWith("BROKEN")
		|| result.verdict?.startsWith("could not verify");
	process.exit(failed ? 1 : 0);
}

main().catch((e) => { console.error(e); process.exit(1); });
