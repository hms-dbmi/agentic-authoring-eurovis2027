import * as fs from "node:fs/promises";
import * as path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

/**
 * Gosling's own validateGoslingSpec, called in node without a browser. The
 * package as a whole needs a browser, but the chunk holding the validator does
 * not, so it is imported on its own, from the gosling.js installed in gosling-build/:
 * the same version the renderer draws with. Prints {state, message, details}.
 *
 *   node gosling-validate.js spec.json
 */
const here = path.dirname(fileURLToPath(import.meta.url));
const dist = path.join(here, "gosling-build", "node_modules", "gosling.js", "dist");
// the chunk's name carries a build hash, so find it by pattern
const chunks = (await fs.readdir(dist)).filter(f => /^compile-.*\.js$/.test(f));
let validateGoslingSpec;
for (const c of chunks) {
	const mod = await import(pathToFileURL(path.join(dist, c)).href);
	validateGoslingSpec = Object.values(mod).find(v => typeof v === "function" && v.name === "validateGoslingSpec");
	if (validateGoslingSpec) break;
}
if (!validateGoslingSpec) {
	console.log(JSON.stringify({ state: "error", message: `validateGoslingSpec not found in ${dist}`, details: "" }));
	process.exit(0);
}
const spec = JSON.parse(await fs.readFile(process.argv[2], "utf8"));
console.error = () => {};  // validateGoslingSpec prints its errors as warnings; they are returned anyway
console.warn = () => {};
const { state, message, details } = validateGoslingSpec(spec);
console.log(JSON.stringify({ state, message, details }));
