/* China paper replication & US commodity transfer (cn-replication-1.0) — cards for Universe, Portfolio Lab, Backtest,
   Research Library and Live Trading. Data: GET /api/china. China data is research-only and never wired to orders. */
let CNDATA = null;
async function chinaData() { if (!CNDATA) CNDATA = await api("/api/china").catch(() => null); return CNDATA; }
const cnN = (v, d = 2) => (v === null || v === undefined || v === "" || Number.isNaN(Number(v)) ? "—" : fmt(Number(v), d));
const cnP = (v, d = 0) => (v === null || v === undefined || v === "" || Number.isNaN(Number(v)) ? "—" : fmt(Number(v) * 100, d) + "%");
const CN_PERIOD = {PAPER_IS: "논문 IS 2018-01~2023-04", STRICT_OOS: "엄격 OOS 2023-05~2024-10", PAPER_OOS_DIAG: "논문식 OOS (부호 기간 중첩 · 진단용)", POST: "논문 이후 2024-11~2026-11"};
const CN_TIMING = {T1: "T1 같은 종가 (진단)", T2: "T2 다음 세션 시가", T3: "T3 D+1 종가", T4_5: "T4 5일 보유", T4_20: "T4 20일 보유"};
const CN_COST = {C0: "비용 없음", C1P: "논문 실제 규칙 (일 5bp)", C1a: "2.5bp 편도", C1b: "2.5bp 왕복", C2: "현행 수수료", C3: "+0.5틱", C4: "+1틱", C5: "+2틱"};
function cnVerdictPill(v) { return pill(v || "—", /SUPPORTED \/|AND TRANSFER/.test(v || "") ? "ok" : /DIAGNOSTIC|LIMITED/.test(v || "") ? "warn" : "bad"); }

