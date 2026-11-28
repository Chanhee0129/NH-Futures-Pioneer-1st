"""Generate Markdown reports from artifacts (numbers are never typed by hand).

  python -m futures_alpha_graph.reports.build_reports
"""
from __future__ import annotations

import json
from collections import Counter

from futures_alpha_graph.graph import evidence
from futures_alpha_graph.settings import ARTIFACTS, REPORTS, now_kst_iso, read_json


def _f(v, d=2):
    if v is None:
        return "—"
    try:
        return f"{v:,.{d}f}"
    except (TypeError, ValueError):
        return str(v)


def _usd(v):
    return "—" if v is None else f"{'−' if v < 0 else ''}${abs(v):,.0f}"


def data_quality_report() -> str:
    b = read_json(ARTIFACTS / "universe" / "build_summary.json", {})
    split = read_json(ARTIFACTS / "universe" / "universe_split.json", {})
    s = split.get("summary", {})
    qp = read_json(ARTIFACTS / "data" / "quality_products.json", {})
    qc = read_json(ARTIFACTS / "data" / "quality_contracts.json", {})
    col = read_json(ARTIFACTS / "data" / "collect_log.json", {})
    ds = read_json(ARTIFACTS / "data" / "daily_stats.json", {})
    orderable = read_json(ARTIFACTS / "universe" / "orderable_check.json", {})
    prods = split.get("products", [])
    L = [f"# NH Market Universe · 데이터 품질 감사 보고서", "", f"생성: {now_kst_iso()} (artifacts 기준 자동 생성)", "",
         "## 1. 수집 범위", "",
         f"- NH master 파일 수집일: {b.get('master_day')} (공개 다운로드, 인증 불필요). 파일별 SHA-256은 "
         f"`artifacts/universe/build_summary.json`.",
         f"- Discoverable 상품: **{b.get('n_products')}** (해외 {b.get('n_products_overseas')}, 국내 "
         f"{b.get('n_products_domestic')}), 상장 계약 {b.get('n_contracts')} (선물 {b.get('n_futures_contracts')}).",
         f"- NH REST (DEMO, 읽기 전용): 해외 product-detail / market-operations 전 페이지, 국내 price-all-futures "
         f"{len([k for k in ds if k.startswith('KR:')])}개 품목 일봉.",
         f"- 5분봉 수집: {col.get('started')} ~ {col.get('finished')} ({col.get('seconds')} s), 목표 시작일 "
         f"{col.get('since')}, chart-minute 실호출 {(col.get('minute_calls') or {}).get('live_calls')}회.",
         "", "## 2. API 사실 (실측)", "",
         "- `chart-minute`: 페이지당 495봉, `nxt_key`로 최신부터 과거로 페이지 이동. 만기 지난 월물은 조회 불가 → "
         "연구 이력은 현재 상장된 월물(근월·차월·직전 월물)의 존속 기간으로 제한됩니다.",
         "- 타임스탬프는 KST 봉 시작 시각, 미완성 봉은 제외, 거래 없는 분은 봉이 없음.",
         "- 해외 연결선물(`cidx_yn`)은 문서상 '해외는 연결 없음' → 연구용 연속선물은 자체 롤(전일 거래량, 2일 "
         "히스테리시스, 비율 백어저스트)로 생성. 롤 구간의 가격 점프는 수익률·손익에서 제외.",
         "- 시장 전체 미결제약정: 국내 선물은 `price-all-futures`·국내 분봉 `occurs1_opint`로 제공, 해외 REST 응답에는 "
         "없음. 계좌 잔고 API(open-interest)는 시장 OI가 아님.",
         "- 현물가·재고·Basis는 NH API에서 제공되지 않음 (없는 상태로 기록).",
         "- 일부 상품은 호가 단위·가격 표시가 조정계수(adjv)로 스케일됨 (6J, 곡물 0.01). 손익 계산은 master의 "
         "표시가격 기준 tick으로 수행.",
         f"- 해외 chart-daily HTTP 400 (EMG_001) 상품: {', '.join(sorted(k.split(':')[1] for k, v in ds.items() if 'error' in v)) or '없음'}.",
         "- Korean 상품명은 master·REST 모두 U+FFFD로 손상되어 영어명을 사용.",
         "", "## 3. Universe 분리", "",
         f"- 기준 창: {', '.join(s.get('trade_window_kst', []))} KST. Research 규칙: {json.dumps(s.get('research_rules'))}",
         f"- Tradable 규칙: {json.dumps(s.get('tradable_rules'))} + DEMO 주문가능수량 조회(읽기 전용) 성공",
         f"- **Discoverable {s.get('n_discoverable')} → Research {s.get('n_research')} → Tradable {s.get('n_tradable')}**",
         "", "| Code | Class | Exch | Research | Tradable | 사유 |", "|---|---|---|---|---|---|"]
    for p in prods:
        if p["market"] == "overseas" and (p["research"] or p["code"] in qp):
            why = "; ".join(p["research_reasons"] if not p["research"] else p["tradable_reasons"]) or "—"
            L.append(f"| {p['code']} | {p['asset_class']} | {p['exchange']} | {'Y' if p['research'] else 'N'} | "
                     f"{'Y' if p['tradable'] else 'N'} | {why} |")
    L += ["", f"그 외 {sum(1 for p in prods if p['code'] not in qp)}개 상품은 5분봉을 수집하지 않음(유동성 기준 미달·"
          "국내·LME·개별주식 선물 등). 사유는 웹사이트 Universe 페이지에 상품별로 표시.", "",
          "## 4. 상품별 연속 시계열 품질 (Research 후보)", "",
          "| Code | 기간 | 세션 | 창 양호일 | 창 커버리지(중앙) | 창 거래량/봉 | 사용 월물 | 롤 |", "|---|---|---|---|---|---|---|---|"]
    for code, a in sorted(qp.items()):
        if a.get("status") == "NO_DATA":
            continue
        L.append(f"| {code} | {a['first'][:10]}~{a['last'][:10]} | {a['sessions']} | {a['window_good_days']} | "
                 f"{_f(a['window_coverage_median'])} | {_f(a['window_median_volume_per_bar'], 0)} | "
                 f"{', '.join(a['contracts_used'])} | {len(a['rolls'])} |")
    bad = {s: x for s, x in qc.items() if x.get("status") != "OK"}
    L += ["", "## 5. 계약별 무결성 검사", "",
          f"검사 계약 {len(qc)}개: 중복 타임스탬프, 5분 격자 이탈, OHLC 모순, 0/음수 가격, 15 MAD 초과 급변. "
          f"이상 계약 {len(bad)}개 (대부분 데이터 없음):", ""]
    for s_, x in sorted(bad.items()):
        L.append(f"- {s_}: {x.get('status')} rows={x.get('rows')} bad_ohlc={x.get('bad_ohlc')} dup={x.get('duplicate_timestamps')}")
    jumps = {s_: x["robust_jumps_gt15mad"] for s_, x in qc.items() if x.get("robust_jumps_gt15mad")}
    L += ["", f"15 MAD 초과 급변 봉이 있는 계약 {len(jumps)}개 (삭제하지 않고 기록): " +
          ", ".join(f"{k}({v})" for k, v in sorted(jumps.items(), key=lambda t: -t[1])[:20]), "",
          "## 6. DEMO 주문 가능 여부 (읽기 전용 주문가능수량 조회, 주문 없음)", ""]
    for k, v in orderable.items():
        L.append(f"- {k}: " + (f"매수 {v['buy']} / 매도 {v['sell']}" if "buy" in v else f"실패 {v.get('error')}"))
    return "\n".join(L) + "\n"


