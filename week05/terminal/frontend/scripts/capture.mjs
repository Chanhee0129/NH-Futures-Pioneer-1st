// 주의: 이 실시간 감시 모드는 CPI 수집기 실행 중에는 쓰지 않는다 (터미널 백엔드가 수집기 파일을 직접 읽기 때문).
// 수집기 실행 중에는 scripts/report_from_export.ps1 (읽기 전용 Export 일괄 캡처)을 쓴다.
// 결정 자동 캡처: 터미널 스트림을 구독하다가 LLM 판단·주문·체결·CPI 실제치 수신이 생기면
// 결정 보고 화면(/report)을 PNG로 저장한다. 읽기 전용 — 엔진, NH, 주문 경로에 접근하지 않는다.
//
//   node scripts/capture.mjs [--base http://127.0.0.1:3005] [--out ../captures] [--until 18:40] [--backfill]
//
// 결정마다: at_t.png (판단 시점만), cockpit.png (그 순간의 콕핏), decision.json (결정 기록 원본),
//           post30.png (판단 30분 뒤, 사후 결과 포함 — 시간이 되면 자동으로 한 번 더 찍음)
import { chromium } from 'playwright';
import fs from 'node:fs';
import path from 'node:path';

const args = Object.fromEntries(
  process.argv.slice(2).reduce((acc, a, i, all) => {
    if (a.startsWith('--')) acc.push([a.slice(2), all[i + 1] && !all[i + 1].startsWith('--') ? all[i + 1] : true]);
    return acc;
  }, []),
);
const BASE = args.base ?? 'http://127.0.0.1:3005';
const OUT = path.resolve(args.out ?? path.join(import.meta.dirname, '..', '..', 'captures'));
const POST_MIN = 30;
const untilKst = String(args.until ?? '18:40');
const untilAt = (() => {
  const d = new Date();
  const kstDate = new Date(d.getTime() + 9 * 3600e3).toISOString().slice(0, 10);
  return new Date(`${kstDate}T${untilKst}:00+09:00`).getTime();
})();
const CHANNELS = 'llm_decision,order_update,fill_update,economic_event';

fs.mkdirSync(OUT, { recursive: true });
const STATE = path.join(OUT, 'state.json');
const INDEX = path.join(OUT, 'index.csv');
const LOG = path.join(OUT, 'capture.log');
const state = fs.existsSync(STATE) ? JSON.parse(fs.readFileSync(STATE, 'utf8')) : { cursor: null, done: {}, post: {} };
if (!fs.existsSync(INDEX)) fs.writeFileSync(INDEX, '﻿captured_kst,trigger,decision_id,decision_kst,llm_action,risk,order,final,kind,folder\n');
fs.writeFileSync(path.join(OUT, 'capture.pid'), String(process.pid));

const kst = (iso) => (iso ? new Date(new Date(iso).getTime() + 9 * 3600e3).toISOString().replace('T', ' ').slice(0, 19) : '');
const stamp = (iso) => kst(iso).replace(/[-: ]/g, '').replace(/^(\d{8})(\d{6})$/, '$1_$2');
const log = (...m) => {
  const line = `${kst(new Date().toISOString())} ${m.join(' ')}`;
  fs.appendFileSync(LOG, line + '\n');
  console.log(line);
};
const save = () => fs.writeFileSync(STATE, JSON.stringify(state, null, 1));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function api(p) {
  const r = await fetch(`${BASE}/api${p}`, { cache: 'no-store' });
  if (!r.ok) throw new Error(`HTTP ${r.status} ${p}`);
  return (await r.json()).data;
}

let browser = null;
async function shot(url, file, waitFor = 'report') {
  browser ??= await chromium.launch({ channel: process.env.PW_CHANNEL ?? 'chrome' });
  const page = await browser.newPage({ viewport: { width: 1920, height: 1080 } });
  try {
    await page.goto(url, { waitUntil: 'domcontentloaded', timeout: 30_000 });
    await page.getByTestId(waitFor).waitFor({ timeout: 30_000 });
    await page.locator('[data-testid=market-chart] canvas').first().waitFor({ timeout: 20_000 });
    await page.waitForTimeout(2500); // markers, event lines and the t line settle
    await page.screenshot({ path: file });
  } finally {
    await page.close();
  }
}