/* ---------------------------------------------------------------- Universe */
function chinaUniverseCard(C) {
  const g = C.gates || {};
  const html = `<div class="card" style="margin-bottom:12px;border-color:#3a3f5a"><h3>시장별 Universe — 중국 재현 · 미국 원자재 · 한국 참조 ${pill("중국 = 연구 전용 (NH 거래 불가)", "warn")}</h3>
   <div class="toolbar"><span class="seg" id="cnUm"><button data-m="cn" class="on">China Replication Universe</button><button data-m="us">US Commodity Universe</button><button data-m="kr">Korea Reference Universe</button></span> <span class="small muted" id="cnUn"></span></div>
   <div id="cnUbody"></div>
   <div class="small muted" style="margin-top:4px">판정 ${cnVerdictPill(g.china_verdict)} · 미국 이전 ${esc(g.stage2_us_transfer || "—")} · 출처 reports/china_replication/CHINA_DATASET_REPORT.md</div></div>`;
  setTimeout(() => {
    const body = document.getElementById("cnUbody");
    if (!body) return;
    const draw = (m) => {
      document.querySelectorAll("#cnUm button").forEach((b) => b.classList.toggle("on", b.dataset.m === m));
      if (m === "cn") {
        const r = C.universe || [];
        document.getElementById("cnUn").textContent = `${r.length}개 품목 (주력·차주력 ${r.length * 2}개 시계열)`;
        body.innerHTML = `<div style="overflow-x:auto;max-height:420px"><table><tr><th>상품</th><th>코드</th><th>거래소</th><th>자산군</th><th>상장(A1)</th><th>데이터 시작</th><th class="num">IS 일수 비율</th><th class="num">엄격 OOS 비율</th><th class="num">현물</th><th class="num">실측 거래대금</th><th class="num">수수료 bp</th><th class="num">1틱 bp</th><th class="num">C4 bp</th><th>출처</th><th>NH</th></tr>`
          + r.map((x) => `<tr><td>${esc(x.product)}</td><td class="mono">${esc(x.variety)}</td><td>${esc(x.exchange)}</td><td class="small">${esc(x.asset_class)}</td><td class="mono small">${esc(x.a1_listing_date)}</td><td class="mono small">${esc(x.first_date || "—")}</td><td class="num">${cnP(x.share_days_paper_is)}</td><td class="num">${cnP(x.share_days_strict_oos)}</td><td class="num">${cnP(x.spot_share)}</td><td class="num">${cnP(x.amount_measured_share)}</td><td class="num">${cnN(x.fee_bp_per_side_C2)}</td><td class="num">${cnN(x.tick_bp)}</td><td class="num">${cnN(x.C4_bp_per_side)}</td><td class="small muted">${esc(String(x.data_source || "").split(" via")[0].slice(0, 40))}</td><td class="small">연구 전용</td></tr>`).join("") + `</table></div>`;
      } else if (m === "us") {
        const r = C.mapping || [];
        document.getElementById("cnUn").textContent = `${r.filter((x) => x.relation === "CLOSE").length}개 직접 대응 · ${r.filter((x) => x.relation === "PROXY").length}개 대리 · ${r.filter((x) => x.relation === "US_ONLY").length}개 미국 전용`;
        body.innerHTML = `<div class="small">경제적 대응 관계만 표시합니다(품질·인도 지역·시장 구조가 다르므로 같은 상품으로 보지 않습니다). NH 데이터: 연결 일봉 OHLC는 2021-10 이후만 유효, 미결제약정·거래대금·차주력 없음 → 기존 DATA NO-GO 유지.</div>
         <div style="overflow-x:auto;max-height:420px"><table><tr><th>중국 상품</th><th>관계</th><th>미국 코드</th><th>설명</th><th>NH 주문가능 조회</th><th>NH OHLC 유효 시작</th></tr>`
          + r.map((x) => `<tr><td>${esc(x.cn_product || "—")}</td><td>${pill(x.relation, x.relation === "CLOSE" ? "ok" : x.relation === "PROXY" ? "warn" : "")}</td><td class="mono">${esc(x.us_codes || "—")}</td><td class="small">${esc(x.note)}</td><td class="mono small">${esc(x.nh_orderable || "—")}</td><td class="mono small">${esc(x.nh_ohlc_valid_from || "—")}</td></tr>`).join("") + `</table></div>`;
      } else {
        document.getElementById("cnUn").textContent = "";
        body.innerHTML = `<div class="small">한국 참조: 공공데이터포털 KRX 패널(2020-01~2026-11)과 같은 39개 팩터 결과는 아래 "국내 선물 거래비용 · 저비용 Universe" 카드와 Research Library의 Paper-40 카드에 있습니다. 한국 Paper-40 A+B static LS (E2 다음날 시가) 결과는 Backtest 화면의 Korea Reference에서 비교합니다.</div>`;
      }
    };
    document.querySelectorAll("#cnUm button").forEach((b) => b.addEventListener("click", () => draw(b.dataset.m)));
    draw("cn");
  }, 0);
  return html;
}

