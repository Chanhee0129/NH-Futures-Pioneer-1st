// 결정 보고 화면 일괄 캡처 (Export 또는 SAMPLE 스택 대상, 읽기 전용).
//   node scripts/report_batch.mjs --base http://127.0.0.1:3020 --kind real|sample --out <dir> [--since <ISO>] [--source <label>]
// 결정마다 <decision_id>_at_t.png (판단 시점만), <decision_id>_post.png (사후 30분 포함), <decision_id>.json 을 만들고
// report_index.json / capture_validation.json 에 메타데이터(결정 ID, 데이터 출처, 캡처 시각, 실제/SAMPLE, sha256, 크기)를 쓴다.
import { chromium } from 'playwright';
import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';

const args = {};
for (let i = 2; i < process.argv.length; i++) {
  const a = process.argv[i];
  if (a.startsWith('--')) args[a.slice(2)] = process.argv[i + 1] && !process.argv[i + 1].startsWith('--') ? process.argv[++i] : true;
}
const BASE = args.base;
const KIND = args.kind; // real | sample
const OUT = path.resolve(args.out);
const SINCE = args.since ? new Date(args.since).getTime() : 0;
if (!BASE || !['real', 'sample'].includes(KIND)) throw new Error('usage: --base URL --kind real|sample --out DIR');
fs.mkdirSync(OUT, { recursive: true });

const api = async (p) => {
  const r = await fetch(`${BASE}/api${p}`);
  if (!r.ok) throw new Error(`HTTP ${r.status} ${p}`);
  return r.json();
};
const sha = (f) => crypto.createHash('sha256').update(fs.readFileSync(f)).digest('hex');
const pngSize = (f) => { const b = fs.readFileSync(f); return [b.readUInt32BE(16), b.readUInt32BE(20)]; };

const status = (await api('/status')).data;
if (KIND === 'sample' && !status.sample_data) throw new Error('kind=sample but the backend is not in SAMPLE mode');
if (KIND === 'real' && status.sample_data) throw new Error('kind=real but the backend is in SAMPLE mode');
const decisions = (await api('/decisions')).data.filter((d) => new Date(d.timestamp).getTime() >= SINCE);
console.log(`${decisions.length} decisions to capture (${KIND})`);

const browser = await chromium.launch({ channel: process.env.PW_CHANNEL ?? 'chrome' });
const ctx = await browser.newContext({ viewport: { width: 1920, height: 1080 }, deviceScaleFactor: 1, colorScheme: 'dark' });
const index = [];
const checks = [];

async function capture(decision, mode) {
  const file = path.join(OUT, `${decision.decision_id}_${mode}.png`);
  const url = `${BASE}/report?decision=${decision.decision_id}&post=${mode === 'post' ? 1 : 0}`;
  const page = await ctx.newPage();
  const consoleErrors = [];
  page.on('pageerror', (e) => consoleErrors.push(e.message));
  try {
    await page.goto(url, { waitUntil: 'networkidle', timeout: 60_000 });
    await page.getByTestId('report').waitFor({ timeout: 30_000 });
    await page.locator('[data-testid=market-chart] canvas').first().waitFor({ timeout: 20_000 });
    await page.waitForTimeout(2500);
    const probe = await page.evaluate(() => {
      const report = document.querySelector('[data-testid=report]');
      const r = report.getBoundingClientRect();
      // text clipped by an ellipsis or hidden overflow inside the report
      const clipped = [...report.querySelectorAll('dd, td, span, div')].filter((el) => {
        const cs = getComputedStyle(el);
        return el.children.length === 0 && el.textContent.trim() && (cs.overflow === 'hidden' || cs.textOverflow === 'ellipsis') && el.scrollWidth > el.clientWidth + 1;
      }).map((el) => el.textContent.trim().slice(0, 60));
      return {
        report_box: [Math.round(r.width), Math.round(r.height)],
        page_scroll: [document.documentElement.scrollWidth, document.documentElement.scrollHeight],
        sample_banner: !!document.querySelector('[data-testid=report-sample]'),
        real_banner: !!document.querySelector('[data-testid=report-real]'),
        ids: document.querySelector('[data-testid=report-ids]')?.textContent ?? '',
        chain: document.querySelector('[data-testid=report-chain]')?.textContent ?? '',
        action: document.querySelector('[data-testid=report-action]')?.textContent ?? '',
        no_future_data: document.body.textContent.includes('미래 데이터 없음'),
        post_shade: !!document.querySelector('[data-testid=post-hoc-shade]'),
        clipped,
      };
    });
    await page.screenshot({ path: file });
    const [w, h] = pngSize(file);
    const ok = w === 1920 && h === 1080 && probe.page_scroll[0] === 1920 && probe.page_scroll[1] === 1080
      && probe.ids.includes(decision.decision_id) && (KIND === 'sample' ? probe.sample_banner : probe.real_banner && !probe.sample_banner)
      && probe.no_future_data && (mode === 'post' ? probe.post_shade : !probe.post_shade) && consoleErrors.length === 0;
    return { file, w, h, probe, ok, consoleErrors };
  } finally {
    await page.close();
  }
}

