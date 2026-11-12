// 실제 브라우저 E2E — 지시서 검증 시나리오 A–F + URL 공유 + 좁은 화면 Drawer.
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

await page.goto(`${base}/`, { waitUntil: "networkidle" });
await page.waitForSelector('[data-testid="event-log"]');

// 최종 완료 기준 흐름: 11/04 선택 → 로그 → LLM 이벤트 → 입력 → 근거 → 판단 → 신호·거래 → 원본
await page.click('[data-testid="date-2026-11-04"]');
check("flow 1: 11/04 rows only", (await page.locator('[data-testid="log-body"] [data-row]').count()) === 56);
await clickRow(ev("LLM_RESPONSE", "T9"));
check("flow 2: LLM event → ALLOW detail", (await text("why")).includes("ALLOW"));
check("flow 3: input context shows probability change", (await text("input-context")).includes("98.05%"));
check("flow 4: economic mechanism + uncertainty", (await text("why")).includes("direction POSITIVE") && (await text("why")).includes("other oil drivers"));
check("flow 5: rule evaluation summary", (await text("rule-summary")).includes("규칙상 ALLOW"));
check("flow 6: related trade T9 result", (await text("relation")).includes("T9") && (await text("relation")).includes("−30 USD"));
await page.click('[data-testid="trace-source"]');
check("flow 7: source log with file:line", /events\.jsonl:\d+/.test(await text("trace-body")));
check("URL holds date + event", page.url().includes(`event=${ev("LLM_RESPONSE", "T9")}`) && page.url().includes("date=2026-11-04"));
await shot("01_flow_T9_allow");

// A — ABSTAIN
await clickRow(ev("LLM_RESPONSE", "T5"));
check("A: ABSTAIN reason + inconsistency flagged", (await text("primary-reason")).includes("Unclear") && (await text("rule-summary")).includes("불일치"));
await page.click('[data-testid="trace-model"]');
check("A: raw model response", (await text("trace-body")).includes('"semantic_decision": "ABSTAIN"'));
await shot("02_A_T5_abstain");

// B — Quant signal
await clickRow(ev("QUANT_SIGNAL", "T8"));
check("B: probability, threshold, rule", (await text("input-context")).includes("97.45%") && (await text("why")).includes("2/2 충족"));
check("B: related trade", (await text("relation")).includes("96.14 → 95.90"));
await shot("03_B_T8_signal");

// C — SKIPPED
await clickRow(skippedId);
const c = await text("why");
check("C: skipped diagnostic", c.includes("Execution Diagnostic") && c.includes("NOT AVAILABLE") && c.includes("유효 판단 수에 포함하지 않음"));
await shot("04_C_skipped");

// D — post-hoc / frozen / pre-order timing
await clickRow(retroId);
check("D: post-hoc labelled", (await text("relation")).includes("POST-HOC ASSESSMENT"));
await page.click('[data-testid="date-ALL"]');
await clickRow(frozenId);
check("D: frozen screening not linked", (await text("relation")).includes("NOT LINKED"));
await shot("05_D_frozen");

// E — raw trace with highlighting
await clickRow(ev("LLM_RESPONSE", "T8"));
await page.click('[data-testid="trace-input"]');
check("E: input JSON highlighted fields", (await page.locator('[data-testid="trace-body"] [data-hit]').count()) > 3);
await page.click('[data-testid="trace-rule"]');
check("E: rule evaluation quotes prompt", (await text("trace-body")).includes("ALLOW requires"));

// exit with quote outage
await clickRow(ev("EXIT_TRIGGER", "T6"));
check("exit T6: repeated quote time shown", (await text("why")).includes("갱신 없음"));
await shot("06_exit_T6_outage");

// filters, trade view, search
await page.click('[data-testid="llm-ABSTAIN"]');
check("filter: ABSTAIN → 9 rows", (await page.locator('[data-testid="log-body"] [data-row]').count()) === 9);
await page.click('[data-testid="llm-ALL"]');
await page.click('[data-testid="view-trade"]');
check("trade view grouping", (await text("log-body")).includes("LLM NOT LINKED"));
await shot("07_trade_view");
await page.click('[data-testid="view-event"]');
await page.fill('[aria-label="이벤트 검색"]', "T7");
check("search T7", (await page.locator('[data-testid="log-body"] [data-row]').count()) > 5);
await page.fill('[aria-label="이벤트 검색"]', "");

// keyboard
const p0 = await text("position");
await page.focus('[data-testid="event-log"]');
await page.keyboard.press("ArrowDown");
check("keyboard ↓ moves selection", (await text("position")) !== p0);

// Data source popover
await page.click('[data-testid="source-toggle"]');
check("data source + validation", (await text("source-menu")).includes("무결성 검증"));
await page.click('[data-testid="source-toggle"]');

// URL deep link
const target = ev("LLM_RESPONSE", "T6");
await page.goto(`${base}/?date=2026-11-04&event=${target}`, { waitUntil: "networkidle" });
await page.waitForSelector('[data-testid="event-log"]');
check("deep link opens same event", (await page.locator(`[data-row="${target}"]`).getAttribute("aria-selected")) === "true");

// F — presentation
await page.goto(`${base}/?mode=presentation`, { waitUntil: "networkidle" });
await page.waitForSelector('[data-testid="stage"]');
const box = await page.locator('[data-testid="stage"]').boundingBox();
check("F: 1920×1080 stage", Math.round(box.width) === 1920 && Math.round(box.height) === 1080);
check("F: representative is a real LLM decision", (await text("detail-header")).includes("LLM_RESPONSE"));

// narrow: drawer
await page.setViewportSize({ width: 1200, height: 860 });
await page.goto(`${base}/`, { waitUntil: "networkidle" });
await page.waitForSelector('[data-testid="event-log"]');
check("narrow: detail opens as drawer", (await page.locator('[data-testid="drawer"]').count()) === 1);
await page.click('[aria-label="상세 닫기"]');
await clickRow(ev("QUANT_SIGNAL", "T3"));
check("narrow: row click reopens drawer", (await page.locator('[data-testid="drawer"] [data-testid="input-context"]').count()) === 1);
await shot("08_narrow_drawer");

await browser.close();
check("no console errors", errors.length === 0, errors.slice(0, 3).join(" | "));
const failed = results.filter((r) => !r.ok);
console.log(`\n${results.length - failed.length}/${results.length} passed`);
if (failed.length) process.exit(1);