/* ---------------------------------------------------------------- Portfolio Lab */
function chinaPortfolioCard(C) {
  const paper = {};
  (C.paper_tables || []).filter((r) => r.metric === "sharpe" && (r.table === 2 || r.table === 7)).forEach((r) => { paper[`${r.table}:${r.factor}`] = r.value; });
  const html = `<div class="card" style="margin-bottom:12px;border-color:#3a3f5a"><h3>원 논문 39개 팩터 — 중국 재현 (Single-Factor Long-Short)</h3>
   <div class="toolbar">분류 <select id="cnFc"><option value="">전체 39</option><option value="A">A 명시 수식 3</option><option value="B">B 근사(소) 23</option><option value="C">C 근사(대) 13</option></select>
     구간 <select id="cnFp">${Object.entries(CN_PERIOD).map(([k, v]) => `<option value="${k}">${v}</option>`).join("")}</select>
     <span class="small muted">D (DMP)는 재현 불가로 미평가</span></div>
   <div style="overflow-x:auto;max-height:440px"><table id="cnFtab"></table></div>
   <div class="small muted" style="margin-top:4px">논문 Sharpe는 Table 2(IS)/7(OOS), 번호는 Table B1 행 순서(본문 6.3절 FSI·FMAT 번호 충돌 행 4/7/25/34 주의). 중국 T1은 같은 종가 체결 진단, T2는 다음 세션 시가 실행 가능 조건. 비용 없음.</div></div>`;
  setTimeout(() => {
    const tab = document.getElementById("cnFtab");
    if (!tab) return;
    const draw = () => {
      const c = document.getElementById("cnFc").value, p = document.getElementById("cnFp").value;
      const rows = (C.single || []).filter((r) => r.period === p && (!c || r.class === c));
      const by = {};
      rows.forEach((r) => { (by[r.factor_id] = by[r.factor_id] || {})[r.timing] = r; });
      const pt = p === "PAPER_IS" ? 2 : 7;
      tab.innerHTML = `<tr><th>행</th><th>팩터</th><th>분류</th><th class="num">논문 Sharpe</th><th class="num">T0 (누출 탐지)</th><th class="num">T1 Sharpe</th><th class="num">T2 Sharpe</th><th class="num">T2 t</th><th class="num">T3</th><th class="num">T4 20일</th><th class="num">T2 IC</th><th class="num">T2 Rank IC</th><th class="num">T2 회전율</th></tr>`
        + Object.values(by).sort((a, b) => (a.T1 || a.T2).row - (b.T1 || b.T2).row).map((x) => {
          const r1 = x.T1 || {}, r2 = x.T2 || {}, any = r1.row ? r1 : r2;
          return `<tr><td class="num">${fint(any.row)}</td><td class="mono">${esc(any.abbr)}</td><td>${esc(any.class)}</td><td class="num">${cnN(paper[`${pt}:${any.row}`])}</td><td class="num">${cnN((x.T0 || {}).LS_C0_sharpe)}</td><td class="num">${cnN(r1.LS_C0_sharpe)}</td><td class="num"><b>${cnN(r2.LS_C0_sharpe)}</b></td><td class="num">${cnN(r2.LS_C0_t_nw)}</td><td class="num">${cnN((x.T3 || {}).LS_C0_sharpe)}</td><td class="num">${cnN((x.T4_20 || {}).LS_C0_sharpe)}</td><td class="num">${cnN(r2.IC, 3)}</td><td class="num">${cnN(r2.RankIC, 3)}</td><td class="num">${cnN(r2.turnover_ls)}</td></tr>`;
        }).join("");
    };
    ["cnFc", "cnFp"].forEach((id) => document.getElementById(id).addEventListener("change", draw));
    draw();
  }, 0);
  return html;
}

