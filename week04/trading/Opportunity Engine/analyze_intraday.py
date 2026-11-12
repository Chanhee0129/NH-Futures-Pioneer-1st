"""저장 일봉·분봉으로 수렴 사건을 분석한다. API 접속 없이 실행한다."""
from __future__ import annotations

import argparse
from collections import defaultdict
import csv
from datetime import datetime, timedelta, time
import hashlib
import json
from pathlib import Path

from opportunity.intraday_study import analyze_session
from opportunity.models import EngineConfig, KST, MarketLeg, PairSnapshot, parse_time


def read_json(path):
    path = Path(path)
    if path.stat().st_size > 16 * 1024 * 1024:
        raise ValueError("분석 입력 파일이 너무 큽니다.")
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError("분석 입력은 JSON 객체여야 합니다.")
    return value


def source_record(path):
    path = Path(path)
    return {"path": str(path.resolve()), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def load_warmup(path, config):
    path = Path(path)
    report = read_json(path)
    history = report.get("history", {})
    if (report.get("history_loaded") is not True or history.get("status") != "ready"
            or history.get("source") != "NH_DOMESTIC_DEMO_REST"
            or history.get("volume_semantics") != "per_bar_verified_against_websocket"
            or history.get("time_label") not in ("start", "end")):
        raise ValueError("실제 웹소켓과 대조한 과거 초기 공급 보고서가 필요합니다.")
    data_path = path.with_name("warmup_history.jsonl")
    if data_path.stat().st_size > 16 * 1024 * 1024:
        raise ValueError("분봉 파일이 너무 큽니다.")
    rows = [PairSnapshot.from_dict(json.loads(line)) for line in data_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if not rows or len(rows) != history.get("loaded_bars"):
        raise ValueError("검증 보고서와 분봉 건수가 다릅니다.")
    if (rows[0].naver.bar_end.isoformat() != history.get("first_bar_end")
            or rows[-1].naver.bar_end.isoformat() != history.get("last_bar_end")):
        raise ValueError("검증 보고서와 분봉 기간이 다릅니다.")
    return rows, {"minute_semantics_verified": True,
                  "validation_scope": "minute_label_and_volume_matched_to_saved_websocket_samples",
                  "historical_data_downloaded_after_evaluation_window": True,
                  "sources": [source_record(path), source_record(data_path)]}


def load_range(path, config):
    path = Path(path)
    report = read_json(path)
    if report.get("source") != "NH_DOMESTIC_DEMO_REST" or not isinstance(report.get("raw_chart_rows"), dict):
        raise ValueError("두 레그의 저장된 과거 분봉 범위 보고서가 필요합니다.")
    legs = []
    for instrument in (config.naver, config.index):
        values = {}
        for raw in report["raw_chart_rows"].get(instrument.symbol, []):
            if raw["symbol"] != instrument.symbol:
                raise ValueError("범위 보고서의 종목이 다릅니다.")
            label = parse_time(raw["label_time"])
            # 11/9에서 검증한 시작 시각 해석을 다른 날짜에 가정한 탐색 자료다.
            stamp = label + timedelta(seconds=60)
            leg = MarketLeg(instrument.symbol, stamp, float(raw["close"]), float(raw["volume"]))
            if stamp in values and values[stamp] != leg:
                raise ValueError("범위 보고서에 충돌하는 중복 분봉이 있습니다.")
            if leg.volume > 0 and time(9, 1) <= stamp.time() <= time(15, 45):
                values[stamp] = leg
        legs.append(values)
    if any(not leg for leg in legs):
        raise ValueError("범위 보고서에 양수 거래량 분봉 두 레그가 필요합니다.")
    collected = parse_time(report.get("completed_at", report["as_of"]))
    rows = [PairSnapshot(collected, "recorded_market", "NH_DOMESTIC_DEMO_REST", legs[0][stamp], legs[1][stamp])
            for stamp in sorted(legs[0].keys() & legs[1].keys())]
    return rows, {"minute_semantics_verified": False,
                  "validation_scope": "provisional_raw_range_rows",
                  "assumed_label_shift_seconds": 60,
                  "volume_semantics": "positive_reported_volume_only",
                  "historical_data_downloaded_after_evaluation_window": True,
                  "sources": [source_record(path)]}


def _number(value, digits=3):
    return "—" if value is None else f"{value:.{digits}f}"


def markdown_report(report):
    lines = ["# 장중 스프레드 수렴 탐색", "",
             "저장된 분봉 종가에서 괴리 발생 후 가격이 고정 목표로 돌아오는지 관찰한 결과다. 실제 주문·체결·손익 또는 수익률 백테스트가 아니다.", "",
             "## 적용한 규칙", "",
             f"- 평가일 이전 일봉만으로 베타를 추정하고 당일 고정했다. 최대 {report['rules']['beta_window']}개 수익률 중 확보된 표본으로 탐색했으며, 운용 표본 기준은 낮추지 않았다.",
             f"- 같은 날 연속된 이전 {report['rules']['baseline_window']}개 분봉으로 평균·표준편차를 계산했다. 현재 분봉은 기준 계산에서 제외했다.",
             f"- {report['rules']['entry_z']} ≤ |z| < {report['rules']['stop_z']}에서 사건을 시작했다. 평균·표준편차·베타·기준가격·목표·손절선을 그 시점에 고정했다.",
             f"- 이후 분봉 종가가 목표 {report['rules']['exit_z']}에 도달하거나 손절 {report['rules']['stop_z']}을 넘는지 관찰했다. 최대 {report['rules']['max_holding_seconds']//60}분, {report['rules']['flatten_time']}까지 관찰한다.",
             f"- 진입은 {report['rules']['entry_start']}~{report['rules']['entry_cutoff']} 미만에만 가능하다. 한 번에 사건 하나만 관찰하고 |z| ≤ {report['rules']['rearm_z']} 복귀와 재준비 시간을 적용했다.",
             "- 시세가 끊기면 보유 사건을 미관측 종료로 분류하고 기준 표본을 다시 준비했다. 자료 마지막에서 열린 사건도 미관측으로 분류했다.",
             "- 첫 공통 분봉 종가를 당일 고정 기준가격으로 사용했다. 실제 계약 수·승수·호가·수수료·슬리피지는 적용하지 않았다.", "",
             "## 관측 결과", "",
             "| 평가일 | 자료 | 분봉 | 평가 봉 | 베타 | R² | 사건 | 목표 | 손절 | 시간 종료 | 미관측 |",
             "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for session in report["sessions"]:
        s, fit = session["summary"], session["calibration"]
        c = s["outcome_counts"]
        quality = "시각·거래량 대조" if session["quality"]["minute_semantics_verified"] else "잠정 시각 해석"
        lines.append(f"| {session['date']} | {quality} | {session['bars']} | {s['evaluated_bars']} | {_number(fit.get('beta'),6)} | {_number(fit.get('r_squared'),6)} | {s['total_excursions']} | {c.get('target',0)} | {c.get('stop',0)} | {c.get('timeout',0)+c.get('session_end',0)} | {s['censored_excursions']} |")
    lines.extend(["", "목표 도달은 진입 시 고정한 평균의 해당 방향 ±0.5 표준편차 선을 종가가 통과했다는 뜻이다. 평균 자체(0)까지 돌아왔다는 뜻은 아니다. 분봉 사이의 고가·저가가 없어 분 내부의 목표·손절 선후 관계는 알 수 없다.", "",
                  "## 사건별 관측", "",
                  "| 평가일 | 시작 | 마지막 관측 | 방향 | 결과 | 관측 분 | 최대 불리 이동(bp) | 종료 시 유리 이동(bp) |",
                  "| --- | --- | --- | --- | --- | ---: | ---: | ---: |"])
    outcomes = {"target": "목표 도달", "stop": "손절선 도달", "timeout": "30분 종료",
                "session_end": "장중 종료시각", "censored_gap": "시세 공백", "censored_end": "자료 종료"}
    for session in report["sessions"]:
        for event in session["excursions"]:
            direction = "NAVER 매도·지수 매수" if event["direction"] == "SHORT_SPREAD" else "NAVER 매수·지수 매도"
            lines.append(f"| {session['date']} | {parse_time(event['entry_time']):%H:%M} | {parse_time(event['last_observed_time']):%H:%M} | {direction} | {outcomes[event['outcome']]} | {event['hold_seconds']/60:.0f} | {event['max_adverse_bps']:.2f} | {event['spread_change_bps']:.2f} |")
    if not any(session["excursions"] for session in report["sessions"]):
        lines.append("| — | — | — | — | 관측 사건 없음 | — | — | — |")
    lines.extend(["", "bp는 고정 기준가격으로 정규화한 베타 조정 스프레드의 변화량(1bp=0.0001)이며, 계좌 수익률이나 원화 손익이 아니다. 미관측 사건의 마지막 값은 청산 체결이 아니다.", "",
                  "## 적용 한계", "",
                  "- 시각을 대조한 당일 자료와 시각 해석이 잠정인 전일 자료는 분리했다. 전체 거래일 달력, 과거 데이터 개정·실제 당시 수신 가능 시각은 독립 검증하지 않았다.",
                  "- 제한된 날짜의 탐색 결과이고, 60개 일간 수익률 조건·실행 호가·비용 검증을 통과한 거래 후보가 아니다. 실제 엔진과 설정 파일은 변경하지 않았다.",
                  "- 작은 표본에서 목표에 도달한 비율은 전략 승률이 아니다. 평균회귀나 비용 차감 후 수익성의 증거로 단정하지 않는다.", "",
                  "## 베타와 운용 조건", ""])
    for session in report["sessions"]:
        fit = session["calibration"]
        lines.append(f"- {session['date']}: 종가 {fit['first_price_date']}~{fit['last_price_date']}, 수익률 {fit['samples']}개. 운용 미충족 사유: {', '.join(session['operational_eligibility']['reasons'])}.")
    lines.extend(["", "`report.json`에 원본 경로·SHA-256·규칙·각 시점 통계·사건 상세를 기록했다. 날짜별 `observations_*.csv`와 `excursions_*.csv`에서도 확인할 수 있다. 이번 실행의 시장 API 요청·주문·체결은 모두 0회다.", ""])
    return "\n".join(lines)


def execute(args):
    config = EngineConfig.from_dict(read_json(args.config))
    if config.bar_seconds != 60:
        raise ValueError("이번 저장 분봉 분석은 60초 봉만 지원합니다.")
    daily = read_json(args.daily_report)
    if daily.get("source") != "NH_DOMESTIC_DEMO_REST":
        raise ValueError("국내 모의 REST 일봉 보고서가 필요합니다.")
    if not args.warmup_report and not args.range_report:
        raise ValueError("저장 분봉 보고서가 하나 이상 필요합니다.")
    sessions, used_days = [], set()
    for path, loader in ((args.warmup_report, load_warmup), (args.range_report, load_range)):
        if not path:
            continue
        rows, quality = loader(path, config)
        by_day = defaultdict(list)
        for row in rows:
            by_day[row.naver.bar_end.date()].append(row)
        for day, day_rows in sorted(by_day.items()):
            if day in used_days:
                raise ValueError("같은 날짜의 서로 다른 분봉 보고서는 한 번에 합치지 않습니다.")
            used_days.add(day)
            sessions.append(analyze_session(day_rows, daily, config, quality=quality))
    if not sessions:
        raise ValueError("평가할 공통 분봉이 없습니다.")
    report = {"mode": "offline_intraday_spread_study", "execution_mode": "none",
              "created_at": datetime.now(KST).isoformat(), "market_api_requests": 0,
              "orders_sent": 0, "fills_generated": 0, "operational_config_changed": False,
              "daily_source": source_record(args.daily_report), "config_source": source_record(args.config),
              "rules": config.to_dict(), "sessions": sorted(sessions, key=lambda s: s["date"])}
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=False)
    (output / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)+"\n", encoding="utf-8")
    (output / "report.md").write_text(markdown_report(report), encoding="utf-8")
    for session in report["sessions"]:
        for kind in ("observations", "excursions"):
            values = session[kind]
            if values:
                with (output / f"{kind}_{session['date']}.csv").open("w", encoding="utf-8-sig", newline="") as file:
                    writer = csv.DictWriter(file, fieldnames=list(values[0]))
                    writer.writeheader()
                    writer.writerows(values)
    return report


def main():
    parser = argparse.ArgumentParser(description="저장된 일봉·분봉의 수렴 탐색. API·주문 없음.")
    parser.add_argument("--config", required=True)
    parser.add_argument("--daily-report", required=True)
    parser.add_argument("--warmup-report")
    parser.add_argument("--range-report")
    parser.add_argument("--output", required=True, help="새 결과 폴더. 기존 폴더는 덮어쓰지 않음")
    args = parser.parse_args()
    report = execute(args)
    print(json.dumps({"output": str(Path(args.output).resolve()), "mode": report["mode"],
                      "orders_sent": 0, "sessions": [{"date": s["date"], "calibration": s["calibration"],
                                                       **s["summary"]} for s in report["sessions"]]}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
