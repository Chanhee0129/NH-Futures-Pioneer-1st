// 실제 브라우저 E2E — Hybrid Review(기본 화면) + Event Log 시나리오 A–F + URL 공유 + 발표 모드 + 좁은 화면.
// 사용: (dev 또는 preview 서버 실행 후)  BASE_URL=http://localhost:4173 node scripts/e2e.mjs [--shots <dir>]
import { chromium } from "playwright-core";
import { mkdir, readFile } from "node:fs/promises";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const base = process.env.BASE_URL ?? "http://localhost:4173";
const shotIndex = process.argv.indexOf("--shots");
const shotDir = shotIndex > 0 ? resolve(process.argv[shotIndex + 1]) : null;
if (shotDir) await mkdir(shotDir, { recursive: true });

const data = JSON.parse(await readFile(resolve(here, "..", "public", "data", "replay.json"), "utf-8"));
const trade = (label) => data.trades.find((t) => t.label === label);
const ev = (type, label) => data.events.find((e) => e.type === type && e.trade_id === trade(label).id).id;
const skippedId = data.events.find((e) => e.type === "LLM_REQUEST" && e.status === "SKIPPED_DATA").id;
const retroId = data.events.find((e) => e.type === "LLM_REPLAY").id;
const frozenId = data.events.find((e) => e.type === "DECISION_FROZEN").id;
const FORBIDDEN = /approved the actual order|prevented the trade|improved profitability/i;

async function launch() {
  for (const channel of ["msedge", "chrome"]) {
    try {
      return await chromium.launch({ channel, headless: true });
    } catch {
      /* next */
    }
  }
  throw new Error("Edge 또는 Chrome 이 필요합니다.");
}

const results = [];
const check = (name, ok, detail = "") => {
  results.push({ name, ok });
  console.log(`${ok ? "PASS" : "FAIL"} ${name}${detail ? " — " + detail : ""}`);
};

const browser = await launch();
const page = await browser.newPage({ viewport: { width: 1920, height: 1080 } });
const errors = [];
page.on("console", (m) => m.type() === "error" && errors.push(m.text()));
page.on("pageerror", (e) => errors.push(String(e)));
const shot = async (name) => shotDir && (await page.screenshot({ path: join(shotDir, name + ".png") }));
const text = (id) => page.locator(`[data-testid="${id}"]`).first().innerText();
const clickRow = (id) => page.click(`[data-row="${id}"]`);
const clickTrade = (label) => page.click(`[data-trade="${label}"]`);
const ready = () => page.waitForSelector('[data-testid="center"]');

/* ---------------- Hybrid Review (기본) ---------------- */
await page.goto(`${base}/`, { waitUntil: "networkidle" });
await ready();
check("H1: default tab is Hybrid Review on 11/04", (await page.getAttribute('[data-testid="tab-hybrid"]', "aria-selected")) === "true" && (await page.locator("[data-trade]").count()) === 5);
check("H2: T8 selected with Quant/LLM side by side", (await page.getAttribute('[data-trade="T8"]', "aria-selected")) === "true" && (await text("quant-card")).includes("+1.95%p") && (await text("llm-card")).includes("ALLOW"));
check("H3: integration status (shadow only, quant controls order)", (await text("integration-status")).includes("LLM REVIEWED BEFORE ORDER") && (await text("integration-status")).includes("ORDER CONTROLLED BY QUANT"));
check("H4: primary reason + hypotheses visible", (await text("primary-reason")).includes("H_PLUS") && (await text("hypotheses")).includes("NOT_REJECTED"));
check("H5: two-lane timeline shows pre-order review", (await text("two-lane")).includes("Reviewed Before Order"));
await shot("01_hybrid_T8");
const expect = { T5: ["ABSTAIN", "Reviewed After Order"], T6: ["ALLOW", "Reviewed After Order"], T7: ["SKIPPED_DATA", "No Model Output"], T9: ["ALLOW", "Reviewed Before Order"] };
for (const [label, [decision, timing]] of Object.entries(expect)) {
  await clickTrade(label);
  const llm = await text("llm-card");
  check(`H6: ${label} → ${decision} · ${timing}`, llm.includes(decision) && llm.includes(timing) && (await text("two-lane")).includes(label));
}
await clickTrade("T5");
check("H7: T5 POLICY MISMATCH", (await text("llm-card")).includes("POLICY MISMATCH"));
await page.click('[data-testid="audit-expander"] summary');
check("H8: policy audit grounded in raw_text", (await text("raw-check")).includes("horizon_assessment=INCOMPATIBLE") && (await text("rule-summary")).includes("규칙상 VETO"));
await shot("02_hybrid_T5_mismatch");
check("H9: no forbidden claims", !FORBIDDEN.test(await page.locator("body").innerText()));
await page.click('[data-testid="open-in-log"]');
check("H10: open in Event Log keeps the event", (await page.getAttribute('[data-testid="tab-event"]', "aria-selected")) === "true" && (await page.getAttribute(`[data-row="${ev("LLM_RESPONSE", "T5")}"]`, "aria-selected")) === "true");