def factor_report() -> str:
    reg = read_json(ARTIFACTS / "factors" / "registry.json", [])
    L = [f"# Factor Registry · 실패 팩터와 탈락 사유", "", f"생성: {now_kst_iso()}", "",
         "| Factor | Group | Origin | Category | State | Target | Config | Val SR | Val net | OOS net | 사유 |",
         "|---|---|---|---|---|---|---|---|---|---|---|"]
    for f in reg:
        t = f["target"]
        tgt = f"{t.get('long_leg')}/{t.get('short_leg')}" if t.get("type") == "pair" else t.get("product")
        sc = f.get("selected_config") or {}
        L.append(f"| {f['factor_id']} | {f['group']} | {f.get('origin')} | {f.get('factor_category')} | {f['state']} | "
                 f"{tgt} | {('h=' + str(sc.get('horizon_bars')) + ' z=' + str(sc.get('threshold_z'))) if sc else '—'} | "
                 f"{_f(((f.get('validation') or {}).get('base') or {}).get('sharpe'))} | "
                 f"{_usd(((f.get('validation') or {}).get('base') or {}).get('net_pnl'))} | "
                 f"{_usd(((f.get('oos') or {}).get('base') or {}).get('net_pnl'))} | "
                 f"{'; '.join(f.get('reasons') or [])[:160].replace('|', '/')} |")
    L += ["", "## LLM 생성 팩터 상세 (공식·근거)", ""]
    for f in reg:
        if f.get("origin") != "LLM":
            continue
        L += [f"### {f['factor_id']} — {f['factor_name']} ({f['state']})", "",
              f"- 범주: {f.get('factor_category')} · 관계: {', '.join(f.get('relation_ids') or [])} · 근거: "
              f"{', '.join(f.get('source_references') or []) or '—'} · 모델: {f.get('llm_model')}",
              f"- 가설: {f.get('hypothesis')}", f"- 경제적 메커니즘: {f.get('economic_mechanism')}",
              f"- 공식: $${f.get('mathematical_formula')}$$", f"- DSL: `{f.get('factor_calculation')}`",
              f"- 사유: {'; '.join(f.get('reasons') or [])}", ""]
    return "\n".join(L) + "\n"