/* ---------------------------------------------------------------- Backtest */
function cnCurveSvg(C, key) {
  const cols = {C0: "#4c9be8", C1a: "#e8a33c", C3: "#d65c5c"};
  const ser = Object.keys(cols).map((ck) => [ck, (C.curves || {})[`${key}|${ck}`] || []]).filter(([, s]) => s.length);
  if (!ser.length) return `<div class="small muted">곡선 없음</div>`;
  const all = ser.flatMap(([, s]) => s.map((p) => p.v));
  const lo = Math.min(...all, 1), hi = Math.max(...all, 1), W = 640, H = 220, n = ser[0][1].length;
  const x = (i) => 40 + i / Math.max(n - 1, 1) * (W - 60), y = (v) => 15 + (hi - v) / Math.max(hi - lo, 1e-9) * (H - 35);
  const lines = ser.map(([ck, s], i) => `<polyline fill="none" stroke="${cols[ck]}" stroke-width="1.6" points="${s.map((p, j) => `${x(j).toFixed(1)},${y(p.v).toFixed(1)}`).join(" ")}"/><text x="${W - 14}" y="${28 + i * 13}" fill="${cols[ck]}" font-size="10" text-anchor="end">${CN_COST[ck]} ${fmt(s[s.length - 1].v, 2)}</text>`).join("");
  const first = ser[0][1][0].t, last = ser[0][1][n - 1].t;
  return `<svg viewBox="0 0 ${W} ${H}" style="width:100%;max-width:${W}px"><line x1="40" x2="${W - 20}" y1="${y(1)}" y2="${y(1)}" stroke="#666" stroke-dasharray="3 3"/><text x="34" y="${y(1) + 3}" fill="#888" font-size="10" text-anchor="end">1.0</text><text x="34" y="${y(hi) + 3}" fill="#888" font-size="10" text-anchor="end">${fmt(hi, 2)}</text><text x="34" y="${y(lo) + 3}" fill="#888" font-size="10" text-anchor="end">${fmt(lo, 2)}</text>${lines}<text x="40" y="${H - 4}" fill="#888" font-size="10">${esc(first)}</text><text x="${W - 20}" y="${H - 4}" fill="#888" font-size="10" text-anchor="end">${esc(last)}</text></svg>`;
}
function chinaBacktestCard(C) {
  const html = `<div class="card" style="margin-bottom:12px;border-color:#3a3f5a"><h3>시장별 백테스트 — Paper Reference · China Replication · US Transfer · Korea Reference</h3>
   <div class="toolbar"><span class="seg" id="cnBm"><button data-m="paper">Paper Reference</button><button data-m="cn" class="on">China Replication</button><button data-m="us">US Transfer</button><button data-m="kr">Korea Reference</button></span></div>
   <div class="toolbar" id="cnBctl">그룹 <select id="cnBg"><option value="F-AB">F-AB 26개 (주)</option><option value="F-A">F-A 3개</option><option value="F-ABC">F-ABC 39개</option></select>
     포트폴리오 <select id="cnBp"><option value="static_LS">Static LS (주)</option><option value="dynamic_LS_refLS">Dynamic LS refLS (주)</option><option value="dynamic_LS_refLO">Dynamic LS refLO</option><option value="static_LO">Static LO</option><option value="dynamic_LO_refLO">Dynamic LO refLO</option><option value="dynamic_LO_refLS">Dynamic LO refLS</option></select>
     구간 <select id="cnBper">${Object.entries(CN_PERIOD).map(([k, v]) => `<option value="${k}">${v}</option>`).join("")}</select>
     Universe <select id="cnBu"><option>CN-FULL</option><option>CN-MAIN</option><option>CN-SECOND</option><option>CN-NODCE</option><option>CN-LIQ</option><option>CN-COMMON</option></select></div>
   <div id="cnBbody"></div></div>`;
  setTimeout(() => {
    const body = document.getElementById("cnBbody");
    if (!body) return;
    let mode = "cn";
    const draw = () => {
      document.querySelectorAll("#cnBm button").forEach((b) => b.classList.toggle("on", b.dataset.m === mode));
      document.getElementById("cnBctl").style.display = mode === "cn" ? "" : "none";
      if (mode === "paper") {
        const t = (C.paper_tables || []).filter((r) => (r.table === 5 || r.table === 10) && r.metric.startsWith("sharpe"));
        const by = {};
        t.forEach((r) => { (by[`${r.table}|${r.portfolio}`] = by[`${r.table}|${r.portfolio}`] || {})[r.metric] = r.value; });
        body.innerHTML = `<div class="small">원 논문 Table 5(IS)·10(OOS) 다중 팩터 포트폴리오. 비용 후(*)는 매일 자본의 5bp를 차감한 결과(표에서 역산한 실제 규칙). 논문 OOS static 부호 기간은 평가 기간과 겹칩니다.</div>
          <table><tr><th>표</th><th>포트폴리오</th><th class="num">Sharpe</th><th class="num">Sharpe*</th></tr>${Object.entries(by).map(([k, v]) => `<tr><td>${k.split("|")[0] === "5" ? "IS" : "OOS"}</td><td class="mono">${esc(k.split("|")[1])}</td><td class="num">${cnN(v.sharpe)}</td><td class="num">${cnN(v.sharpe_net)}</td></tr>`).join("")}</table>`;
        return;
      }
      if (mode === "us") {
        const g = C.gates || {};
        body.innerHTML = `<div class="note" style="margin:0">${esc(g.stage2_us_transfer || "결과 없음")}<br>미국 이전 백테스트는 중국 Gate R·E를 모두 통과한 경우에만 실행합니다(사전 동결 규칙). 실행하지 않은 결과는 만들지 않습니다. 데이터 준비 상태: reports/china_replication/US_DATA_FEASIBILITY.md</div>`;
        return;
      }
      if (mode === "kr") {
        const k = C.korea_reference || [];
        body.innerHTML = `<div class="small">한국 KRX 패널(2023-01~2026-11 평가)의 같은 A+B 그룹 결과(paper40-1.0). E1 = 같은 종가(진단), E2 = 다음날 시가, E4 = E3 + KRX 비용.</div><table><tr><th>포트폴리오</th><th>조건</th><th class="num">평가 Sharpe</th><th class="num">평가 연수익</th><th class="num">회전율</th></tr>`
          + k.filter((r) => ["static_LS", "dynamic_LS_refLS"].includes(r.portfolio)).map((r) => `<tr><td class="mono">${esc(r.portfolio)}</td><td>${esc(r.condition)}</td><td class="num">${cnN(r.evaluation_sharpe)}</td><td class="num">${cnP(r.evaluation_ann_return, 1)}</td><td class="num">${cnN(r.turnover)}</td></tr>`).join("") + `</table>`;
        return;
      }
      const gsel = document.getElementById("cnBg").value, ps = document.getElementById("cnBp").value, per = document.getElementById("cnBper").value, u = document.getElementById("cnBu").value;
      const rows = (C.multi || []).filter((r) => r.group === gsel && r.portfolio === ps && r.period === per && r.universe === u);
      const order = ["T1", "T2", "T3", "T4_5", "T4_20"];
      rows.sort((a, b) => order.indexOf(a.timing) - order.indexOf(b.timing));
      const yr = (C.yearly || []).filter((r) => r.portfolio === ps && r.period === per);
      body.innerHTML = `<h3>체결 시점 × 거래비용 (Sharpe)</h3><div style="overflow-x:auto"><table><tr><th>체결</th>${Object.values(CN_COST).map((v) => `<th class="num">${v}</th>`).join("")}<th class="num">연수익 (C0, 복리)</th><th class="num">MDD</th><th class="num">t (NW)</th><th class="num">일 회전율</th><th class="num">손익분기 편도 bp</th></tr>`
        + rows.map((r) => `<tr><td>${esc(CN_TIMING[r.timing] || r.timing)}</td>${Object.keys(CN_COST).map((ck) => `<td class="num">${ck === "C0" ? "<b>" : ""}${cnN(r[ck + "_sharpe"])}${ck === "C0" ? "</b>" : ""}</td>`).join("")}<td class="num">${cnP(r.C0_ann_geo, 1)}</td><td class="num">${cnP(r.C0_mdd, 1)}</td><td class="num">${cnN(r.C0_t_nw)}</td><td class="num">${cnN(r.turnover)}</td><td class="num">${cnN(r.breakeven_bp_per_side, 1)}</td></tr>`).join("") + `</table></div>
        <div class="grid g2" style="margin-top:10px"><div><h3>누적수익 — T1 같은 종가 (진단)</h3>${u === "CN-FULL" && gsel === "F-AB" && ["static_LS", "dynamic_LS_refLS"].includes(ps) ? cnCurveSvg(C, `measured|${gsel}|${ps}|T1|${per}`) : `<div class="small muted">곡선은 CN-FULL · F-AB · 주 포트폴리오만 저장</div>`}</div>
          <div><h3>누적수익 — T2 다음 세션 시가</h3>${u === "CN-FULL" && gsel === "F-AB" && ["static_LS", "dynamic_LS_refLS"].includes(ps) ? cnCurveSvg(C, `measured|${gsel}|${ps}|T2|${per}`) : ""}</div></div>
        ${yr.length ? `<h3 style="margin-top:10px">연도별 Sharpe (F-AB, CN-FULL)</h3><table><tr><th>체결</th>${[...new Set(yr.map((r) => r.year))].map((y) => `<th class="num">${y}</th>`).join("")}</tr>${["T1", "T2"].map((tm) => `<tr><td>${tm}</td>${[...new Set(yr.map((r) => r.year))].map((y) => { const z = yr.find((r) => r.timing === tm && r.year === y); return `<td class="num">${cnN(z && z.sharpe)}</td>`; }).join("")}</tr>`).join("")}</table>` : ""}
        <div class="small muted">비용: C1P = 논문 표에서 역산한 실제 규칙(투자일마다 자본의 5bp), C1a/C1b = 2.5bp 편도/왕복, C2 = 현행 거래소 수수료(2026-11-30 스냅샷, 과거 전체 적용 = 시나리오), C3–C5 = 수수료 + 0.5/1/2틱. 회전율 = Σ|ΔW| (+롤 2|w|), Long-short 총노출 2.</div>`;
    };
    document.querySelectorAll("#cnBm button").forEach((b) => b.addEventListener("click", () => { mode = b.dataset.m; draw(); }));
    ["cnBg", "cnBp", "cnBper", "cnBu"].forEach((id) => document.getElementById(id).addEventListener("change", draw));
    draw();
  }, 0);
  return html;
}

