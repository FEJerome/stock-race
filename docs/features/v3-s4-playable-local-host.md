# V3 S4 Playable Local Host — Delivery Record (Issue #55, PR-4)

*English delivery record, aligned with the contract chapter 12 supplement style. This file documents what was delivered and how it was verified; it is a task record, not product documentation.*

> Status: delivered on branch `feat/s4-web-host` (three implementation commits on top of `main`, plus this delivery record as a fourth documentation-only commit), all acceptance checks green including the first remote CI runs, pending maintainer final visual review before merge.

## 1. Scope and provenance

Issue #55 asks for a **playable local web host** for the S4 constrained-portfolio slice: the maintainer can hire the AI manager (A YI / 阿一), run the four-cell interview, sign the authoritative readback, dispatch the signed strategy into a frozen market, watch the portfolio run as point-in-time theatre, and review the report with the sensitivity gate — entirely offline, with no real model call and no network access by default.

The delivery is three implementation commits, in order (this record was committed afterwards as a fourth, documentation-only commit):

1. `7f289bb` — local host slice routes (four-cell interview sessions, `confirm-2`, persisted portfolio runs, persisted sensitivity artifacts), the hand-authored synthetic snapshot pool, the runnable dev entry (`npm run start:local`), and a portfolio CLI sharing the engine entry with the host (dual-host parity pinned by contract test).
2. `2cd1d7f` — the playable static UI (landing, interview with the four-cell slot panel, readback signature, dispatch, theatre, review) wired to the real application APIs; no static golden numbers remain on any surface.
3. `4eac058` — the standalone `v3-e2e` Playwright package (own lockfile; v3's frozen dependency list untouched), its full-slice reconciliation spec, and the path-filtered CI workflow.

Contract basis: `v3-demo-complete-contract.md` chapter 12 (S4 supplement), especially §12.2 (four-cell draft), §12.6 (readback and confirmation), §12.7 (report 2.0.0 and the sensitivity gate), and §12.9 (semantic-stage obligations).

## 2. How to run

```bash
cd v3
npm ci
npm run start:local
# → http://127.0.0.1:4173
```

Options (appended after `--`): `--port <n>` (default 4173), `--data-root <dir>` (default `<repo>/v3-data`), `--real` (real model adapter via `V3_MODEL_API_KEY` / `V3_MODEL_BASE_URL` / `V3_MODEL_ID` — authorized windows only, never the default).

The default mode is the **deterministic fake interview driver**, badged on every surface: scripted questions and one scripted strategy card, zero model calls, zero network. The `--real` window is a separate maintainer authorization and was not exercised in this delivery.

## 3. Snapshot pool provenance (read this before trusting any number)

The slice pool is **hand-authored synthetic demo data that ships with the repository**: three synthetic stocks (`stock:synthetic.alpha` / `beta` / `gamma`, 48 sessions each, 2024-01-02..2024-03-07), authored so the scripted strategy card produces a recognizable story — alpha round-trips, beta triggers the position stop-loss exactly once, gamma never produces a signal (no-signal control). Every API payload and every UI surface labels the source `hand-authored-synthetic`.

**This pool is not real market data and is not a data source.** Real A-share history enters only through the local offline snapshot importer (merged in PR #47), which materializes immutable `DataSnapshot` files under the maintainer's own `.local/v3-data` directory; that directory is git-ignored and never enters the repository. A portfolio run binds assets exclusively by frozen snapshot digest (§12.4), so a run over imported real snapshots and a run over the demo pool follow the identical code path — the pool only changes which bytes sit behind the digest.

Simulation-only boundary is unchanged: this host never connects to live trading, never fetches live quotes, and makes no investment recommendation.

## 4. Verification record

Three verification passes exist: the delivery self-check (2026-11-18), a fresh-eyes re-verification by a session that did not participate in the implementation (2026-11-19), and an independent PR review re-verification on PR #56 (2026-12-03). The first two ran at branch tip `4eac058` — the last implementation commit, made before this record existed. The third ran at the current tip `c9bb8a4` and confirmed the code surface is byte-identical to `4eac058`: the only delta is this delivery record and the README index line, so no verification claim depends on the record commit itself (the record commit is not a change to the code under test). All numbers below are from the 2026-11-19 fresh-eyes pass unless noted; the 2026-12-03 review re-ran the same checks green.

### 4.1 Unit and contract tests (v3)

- `npm test` (vitest, full suite): **33 test files passed, 287 tests passed / 1 skipped** (the skip is a pre-existing, unrelated pending test), duration ~4.2s. No regressions against the pre-S4 goldens and vectors (§12.8 guard tests included).
- `tests/contract/s4-web-host.test.ts` alone: **5/5 passed**, covering the labelled pool listing, the full interview → confirm → portfolio run → sensitivity chain, the `CONFIRM_DIGEST_MISMATCH` (409) gate, the `STRATEGY_NOT_CONFIRMED` (409) gate, and the **dual-host parity nail**: the portfolio CLI and the local host produce the identical `runDigest` for identical inputs.

### 4.2 Browser-level acceptance (v3-e2e)

- Prerequisite: the spec recomputes the digests independently by importing v3's canonical digest implementation cross-package (`../../v3/core/strategy/canonical/digest.js`, which resolves `@noble/hashes` from v3's own install), so `npm ci` in `v3` must run before installing and running `v3-e2e`.
- Clean-room setup: `npm ci` in `v3-e2e`, Chromium already present (`npx playwright install chromium` a no-op).
- `npx playwright test`: **1/1 spec passed** (~9.4s) on a real Chromium, zero-network, against the same `npm run start:local` entry the maintainer uses, driven by the deterministic fake and the synthetic pool.
- The spec asserts a **three-way ledger reconciliation**: on-screen values ⇔ the persisted run API ⇔ independently recomputed `eventDigest` / `reportDigest` via the canonical digest path; every ledger fill and rejection appears exactly once on screen, and the screen shows **no trade absent from the engine ledger**.
- Evidence retained locally (git-ignored, not committed): `v3-e2e/evidence/01-landing.png` … `10-sensitivity.png` (ten per-stage screenshots) and `v3-e2e/playwright-report/index.html`.

### 4.3 Manual smoke over HTTP

With the host started on port 4173 against an isolated temporary data root (the maintainer's real `.local/v3-data` was never touched), the full chain was driven with `curl` only:

1. `GET /` → 200, landing page contains the A YI brand mark.
2. `GET /snapshots` → three assets, all labelled `hand-authored-synthetic`.
3. `POST /interview/start` + five `POST /interview/turn` → four question turns then the draft card (`strategyDigest sha256:05193b89…`), all four cells filled.
4. `POST /strategies/confirm-2` → signed as `strategy-000001` revision 1.
5. `POST /runs/portfolio` → `ok: true`, `runDigest sha256:6c026780…`; per-asset ledger matches the contract-test expectations exactly (`alpha` 2 fills, `beta` 3 fills with exactly 1 position stop-loss; cumulative return 24.7815%, max drawdown 3.9946%).
6. `GET /runs/portfolio/:runDigest` → 200 (persisted run re-readable with its RunSpec).
7. `POST …/sensitivity` → 7 variants, verdict `trustworthy: true`; `GET …/sensitivity` → 200 (artifact persisted and re-readable).

No real model was called at any point; the driver badge and `adapterInfo` reported the deterministic fake throughout.

### 4.4 Remote CI runs (first run, 2026-12-03)

Both path-filtered workflows have now run remotely for the first time on this branch and passed: `V3 E2E` run 47055753628 (job 144078556985, success, report uploaded as a CI artifact) and `V3 CI` run 47055753241 (job 144078556855, success).

## 5. Design decisions and deferred items

- **Fake injection seam.** The runnable dev entry wires the deterministic fake exclusively through the existing `testOverrides` seam; the fake-import guard test names `dev-entry.ts` as the single maintainer-approved carve-out, and the production composition path still accepts no fake.
- **Session state.** Interview sessions are process-local (in-memory) by design: the local host is a single-user playground; confirmed strategies, runs, and sensitivity artifacts persist under the data root, conversational state does not need to.
- **Run retrieval envelope.** `GET /runs/portfolio/:runDigest` returns `{ runSpec, result }` so sensitivity analysis can reload the exact snapshot bindings without a second channel.
- **UI scope.** The deep-navy + cyan-gold single-focus flow follows the approved visual prototype; a light theme is intentionally not built.
- **Pool behaviour note.** The portfolio stop-loss does not trigger in this pool (peak drawdown stays under the 15% scripted line); the per-asset stop-loss path is the one exercised end-to-end.

## 6. What remains outside this delivery

- Maintainer final visual review (hard gate before merge).
- Real-model window (`--real`): separate maintainer authorization; the entry exists and is off by default.
- Real A-share play-through: available to the maintainer locally by importing snapshots via the PR #47 importer into `.local/v3-data` and dispatching against those digests; not part of the committed slice.
