// 브라우저 E2E 점검: 선택 동기화, 리플레이, 필터, 원본 JSON, 빈 상태, 콘솔 오류.
// 사용: (dev 또는 preview 서버 실행 후)  BASE_URL=http://localhost:4173 node scripts/e2e.mjs [--shots <dir>]
import { chromium } from "playwright-core";
import { mkdir } from "node:fs/promises";
import { join, resolve } from "node:path";

const base = process.env.BASE_URL ?? "http://localhost:4173";
const shotIndex = process.argv.indexOf("--shots");
const shotDir = shotIndex > 0 ? resolve(process.argv[shotIndex + 1]) : null;
if (shotDir) await mkdir(shotDir, { recursive: true });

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

await page.goto(`${base}/?static=1`, { waitUntil: "networkidle" });
await page.waitForSelector('[data-testid="graph"]');

// 1. 초기 대표 이벤트
check("initial: KPI trades = 9", (await text("kpi-trades")).includes("9"));
check("initial: KPI net = −$75", (await text("kpi-pnl")).includes("−$75"));
check("initial: representative judgment shown", ["ALLOW", "ABSTAIN", "VETO"].includes((await text("judgment-decision")).trim()));
await shot("01_normal_initial");

// 2. 11/03 거래 선택 → LLM 빈 상태
await page.click('[data-testid="trade-T1"]');
check("T1: inspector empty state", (await text("inspector-empty")).includes("NO LLM JUDGMENT"));
check("T1: LLM node off", (await page.locator('[data-node="llm"]').getAttribute("data-state")) === "off");
check("T1: order path active", (await page.locator('[data-node="order"]').getAttribute("data-state")) === "active");
await shot("02_T1_no_llm");

// 3. 건너뛴 판단 (T7) + 사후 재평가 탭
await page.click('[data-testid="trade-T7"]');
check("T7: decision SKIPPED", (await text("judgment-decision")).includes("SKIPPED"));
await page.locator('[role="tab"]', { hasText: "POST-HOC" }).click();
check("T7: post-hoc tab marked not original", (await text("judgment-timing")).includes("NOT ORIGINAL"));
await shot("03_T7_posthoc");

// 4. AFTER_ORDER 판단 (T5)
await page.click('[data-testid="trade-T5"]');
check("T5: ABSTAIN recorded AFTER ORDER", (await text("judgment-decision")).includes("ABSTAIN") && (await text("judgment-timing")).includes("AFTER ORDER"));

// 5. Frozen screening
await page.locator('[role="tab"]', { hasText: "FROZEN H+" }).click();
check("frozen: ABSTAIN + UNANIMOUS", (await text("judgment-decision")).includes("ABSTAIN") && (await text("judgment-timing")).includes("UNANIMOUS"));
check("frozen: core state", (await text("core-state")).includes("DECISION FROZEN"));
await shot("04_frozen");

// 6. 리플레이
await page.click('[data-testid="trade-T8"]');
await page.click('[aria-label="Restart"]');
const p0 = await text("replay-progress");
await page.click('[aria-label="Next event"]');
await page.click('[aria-label="Next event"]');
const p2 = await text("replay-progress");
check("replay: restart → 1, next ×2 → 3", p0.startsWith("1/") && p2.startsWith("3/"), `${p0} → ${p2}`);
await page.click('[aria-label="Previous event"]');
check("replay: prev → 2", (await text("replay-progress")).startsWith("2/"));
await page.locator('[data-testid="replay-controls"] button', { hasText: "4x" }).click();
await page.click('[aria-label="Play"]');
await page.waitForTimeout(1300);
await page.click('[aria-label="Pause"]');
const p3 = parseInt(await text("replay-progress"), 10);
check("replay: play at 4x advances", p3 >= 5, `position ${p3}`);

// 7. 날짜 필터
await page.locator('[aria-label="Date selector"] button', { hasText: "11.03" }).click();
check("day filter: chart 11.04 hidden", (await page.locator('[data-testid="chart-2026-11-04"]').count()) === 0);
check("day filter: replay total shrinks", parseInt((await text("replay-progress")).split("/")[1], 10) < 107);
await page.locator('[aria-label="Date selector"] button', { hasText: "ALL" }).click();

// 8. 로그: 범위·검색·원본 JSON
await page.click('[data-testid="trade-T9"]');
const scoped = parseInt(await text("log-count"), 10);
await page.click('[data-testid="scope-ALL"]');
const all = parseInt(await text("log-count"), 10);
check("log: THIS TRADE < ALL", scoped > 0 && scoped < all, `${scoped} < ${all}`);
await page.fill('[aria-label="Search events"]', "LLM_RESPONSE");
check("log: search LLM_RESPONSE → 4 rows", parseInt(await text("log-count"), 10) === 4);
await page.locator('[data-testid="log-body"] [data-row]').first().click();
check("log row → inspector synced", ["ALLOW", "ABSTAIN"].includes((await text("judgment-decision")).trim()));
await page.locator('[data-testid="log-body"] [aria-label^="Open raw JSON"]').first().click();
check("raw JSON drawer shows decision + source", (await text("drawer-body")).includes("semantic_decision") && (await text("drawer")).includes("events.jsonl"));
await shot("05_raw_json");
await page.keyboard.press("Escape");
check("drawer closes on Escape", (await page.locator('[data-testid="drawer"]').count()) === 0);
await page.fill('[aria-label="Search events"]', "zzz-no-such-event");
check("log: empty state", (await text("log-body")).includes("NO MATCHING RECORD"));
await page.fill('[aria-label="Search events"]', "");

// 9. 원본 응답 / 가설 선택
await page.click('[data-testid="trade-T8"]');
await page.click('[data-testid="open-raw"]');
check("raw model response drawer", (await text("drawer-body")).includes('"relationship_id"'));
await page.keyboard.press("Escape");
await page.click('[data-testid="hyp-H_MINUS"]');
check("hypothesis card toggles", (await page.locator('[data-testid="hyp-H_MINUS"]').getAttribute("aria-pressed")) === "true");

// 10. 발표 모드
await page.goto(`${base}/?mode=presentation&static=1`, { waitUntil: "networkidle" });
await page.waitForSelector('[data-testid="stage"]');
check("presentation: search hidden", (await page.locator('[aria-label="Search events"]').count()) === 0);
const box = await page.locator('[data-testid="stage"]').boundingBox();
check("presentation: 1920×1080 stage", Math.round(box.width) === 1920 && Math.round(box.height) === 1080);

// 11. 작은 창 (1440×900)에서도 넘침 없이 동작
await page.setViewportSize({ width: 1440, height: 900 });
await page.goto(`${base}/?static=1`, { waitUntil: "networkidle" });
await page.waitForSelector('[data-testid="graph"]');
await shot("06_normal_1440x900");

await browser.close();
check("no console errors", errors.length === 0, errors.slice(0, 3).join(" | "));
const failed = results.filter((r) => !r.ok);
console.log(`\n${results.length - failed.length}/${results.length} passed`);
if (failed.length) process.exit(1);