/* ---------------------------------------------------------------- Research Library */
function chinaLibraryCard(C) {
  const g = C.gates || {}, R = g.R || {}, E = g.E || {}, ds = C.dataset || {}, pr = (C.paper || {}).implied_daily_drag_bp || {};
  const ok = (b) => (b ? pill("PASS", "ok") : pill("FAIL", "bad"));
  const e1 = Object.entries(E.by_portfolio || {});
  return `<div class="card" style="margin-bottom:12px;border-color:#3a3f5a"><h3>China Paper Replication & US Transfer ${cnVerdictPill(g.china_verdict)}</h3>
   <div class="kv"><span class="k">원 논문</span><span class="small">Cheng · Liu · Zhou, LLMs and Futures Price Factors in China (arXiv 2509.23609, JFM 10.1002/fut.70061 — 저널판 열람 불가). Wind 52개 품목 × 주력·차주력 = 104 시계열, IS 2018-01~2023-04, OOS 2023-05~2024-10, 비용 0.025%.</span>
   <span class="k">논문 비용 규칙</span><span class="small">총·순 연수익에서 역산한 일 비용 ${cnN(pr.single_geom_median)}bp/일 (80개 포트폴리오 모두 동일) → 회전율과 무관하게 매일 자본의 0.05% 차감, 연수익은 복리.</span>
   <span class="k">재현 데이터</span><span class="small">${fint(ds.products_with_data)}/${fint(ds.products_in_table_a1)} 품목, ${fint(ds.series_with_data)} 시계열, 관측 ${fint(ds.observations_ok)}. 거래소 공식 일별(SHFE·CZCE·CFFEX·INE, AKShare) + DCE는 Sina(2018-09 이후; DCE 공식 사이트는 자동 접근 차단, 우회하지 않음). 현물 100ppi 2013+.</span>
   <span class="k">Gate R</span><span class="small">${ok(R.pass)} 데이터 ${ok((R.R1_data || {}).pass)} · 구현 ${ok((R.R2_implementation || {}).pass)} · 방향 ${ok((R.R3_direction || {}).pass)} (논문 Table 2와 Spearman ${cnN((R.R3_direction || {}).spearman_vs_table2)}, p ${cnN((R.R3_direction || {}).p_one_sided, 3)})</span>
   <span class="k">Gate E</span><span class="small">${ok(E.pass)} ${e1.map(([k, v]) => `${esc(k)}: E1 ${ok(v.E1)} E2 ${ok(v.E2)} E3 ${ok(v.E3)} E4 ${ok(v.E4)}`).join(" · ")}</span>
   <span class="k">미국 이전</span><span class="small">${esc(g.stage2_us_transfer || "—")}</span></div>
   <div class="small muted">보고서: reports/china_replication/FINAL_RECOMMENDATION.md · CHINA_REPLICATION_VERDICT.md · PAPER_REPLICATION_COMPARISON.md · FAILURE_CAUSE_ANALYSIS.md · 사전등록 configs/china_replication.json · 신규 LLM 0 · NH 주문 0 · 유료 데이터 0</div></div>`;
}

/* ---------------------------------------------------------------- Live Trading */
function chinaLiveCard(C) {
  const g = C.gates || {};
  return `<div class="card" style="margin-bottom:12px;border-color:#3a3f5a"><b>중국 재현 연구</b> · 중국 시장 데이터는 주문 기능에 연결되지 않습니다(연구 전용). 미국 원자재 이전: ${esc(g.stage2_us_transfer || "—")}. 승인된 NH DEMO 후보 없음.</div>`;
}
