# Gosling authoring evaluation

Code for the six authoring schemes, the LLM judge, and the expert-feedback study interface.

## Supplementary materials site

The supplementary site is built from `docs/` and is configured to publish to <https://hms-dbmi.github.io/agentic-authoring-eurovis2027/> through `.github/workflows/pages.yml`, which uploads only `docs/`.

| Section | Location |
|---|---|
| Evaluation Framework, Experiment Code & Data | `docs/evaluation/` |
| Statistical Analysis Replication | [`replication/manuscript-reproduction.ipynb`](replication/manuscript-reproduction.ipynb), with the package at `docs/downloads/authoring-reproducibility.zip` and a PDF rendering at `docs/downloads/manuscript-reproduction.pdf` |
| Miscellaneous (design process, formative inspection, design-rule provenance) | `docs/miscellaneous.html`, with `docs/assets/methods.json` |

| Folder | Contents |
|---|---|
| `authoring/` | Six authoring schemes, v3 evaluation dataset (150 requests, 50 reference specs), experiment runner, Gosling renderer, judge (`judge_v2`) |
| `revisit/` | reVISit study runtime with the `prelim-assigned` configuration (10 assignments x 20 items, 164 unique stimuli, 4 shared anchors) and a Firebase bootstrap |

Validated with Python 3.12 and Node.js 22.

## Authoring

Requirements: Python 3.12, Node.js 22 with npm, and Docker (the agents' `query_data` tool runs in a container built on first use). Authoring and judging make paid OpenAI/Anthropic API calls.

Setup, from `authoring/`:

```bash
python3.12 -m venv .venv                      # the runner starts schemes with .venv/bin/python
.venv/bin/pip install -r requirements-lock.txt
(cd src/authoring/renderer && npm ci)          # puppeteer renderer
(cd src/authoring/renderer/gosling-build && npm ci)   # gosling.js 1.0.7; postinstall applies patch-gosling.mjs
node src/authoring/renderer/build-bundle.mjs   # writes renderer/vendor/gosling-bundle.js
cp .env.example .env                           # OPENAI_API_KEY, ANTHROPIC_API_KEY
```

Re-run `build-bundle.mjs` after any `npm ci` in `gosling-build/`.

### Schemes

| Manuscript | `--schemes` name |
|---|---|
| Direct Generation | `one-shot` |
| Fixed Pipeline | `fixed-pipeline` |
| Single Agent | `single-author` |
| Multi Agents | `multi-author` |
| Single Agent + Reviewer | `single-author-pg` |
| Multi Agents + Reviewer | `multi-author-pg` |

The registry also holds `one-shot-vanilla`, which is not one of the six schemes. List the six explicitly. `--bare` turns off the tuning rules (`kb/genomics_tuning.md`) and harness repairs (`repairs.py`).

### Authoring, rendering, judging

Run from `authoring/src`. One experiment per repetition, named `_r0`, `_r1`, `_r2`:

```bash
SCHEMES="one-shot fixed-pipeline single-author single-author-pg multi-author multi-author-pg"
for r in 0 1 2; do
  ../.venv/bin/python -m eval.runner '*' --bare --schemes $SCHEMES --model gpt-6.1-sol --name main_r$r
done
../.venv/bin/python -m eval.export_corpus ../experiments/*_main_r0 ../experiments/*_main_r1 ../experiments/*_main_r2 --name main
node authoring/renderer/gosling-screenshot.js ../artifacts/corpora/main/input ../artifacts/corpora/main/render
../.venv/bin/python -m analysis.judge_v2.run --data-dir ../artifacts/corpora/main \
    --render-dir ../artifacts/corpora/main/render --model gpt-6-luna --name main
```

- Case patterns have the form `S{1-3}.L{1-3}.<spec_id>`, and `*` matches any segment, e.g. `'S2.L1.*'`.
- The Python CLI commands accept `--help`.
- `--dry-run` on the judge computes inputs and the G1/G2 gates without a model or key.
- Judge reasoning effort is `config.JUDGE_REASONING_EFFORT` (`medium`).
- Outputs (`experiments/`, `artifacts/`) are git-ignored.

### Tests (offline, no model calls)

```bash
.venv/bin/python -m pytest -q                           # from authoring/
.venv/bin/python src/authoring/schemes/verify_prompts.py
.venv/bin/python src/authoring/data_inspector/test_query_runner.py   # needs Docker and network
```

## Study runtime (`revisit/`)

1. Create your own Firebase project. Enable Anonymous and Email/Password authentication, create and verify an admin account, and initialize Firestore and Storage.
2. In `firebase/firestore.rules` and `firebase/storage.rules`, replace `YOUR_VERIFIED_ADMIN_EMAIL` with that admin email.
3. Install, configure, and export the bootstrap. The export writes `private/assigned-bootstrap.json`, which is git-ignored:

   ```bash
   cp .env.example .env.production.local     # Firebase web config
   npm ci
   npm run test:release                      # offline: parser, 10x20 assignment, survey, autosave, auth
   ```

4. Bootstrap the campaign. Copy `bootstrap.env.example`, fill it in, and `source` it first. Variables: `FIREBASE_PROJECT_ID`, `FIREBASE_STORAGE_BUCKET`, `REVISIT_BASE_URL`, `ADMIN_VERIFIED_EMAIL`, `ADMIN_UID`, and optionally `FIREBASE_ACCESS_TOKEN` (otherwise the Firebase CLI login is used):

   ```bash
   node bootstrap.mjs --dry-run              # validates 10x20/164/4; no credentials, no cloud calls
   node bootstrap.mjs                        # create-only writes; invitation links -> private/invitations.json
   ```

5. Build and deploy:

   ```bash
   npm run build
   firebase deploy --only hosting,firestore:rules,storage --project <your-project-id>
   ```

The dev server uses the `dev-` collection prefix. Preview the `prod-` campaign with `npx vite preview` after a build.

The study stimuli (`public/prelim-assigned/`) load gosling.js 0.17.0, HiGlass, and React from esm.sh/unpkg at view time.

## Licenses

- `revisit/`: MIT (upstream reVISit `LICENSE`, `CITATION.cff`).
- `authoring/src/authoring/renderer/`: MIT (`LICENSE`, Trevor Manz).
- No license is given for the rest of the repository.