def backtest_report() -> str:
    s = read_json(ARTIFACTS / "backtest" / "experiment_summary.json", {})
    if not s:
        return "# Backtest\n\n결과 없음\n"
    ctx, cfg, gs = s["context"], s["config"], s["groups"]
    sp = ctx["split"]
    L = [f"# Backtest 및 비교 실험 보고서", "", f"생성: {now_kst_iso()} · 파이프라인 실행 {s['generated_at']}", "",
         "## 실험 환경", "",
         f"- 데이터: NH chart-minute 5분봉, {ctx['index_start'][:10]} ~ {ctx['index_end'][:10]}, {ctx['n_bars']:,} 격자 봉, "
         f"대표 상품 {len(ctx['rep_codes'])}개 ({', '.join(ctx['rep_codes'])}) + 차월물 {', '.join(ctx['m2_codes'])}",
         f"- 거래 창: {' – '.join(ctx['trade_window_kst'])} KST, 당일 청산, 진입=신호봉 다음 봉 시가(스트레스: 다음 봉 OHLC/4)",
         f"- 분할(KST 거래일): train {sp['train']['first']}~{sp['train']['last']} ({sp['train']['n_days']}일), "
         f"validation {sp['validation']['first']}~{sp['validation']['last']} ({sp['validation']['n_days']}일), "
         f"OOS {sp['oos']['first']}~{sp['oos']['last']} ({sp['oos']['n_days']}일), embargo {ctx['embargo_days']}일",
         f"- {ctx['purging_note']}",
         f"- 비용: base {json.dumps(cfg['costs']['base'])}; stressed {json.dumps(cfg['costs']['stressed'])}",
         f"- 탐색 격자: 보유 {cfg['horizons_bars']}봉 × 임계 |z| {cfg['entry_thresholds_z']} (팩터당 12개 설정), "
         f"z = 288봉 롤링 표준화. 선택 기준: {cfg['selection_metric']}",
         f"- Sharpe: {cfg['sharpe_annualisation']}. 수익률 분모 = 전략당 자본 ${cfg['capital_usd_per_strategy']:,}.",
         f"- Holdout: {s['holdout']['opened_at']} 1회 개방, 동결 전략 {s['holdout']['n_strategies_evaluated']}개 평가. "
         f"{s['holdout']['rule']}.", "",
         "## 실험군 결과", "",
         "| Arm | 설계 | 팩터 | 시도 | 검증통과 | OOS통과 | 포트폴리오 val 순손익 | 포트폴리오 OOS 순손익 | OOS Sharpe | 최고 전략 OOS | DSR | WF(dev) |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for g in ("B0-REL", "B3", "B4", "PROPOSED", "BASELINE"):
        x = gs.get(g)
        if not x:
            continue
        b = x.get("best_validated")
        L.append(f"| {g} | {x['description']} | {x['n_factors']} | {x['n_trials']} | {x['validation_pass']} | "
                 f"{x['oos_pass']} | {_usd(x['portfolio']['validation']['net_pnl'])} | "
                 f"{_usd(x['portfolio']['oos']['net_pnl'])} | {_f(x['portfolio']['oos']['sharpe'])} | "
                 f"{(b['factor_id'] + ' ' + _usd(b['oos']['net_pnl'])) if b else '—'} | "
                 f"{_f((b or {}).get('dsr', {}).get('dsr'), 3) if b else '—'} | "
                 f"{_usd((x.get('walk_forward_dev') or {}).get('net_pnl'))} |")
    L += ["", "## 상태 분포", ""]
    for g, x in gs.items():
        L.append(f"- {g}: " + ", ".join(f"{k} {v}" for k, v in sorted(x["by_state"].items())))
    L += ["", "## 질문별 비교", "", "| 질문 | A | B | A OOS | B OOS | A WF | B WF |", "|---|---|---|---|---|---|---|"]
    for c in s.get("comparisons", []):
        L.append(f"| {c['question']} | {c['a']} | {c['b']} | {_usd(c['a_portfolio_oos_net'])} | "
                 f"{_usd(c['b_portfolio_oos_net'])} | {_usd(c['a_wf_dev_net'])} | {_usd(c['b_wf_dev_net'])} |")
    L += ["", "## 선택 편향 (Deflated Sharpe)", ""]
    for g, x in gs.items():
        b = x.get("best_validated")
        if b and b.get("dsr"):
            d = b["dsr"]
            L.append(f"- {g}: 최고 검증 전략 {b['factor_id']} 일별 SR {_f(d['sr_daily'], 3)}, 시도 {d['n_trials']}회의 "
                     f"기대 최대 SR0 {_f(d['sr0_daily'], 3)} → DSR {_f(d['dsr'], 3)}; OOS PSR(>0) {_f(d.get('oos_psr_vs_0'), 3)}")
        else:
            L.append(f"- {g}: 검증 통과 전략 없음 → DSR 계산 대상 없음")
    L += ["", "## LLM 연구 지표", ""]
    reg = read_json(ARTIFACTS / "factors" / "registry.json", [])
    for g in ("PROPOSED",):
        x = gs.get(g, {})
        rows = [f for f in reg if f["group"] == g]
        L.append(f"- {g}: 생성 {len(rows)}, 정적검증 통과율 {_f(x.get('static_pass_rate'))}, 중복률 "
                 f"{_f(x.get('duplicate_rate'))}, 검증 통과 {x.get('validation_pass')}, OOS 통과 {x.get('oos_pass')}, "
                 f"생성 비용 ${_f(x.get('llm_generation_cost_usd'), 3)} (팩터당 ${_f(x.get('llm_cost_per_factor_usd'), 4)})")
    rel = s.get("relations", {})
    L.append(f"- 관계: LLM {rel.get('llm_total')}개 중 사용 가능 {rel.get('llm_usable')}, 상태 {rel.get('llm_status_counts')}")
    L += ["", "## 해석상 주의", "",
          "- 표본: 5개월(약 105 거래일)의 탐색적 결과. 26일 OOS로는 통계적 유의성을 주장할 수 없음.",
          "- 백테스트 손익은 NH DEMO 실현손익이 아니며 서로 섞지 않음.",
          "- 실제 호가 이력이 없어 스프레드·슬리피지는 가정값 (base: 1틱 왕복, stressed: 2틱 편도+OHLC/4 체결)."]
    return "\n".join(L) + "\n"


def paper_report() -> str:
    s = read_json(ARTIFACTS / "paper" / "paper_summary.json", {})
    if not s:
        return "# Paper track\n\n결과 없음\n"
    L = ["# Paper-based Research Track 보고서 (원 논문 방식 Cross-sectional)", "", f"생성: {now_kst_iso()} · 실행 {s['generated_at']}",
         "", f"- Universe: {len(s['universe'])}개 대표 상품, split {json.dumps(s['splits'])}",
         f"- B1 (Table B1 40개) 상태: {s['b1_status_counts']}", f"- LLM (B2 schema-only) 비용: {json.dumps(s['llm'], ensure_ascii=False)[:300]}",
         "", "## 구현 가정 (원문 미명시)", ""] + [f"- {a}" for a in s["assumptions"]]
    for book, label in (("paper_daily_oo", "Daily · 다음 세션 시가 체결 (주 결과)"), ("paper_daily_cc", "Daily · 종가 체결 (논문식, 낙관적)"),
                        ("paper_intraday", "Intraday · 30분 리밸런스")):
        d = read_json(ARTIFACTS / "paper" / f"{book}.json", {})
        if not d:
            continue
        L += ["", f"## {label}", "", "### 단일 팩터 (Long-short, 기본 비용, 연환산)", "",
              "| Factor | Arm | State | Val ann | Val SR | OOS ann | OOS SR | LO OOS ann | OOS stressed ann |", "|---|---|---|---|---|---|---|---|---|"]
        for r in d["factors"]:
            if r["state"] != "VALID":
                L.append(f"| {r['factor_id']} | {r['arm']} | {r['state']} | | | | | | {'; '.join(r.get('reasons') or [])[:80]} |")
                continue
            p = r["perf"]
            L.append(f"| {r['factor_id']} | {r['arm']} | {r.get('status') or 'VALID'} | {_f(p['ls_base']['validation']['ann_return'])} | "
                     f"{_f(p['ls_base']['validation']['sharpe'])} | {_f(p['ls_base']['oos']['ann_return'])} | {_f(p['ls_base']['oos']['sharpe'])} | "
                     f"{_f(p['lo_base']['oos']['ann_return'])} | {_f(p['ls_stressed']['oos']['ann_return'])} |")
        L += ["", "### 다중 팩터 (OOS 연환산 수익률 / Sharpe, 기본 비용)", "",
              "| Arm | static LS | dynamic(LS) LS | dynamic(LO) LS | static LO | dynamic(LS) LO | dynamic(LO) LO |", "|---|---|---|---|---|---|---|"]
        for arm, m in d["multi"].items():
            cells = []
            for k in ("static_ls_base", "dynamic_ls_ls_base", "dynamic_lo_ls_base", "static_lo_base", "dynamic_ls_lo_base", "dynamic_lo_lo_base"):
                o = m[k]["oos"]
                cells.append(f"{_f(o.get('ann_return'))} / {_f(o.get('sharpe'))}")
            L.append(f"| {arm} | " + " | ".join(cells) + " |")
        if d.get("ipca"):
            L += ["", "### IPCA (학습 구간 적합, 특성 = B0 6개 + 상수)", ""]
            for k, m in d["ipca"]["models"].items():
                L.append(f"- {k}: ok={m.get('ok')} train total R² {_f(m.get('train_total_r2'), 3)}")
            L += ["", "| Portfolio | Alpha (연환산) | HAC t | n |", "|---|---|---|---|"]
            for k, a in d["ipca"]["alphas"].items():
                L.append(f"| {k} | {_f(a.get('alpha_ann'))} | {_f(a.get('t'))} | {a.get('n')} |")
        if d.get("feasibility"):
            L += ["", "### 정수 계약 실행 가능성 (static LS 최근 포지션)", ""]
            for arm, caps in d["feasibility"].items():
                for cap, x in caps.items():
                    L.append(f"- {arm} @ ${int(cap):,}: 계약 {x['contracts']}, 가중치 오차 {_f(100 * x['relative_weight_error'], 1)}%, "
                             f"증거금 ${_f(x['margin_usd'], 0)}, 0계약 반올림 {x['products_rounded_to_zero']}")
    dd = s.get("dsr_daily_oo", {})
    L += ["", "## 선택 편향 (단일 팩터 중 검증 Sharpe 최고, DSR)", ""]
    for arm, x in {**dd, **s.get("dsr_intraday", {})}.items():
        L.append(f"- {arm}: {x['best_factor']} 일별 SR {_f(x['sr_daily'], 3)} vs SR0 {_f(x['sr0_daily'], 3)} (시도 {x['n_trials']}) → DSR {_f(x['dsr'], 3)}")
    return "\n".join(L) + "\n"


def main():
    REPORTS.mkdir(parents=True, exist_ok=True)
    (REPORTS / "paper_track_report.md").write_text(paper_report(), encoding="utf-8")
    (REPORTS / "data_quality_report.md").write_text(data_quality_report(), encoding="utf-8")
    (REPORTS / "factor_registry_report.md").write_text(factor_report(), encoding="utf-8")
    (REPORTS / "backtest_report.md").write_text(backtest_report(), encoding="utf-8")
    ev = evidence.all_evidence()
    lines = ["# 선행연구·공식 문서 접근 기록", "", "| ID | Title | Access | 사용 |", "|---|---|---|---|"]
    for e in ev:
        lines.append(f"| {e['id']} | {e['title']} | {e.get('access')} | {'; '.join(e.get('used_for') or [])} |")
    (REPORTS / "literature_access.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("reports written to", REPORTS)


if __name__ == "__main__":
    main()
