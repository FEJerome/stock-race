# ashare-ingest

Real A-share snapshot importer for the stock-race v3 backtest engine.

Pipeline (the language boundary sits at "prepared JSON -> materialize"):

1. `fetch` (online, opt-in, serial, conservative pacing): Baostock primary source
   plus AKShare/Eastmoney cross-check source. Every call is archived verbatim
   (raw CSV/JSON + per-call manifest with hashes).
2. `build` (offline): trading-calendar alignment, session state machine
   (trading/suspended/missing), corporate-action mapping, point-in-time
   adjustment (`adjustment-formula@1`, computed from frozen raw only), full
   per-day dual-source reconciliation. Any blocking issue stops the stock —
   there is deliberately no `--single-source` / `--force-blocked` switch.
   Auditable corporate-action supplements (see below) are the only channel
   for primary-source gaps or exchange reference-price bases.

### Corporate-action supplements (offline, maintainer-controlled)

When the primary source provably omits an action (e.g. a special dividend
absent from Baostock's dividend table but corroborated by the cross-check
source and the exchange preclose arithmetic), or when the exchange computes
the ex-dividend reference price on a virtual per-share cash basis (issuers
whose repurchase-account shares do not participate), the facts enter the
pipeline only through a supplement file:

```
<data-root>/supplements/<safe-asset-id>.json   # e.g. stock_cn-a.sh.601318.json
```

Each entry carries: `kind` (`missing-action` or
`differentiated-dividend-reference`), `exDate`, a human `reason`, at least one
`evidence` record (archived file + sha256 + source URL, hash-verified at load
time) and an `authorization` block. Entries whose `authorization.status` is
not `"released"` are rejected, keeping the stock BLOCKED. Supplements never
widen tolerances and never alter the frozen adjustment formula: a
differentiated-dividend reference only replaces the cash basis of the
preclose sentinel for that ex-date. Applied supplements are recorded in the
snapshot's `qualityIssues` (`SUPPLEMENTED_CORPORATE_ACTIONS`, non-blocking)
and in the import manifest (`supplements`, with evidence hashes); assets
without supplements produce byte-identical output to the pre-supplement
pipeline.

Additional `build` options:

```bash
--supplements-dir <dir>   # default <data-root>/supplements; a missing
                          # directory means no supplements (unchanged behavior)
--report-suffix=-rerun    # report filename suffix, so a re-run never
                          # overwrites an earlier report referenced by
                          # frozen manifests (note the '=' for dash-prefixed values)
```
3. TS materialization: `v3/hosts/cli/import-snapshot.ts` validates the prepared
   JSON, computes the canonical digest (single source of truth, TypeScript
   only) and freezes `snapshots/<digest>/{snapshot.json,import-manifest.json}`.

Real data lives only in the main repository `.local/v3-data/` (gitignored).
Never `git add` real data; the committed fixtures under `tests/fixtures/` are
hand-authored miniatures.

## Usage

```bash
# 0) isolated venv with pinned sources (reuses the PR-0 probe venv on this machine)
VENV=/path/to/venv   # e.g. <repo>/.local/data-research/venv

# 1) fetch (online, opt-in; one importRunId per invocation)
"$VENV/bin/python" -m ashare_ingest.cli fetch \
  --codes 600519,601318,000858,600036 \
  --start 2023-01-01 --end 2024-12-31 \
  --data-root <repo>/.local/v3-data

# 2) build (offline; writes prepared JSON + import manifest + reconcile report)
"$VENV/bin/python" -m ashare_ingest.cli build \
  --raw-dir <repo>/.local/v3-data/raw/<importRunId> \
  --data-root <repo>/.local/v3-data \
  --start 2023-01-01 --end 2024-12-31

# 3) materialize (TypeScript, computes the digest)
node <v3-bundle> --prepared <prepared.json> --manifest <import-manifest.json> \
  --snapshots-root <repo>/.local/v3-data/snapshots

# 4) opt-in offline verification of the raw -> manifest -> snapshot chain
"$VENV/bin/python" -m ashare_ingest.cli verify-real --data-root <repo>/.local/v3-data
```

## Boundaries

- Pinned source versions: `baostock==0.9.4`, `akshare==1.20.65`.
- AKShare data is academic-research-only; Baostock data licensing is
  unconfirmed. Snapshots must not be redistributed publicly.
- CI runs the pytest suite only; it never touches the network.
- The repository copy of `s4-data-cleaning-plan.md` (main repo `.local/`) is the
  normative plan for this tool.
