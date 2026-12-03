// Fixes gosling.js 1.0.7 in node_modules, after every install (postinstall) and before the
// renderer bundle is built, so the agents' renders and the judge's renders share it.
//
// The axis track draws its end labels once before HiGlass gives it the real x range ([0, 1]);
// the right label is then position 0, d3's precisionPrefix(0, …) is NaN, the format ",.NaN"
// throws, and HiGlass replaces the axis with "Unknown track type: axis-track". The
// gosling.js.org editor draws the same spec without the error; with the guard, so do we.
import { readFileSync, writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const FILE = path.join(path.dirname(fileURLToPath(import.meta.url)), "node_modules", "gosling.js", "dist", "gosling.js");
const FROM = "const p = precisionPrefix(pos, viewWidth);";
const TO = "const p = precisionPrefix(pos, viewWidth) || 0;";

export function patchGosling() {
	const src = readFileSync(FILE, "utf8");
	if (src.includes(TO)) return "already patched";
	if (!src.includes(FROM)) throw new Error(`gosling.js changed: "${FROM}" not found in ${FILE}; review the patch`);
	writeFileSync(FILE, src.replace(FROM, TO));
	return "patched";
}

if (process.argv[1] === fileURLToPath(import.meta.url)) console.log(`gosling.js axis guard: ${patchGosling()}`);
