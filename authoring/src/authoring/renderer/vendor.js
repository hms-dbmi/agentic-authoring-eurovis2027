// The gosling.js build (build-bundle.mjs) as an inline <script> for render pages.
import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const BUNDLE = path.join(path.dirname(fileURLToPath(import.meta.url)), "vendor", "gosling-bundle.js");
let _script = null;

/** `<script>` that sets globalThis.gosling; read once per process. */
export function goslingScript() {
	if (_script) return _script;
	let code;
	try {
		code = readFileSync(BUNDLE, "utf8");
	} catch {
		throw new Error(`${BUNDLE} is missing: run node src/authoring/renderer/build-bundle.mjs`);
	}
	// inline, so "</script" inside the code must not end the tag
	_script = `<script>${code.replaceAll("</script", "<\\/script")}</script>`;
	return _script;
}
