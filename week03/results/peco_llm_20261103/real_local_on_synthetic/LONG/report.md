# PECO Local LLM Shadow 실행 결과

- 후보 1건; S1 주문 intent 1건; 체결 확인 1건.
- S2는 실제 NH 체결이 아니며 LLM 완료·사용 시각 이후 호가로만 추정한다.
- 사후 평가와 실행 가능 추정을 구분한다. 원천 확률 시각 미검증·자료 부족은 LLM으로 해소되지 않는다.

```json
{
  "E1": {
    "candidates": 1,
    "decisions": {
      "ABSTAIN": 1
    },
    "valid_judgments": 1,
    "available_before_order_rate": 0.0,
    "mean_latency_ms": 5781.0,
    "cache_hits": 0,
    "json_or_schema_errors": 0,
    "completed_s1_matches": 1,
    "s1_comparison_net_usd": -22.0,
    "s2_executable_estimate_status": "ESTIMATED_CONDITIONAL_ON_S1_CANDIDATES",
    "s2_net_usd": 0.0,
    "matched_loss_avoided_usd": 22.0,
    "matched_profit_missed_usd": 0,
    "timely_loss_avoided_usd": 0,
    "timely_profit_missed_usd": 0,
    "repeated_independent_inference_consistency": "NOT_MEASURED_CACHE_REUSE_IS_NOT_NEW_INFERENCE",
    "json_or_schema_error_rate": 0.0,
    "schema_and_citation_valid_rate": 1.0
  },
  "E2": {
    "candidates": 1,
    "decisions": {
      "ABSTAIN": 1
    },
    "valid_judgments": 1,
    "available_before_order_rate": 0.0,
    "mean_latency_ms": 1672.0,
    "cache_hits": 0,
    "json_or_schema_errors": 0,
    "completed_s1_matches": 1,
    "s1_comparison_net_usd": -22.0,
    "s2_executable_estimate_status": "ESTIMATED_CONDITIONAL_ON_S1_CANDIDATES",
    "s2_net_usd": 0.0,
    "matched_loss_avoided_usd": 22.0,
    "matched_profit_missed_usd": 0,
    "timely_loss_avoided_usd": 0,
    "timely_profit_missed_usd": 0,
    "repeated_independent_inference_consistency": "NOT_MEASURED_CACHE_REUSE_IS_NOT_NEW_INFERENCE",
    "json_or_schema_error_rate": 0.0,
    "schema_and_citation_valid_rate": 1.0
  }
}
```
