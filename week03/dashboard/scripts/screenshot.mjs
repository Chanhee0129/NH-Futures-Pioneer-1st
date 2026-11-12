// 발표용 1920×1080 PNG 생성 + 브라우저 콘솔 오류 점검.
// 사용: npm run build && npm run preview  (다른 터미널)  →  npm run screenshot
//   BASE_URL=http://localhost:5173 node scripts/screenshot.mjs   (dev 서버 대상)
//   --clips <dir>  : 육안 검수용 4분할 확대 이미지도 저장
// 설치된 Edge/Chrome 을 사용한다 (브라우저 다운로드 없음).
import { chromium } from "playwright-core";
import { mkdir } from "node:fs/promises";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const base = process.env.BASE_URL ?? "http://localhost:4173";
const out = resolve(here, "..", "screenshots", "peco_presentation_1920x1080.png");
const clipIndex = process.argv.indexOf("--clips");
const clipDir = clipIndex > 0 ? resolve(process.argv[clipIndex + 1]) : null;
const query = process.env.QUERY ?? "mode=presentation&static=1";

async function launch() {
  for (const channel of ["msedge", "chrome"]) {
    try {
      return await chromium.launch({ channel, headless: true });
    } catch {
      /* 다음 채널 시도 */
    }
  }
  throw new Error("Edge 또는 Chrome 이 필요합니다.");
}

const browser = await launch();
const page = await browser.newPage({ viewport: { width: 1920, height: 1080 }, deviceScaleFactor: 1 });
const errors = [];
page.on("console", (m) => m.type() === "error" && errors.push(m.text()));
page.on("pageerror", (e) => errors.push(String(e)));

await page.goto(`${base}/?${query}`, { waitUntil: "networkidle" });
await page.waitForSelector('[data-testid="graph"]');
await page.evaluate(() => document.fonts.ready);
await page.waitForTimeout(400);

// 잘림 검사: 패널 본문이 영역을 넘치는지, 화면 밖으로 나간 패널이 있는지
const layout = await page.evaluate(() => {
  const issues = [];
  for (const el of document.querySelectorAll("[data-testid]")) {
    const r = el.getBoundingClientRect();
    if (r.width === 0) continue;
    if (r.right > window.innerWidth + 1 || r.bottom > window.innerHeight + 1 || r.left < -1 || r.top < -1)
      issues.push(`${el.getAttribute("data-testid")} out of viewport (${Math.round(r.left)},${Math.round(r.top)},${Math.round(r.right)},${Math.round(r.bottom)})`);
  }
  for (const id of ["thesis", "inspector"]) {
    const body = document.querySelector(`[data-testid="${id}"] > div`);
    if (body && body.scrollHeight > body.clientHeight + 1) issues.push(`${id} content overflows by ${body.scrollHeight - body.clientHeight}px`);
  }
  return issues;
});

await mkdir(dirname(out), { recursive: true });
await page.screenshot({ path: out, type: "png" });
if (clipDir) {
  await mkdir(clipDir, { recursive: true });
  const cells = { tl: [0, 0], tr: [960, 0], bl: [0, 540], br: [960, 540] };
  for (const [name, [x, y]] of Object.entries(cells))
    await page.screenshot({ path: join(clipDir, `clip_${name}.png`), clip: { x, y, width: 960, height: 540 } });
}
await browser.close();

console.log("saved", out);
console.log("console errors:", errors.length, errors.slice(0, 5));
console.log("layout issues:", layout.length, layout);
if (errors.length || layout.length) process.exit(1);
