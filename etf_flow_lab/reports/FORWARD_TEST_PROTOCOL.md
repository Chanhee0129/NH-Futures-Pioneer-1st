# FORWARD TEST PROTOCOL (observation only — no orders)

Registered 2026-11-29 (Sunday), before any forward data exists. Frozen inputs: `configs/research_design.json`
efl-design-v1 (SHA-256 `configs/research_design.sha256`), selected parameters in `artifacts/research/h1_results.json`
(B0 θ=2%; B1/B2 θ=0, κ=1.5). Nothing below may be re-tuned on forward data; a changed design needs a new version id.

## Window
2026-11-30 … 2027-01-29 (≈ 40 trading days), plus the Dec-26 roll (D-3..D = 2026-12-07 … 12-10) and the Jan-27 roll
(2027-01-11 … 01-14).

## Daily collection (read-only, after 16:00 KST; ≈ 30 NH market-data calls/day, 6 manager requests/day)
```
python -m etf_flow_lab.data.collectors.managers --start <today> --end <today>
python -m etf_flow_lab.data.collectors.nh_futures --since <today> --contract-minute-since <today>
python -m etf_flow_lab.data.normalizers.exposure_panel
```
Collected live (unlike the past): both legs of the Dec/Jan and Jan/Feb spreads at 1-minute resolution.

## Evaluation (once, after the window)
- R0: same regressions on forward days (expected slope ≈ −1 if the mechanism persists).
- H1: B0/B1/B2 at the frozen parameters, C3 costs; report IC, net P&L, CI. Gate 4 rule unchanged.
- H2: Δspread during the two roll windows with intraday legs; still DATA LIMITED (2–4 events).

## Order policy
No NH DEMO or REAL order during or after the forward test unless a strategy passes Gate 4 on forward data **and** the
user gives a separate written approval. The website's order endpoint stays server-side blocked.
