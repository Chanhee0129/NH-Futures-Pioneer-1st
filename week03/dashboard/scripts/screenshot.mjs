// 발표용 1920×1080 PNG (실제 동작 화면) + 콘솔 오류·레이아웃 점검.
// 사용: npm run build && npm run preview (다른 터미널) → npm run screenshot
//   BASE_URL=http://localhost:5173 node scripts/screenshot.mjs   (dev 서버 대상)
//   QUERY="mode=presentation&event=E00123"  (기본: 발표 모드 + 대표 이벤트)
//   --clips <dir> : 4분할 확대 이미지 저장
// 설치된 Edge/Chrome 을 사용한다 (브라우저 다운로드 없음).
import { chromium } from "playwright-core";
import { mkdir } from "node:fs/promises";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const base = process.env.BASE_URL ?? "http://localhost:4173";
const out = resolve(here, "..", "screenshots", process.env.OUT ?? "peco_presentation_1920x1080.png");
const clipIndex = process.argv.indexOf("--clips");
const clipDir = clipIndex > 0 ? resolve(process.argv[clipIndex + 1]) : null;
const query = process.env.QUERY ?? "mode=presentation";

async function launch() {
  for (const channel of ["msedge", "chrome"]) {
    try {
      return await chromium.launch({ channel, headless: true });
    } catch {
      /* 다음 채널 */
    }
  }
  throw new Error("Edge 또는 Chrome 이 필요합니다.");
}

const browser = await launch();
const page = await browser.newPage({ viewport: { width: 1920, height: 1080 }, deviceScaleFactor: Number(process.env.DPR ?? 1) });
const errors = [];
page.on("console", (m) => m.type() === "error" && errors.push(m.text()));
page.on("pageerror", (e) => errors.push(String(e)));

await page.goto(`${base}/?${query}`, { waitUntil: "networkidle" });
await page.waitForSelector('[data-testid="center"]');
await page.evaluate(() => document.fonts.ready);
await page.waitForTimeout(300);

const layout = await page.evaluate(() => {
  const issues = [];
  const vw = window.innerWidth;
  const vh = window.innerHeight;
  const presentation = !!document.querySelector('[data-testid="stage"]');
  for (const id of ["kpi", "activity", "center", "detail", ...(presentation ? [] : ["sidenav"])]) {
    const el = document.querySelector(`[data-testid="${id}"]`);
    if (!el) {
      issues.push(`${id} missing`);
      continue;
    }
    const r = el.getBoundingClientRect();
    if (r.right > vw + 1 || r.bottom > vh + 1) issues.push(`${id} outside viewport (${Math.round(r.right)}×${Math.round(r.bottom)})`);
  }
  // 첫 화면에서 판단 근거 핵심 영역이 스크롤 없이 보여야 한다
  const detail = document.querySelector('[data-testid="detail"]');
  const dr = detail?.getBoundingClientRect();
  // 발표 화면: Hybrid 표 · Quant/LLM 비교 · 판단 근거(최종 판정·사유·가설)가 첫 화면에 보여야 함
  for (const id of ["detail-header", "paired", "primary-reason", "hypotheses"]) {
    const el = document.querySelector(`[data-testid="${id}"]`);
    if (!el || !dr) continue;
    const r = el.getBoundingClientRect();
    if (r.bottom > dr.bottom + 1) issues.push(`${id} below the fold of the detail panel`);
  }
  // 작은 글씨 검사 (11px 미만)
  let tiny = 0;
  for (const el of document.querySelectorAll("body *")) {
    if (!el.childNodes.length || ![...el.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim())) continue;
    const fs = parseFloat(getComputedStyle(el).fontSize);
    const r = el.getBoundingClientRect();
    if (fs < 10 && r.width > 0 && r.bottom < vh) tiny++;
  }
  if (tiny) issues.push(`${tiny} text nodes under 10px`);
  const rows = document.querySelectorAll('[data-testid="hybrid-body"] [data-trade], [data-testid="log-body"] [data-row]');
  let visibleRows = 0;
  const body = (document.querySelector('[data-testid="hybrid-body"]') ?? document.querySelector('[data-testid="log-body"]'))?.getBoundingClientRect();
  for (const r of rows) {
    const b = r.getBoundingClientRect();
    if (body && b.top >= body.top && b.bottom <= body.bottom) visibleRows++;
  }
  return { issues, visibleRows };
});

await mkdir(dirname(out), { recursive: true });
await page.screenshot({ path: out, type: "png" });
if (clipDir) {
  await mkdir(clipDir, { recursive: true });
  const cells = { tl: [0, 0], tr: [960, 0], bl: [0, 540], br: [960, 540] };
  for (const [name, [x, y]] of Object.entries(cells)) await page.screenshot({ path: join(clipDir, `clip_${name}.png`), clip: { x, y, width: 960, height: 540 } });
}
await browser.close();

console.log("saved", out);
console.log("visible table rows:", layout.visibleRows);
console.log("console errors:", errors.length, errors.slice(0, 5));
console.log("layout issues:", layout.issues.length, layout.issues);
if (errors.length || layout.issues.length) process.exit(1);
