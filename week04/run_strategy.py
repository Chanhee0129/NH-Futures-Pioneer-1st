"""Week04 실행 진입점: BACKTEST / SHADOW / DEMO / HALTED.

    python -X utf8 week04/run_strategy.py --mode BACKTEST
    python -X utf8 week04/run_strategy.py --mode SHADOW
    python -X utf8 week04/run_strategy.py --mode DEMO --confirm-demo-orders

BACKTEST  저장된 분봉과 고정된 팩터 제안만 사용한다. 네트워크·주문 없음.
SHADOW    실제 NH 시세로 신호를 만들고 가상 체결만 기록한다. NH 주문 없음.
DEMO      NH 국내 모의계좌에 주문한다. 아래 조건을 모두 만족해야 시작한다.
          1) 설정 파일의 mode가 DEMO이고 demo.orders_approved 승인 기록이 있음
          2) 선정 전략(selected_strategy.json)의 live_mode가 DEMO_ELIGIBLE
          3) 엔진 설정의 한도가 risk 한도 이내
          4) --confirm-demo-orders
          5) week04/.env의 WEEK04_MAX_POSITION_LOSS_KRW가 risk.max_loss_per_trade_krw와 같음
HALTED    DEMO와 같은 조건으로 시작하되 첫 순간부터 신규 진입을 막는다. 보유 포지션의
          손절·시간청산·운영자 청산만 수행한다(청산 주문도 주문이므로 승인 기록이 필요하다).
실계좌 환경은 지원하지 않는다.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

import yaml

WEEK04 = Path(__file__).resolve().parent
if str(WEEK04.parent) not in sys.path:
    sys.path.insert(0, str(WEEK04.parent))


def load_config(path):
    config = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if not isinstance(config, dict) or config.get("mode") not in ("BACKTEST", "SHADOW", "DEMO", "HALTED"):
        raise ValueError("설정의 mode는 BACKTEST, SHADOW, DEMO, HALTED 중 하나여야 합니다.")
    if config.get("environment") != "DEMO":
        raise ValueError("environment는 DEMO만 허용합니다. 실계좌는 실행 대상이 아닙니다.")
    return config


def limit_violations(engine, risk):
    """엔진 설정이 승인된 위험 한도보다 느슨한 항목을 돌려준다."""
    stock = engine.get("stock") or engine.get("naver") or {}
    index = engine.get("index") or {}
    checks = [
        ("max_gross_notional", engine.get("max_gross_notional"), risk["max_gross_notional_krw"], "max"),
        ("stock.max_contracts", stock.get("max_contracts"), risk["max_contracts"]["stock"], "max"),
        ("index.max_contracts", index.get("max_contracts"), risk["max_contracts"]["index"], "max"),
        ("max_hedge_error", engine.get("max_hedge_error"), risk["max_hedge_error"], "max"),
        ("max_holding_seconds", engine.get("max_holding_seconds"), risk["max_holding_seconds"], "max"),
        ("max_quote_age_seconds", engine.get("max_quote_age_seconds"), risk["max_quote_age_seconds"], "max"),
        ("max_quote_skew_seconds", engine.get("max_quote_skew_seconds"), risk["max_quote_skew_seconds"], "max"),
        ("stop_z", engine.get("stop_z"), risk["stop_z"], "max"),
        ("slippage_ticks", engine.get("slippage_ticks"), risk["slippage_ticks"], "min"),
        ("cost_buffer", engine.get("cost_buffer"), risk["cost_buffer"], "min"),
        ("entry_z", engine.get("entry_z"), risk["entry_z"], "min"),
    ]
    problems = []
    for name, actual, limit, kind in checks:
        if actual is None:
            problems.append(f"{name}: 엔진 설정에 값이 없습니다")
        elif (kind == "max" and actual > limit) or (kind == "min" and actual < limit):
            problems.append(f"{name}: 엔진 {actual} / 한도 {limit}")
    return problems


def env_value(path, key):
    """KEY=VALUE 형식 환경 파일에서 비밀이 아닌 한 항목만 읽는다. 없으면 None."""
    try:
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            name, _, value = line.partition("=")
            if name.strip() == key and value.strip():
                return value.strip()
    except OSError:
        pass
    return None


def demo_blockers(config, selected, engine, confirmed, *, mode="DEMO", position_loss_limit=None):
    """DEMO(또는 HALTED) 주문을 막는 사유 목록. 비어 있어야 시작한다."""
    blockers = []
    if config["mode"] != mode:
        blockers.append(f"설정 파일의 mode가 {mode}가 아닙니다")
    try:
        loss_limit = None if position_loss_limit is None else float(position_loss_limit)
    except ValueError:
        loss_limit = None
    if loss_limit != float(config["risk"]["max_loss_per_trade_krw"]):
        blockers.append("week04/.env의 WEEK04_MAX_POSITION_LOSS_KRW가 risk.max_loss_per_trade_krw와 다릅니다")
    if engine.get("baseline_min_coverage") is None:
        blockers.append("엔진 설정에 baseline_min_coverage가 없습니다(백테스트와 다른 기준선 정의)")
    approval = config.get("demo") or {}
    if approval.get("orders_approved") is not True or not approval.get("approved_by") \
            or not approval.get("approved_at") or not approval.get("approved_scope"):
        blockers.append("demo.orders_approved 승인 기록(승인자·시각·범위)이 없습니다")
    if not confirmed:
        blockers.append("--confirm-demo-orders가 없습니다")
    if selected is None:
        blockers.append("selected_strategy.json이 없습니다")
    elif mode == "DEMO" and selected.get("live_mode") != "DEMO_ELIGIBLE":
        blockers.append(f"선정 전략의 live_mode가 {selected.get('live_mode')}입니다: {selected.get('reason')}")
    elif mode == "DEMO" and selected.get("strategy_id") != "baseline_zscore":
        blockers.append("엔진에 연결된 전략은 baseline_zscore뿐입니다. 선정된 팩터 전략은 SHADOW 기록만 지원합니다")
    blockers.extend(limit_violations(engine, config["risk"]))
    return blockers


def main(argv=None):
    parser = argparse.ArgumentParser(description="Week04 국내 스프레드 전략 실행 (BACKTEST/SHADOW/DEMO)")
    parser.add_argument("--mode", choices=("BACKTEST", "SHADOW", "DEMO", "HALTED"), required=True)
    parser.add_argument("--config", default=str(WEEK04 / "config" / "domestic_demo.yaml"))
    parser.add_argument("--confirm-demo-orders", action="store_true")
    parser.add_argument("--llm-reviewer", choices=("mock", "configured"),
                        help="SHADOW의 장중 검토자. 기본 mock(Quant Only), configured는 실제 Claude 호출")
    parser.add_argument("--prefix", help="결과 폴더 접두사")
    args = parser.parse_args(argv)
    try:
        config = load_config(args.config)
    except (OSError, ValueError, yaml.YAMLError) as exc:
        print(f"설정 오류: {exc}", file=sys.stderr)
        return 2
    if args.mode in ("DEMO", "HALTED") and config["mode"] != args.mode:
        print(f"설정 파일의 mode가 {args.mode}가 아니므로 DEMO 주문 경로를 시작하지 않습니다.", file=sys.stderr)
        return 2
    selected_path = WEEK04 / config["selected_strategy"]
    selected = json.loads(selected_path.read_text(encoding="utf-8")) if selected_path.exists() else None
    if args.mode == "BACKTEST":
        from week04.research import pipeline
        source = pipeline.RESULTS / f"research_{config['pair']}"
        replay = source / "llm_proposals_20261112.json"
        tick_bps = (selected or {}).get("cost_model", {}).get("leg_a_tick_bps_today")
        price = 209000.0 if not tick_bps else round(500 / tick_bps * 1e4, -3)
        pipeline.research(config["pair"], a_price_today=price, use_llm=False,
                          replay=str(replay) if replay.exists() else None,
                          out_dir=pipeline.RESULTS / f"backtest_{config['pair']}")
        return 0
    engine_path = WEEK04 / config["engine_config"]
    if not engine_path.is_file():
        print(f"당일 엔진 설정이 없습니다: {engine_path}", file=sys.stderr)
        return 2
    engine = json.loads(engine_path.read_text(encoding="utf-8"))
    from week04 import supervisor
    session, risk = config["session"], config["risk"]
    common = ["--config", str(engine_path), "--until", session["supervisor_until"],
              "--entry-cutoff", session["entry_cutoff"], "--max-restarts", str(session["max_restarts"])]
    if args.mode == "SHADOW":
        problems = limit_violations(engine, risk)
        if problems:
            print("경고: 엔진 설정이 위험 한도와 다릅니다(SHADOW는 주문하지 않으므로 계속):", *problems, sep="\n  ")
        return supervisor.main(["--mode", "SHADOW", "--llm-provider", args.llm_reviewer or "mock",
                                "--prefix", args.prefix or "shadow", *common])
    blockers = demo_blockers(config, selected, engine, args.confirm_demo_orders, mode=args.mode,
                             position_loss_limit=env_value(WEEK04 / ".env", "WEEK04_MAX_POSITION_LOSS_KRW"))
    if blockers:
        print("DEMO 주문을 시작하지 않습니다:", *blockers, sep="\n  - ", file=sys.stderr)
        return 3
    extra = ["--halt-entries"] if args.mode == "HALTED" else []
    return supervisor.main(["--mode", "DEMO", "--demo-orders", "--llm-provider", "configured",
                            "--daily-loss-limit", str(risk["daily_loss_limit_krw"]),
                            "--prefix", args.prefix or args.mode.lower(), *extra, *common])


if __name__ == "__main__":
    raise SystemExit(main())
