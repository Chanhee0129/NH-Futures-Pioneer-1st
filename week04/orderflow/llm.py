"""실제 Claude 판단. week04 llm_decision.anthropic_provider.complete_messages(1회 전송·재전송 없음)를 사용한다.

결정: ENTER_LONG / ENTER_SHORT / NO_TRADE / HOLD / EXIT
- 후보 검토(포지션 없음): ENTER_LONG·ENTER_SHORT·NO_TRADE만 유효
- 보유 중: HOLD·EXIT만 유효
호출 실패·형식 오류 시: 진입은 NO_TRADE, 보유 중은 HOLD(규칙 기반 손절·시간청산은 계속 작동).
"""
from __future__ import annotations

import sys
import time

from .nh import WEEK04

TRADING = WEEK04 / "trading"
if str(TRADING) not in sys.path:
    sys.path.insert(0, str(TRADING))

from llm_decision.anthropic_provider import complete_messages, AnthropicProviderError  # noqa: E402

DECISIONS = ("ENTER_LONG", "ENTER_SHORT", "NO_TRADE", "HOLD", "EXIT")
ENTRY_ALLOWED = ("ENTER_LONG", "ENTER_SHORT", "NO_TRADE")
POSITION_ALLOWED = ("HOLD", "EXIT")

SCHEMA = {
    "type": "object",
    "properties": {
        "decision": {"type": "string", "enum": list(DECISIONS)},
        "confidence": {"type": "number", "description": "0~1"},
        "reason": {"type": "string", "description": "한국어 2문장 이내"},
    },
    "required": ["decision", "confidence", "reason"],
    "additionalProperties": False,
}

SYSTEM = """너는 한국 국내선물(미니코스피200) 단기 주문장 수급 전략의 매매 검토자다.
가설(Persistent Order Flow Pressure): 기관의 분할 주문·유동성 수요가 5단계 호가 잔량 불균형을 여러 분 지속시키고,
이것이 수 분 단위 가격에 영향을 줄 수 있다. 이 가설과 임계값(+/-0.3, 3개 1분 구간)은 검증되지 않은 시험 설정이다
(EXPLORATORY_UNVALIDATED). 과거 호가 데이터가 없어 수익성은 입증되지 않았다.

입력 JSON의 실제 수신 호가·불균형·스프레드·비용·보유 상태를 보고 하나만 결정한다.
- state=FLAT: allowed_decisions 중 ENTER_LONG, ENTER_SHORT, NO_TRADE. 후보 방향과 반대 진입은 하지 않는다.
  불균형이 약해지는 중이거나, 가격이 이미 불균형 방향으로 크게 움직였거나, 스프레드·비용이 기대 움직임 대비 크면 NO_TRADE.
- state=IN_POSITION: HOLD 또는 EXIT. 불균형이 보유 방향과 반대로 돌아섰거나 소멸했으면 EXIT.
위험 한도(손절·최대보유 10분·강제청산)는 별도 규칙이 집행하므로 그것을 대신하려 하지 마라.
reason은 수치 근거를 포함해 한국어 2문장 이내로 쓴다."""


class ClaudeDecider:
    def __init__(self, api_key: str, *, model="claude-sonnet-5-5", timeout=45.0, effort="low"):
        self.api_key, self.model, self.timeout, self.effort = api_key, model, timeout, effort
        self.calls = 0

    def __call__(self, payload: dict) -> dict:
        allowed = payload["allowed_decisions"]
        fallback = "NO_TRADE" if "NO_TRADE" in allowed else "HOLD"
        started = time.monotonic()
        self.calls += 1
        try:
            result = complete_messages(api_key=self.api_key, system=SYSTEM, payload=payload, schema=SCHEMA,
                                       model=self.model, timeout=self.timeout, max_output_tokens=2048,
                                       effort=self.effort)
        except AnthropicProviderError as exc:
            return {"decision": fallback, "confidence": 0.0, "reason": "llm_error:" + exc.code,
                    "valid": False, "source": "fallback", "latency_s": round(time.monotonic() - started, 2)}
        out = result.output if isinstance(result.output, dict) else {}
        decision = out.get("decision")
        valid = decision in allowed
        return {"decision": decision if valid else fallback,
                "raw_decision": decision,
                "confidence": out.get("confidence"), "reason": str(out.get("reason", ""))[:400],
                "valid": valid, "source": "claude", "model": result.model,
                "usage": result.usage, "cost_usd": result.estimated_cost_usd,
                "latency_s": round(result.latency_seconds, 2)}
