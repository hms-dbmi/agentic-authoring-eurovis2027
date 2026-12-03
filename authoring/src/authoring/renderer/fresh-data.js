/**
 * Data requests wait until the page has subscribed to Gosling's events.
 *
 * The render pages subscribe to `rawData` only after embed() returns, and
 * Gosling offers no earlier hook. A small data file served from cache can
 * finish loading before that, so its event is lost and a drawn track is logged
 * as having received no data. Holding data requests until the page sets
 * `globalThis.__subscribed` closes the race. Gosling itself is inlined in the
 * page (vendor.js), so only data goes over the network.
 *
 * Specs that load VCF, BAM, BED or GFF need another route: Gosling reads those
 * in web workers, whose requests interception pauses but never hands to this
 * handler, so they wait forever. Those pages hold only the spec's other data
 * URLs (CSV, JSON, tiles), which the page itself fetches, and skip the cache.
 */
const WORKER_TYPES = new Set(["vcf", "bam", "bed", "gff"]);
const WORKER_DATA = /"type"\s*:\s*"(vcf|bam|bed|gff)"/;
const HOLD_LIMIT_MS = 20000;

/** URLs of the spec's data blocks that the page, not a worker, fetches. */
function pageDataUrls(spec) {
	const urls = new Set();
	const walk = (n) => {
		if (Array.isArray(n)) return n.forEach(walk);
		if (!n || typeof n !== "object") return;
		const d = n.data;
		if (d && typeof d.url === "string" && !WORKER_TYPES.has(d.type)) urls.add(d.url);
		Object.values(n).forEach(walk);
	};
	walk(spec);
	return [...urls];
}

export async function freshData(page, specText = "") {
	const text = typeof specText === "string" ? specText : JSON.stringify(specText);
	let subscribed = null;
	const whenSubscribed = () => (subscribed ??= page
		.waitForFunction(() => globalThis.__subscribed === true, { timeout: HOLD_LIMIT_MS, polling: 50 })
		.catch(() => {}));
	if (WORKER_DATA.test(text)) {
		await page.setCacheEnabled(false);
		let urls = [];
		try { urls = pageDataUrls(JSON.parse(text)); } catch {}
		if (!urls.length) return;
		// CDP patterns, not setRequestInterception: only matching requests pause,
		// so the workers' requests are never touched
		const cdp = await page.createCDPSession();
		cdp.on("Fetch.requestPaused", async (e) => {
			await whenSubscribed();
			try { await cdp.send("Fetch.continueRequest", { requestId: e.requestId }); } catch {}
		});
		await cdp.send("Fetch.enable", {
			patterns: urls.map((u) => ({ urlPattern: u.replace(/[\\*?]/g, "\\$&") + "*" })),
		});
		return;
	}
	await page.setRequestInterception(true, true);  // cacheSafe: keep the cache
	page.on("request", async (req) => {
		if (req.isInterceptResolutionHandled()) return;
		if (req.url().startsWith("http")) await whenSubscribed();
		try { await req.continue(); } catch {}  // the page may have closed meanwhile
	});
}
