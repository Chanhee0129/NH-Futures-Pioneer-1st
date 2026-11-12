"""기존 시장 설정으로 규칙 매매와 선택적인 Claude 검토를 실행한다."""
from __future__ import annotations

import argparse
import importlib.util
import json
from pathlib import Path
import sys

BASE = Path(__file__).resolve().parent


def arguments(argv=None):
    parser = argparse.ArgumentParser(description="스프레드 매매 통합 실행. 기본은 LLM 검토·실제 시세·가상 주문입니다.")
    parser.add_argument("--demo-orders", action="store_true", help="진입 조건 확인 후 NH 국내 모의계좌에 주문")
    llm = parser.add_mutually_exclusive_group()
    llm.add_argument("--llm", dest="llm_enabled", action="store_true", help="Claude 검토 사용(기본값)")
    llm.add_argument("--no-llm", dest="llm_enabled", action="store_false", help="LLM·뉴스 수집 없이 규칙 기반으로 실행")
    parser.set_defaults(llm_enabled=True)
    costs = parser.add_mutually_exclusive_group()
    costs.add_argument("--cost-filter", dest="cost_filter_enabled", action="store_true",
                       help="목표 수렴 이익이 예상 비용×배수를 초과해야 진입")
    costs.add_argument("--no-cost-filter", dest="cost_filter_enabled", action="store_false",
                       help="비용 대비 이익 조건을 해제. 비용 기록·다른 매매 규칙은 유지")
    parser.set_defaults(cost_filter_enabled=None)
    parser.add_argument("--duration", type=float, default=23400, help="실행 시간(초), 기본 23400(6시간 30분)")
    parser.add_argument("--config", default=str(BASE/"trading"/"Opportunity Engine"/"config.local.json"))
    parser.add_argument("--env-file", default=str(BASE/".env"))
    parser.add_argument("--use-app-token", action="store_true", help="앱에 저장된 국내 모의 토큰을 시세·계좌 조회·주문에 공유")
    parser.add_argument("--resume-position", action="store_true", help="저장된 모의 포지션의 청산 관리만 재개. 신규 진입·LLM 호출 없음")
    parser.add_argument("--resume-source", help="선택: 복구할 원본 approved_pipeline_demo 결과 폴더")
    parser.add_argument("--llm-evidence", help="선택: 자동 수집 대신 외부 수집기의 증거 JSON 사용")
    parser.add_argument("--llm-risk-config", help="선택: 기존 퀀트 조건 대신 명시한 추가 위험 정책 사용")
    parser.add_argument("--output")
    parser.add_argument("--check-config", action="store_true", help="외부 접속 없이 설정 유무만 검사")
    return parser.parse_args(argv)


def pipeline_arguments(args):
    values = ["run", "--mode", "demo" if args.demo_orders else "paper", "--llm-provider",
              "configured" if args.llm_enabled else "none",
              "--config", str(Path(args.config).resolve()), "--env-file", str(Path(args.env_file).resolve()),
              "--warmup", "--duration", str(args.duration)]
    if args.demo_orders:
        values.append("--demo-orders")
    if getattr(args, "use_app_token", False):
        values.append("--use-app-token")
    cost_filter = getattr(args, "cost_filter_enabled", None)
    if cost_filter is not None:
        values.append("--cost-filter" if cost_filter else "--no-cost-filter")
    for key in ("llm_evidence", "llm_risk_config", "output"):
        if getattr(args, key):
            values.extend(["--"+key.replace("_", "-"), getattr(args, key)])
    return values


def main(argv=None):
    args = arguments(argv)
    sys.path.insert(0, str(BASE.parent))
    sys.path.insert(0, str(BASE/"trading"/"Opportunity Engine"))
    if args.resume_position:
        from opportunity.resume_commands import run_resume
        return run_resume(args, BASE/"trading"/"Opportunity Engine")
    if args.resume_source:
        print("--resume-source는 --resume-position과 함께 사용합니다.", file=sys.stderr)
        return 2
    if not args.llm_enabled and (args.llm_evidence or args.llm_risk_config):
        print("--no-llm에서는 --llm-evidence와 --llm-risk-config를 함께 사용하지 않습니다.", file=sys.stderr)
        return 2
    try:
        exists = Path(args.config).is_file()
        if args.llm_enabled:
            from week04.trading.llm_decision.environment import llm_settings, provider_name
            settings = llm_settings(args.env_file)
            if provider_name(settings) != "anthropic":
                raise ValueError("week04/.env의 WEEK04_LLM_PROVIDER를 anthropic으로 설정하세요.")
            present = bool(settings.get("ANTHROPIC_API_KEY", "").strip())
            if args.check_config:
                print(json.dumps({"llm_enabled": True, "claude_key_present": present,
                                  "market_config_exists": exists,
                                  "model": settings.get("ANTHROPIC_MODEL") or "claude-sonnet-5-5",
                                  "ready_to_start": present and exists, "network_calls": 0,
                                  "notice": "파일·키 유무만 확인했습니다. 인증·시세·자료 수집·주문 검증 결과가 아닙니다."},
                                 ensure_ascii=False, indent=2))
                return 0 if present and exists else 1
            if not present:
                raise ValueError("ANTHROPIC_API_KEY가 비어 있습니다. week04/.env에 입력하세요.")
        elif args.check_config:
            print(json.dumps({"llm_enabled": False, "claude_key_required": False,
                              "market_config_exists": exists, "model": None,
                              "ready_to_start": exists, "network_calls": 0,
                              "notice": "시장 설정 파일 유무만 확인했습니다. NH 인증·시세·주문 검증 결과가 아닙니다."},
                             ensure_ascii=False, indent=2))
            return 0 if exists else 1
        if not exists:
            raise ValueError("시장 설정 파일이 없습니다. --config 경로를 확인하세요.")
    except (OSError, ValueError):
        # 입력 파일 내용이나 인증값이 예외에 섞이지 않도록 공개 메시지만 사용한다.
        message = ("실행 준비 실패: week04/.env의 Claude 설정과 시장 설정 파일을 확인하세요. "
                   "필수 항목은 WEEK04_LLM_PROVIDER=anthropic, ANTHROPIC_API_KEY입니다."
                   if args.llm_enabled else "실행 준비 실패: --config의 시장 설정 파일 경로를 확인하세요.")
        print(message, file=sys.stderr)
        return 2
    spec = importlib.util.spec_from_file_location("opportunity_engine_entrypoint", BASE/"trading"/"Opportunity Engine"/"run.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    previous = sys.argv
    try:
        sys.argv = [str(BASE/"trading"/"Opportunity Engine"/"run.py"), *pipeline_arguments(args)]
        return module.main()
    finally:
        sys.argv = previous


if __name__ == "__main__":
    raise SystemExit(main())
