// Bundles the gosling.js installed in gosling-build/ (patched by its postinstall), with the higlass,
// react and pixi.js it resolves, into vendor/gosling-bundle.js, which every render page inlines.
// Run after `npm ci` in gosling-build/:  node src/authoring/renderer/build-bundle.mjs
import { createRequire } from "node:module";
import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const app = path.join(here, "gosling-build");
// the gosling.js fix, in case postinstall did not run
const { patchGosling } = await import(path.join(app, "patch-gosling.mjs"));
console.log(`gosling.js axis guard: ${patchGosling()}`);
const require = createRequire(path.join(app, "package.json"));
const esbuild = require("esbuild");
const version = (p) => JSON.parse(readFileSync(path.join(app, "node_modules", p, "package.json"))).version;
const versions = ["gosling.js", "higlass", "higlass-text", "pixi.js", "react", "react-dom"]
	.map((p) => `${p}@${version(p)}`).join(" ");

await esbuild.build({
	stdin: { contents: 'import * as gosling from "gosling.js"; globalThis.gosling = gosling;', resolveDir: app },
	bundle: true,
	format: "iife",
	platform: "browser",
	minify: true,
	define: { "process.env.NODE_ENV": '"production"', global: "globalThis" },
	banner: { js: `/* ${versions} */` },
	outfile: path.join(here, "vendor", "gosling-bundle.js"),
	logLevel: "warning",
});
console.log(`vendor/gosling-bundle.js: ${versions}`);
