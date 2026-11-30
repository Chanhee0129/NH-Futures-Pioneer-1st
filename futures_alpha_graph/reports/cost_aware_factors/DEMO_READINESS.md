# DEMO_READINESS (caf-1.0)

## Status: **NOT READY — no DEMO trading** (orders: REAL 0, DEMO 0)

| Gate | Requirement | Status |
|---|---|---|
| Validated candidate | walk-forward portfolio net Sharpe ≥ 0.5, positive in ≥ 2/3 folds, C4 > 0, no instrument > 50% | **FAIL**: net Sharpe −0.38, positive in 1/3 folds, C4 −0.89 |
| Multiple testing | deflated Sharpe > 0.95 or reality check p < 0.05 (P0) | **FAIL**: DSR ≈ 0, reality check p = 0.996 |
| Forward evidence | ≥ 60–120 new KRX sessions under `FORWARD_TEST_PROTOCOL.md` | **NOT RUN** |
| Data in live operation | daily NH post-close snapshot for the spot-based inputs | not collected (needs a pre-registered collector and approval) |
| Whole-contract sizing at ~100M KRW | sleeve holds non-zero positions | **FAIL** for index futures (rounds to 0); KTB binary 0/±1 |
| Margin | read the NH margin requirement | not retrieved |
| User approval | explicit approval in chat for account, date and config hash | not requested: no candidate |

The brief says: "통계적으로 검증된 팩터가 없다면 억지로 DEMO 거래를 진행하지 않는다." Accordingly, the next possible step is **virtual tracking** of the F4 configuration (`FINAL_PORTFOLIO_CONFIG.json`, marked NOT A CANDIDATE) with read-only data, starting only after the user approves the read-only collector.
