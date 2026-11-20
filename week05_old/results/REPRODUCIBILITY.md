# Evidence manifest

`market_sample.json` contains a small extract of real NH DEMO market data, never synthetic candles.
Its `received_at` is the actual historical-download capture time. It is **not** backdated to a past event.
Consequently the historical decision engine rejects this extract as point-in-time trading input.

`economic_events.csv` contains dated ONS bulletin copies and scheduled releases. A value parsed from
a dated page is not proof that the value was the first published vintage. `first_release_verified`
remains false. `Forecast` (economist consensus) is never replaced with `TEForecast` (provider forecast).

`api_audit.json` exports only allowlisted fields. Raw replies, credentials, account details, websocket
keys, model payloads and the complete dataset stay in ignored `week05/runtime/`.
`data_inventory.json` records private capture hashes, counts, clocks, and bar-quality findings.
Existing feasibility files were copied into an isolated worktree before adaptation; source hashes are
in `inherited_provenance.json`. Existing source files and other weeks are not modified.

`week05_tests.txt` and `regression_tests.txt` are actual pytest output. Fixtures live only in `tests/`
and use `synthetic=True`. An order reaching the test broker is not an NH DEMO fill.
`demo_admission.json` records an admission check with zero order requests, not an event-time run.

Portable reproduction (repository root):

```powershell
python -m pip install -r week05/requirements.txt -r week04/requirements.txt
python -m pytest week05/tests -q
python -m pytest week02/tests week04/tests "week04/Opportunity Engine/tests" -q
python -m week05.run_event_study
python -m week05.run_backtest --commission-per-side 1.0
python -m week05.run_demo
python -m week05.validate_results
```

The last validation command checks evidence consistency and writes a **NO_GO** completion report.
Success of that command is not a profitable-strategy or actual-fill claim.

Private raw-capture reproduction (DEMO read-only credentials must already exist; no registration or purchase):

```powershell
python -m week05.collect_data --phase probe
python -m week05.collect_data --phase backfill --symbol M6BZ26 --since 2026-05-18 --max-pages 120
python -m week05.collect_data --phase backfill --symbol 6BZ26 --since 2026-05-18 --max-pages 500
python -m week05.collect_data --phase backfill --symbol MGCZ26 --since 2026-05-18 --max-pages 500
python -m week05.collect_data --phase live --seconds 130
python -m week05.collect_data --phase events --since 2024-11-17
python -m week05.data.export_evidence --captures week05/runtime/fresh
python -m week05.data.fallback_study
```

The collector resumes a symbol's server cursor rather than restarting pagination. Date filters alone
were observed to return recent bars; always inspect the returned dates and cursor. `TARGET_REACHED`
means a returned timestamp reached the requested date, not six months of complete active-contract data.
Contract codes are the November 2026 master selection and must be rediscovered for a later run.

`mgc_fallback.json` uses the full private dataset. To recompute it, recollect the raw data. Public
coverage and SHA-256 manifests make this limitation visible; the small GBP extract cannot reproduce
all gold-session windows. No strategy performance is inferred from the gold feasibility check.