// ---------------------------------------------------------------- queue (one capture at a time)
const queue = [];
let busy = false;
let running = null;
function enqueue(job) {
  if (state.done[job.key]) return;
  if (running === job.key || queue.some((j) => j.key === job.key)) return;
  queue.push(job);
  pump();
}
async function pump() {
  if (busy) return;
  busy = true;
  while (queue.length) {
    const job = queue.shift();
    running = job.key;
    for (let attempt = 1; attempt <= 5; attempt++) {
      try {
        await job.run();
        state.done[job.key] = new Date().toISOString();
        save();
        break;
      } catch (e) {
        log('retry', attempt, job.key, String(e.message ?? e).slice(0, 160));
        if (attempt === 5) {
          fs.appendFileSync(INDEX, `${kst(new Date().toISOString())},${job.trigger},${job.decisionId ?? ''},,,,,FAILED,${job.kind},\n`);
          state.done[job.key] = 'FAILED';
          save();
        } else await sleep(30_000);
      }
    }
  }
  running = null;
  busy = false;
}

function decisionJob(decisionId, trigger, key) {
  return {
    key, trigger, decisionId, kind: 'at_t',
    run: async () => {
      let d = null;
      for (let i = 0; i < 10 && !d; i++) {
        try { d = await api(`/decisions/${decisionId}`); } catch { await sleep(1000); }
      }
      if (!d) throw new Error('decision not available');
      const folder = path.join(OUT, `${stamp(d.timestamp)}_${decisionId.slice(0, 8)}`);
      fs.mkdirSync(folder, { recursive: true });
      const suffix = trigger === 'llm_decision' ? '' : `_${trigger}`;
      fs.writeFileSync(path.join(folder, `decision${suffix}.json`), JSON.stringify(d, null, 1));
      await shot(`${BASE}/report?decision=${decisionId}&post=0`, path.join(folder, `at_t${suffix}.png`));
      if (trigger === 'llm_decision') await shot(`${BASE}/`, path.join(folder, 'cockpit.png'), 'cockpit');
      fs.appendFileSync(INDEX, [kst(new Date().toISOString()), trigger, decisionId, kst(d.timestamp), d.llm?.action ?? d.llm?.status, d.risk?.result,
        d.order_state, d.final_status, 'at_t', path.basename(folder)].join(',') + '\n');
      // schedule the post-hoc capture once per decision
      if (!state.post[decisionId]) {
        state.post[decisionId] = { due: new Date(new Date(d.timestamp).getTime() + (POST_MIN + 1) * 60e3).toISOString(), folder: path.basename(folder) };
        save();
      }
      log('captured', trigger, decisionId.slice(0, 8), d.llm?.action ?? d.llm?.status, '→', d.final_status);
    },
  };
}

function postJob(decisionId, info) {
  return {
    key: `post:${decisionId}`, trigger: 'post30', decisionId, kind: 'post30',
    run: async () => {
      const folder = path.join(OUT, info.folder);
      fs.mkdirSync(folder, { recursive: true });
      const d = await api(`/decisions/${decisionId}`);
      fs.writeFileSync(path.join(folder, 'decision_post30.json'), JSON.stringify(d, null, 1));
      await shot(`${BASE}/report?decision=${decisionId}&post=1`, path.join(folder, 'post30.png'));
      fs.appendFileSync(INDEX, [kst(new Date().toISOString()), 'post30', decisionId, kst(d.timestamp), d.llm?.action ?? d.llm?.status, d.risk?.result,
        d.order_state, d.final_status, 'post30', info.folder].join(',') + '\n');
      log('captured post30', decisionId.slice(0, 8), d.final_status);
    },
  };
}