for (const d of decisions) {
  const full = (await api(`/decisions/${d.decision_id}`)).data;
  fs.writeFileSync(path.join(OUT, `${d.decision_id}.json`), JSON.stringify({ kind: KIND, source: status.source_label ?? status.data_origin, decision: full }, null, 1));
  for (const mode of ['at_t', 'post']) {
    let res = null;
    let error = null;
    for (let attempt = 1; attempt <= 3 && !res?.ok; attempt++) {
      try { res = await capture(d, mode); } catch (e) { error = String(e.message ?? e).slice(0, 200); }
    }
    const rec = {
      decision_id: d.decision_id, event_id: d.event_id, decision_time_utc: d.timestamp, mode, kind: KIND,
      data_origin: status.data_origin, data_source: status.source_label ?? (KIND === 'sample' ? 'SAMPLE fixture' : 'live'),
      llm_action: d.action ?? d.llm_status, risk: d.risk_result, order_state: d.order_state, final_status: d.final_status,
      nh_orders: d.nh_orders ?? 0, file: res ? path.basename(res.file) : null, sha256: res ? sha(res.file) : null,
      width: res?.w ?? null, height: res?.h ?? null, captured_at_utc: new Date().toISOString(),
      status: res?.ok ? 'OK' : 'FAILED', error: res?.ok ? null : (error ?? 'validation failed'),
    };
    index.push(rec);
    checks.push({ decision_id: d.decision_id, mode, ok: !!res?.ok, probe: res?.probe ?? null, console_errors: res?.consoleErrors ?? [], error });
    console.log(rec.status, mode, d.decision_id.slice(0, 8), rec.llm_action, rec.final_status);
  }
}
await browser.close();

const merge = (file, rows, key) => {
  const prev = fs.existsSync(file) ? JSON.parse(fs.readFileSync(file, 'utf8')) : [];
  const keep = prev.filter((r) => !rows.some((n) => key(n) === key(r)));
  fs.writeFileSync(file, JSON.stringify([...keep, ...rows], null, 1));
};
const root = path.dirname(OUT);
merge(path.join(root, 'report_index.json'), index, (r) => `${r.kind}:${r.decision_id}:${r.mode}`);
merge(path.join(root, 'capture_validation.json'), checks.map((c) => ({ ...c, kind: KIND, checked_at_utc: new Date().toISOString() })), (r) => `${r.kind}:${r.decision_id}:${r.mode}`);
const failed = index.filter((r) => r.status !== 'OK').length;
console.log(`done: ${index.length - failed} ok, ${failed} failed`);
process.exit(failed ? 1 : 0);
