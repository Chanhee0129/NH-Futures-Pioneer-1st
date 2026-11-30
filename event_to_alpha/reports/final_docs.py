"""Render STATISTICAL_VALIDATION.md and DATA_SOURCE_AUDIT.md from outputs/ (numbers are never typed by hand).

python -m event_to_alpha.reports.final_docs
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd

from event_to_alpha import config as C

O = C.OUT


def md(df: pd.DataFrame, cols: list[str], fmt: dict | None = None) -> str:
    fmt = fmt or {}
    if df is None or df.empty:
        return "_(없음)_\n"
    out = "| " + " | ".join(cols) + " |\n|" + "---|" * len(cols) + "\n"
    for _, r in df.iterrows():
        cells = []
        for c in cols:
            v = r.get(c)
            if c in fmt and v is not None and not (isinstance(v, float) and np.isnan(v)):
                v = fmt[c](v)
            elif isinstance(v, float):
                v = "—" if np.isnan(v) else f"{v:.3f}"
            cells.append(str(v))
        out += "| " + " | ".join(cells) + " |\n"
    return out


def j(name):
    p = O / name
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def stat_validation() -> str:
    base = pd.read_csv(O / "BASELINE_COMPARISON.csv")
    cost = pd.read_csv(O / "TRANSACTION_COST_SENSITIVITY.csv")
    es = pd.read_csv(O / "EVENT_STUDY_RESULTS.csv")
    nest = pd.read_csv(O / "NESTED_COMPARISONS.csv")
    wf = pd.read_csv(O / "WALK_FORWARD_RESULTS.csv")
    reg = pd.read_csv(O / "NIGHT_MARKET_REGIME_RESULTS.csv")
    split = pd.read_csv(O / "EVENT_STUDY_NIGHT_MARKET_SPLIT.csv")
    ge = j("GRAPH_EDGE_STATS.json")
    llm = j("LLM_EXTRACTION_SUMMARY.json")
    pct = lambda v: f"{100 * v:.2f}%"
    f2 = lambda v: f"{v:.2f}"
    s = ["# STATISTICAL_VALIDATION", "",
         f"자동 생성 (`reports/final_docs.py`), 프로토콜 {C.PROTOCOL_VERSION} + 수정 A1·A2. 모든 수치는 `outputs/*.csv|json`에서 읽었다.", "",
         "## 1. 검증 장치", "",
         "| 장치 | 구현 | 위치 |", "|---|---|---|",
         "| 시점별 가용성 | 08:30 KST 컷오프, 미국 종가·공식 발표·헤드라인 공개시각 점검 | POINT_IN_TIME_AUDIT.csv |",
         "| Prefix truncation / 룩어헤드 | 학습은 테스트일 이전 행만, gap_ret 특징 제외(A1) | engine.walk_forward, tests |",
         "| 실제 계약 롤오버 | 모든 수익률을 같은 종목코드 안에서 계산, MAIN=전일 미결제 최대 | data/market.py |",
         "| 시간순 Walk-forward | 확장 창, 21일(뉴스 표본 10일)마다 재적합, alpha 고정 10 | WALK_FORWARD_RESULTS.csv |",
         "| 중첩 수익률 | 주 목표는 비중첩 당일 시가→종가; 5일은 민감도만 | — |",
         "| HAC / 블록 부트스트랩 | 이벤트 스터디 Newey-West(5), Sharpe·차이 정상 블록 부트스트랩(블록 10, 2000회) | — |",
         "| 다중검정 | H1–H3 24개 Holm, 그래프 예측 엣지 Holm | EVENT_STUDY_RESULTS.csv, GRAPH_EDGE_STATS.json |",
         "| 제도 변경 | KRX 자체 야간시장 2025-06-09 전후 분할 | NIGHT_MARKET_REGIME_RESULTS.csv |",
         "| 재사용 데이터 | KRX 2020–2026은 Track 1에서 사용됨 → 신규 보류 표본이라고 주장하지 않음 | RESEARCH_PROTOCOL.json disclosure |", ""]
    s += ["## 2. H1–H3 이벤트 스터디 (전체 정량 기간)", "",
          "기울기 단위: 미 2년물은 bp당 국내 수익률 bp, S&P500은 로그수익률 1(=100%)당 bp. `effect_per_1sd`가 해석하기 쉽다.", "",
          md(es, ["hypothesis", "asset", "target", "event_days", "slope_event_bp_per_unit", "effect_per_1sd_driver_bp", "t", "p_holm", "sign_matches"],
             {"p_holm": lambda v: f"{v:.4f}", "slope_event_bp_per_unit": lambda v: f"{v:.3f}", "effect_per_1sd_driver_bp": lambda v: f"{v:.2f}"}), ""]
    ng = es[es.target == "gap_ret"]
    no = es[es.target == "oc_ret"]
    s += [f"- gap(진입 전 반영): Holm 5% 유의 {int(ng.significant_holm_5pct.sum())}/12, 가설 부호 일치 {int(ng.sign_matches.sum())}/12.",
          f"- oc(진입 후 거래 가능 구간): Holm 5% 유의 {int(no.significant_holm_5pct.sum())}/12. 최소 보정 전 p = {no.p.min():.3f}.", ""]
    s += ["## 3. 예측력 (Walk-forward, 자산 전체)", "",
          md(wf[wf.year.astype(str) == "ALL"], ["sample", "arm", "asset", "n", "oos_r2_vs_zero", "hit_rate", "corr"],
             {"oos_r2_vs_zero": lambda v: f"{v:.4f}", "hit_rate": lambda v: f"{v:.3f}", "corr": lambda v: f"{v:.3f}"}), ""]
    s += ["## 4. 실험군 비교 (C3, 자본 10억)", "",
          md(base, ["sample", "arm", "days", "trades", "no_trade_ratio", "net_return", "gross_return", "net_sharpe", "sharpe_ci90_lo", "sharpe_ci90_hi",
                    "sharpe_first_half", "sharpe_second_half", "max_drawdown", "break_even_bp_per_side", "gate"],
             {"net_return": pct, "gross_return": pct, "max_drawdown": pct, "no_trade_ratio": f2}), ""]
    s += ["## 5. 중첩 비교 (정보 추가 효과)", "",
          md(nest, ["sample", "base", "candidate", "question", "clark_west_t", "clark_west_p", "sharpe_diff_c3", "sharpe_diff_ci90_lo", "sharpe_diff_ci90_hi", "trades_base", "trades_candidate"]), ""]
    piv = cost.pivot_table(index=["sample", "arm"], columns="cost", values="net_sharpe").reset_index()
    s += ["## 6. 거래비용 민감도 (Net Sharpe; 비용 시나리오마다 거래 허들도 같은 비용으로 계산)", "",
          md(piv, ["sample", "arm", "C0", "C1", "C2", "C3", "C4"]), ""]
    s += ["## 7. 야간시장 전후", "", md(reg, ["sample", "arm", "period", "days", "trades", "net_sharpe", "net_return"], {"net_return": pct}), "",
          "단순 회귀(모든 날, 이벤트 상호작용 없음):", "", md(split, ["asset", "driver", "period", "target", "n", "slope", "t", "r2"]), ""]
    pred = [e for e in ge if e.get("edge_id", "").startswith("PRED:")]
    obs = [e for e in ge if e.get("edge_id", "").startswith("OBS:")]
    s += ["## 8. 그래프 엣지 통계", "",
          f"- 관측 연관(gap, 학습 구간): {sum(e['validation_status'] == 'OBSERVED_SIGNIFICANT' for e in obs)}/{len(obs)} 유의, 가설 부호 일치 {sum(e['sign_consistent_with_hypothesis'] for e in obs)}/{len(obs)}.",
          f"- 예측 관계(oc, OOS + Clark-West + Holm): VALIDATED {sum(e['validation_status'] == 'VALIDATED' for e in pred)}/{len(pred)}.", "",
          md(pd.DataFrame(pred), ["edge_id", "oos_r2", "oos_corr", "clark_west_t", "p_holm", "validation_status"], {"oos_r2": lambda v: f"{v:.5f}", "p_holm": lambda v: f"{v:.3f}"}), ""]
    if llm:
        s += ["## 9. LLM 추출 정확도", "",
              f"- 평가 일수 {llm.get('days_evaluated')}, 스키마 유효 {llm.get('schema_valid_rate', 0):.3f}, 근거 ID 유효 {llm.get('evidence_id_validity', 0):.3f}, 수치 근거 일치 {llm.get('numeric_grounding_rate', 0):.3f}, 하루 평균 충격 수 {llm.get('mean_shocks_per_day', 0):.2f}.",
              "- 공식 캘린더(silver) 재현율: " + ", ".join(f"{k} {v['recall_on_release_days']:.2f} (발표일 {v['release_days']}, 비발표일 검출률 {v['detection_rate_other_days']:.2f})" for k, v in llm.get("silver_official_calendar", {}).items() if v.get("recall_on_release_days") is not None),
              "- 시장 방향 일치: " + ", ".join(f"{k} {v['agreement_with_market_sign']:.2f} (n={v['n_directional']})" for k, v in llm.get("market_direction_consistency", {}).items() if v.get("agreement_with_market_sign") is not None), ""]
        ra = llm.get("reference_annotation")
        if ra:
            s += [f"독립 AI 참조 주석(사람 정답 아님, {ra['days']}일, 파일럿):", "",
                  md(pd.DataFrame([{"type": k, **v} for k, v in ra["by_type"].items()]), ["type", "ref_days", "llm_days", "precision", "recall", "f1", "direction_agreement_when_both"]),
                  f"주 충격 일치율 {ra['primary_shock_agreement']:.2f}.", ""]
    s += ["## 10. 한계", "",
          "- 뉴스 표본은 수익률과 무관한 달력 규칙으로 고른 약 260일이며 장기 검증이 아니다. 2025년 이후는 GDELT GFG 소멸로 GKG 제목(다른 출처)을 사용했다.",
          "- 08:45 시가 단일가 진입은 거래소 시가·종가 기반 진단 결과다. NH 09:05 진입은 과거 분봉이 없어 NOT_RUN.",
          "- 컨센서스가 없어 서프라이즈를 계산하지 않았다. 이벤트 강도는 시장 반응(미 2년물·S&P500)과 이전 발표 대비 변화로만 측정했다.",
          "- 증거금률은 2026-05 한 시점 값을 전 기간에 적용했다. 국채·통화 수수료는 가정값이다."]
    return "\n".join(s) + "\n"


def data_source_audit() -> str:
    man = j("DATA_MANIFEST.json")
    cov = pd.read_csv(O / "NEWS_COVERAGE.csv") if (O / "NEWS_COVERAGE.csv").exists() else pd.DataFrame()
    m, o, n = man.get("market", {}), man.get("official", {}), man.get("news", {})
    yr = pd.DataFrame([{"year": k, **v} for k, v in n.get("coverage_by_year", {}).items()])
    s = ["# DATA_SOURCE_AUDIT", "", "자동 생성 (`reports/final_docs.py`) + 감사 노트: [EXTERNAL_DATA_AUDIT_NOTES.md](EXTERNAL_DATA_AUDIT_NOTES.md).", "",
         "## 1. 출처별 판정", "",
         "| 출처 | 판정 | 사용 방법 | 기간 | 라이선스·제약 |", "|---|---|---|---|---|",
         f"| KRX 선물 일봉 (data.go.kr FSC, Track 1 패널 재사용) | AVAILABLE | 4종 MAIN 계약 OHLC·정산가·미결제, 같은 종목 내 수익률 | {m.get('first')} ~ {m.get('last')} ({m.get('kr_days')}거래일) | 공공누리 4유형: 원자료 재배포 금지, 집계만 커밋. D+1 13:00 공개 |",
         "| KRX 야간 세션 행 | PARTIAL | data.go.kr 야간 행은 2020-12-18까지만 존재 → gap에 포함해 처리 | 2020 | 2025-06-09 이후 야간 가격 별도 없음 |",
         "| 분봉·호가 | NOT_AVAILABLE (과거) | NH chart-minute는 최근 약 10일만 → 09:05 진입 백테스트 NOT_RUN | — | — |",
         f"| FRED SP500·NASDAQ100·DGS2·DGS10·VIXCLS | AVAILABLE | 미국 세션 변화, 공개시각 보수적 가정(국채 18:00 ET) | {m.get('us_first')} ~ {m.get('us_last')} | S&P/NASDAQ 지수값 개인용, 재배포 금지 |",
         "| FRED DTWEXBGS·DEX* | EXCLUDED | H.10은 주간 공표 → 다음날 아침 미공개 | — | 시점 위반 방지 |",
         "| NH 해외 DX 연속 종가 | AVAILABLE | 달러 지표(롤·오류 |z|>6 마스킹 1건) | 2019~ | NH 원자료 재배포 금지 |",
         f"| ALFRED 최초 발표값 | AVAILABLE | CPI·PPI·PCE·NFP·청구·GDP 발표일과 최초값 | {o.get('first')} ~ {o.get('last')} ({o.get('n_events')}건) | 미국 정부 공공 자료 |",
         "| Fed FOMC 성명·의사록 페이지 | AVAILABLE | 발표일·시각(성명 페이지 'For release at') | 2020~2026 (의사록 2021~) | 공공 |",
         "| BLS 일정 페이지 | NOT_AVAILABLE | 스크립트 접근 403 (우회하지 않음) → ALFRED 빈티지로 대체 | — | — |",
         "| 컨센서스(예상치) | NOT_AVAILABLE | 무료 출처 없음 → 서프라이즈 미계산 | — | 유료 피드 필요 |",
         "| CAMEF 데이터셋 | PARTIAL / NOT USED | 3.98GB Google Drive, 라이선스 없음, 모든 이벤트를 08:30으로 정렬 | ~2024-06 | 다운로드하지 않음 |",
         "| What Moves Markets DB | AVAILABLE / REFERENCE | 08:30 ET 관행 교차확인, 분류 체계 | 2002-03 ~ 2020-08 | 라이선스 미표기, 재배포 안 함 |",
         "| FinDKG | AVAILABLE / NOT USED | 주간 엔터티 그래프, 시각 정보 없음 | 2018~2022 | 비상업 연구용 |",
         f"| GDELT Global Frontpage Graph (1순위) | PARTIAL | 22:00 UTC(07:00 KST) 스냅샷의 금융 프런트페이지 링크 텍스트 | 2020~2025 초 정상, 2025-03 3개 페이지, 2025-09 링크 4만, 2025 말 이후 45바이트 빈 파일 | GDELT 공개(인용), 헤드라인은 출판사 저작권 |",
         "| GDELT DOC API | NOT USED | 표본 질의는 성공했으나 반복 질의 429 (1회/5초 제한) | — | — |",
         "| GDELT 2.0 GKG (대체) | AVAILABLE | GFG가 비거나 약한 날 12:00–23:00 UTC 15분 파일의 금융 도메인 PAGE_TITLE | 2025~2026 표본일 | 동일 |", "",
         "## 2. 뉴스 확보", "",
         f"- 사전등록 표본일 {n.get('days_planned')}일 (pilot30 ∪ sample240, 달력 위치 규칙). GFG 행이 있는 날 {n.get('gfg_days_with_rows')}일, GKG 수집일 {n.get('gkg_days')}일, LLM 분석 가능(매크로 헤드라인 ≥5) {n.get('days_ok')}일.",
         f"- 선택된 헤드라인 행 {n.get('headline_rows_selected')}개 (하루 최대 36, 중복 그룹화 후). GFG 원시 링크 스캔 {n.get('gfg_raw_links_scanned'):,}행.",
         f"- 출처별 이벤트 레코드: {n.get('events_by_source')}", "",
         md(yr, ["year", "planned", "llm_ok"]), "",
         "- 기사 전문은 사용하지 않았다(text_type = headline_only). 현재 시점에 수정된 본문을 과거 원문으로 쓰지 않는다.",
         "- 합성 뉴스는 사용하지 않았다. 대규모 다운로드 전 파일 크기(GFG 약 250MB/시간)와 처리 속도를 먼저 측정했고, 원본은 저장하지 않고 스트리밍 필터 결과만 저장했다.", "",
         "## 3. 시점 처리", "",
         "- 한국 거래일 t의 정보 집합: 08:30 KST 이전에 공개된 값만. 미국 휴장·주말은 직전 결정 이후 누적 변화로 처리. DST는 America/New_York 시간대로 처리.",
         "- 공식 발표: ALFRED 빈티지 날짜 = 발표일, 시각은 기관 관행(08:30 ET; PCE 2025년부터 10:00 ET; FOMC 성명 페이지 시각). 발표 후 첫 08:30 KST 거래일에 매핑.",
         "- 헤드라인: GFG/GKG 파일 Last-Modified = available_at. 컷오프 이후 파일은 사용하지 않음.", ""]
    return "\n".join(s) + "\n"


def main():
    (C.DOCS / "STATISTICAL_VALIDATION.md").write_text(stat_validation(), encoding="utf-8")
    (C.DOCS / "DATA_SOURCE_AUDIT.md").write_text(data_source_audit(), encoding="utf-8")
    print("written")


if __name__ == "__main__":
    main()
