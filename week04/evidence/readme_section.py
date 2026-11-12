"""Write the close-run section of week04/README.md from the summary files (offline).

The section sits between two markers so it can be regenerated without touching the rest:
    <!-- close-run:start --> ... <!-- close-run:end -->

    python -X utf8 -m week04.evidence.readme_section --day 20261112 [--notes notes.md]
"""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

from week04.evidence.capture import EVIDENCE, WEEK04
from week04.evidence.summary import money, table

START, END = "<!-- close-run:start -->", "<!-- close-run:end -->"
README = WEEK04 / "README.md"


def _captions():
    path = EVIDENCE / "README_figure_captions.md"
    out = []
    for line in path.read_text(encoding="utf-8").splitlines() if path.exists() else []:
        if line.startswith("- `week04/screenshots/") and "` — " in line:
            file, caption = line[3:].split("` — ", 1)
            out.append((file.replace("week04/", ""), caption))
    return out


def section(day, notes=""):
    summary = json.loads((EVIDENCE / "close_run_summary.json").read_text(encoding="utf-8"))
    ops, signals, split = summary["operation"], summary["signals"], summary["trades"]
    account, stages = summary["account_reconciliation"], summary["stages_completed"]
    with (EVIDENCE / "evidence_manifest.csv").open(encoding="utf-8-sig") as stream:
        manifest = [row for row in csv.DictReader(stream)]
    raw = [row for row in manifest if row["file_exists"] == "True" and not row["file_name"].startswith("curated/")]
    stamp = summary["date"]
    done = [name for name, value in stages.items() if value]
    lines = [START, "", f"## 19. 장 마감 운영과 증거자료 ({stamp})", "",
             f"> 전략은 구현·검증을 마쳤지만 **자동매매 전략으로 선정된 것은 없다**(18장까지의 결론 그대로). "
             f"그래도 이 시스템은 NH 국내 DEMO에서 **주문 → 체결 → 청산 → 계좌 대사**를 끝까지 수행할 수 있다. "
             f"이를 장중 `SHADOW` 운영과 **운영자 승인 검증 거래 {split['validation']['trades']}건**으로 확인했고, "
             f"근거는 실제 화면 캡처·실제 API 응답·계좌 대사다. 완료 단계: {', '.join(f'`{name}`' for name in done)}.", "",
             "이 장의 수치는 모두 `python -X utf8 -m week04.evidence.summary --day " + day + "` 가 기록 파일에서 계산한 값이다. "
             "가짜 화면·주문·체결은 만들지 않았다. ‘화면’은 두 종류뿐이다: (1) 자체 운영 대시보드의 실제 캡처, "
             "(2) 읽기 전용 API 응답·실행 원장을 표로 옮긴 화면(머리말에 증권사 HTS 화면이 아님을 명시).", "",
             "### 19.1 거래를 두 종류로 구분", "",
             table(["구분", "뜻", "오늘", "순손익", "전략 성과 포함"],
                   [("A. 전략 신호 거래 (`trade_category=strategy`)", "선정 게이트를 통과한 전략이 낸 주문",
                     f"{split['strategy']['trades']}건 (주문 {split['strategy']['orders']}건)", money(split["strategy"]["net_krw"]) + "원", "예"),
                    ("B. 운영자 승인 검증 거래 (`trade_category=validation`)", "주문·체결·청산 경로와 증거 확보용, 최소 수량·즉시 청산",
                     f"{split['validation']['trades']}건 (주문 {split['validation']['orders']}건)", money(split["validation"]["net_krw"]) + "원", "**아니오**")]), "",
             "`results/evidence/trade_log_enriched.csv`와 `trades/<거래 ID>/trade.json`의 모든 거래에는 `trade_category`, "
             "`counts_for_strategy_performance`, `counts_for_execution_evidence`가 있다. 기존 `results/cost_aware/demo_trades.csv`는 "
             "같은 거래를 `purpose = order_path_verification`으로 구분한다. 두 손익은 어디에서도 합산하지 않는다.", "",
             "### 19.2 표 A. 일일 운영 요약", ""]
    md = (EVIDENCE / "close_run_summary.md").read_text(encoding="utf-8")
    grab = lambda title: md.split(title, 1)[1].split("## ", 1)[0].strip() if title in md else ""
    lines += [grab("## 표 A. 일일 운영 요약"), "", "### 19.3 그림", ""]
    for file, caption in _captions():
        lines += [f"![{caption.split('.')[0]}.]({file})", "", f"*{caption}*", ""]
    lines += ["패널은 `week04/evidence/figures.py`가 기록 자료만으로 만든다. 차트는 기록된 1분봉으로 그린 것이며 증권사 화면을 흉내 내지 않는다.", "",
              "### 19.4 표 B. 이벤트 증거 목록 (원본 캡처)", "",
              table(["이벤트 시각", "캡처 시각", "이벤트", "파일", "구분", "설명"],
                    [(row["event_at"][11:19], row["captured_at"][11:19], row["event_type"], f"[{Path(row['file_name']).name}](screenshots/{row['file_name']})",
                      "검증" if row["operator_approved_demo_validation"] == "True" else "운영", row["caption"]) for row in raw]), "",
              "이벤트 시각과 캡처 시각이 다른 행은 저장된 실행 원장·계좌 응답으로 그 이벤트의 화면을 나중에 만든 것이다(오전 검증 거래). "
              "전체 목록(정리 패널 포함, 필드: file_name, captured_at, instrument_a, instrument_b, month, event_type, strategy_trade, "
              "operator_approved_demo_validation, caption, related_order_id, related_trade_id, notes): "
              "[results/evidence/evidence_manifest.csv](results/evidence/evidence_manifest.csv).", "",
              "### 19.5 표 C. 거래 상세", "", grab("## 표 C. 거래 상세"), "",
              "### 19.6 손익과 계좌 대사", "",
              table(["항목", "값"],
                    [("시작 ↔ 종료 조회", f"{str(account['start_taken_at'])[:19]} ↔ {str(account['end_taken_at'])[:19]}"),
                     ("종료 시 보유 / 미체결", f"{account['open_positions_at_end']} / {account['pending_orders_at_end']}"),
                     ("계좌 주문내역 건수 / 실행 원장 주문 수", f"{account['order_history_count_at_end']} / {account['orders_in_trade_ledger']}"),
                     ("계좌 현금 변화", money(account["cash_change_krw"]) + "원"),
                     ("원장 체결가로 계산한 순손익", money(account["net_computed_from_trades_krw"]) + "원"),
                     ("차이", f"{account['account_minus_computed_krw']}원"),
                     ("전략 손익 / 검증 거래 손익", f"{money(account['strategy_pnl_krw'])}원 / {money(account['validation_pnl_krw'])}원"),
                     ("대사 결과", "일치" if account["reconciled"] else "불일치 또는 미완료")]), "",
              "원본: [results/evidence/account_reconciliation_end.json](results/evidence/account_reconciliation_end.json).", ""]
    if notes:
        lines += [notes.strip(), ""]
    lines += ["### 19.8 산출물과 재현", "",
              "| 파일 | 내용 |", "|---|---|",
              "| `results/evidence/close_run_summary.json` · `.md` | 일일 운영 요약, 표 A–C |",
              "| `results/evidence/trade_log_enriched.csv` | 거래별 구분 플래그·체결가·손익·대사 |",
              "| `results/evidence/shadow_signal_log.csv` | 분봉별 Z, 엔진 판정, 비용 차감 값 |",
              "| `results/evidence/evidence_manifest.csv` · `screenshots_manifest.jsonl` | 증거 파일 목록 |",
              "| `results/evidence/account_reconciliation_end.json` | 장 마감 계좌 대사 |",
              "| `results/evidence/run_status_{start,mid,end}.json` | 시작·중간·종료 상태 |",
              "| `results/evidence/operator_halt_persistence.json` | 신규 진입 중지의 재시작 후 유지 기록 |",
              "| `results/evidence/trades/<거래 ID>/trade.json` | 거래 1건의 증거 묶음 |",
              "| `results/evidence/README_figure_captions.md` | 그림 캡션 초안 |",
              "| `screenshots/close_run/` · `screenshots/curated/` | 원본 캡처 · 정리 패널 |", "",
              "```bash", "python -X utf8 -m week04.evidence.summary --day " + day + "        # 요약·거래 로그·증거 목록 (오프라인)",
              "python -X utf8 -m week04.evidence.figures --day " + day + "        # 정리 패널 6장 (오프라인)",
              "python -X utf8 -m week04.evidence.readme_section --day " + day + " # 이 장 다시 쓰기", "```", "", END]
    return chr(10).join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description="README의 close-run 장 생성")
    parser.add_argument("--day", required=True)
    parser.add_argument("--notes", help="19.7 운영 경험·한계 문단이 든 Markdown 파일")
    args = parser.parse_args(argv)
    notes = Path(args.notes).read_text(encoding="utf-8") if args.notes else ""
    text, body = README.read_text(encoding="utf-8"), section(args.day, notes)
    if START in text and END in text:
        text = text.split(START, 1)[0] + body + text.split(END, 1)[1]
    else:
        anchor = chr(10) + "## 결과 파일"
        text = text.replace(anchor, chr(10) + body + chr(10) + anchor, 1) if anchor in text else text.rstrip() + chr(10) * 2 + body + chr(10)
    README.write_text(text, encoding="utf-8")
    print("README updated", len(body))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
