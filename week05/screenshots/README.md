# Evidence figures

- `data_coverage.png`: actual NH contract data span and GBP event-window completeness, from `results/data_inventory.json` and `results/window_coverage.json`.
- `mgc_open_volatility.png`: 30-minute post/pre London-open volatility in complete observed MGC windows, from `results/mgc_fallback.json`.

These are **rendered research figures**, not terminal or account screenshots. No actual Week05 DEMO
order was sent, so no account-fill screenshot exists. Test execution evidence is the unedited pytest
output in `results/`; synthetic order routing is explicitly labelled in `routing_rehearsal.json`.

Rebuild with `python -m week05.render_evidence` from the repository root.