/* ---------------- Event Log scenarios ---------------- */
await page.goto(`${base}/?view=event&date=2026-11-04`, { waitUntil: "networkidle" });
await ready();
await clickRow(ev("LLM_RESPONSE", "T9"));
check("A1: LLM event → why + paired", (await text("why")).includes("ALLOW") && (await text("quant-card")).includes("98.05%"));
await page.click('[data-testid="trace-source"]');
check("A2: source log with file:line", /events\.jsonl:\d+/.test(await text("trace-body")));
check("A3: URL holds date + event", page.url().includes(`event=${ev("LLM_RESPONSE", "T9")}`) && page.url().includes("date=2026-11-04"));
await clickRow(ev("LLM_RESPONSE", "T5"));
await page.click('[data-testid="trace-model"]');
check("A4: raw model response", (await text("trace-body")).includes('"semantic_decision": "ABSTAIN"'));
await clickRow(ev("QUANT_SIGNAL", "T8"));
check("B: quant signal rule + trade", (await text("input-context")).includes("97.45%") && (await text("why")).includes("2/2 충족") && (await text("relation")).includes("96.14 → 95.90"));
await clickRow(skippedId);
check("C: skipped diagnostic", (await text("why")).includes("Execution Diagnostic") && (await text("why")).includes("유효 판단 수에 포함하지 않음"));
await clickRow(retroId);
check("D1: post-hoc labelled", (await text("relation")).includes("POST-HOC ASSESSMENT"));
await clickRow(ev("EXIT_TRIGGER", "T6"));
check("D2: T6 exit — no logged outage, delay observed", (await text("why")).includes("장애 이벤트 기록 없음") && (await text("why")).includes("관측됨"));
await shot("03_exit_T6");
await page.click('[data-testid="date-ALL"]');
await clickRow(frozenId);
check("D3: frozen screening not linked", (await text("relation")).includes("NOT LINKED"));
await clickRow(ev("LLM_RESPONSE", "T8"));
await page.click('[data-testid="trace-input"]');
check("E1: input JSON highlighted", (await page.locator('[data-testid="trace-body"] [data-hit]').count()) > 3);
await page.click('[data-testid="trace-rule"]');
check("E2: rule evaluation quotes prompt", (await text("trace-body")).includes("ALLOW requires"));
await page.click('[data-testid="llm-ABSTAIN"]');
check("filter: ABSTAIN (live) → 1 row", (await page.locator('[data-testid="log-body"] [data-row]').count()) === 1);
await page.click('[data-testid="llm-ALL"]');
await page.click('[data-testid="kind-screening"]');
check("filter: screening → 2 decisions + 6 calls", (await page.locator('[data-testid="log-body"] [data-row]').count()) === 8);
await page.click('[data-testid="kind-ALL"]');
await page.click('[data-testid="tab-trade"]');
check("Trade Events tab", (await text("log-body")).includes("LLM NOT LINKED"));
await page.click('[data-testid="source-toggle"]');
check("data source + validation", (await text("source-menu")).includes("무결성 검증"));
await page.click('[data-testid="source-toggle"]');

/* ---------------- deep link / presentation / narrow ---------------- */
const target = ev("LLM_RESPONSE", "T6");
await page.goto(`${base}/?date=2026-11-04&event=${target}`, { waitUntil: "networkidle" });
await ready();
check("deep link opens same trade in Hybrid Review", (await page.getAttribute('[data-trade="T6"]', "aria-selected")) === "true");
await page.goto(`${base}/?mode=presentation`, { waitUntil: "networkidle" });
await page.waitForSelector('[data-testid="stage"]');
const box = await page.locator('[data-testid="stage"]').boundingBox();
check("F1: 1920×1080 stage", Math.round(box.width) === 1920 && Math.round(box.height) === 1080);
check("F2: hybrid table + T8 comparison", (await page.locator("[data-trade]").count()) === 5 && (await text("llm-card")).includes("ALLOW") && (await text("quant-card")).includes("LONG"));
await page.setViewportSize({ width: 1200, height: 860 });
await page.goto(`${base}/`, { waitUntil: "networkidle" });
await ready();
check("narrow: detail opens as drawer", (await page.locator('[data-testid="drawer"]').count()) === 1);
await page.click('[aria-label="상세 닫기"]');
await clickTrade("T9");
check("narrow: trade click reopens drawer", (await page.locator('[data-testid="drawer"] [data-testid="paired"]').count()) === 1);
await shot("04_narrow");

await browser.close();
check("no console errors", errors.length === 0, errors.slice(0, 3).join(" | "));
const failed = results.filter((r) => !r.ok);
console.log(`\n${results.length - failed.length}/${results.length} passed`);
if (failed.length) process.exit(1);
