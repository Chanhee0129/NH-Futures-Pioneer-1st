GBP48 recovery is an isolated, offline audit. All new code and generated files stay in this directory. No broker, authentication, order, WebSocket or model client is invoked.

The final findings are in [recovery_report.md](recovery_report.md). The frozen universe is the 48 completed CPI/retail releases in the shared Week05 CSV, not its 8 pending/auxiliary rows. All comparisons require `GBP48_EXECUTION_95_V1`; 64/90-minute contracts are separate diagnostics.

Run from this worktree's repository root with Python 3.10+ and the existing Week05 dependencies/time-zone data:

```powershell
./week05/results/gbp48_recovery/run_recovery.ps1
```

Individual steps:

```powershell
$env:OMP_NUM_THREADS = '1'
$env:MKL_NUM_THREADS = '1'
$env:OPENBLAS_NUM_THREADS = '1'
$env:PYTHONDONTWRITEBYTECODE = '1'
python -B -X utf8 -m week05.results.gbp48_recovery.audit
python -B -X utf8 -m week05.results.gbp48_recovery.experiment
python -B -X utf8 -m week05.results.gbp48_recovery.check
python -B -X utf8 -m week05.results.gbp48_recovery.report
```

The PowerShell runner stops on any failed stage. An interrupted audit leaves `audit_run_state.json` incomplete; the experiment refuses incomplete or changed outputs. `check` tests the public artifacts and the deterministic simulator without network access. Synthetic fixtures never enter real-event counts or reported performance.

`audit` defaults to these read-only source roots, overridable with `--original`, `--shared`, `--prior`:

- `D:/PycharmProjects/nhrestapipionner`
- `D:/PycharmProjects/nh-week05-macro-event`
- `D:/PycharmProjects/nh-week05-historical-recovery/week05/historical_recovery`

Raw copies and originals are SHA-256 checked. `_private/` contains broker responses, source articles, ONS workbooks, provider sample and selected real event bars. It is ignored and must not be pushed. A public clone can run `check` against the committed audit and unit tests; it cannot reproduce the source audit without the authorized local originals. No dependency installation or shared environment change is needed.

The directory's `.gitattributes` disables automatic newline conversion so the committed artifact bytes retain their recorded SHA-256 hashes across platforms.

Existing ONS/consensus acquisitions belong to prior work at `a37aa99`, not this workstream. B rechecks the original workbook cells, headers, version index and hashes. Current or later downloaded receipts are never backdated. The existing FirstRate sample remains an inherited sample, not newly recovered event history.

`experiment.py` exposes `paired_experiment` for audited, timestamped cases and tests. Current real imports remain empty because all cases fail required coverage, contract and receipt evidence. A future positive case requires a reviewed importer with actual hashed contract/receipt provenance; a CSV boolean alone cannot activate replay. The CLI explicitly rejects a newly positive CSV until that import path is supplied. No sealed-test performance is evaluated. The test release gate would also require more independent validation events under the unchanged 12-event criterion.

Real quotes, when explicitly supplied to the low-level simulator, remain real bid/ask fills even in a zero-assumed-cost scenario; zero does not remove an observed spread. Without quotes, all fills are conservative next-open assumptions. The OHLC stop-first rule is pessimistic and does not reconstruct intrabar execution.

The requested shared instructions, first Week05 ZIP and handoff schema were not found. `handoff_B.json` therefore says `BLOCKED_SCHEMA_UNAVAILABLE`; this is not schema conformance. If the actual schema is supplied, `report --schema PATH` performs JSON Schema validation and fails on a mismatch. It never writes a fabricated replacement schema.

Delivery metadata can be finalized after the implementation commit is pushed:

```powershell
python -B -X utf8 -m week05.results.gbp48_recovery.report --implementation-sha <verified-content-sha> --remote-implementation-sha <verified-remote-sha>
```

`implementation_sha` identifies the tested code and audit content. A later delivery-metadata commit has its own HEAD; use `git rev-parse HEAD` and `git ls-remote origin refs/heads/feat/week05-gbp48-history` for the final commit. Self-referential Git hashes are not fabricated.

## Second-pass ZIP cross-check

A separate second pass compared the supplied Week05 ZIP and re-parsed the original NH captures independently. See [zip_crosscheck.md](zip_crosscheck.md) and `handoff_B_zip_crosscheck.json`. It confirms the first-pass counts and NO_GO. It adds the A 60-bar window contract and four expiry-rule-determined Z26 events. Run `python -B -X utf8 -m week05.results.gbp48_recovery.zip_crosscheck`.
