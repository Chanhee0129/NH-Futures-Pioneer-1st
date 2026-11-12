# Run demo-20261112T064159-ccc7

- mode: **NH_DEMO_ORDERS** (strategy mode EXPERIMENTAL_DEMO, edge status INSUFFICIENT)
- started: 2026-11-12T15:41:59+09:00 / finished: 2026-11-12T18:00:05+09:00
- status: COMPLETED
- NH DEMO order requests: 10, acks: 10; simulated orders: 0
- signals: 40, actionable: 11, filled trades: 5, realized net USD: 197.0
- blocked reasons: {"SIGNAL_WHILE_MANAGE": 10, "COOLDOWN": 6, "SIGNAL_NOT_TRADED": 19}
- account after (REST): positions {}, pending 0, flat True
- valuation start: {"at": {"utc": "2026-11-12T06:42:03+00:00", "kst": "2026-11-12T15:42:03+09:00"}, "basis": "NH DEMO deposit inquiry (direct)", "tot_acc_aset_wth_amt": "99952.250", "dps_aset_amt": "99952.250", "dps_tot_amt": "100000.000", "cls_pl_amt": "-3.750", "fut_opint_pl_amt": "0.000", "fee": "44.000", "ord_psb_amt": "99952.250"}
- valuation end: {"at": {"utc": "2026-11-12T09:00:05+00:00", "kst": "2026-11-12T18:00:05+09:00"}, "tot_acc_aset_wth_amt": "100149.250", "dps_aset_amt": "100149.250", "dps_tot_amt": "100000.000", "cls_pl_amt": "213.250", "fut_opint_pl_amt": "0.000", "fee": "64.000", "ord_psb_amt": "100149.250"}
- LLM: {"calls": 19, "failures": 0, "usage": {"reported_calls": 19, "input_tokens": 80038, "output_tokens": 32803, "estimated_cost_usd": 0.488106, "unpriced_calls": 0, "scope": "reported_anthropic_responses", "currency": "USD", "notice": "응답에서 확인한 사용량 기준 추정치이며 미수신 응답 비용·세금은 포함하지 않습니다."}}
- event feed: {"status": "EVENT_API_UNAVAILABLE", "as_of": "2026-11-12T08:57:02.014764+00:00", "errors": 6}

| trade | purpose | symbol | dir | qty | entry | exit | reason | net USD |
|---|---|---|---|---|---|---|---|---|
| demo-20261112T064159-ccc7-T1 | STRATEGY | MGCZ26 | SHORT | 1 | 3976.1 | 3971.4 | TARGET | 43.0 |
| demo-20261112T064159-ccc7-T2 | STRATEGY | MGCZ26 | SHORT | 1 | 3970.1 | 3963.1 | TARGET | 66.0 |
| demo-20261112T064159-ccc7-T3 | STRATEGY | MGCZ26 | SHORT | 1 | 3963.7 | 3958.5 | TARGET | 48.0 |
| demo-20261112T064159-ccc7-T4 | STRATEGY | MCLF27 | LONG | 1 | 86.35 | 86.21 | STOP | -18.0 |
| demo-20261112T064159-ccc7-T5 | STRATEGY | MGCZ26 | SHORT | 1 | 3951.7 | 3945.5 | TARGET | 58.0 |