function cockpitJob(key, trigger, label) {
  return {
    key, trigger, kind: 'cockpit',
    run: async () => {
      const folder = path.join(OUT, `${stamp(new Date().toISOString())}_${label}`);
      fs.mkdirSync(folder, { recursive: true });
      await shot(`${BASE}/`, path.join(folder, 'cockpit.png'), 'cockpit');
      fs.writeFileSync(path.join(folder, 'events.json'), JSON.stringify(await api('/events'), null, 1));
      fs.appendFileSync(INDEX, [kst(new Date().toISOString()), trigger, '', '', '', '', '', '', 'cockpit', path.basename(folder)].join(',') + '\n');
      log('captured', trigger);
    },
  };
}

function onEvent(channel, e) {
  const p = e.payload ?? {};
  if (channel === 'llm_decision' && p.decision_id) enqueue(decisionJob(p.decision_id, 'llm_decision', `dec:${p.decision_id}:${p.final_status}`));
  else if (channel === 'order_update' && p.order_id) enqueue(decisionJob(p.order_id, 'order', `ord:${p.order_id}:${p.status}:${p.filled}`));
  else if (channel === 'fill_update' && p.order_id) enqueue(decisionJob(p.order_id, 'fill', `fill:${p.fill_id}`));
  else if (channel === 'economic_event' && p.capture?.kind === 'FIRST_OBSERVED_OFFICIAL_ACTUAL') enqueue(cockpitJob('actual_received', 'actual_received', 'CPI_actual'));
}

// ---------------------------------------------------------------- stream (resumes from the saved cursor)
async function follow() {
  while (Date.now() < untilAt) {
    try {
      if (state.cursor == null) state.cursor = (await api('/status')).stream_seq;
      const res = await fetch(`${BASE}/api/stream?cursor=${state.cursor}&channels=${CHANNELS}`, { headers: { accept: 'text/event-stream' } });
      if (!res.ok || !res.body) throw new Error(`stream HTTP ${res.status}`);
      log('stream connected at seq', state.cursor);
      const reader = res.body.getReader();
      const dec = new TextDecoder();
      let buf = '';
      let lastData = Date.now();
      while (Date.now() < untilAt) {
        const read = await Promise.race([reader.read(), sleep(30_000).then(() => ({ timeout: true }))]);
        if (read.timeout) {
          if (Date.now() - lastData > 30_000) throw new Error('stream silent for 30 s');
          continue;
        }
        if (read.done) throw new Error('stream closed');
        lastData = Date.now();
        buf += dec.decode(read.value, { stream: true });
        let i;
        while ((i = buf.indexOf('\n\n')) >= 0) {
          const block = buf.slice(0, i);
          buf = buf.slice(i + 2);
          const name = /^event: (.*)$/m.exec(block)?.[1];
          const data = /^data: (.*)$/m.exec(block)?.[1];
          if (!name || !data) continue;
          const msg = JSON.parse(data);
          if (name === 'resync') { state.cursor = msg.seq; save(); continue; }
          if (msg.seq != null && name !== 'hello' && name !== 'heartbeat') {
            state.cursor = Math.max(state.cursor ?? 0, msg.seq);
            onEvent(name, msg);
            save();
          }
        }
      }
      reader.cancel().catch(() => {});
    } catch (e) {
      log('stream error, reconnecting in 5 s:', String(e.message ?? e).slice(0, 120));
      await sleep(5000);
    }
  }
}

// post-hoc captures come due 31 minutes after each decision
setInterval(() => {
  for (const [id, info] of Object.entries(state.post)) {
    if (!state.done[`post:${id}`] && Date.now() >= new Date(info.due).getTime()) enqueue(postJob(id, info));
  }
}, 15_000);

async function backfill() {
  const decisions = await api('/decisions');
  log('backfill', decisions.length, 'decisions');
  for (const d of decisions) enqueue(decisionJob(d.decision_id, 'llm_decision', `dec:${d.decision_id}:${d.final_status}`));
}

log('capture start', BASE, '→', OUT, 'until', untilKst, 'KST');
if (args.backfill) await backfill().catch((e) => log('backfill failed', e.message));
await follow();
while (queue.length || busy) await sleep(1000);
log('capture stop (until reached)');
await browser?.close();
process.exit(0);
