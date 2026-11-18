import { expect, test, type Page } from '@playwright/test';
import { createHash } from 'node:crypto';

// Runs against the SAMPLE DATA stack (ports 8711 / 3006). Decision ids are md5 of their fixture key.
const TOKEN = 'e2e-sample-token-not-a-secret';
const id = (k: string) => createHash('md5').update(k).digest('hex');

async function ready(page: Page, path = '/') {
  await page.goto(path);
  await expect(page.getByTestId('stream-conn')).toHaveText('LIVE', { timeout: 20_000 });
}
const box = async (page: Page, testId: string) => (await page.getByTestId(testId).boundingBox())!;

test.describe('desktop 1440x900', () => {
  test('layout: sample banner, all panels, no overlap, no page scroll', async ({ page }) => {
    await ready(page);
    await expect(page.getByTestId('sample-banner')).toContainText('SAMPLE DATA');
    for (const t of ['topbar', 'event-monitor', 'chart-panel', 'strategy-signals', 'llm-decision', 'execution-monitor', 'dock'])
      await expect(page.getByTestId(t)).toBeVisible();
    const [left, center, sig, llm, exec, dock] = await Promise.all(
      ['event-monitor', 'chart-panel', 'strategy-signals', 'llm-decision', 'execution-monitor', 'dock'].map((t) => box(page, t)),
    );
    expect(left.x + left.width).toBeLessThanOrEqual(center.x + 1);
    expect(center.x + center.width).toBeLessThanOrEqual(sig.x + 1);
    expect(sig.y + sig.height).toBeLessThanOrEqual(llm.y + 1);
    expect(llm.y + llm.height).toBeLessThanOrEqual(exec.y + 1);
    expect(Math.max(left.y + left.height, center.y + center.height, exec.y + exec.height)).toBeLessThanOrEqual(dock.y + 1);
    // reference proportions: about 20 / 50 / 30
    const total = left.width + center.width + sig.width;
    expect(left.width / total).toBeGreaterThan(0.15);
    expect(center.width / total).toBeGreaterThan(0.42);
    expect(sig.width / total).toBeGreaterThan(0.24);
    const overflow = await page.evaluate(() => [document.documentElement.scrollWidth - window.innerWidth, document.documentElement.scrollHeight - window.innerHeight]);
    expect(overflow[0]).toBeLessThanOrEqual(0);
    expect(overflow[1]).toBeLessThanOrEqual(0);
  });

  test('chart: candles, separate markers per fact, event lines, interval filter', async ({ page }) => {
    await ready(page);
    const chart = page.getByTestId('market-chart');
    await expect(chart.locator('canvas').first()).toBeVisible();
    await expect.poll(async () => Number(await chart.getAttribute('data-candles'))).toBeGreaterThan(20);
    // 6 LLM decisions + 3 quant signals + 3 orders + 2 fills, never merged
    await expect.poll(async () => Number(await chart.getAttribute('data-markers'))).toBe(14);
    await expect(page.getByTestId('event-line').first()).toBeVisible();
    await expect(page.getByTestId('event-line')).toHaveCount(2); // release time + actual received
    const before = Number(await chart.getAttribute('data-candles'));
    const req = page.waitForRequest((r) => r.url().includes('/api/market/candles') && r.url().includes('interval=5m'));
    await page.getByRole('radio', { name: '5m', exact: true }).click();
    await req;
    await expect(chart).toHaveAttribute('data-interval', '5m');
    await expect.poll(async () => Number(await chart.getAttribute('data-candles'))).toBeLessThan(before);
  });

  test('live stream updates the chart without reload', async ({ page }) => {
    await ready(page);
    const requests: string[] = [];
    page.on('request', (r) => requests.push(r.url()));
    const seq = async () => Number((await page.getByTestId('stream-conn').locator('..').locator('..').getAttribute('title'))!.match(/seq (\d+)/)![1]);
    const first = await seq();
    await expect.poll(seq, { timeout: 20_000 }).toBeGreaterThan(first);
    expect(requests.filter((u) => u.endsWith('/'))).toHaveLength(0); // no navigation happened
  });

  test('LLM decision card, chain and Decision Inspector', async ({ page }) => {
    await ready(page);
    const card = page.getByTestId('llm-decision');
    await expect(card.getByTestId('llm-action')).toHaveText('ENTER_LONG');
    await expect(card.getByTestId('decision-chain')).toContainText('PASSED');
    await expect(card.getByTestId('decision-chain')).toContainText('ACCEPTED'); // accepted, not filled
    await expect(card.getByTestId('decision-chain')).toContainText('NO_FILL');
    await card.getByTestId('inspect-decision').click();
    const inspector = page.getByTestId('inspector');
    await expect(inspector).toBeVisible();
    for (const step of ['1. Event', '2. Market snapshot', '3. Quant signals', '4. Thesis version', '5. LLM output', '6. Risk decision', '7. Order', '8. Fill', '9. P&L'])
      await expect(inspector.getByText(step, { exact: false })).toBeVisible();
    await expect(inspector).toContainText(id('open'));
    await expect(inspector).toContainText('INFERRED_BY_EVENT_ID');
    await page.keyboard.press('Escape');
    await expect(inspector).toBeHidden();
  });

  test('blotter: decisions, risk rejection, orders vs fills, positions', async ({ page }) => {
    await ready(page);
    const dock = page.getByTestId('dock');
    await expect(dock.getByTestId('decision-row')).toHaveCount(6);
    const rejected = dock.getByTestId('decision-row').filter({ hasText: 'MODEL_DIRECTION_POLICY_BLOCKED' });
    await expect(rejected).toContainText('SHORT');
    await expect(rejected).toContainText('REJECTED');
    await expect(rejected).toContainText('NOT_SUBMITTED');
    const failed = dock.getByTestId('decision-row').filter({ hasText: 'LLM_FAILED_WAIT_NO_ENTRY' });
    await expect(failed).toContainText('LLM_FAILED_NO_ORDER');
    await dock.getByRole('tab', { name: /Orders/ }).click();
    const orders = dock.getByTestId('orders-table').locator('tbody tr');
    await expect(orders).toHaveCount(3);
    await expect(orders.filter({ hasText: 'ACCEPTED' })).toHaveCount(1);
    await expect(orders.filter({ hasText: 'FILLED' })).toHaveCount(2);
    await dock.getByRole('tab', { name: /Fills/ }).click();
    const fills = dock.getByTestId('fills-table').locator('tbody tr');
    await expect(fills).toHaveCount(2);
    await expect(dock.getByTestId('fills-table')).not.toContainText(id('open').slice(0, 8));
    await expect(dock.getByTestId('fills-table')).toContainText('not recorded'); // fill time is not invented
    await dock.getByRole('tab', { name: 'Positions' }).click();
    await expect(dock).toContainText('FLAT');
    await expect(dock).toContainText('RECONCILED');
    await expect(page.getByTestId('position')).toHaveText('FLAT');
  });

  test('panel resize is applied and restored after reload', async ({ page }) => {
    await ready(page);
    const before = await box(page, 'event-monitor');
    const sep = page.getByTestId('cockpit').locator('> [data-separator]').first();
    const s = (await sep.boundingBox())!;
    await page.mouse.move(s.x + s.width / 2, s.y + 200);
    await page.mouse.down();
    await page.mouse.move(s.x + 120, s.y + 200, { steps: 8 });
    await page.mouse.up();
    const after = await box(page, 'event-monitor');
    expect(after.width).toBeGreaterThan(before.width + 80);
    const chart = await box(page, 'chart-panel');
    expect(after.x + after.width).toBeLessThanOrEqual(chart.x + 1); // chart resized, still no overlap
    await page.reload();
    await expect(page.getByTestId('event-monitor')).toBeVisible();
    await expect.poll(async () => (await box(page, 'event-monitor')).width).toBeGreaterThan(before.width + 80);
  });

  test('thesis board links thesis → evidence → decisions → trades', async ({ page }) => {
    await ready(page, '/thesis?id=TH-UKCPI-2026-10');
    const board = page.getByTestId('thesis-board');
    await expect(board).toContainText('ACTIVE_OBSERVATION');
    await expect(board).toContainText('Kill conditions');
    await expect(board).toContainText('Version history');
    await expect(board.getByTestId('thesis-decisions').locator('tbody tr')).toHaveCount(6);
    await expect(board.getByTestId('thesis-decisions')).toContainText('FILLED');
    await board.getByTestId('thesis-decisions').locator('tbody tr').first().click();
    await expect(page.getByTestId('inspector')).toBeVisible();
  });

  test('decision replay: state at t, no future data, post-hoc separated, prev/next', async ({ page }) => {
    await ready(page, `/replay?decision=${id('long')}`);
    const known = page.getByTestId('known-at-t');
    await expect(known).toContainText('NO_FUTURE_DATA');
    await expect(known).toContainText(id('long').slice(0, 8));
    const trace = page.getByTestId('trace');
    await expect(trace).toContainText('SUBMITTED');
    await expect(trace).toContainText('NO_FILL');          // the fill came later
    await expect(page.getByTestId('post-hoc')).toContainText('FILLED');
    await expect(page.getByTestId('audit-trail')).not.toContainText(id('open').slice(0, 8));
    await expect(page.getByTestId('audit-trail')).not.toContainText(id('exit').slice(0, 8));
    await page.getByTestId('prev-decision').click();
    await expect(page).toHaveURL(new RegExp(`decision=${id('failed')}`));
    await expect(page.getByTestId('known-at-t')).toContainText(id('failed').slice(0, 8));
    await page.getByTestId('next-decision').click();
    await expect(page).toHaveURL(new RegExp(`decision=${id('long')}`));
    await expect(page.getByTestId('known-at-t')).toContainText(id('long').slice(0, 8));
    await page.getByTestId('next-decision').click();
    await expect(page).toHaveURL(new RegExp(`decision=${id('blocked')}`));
    await expect(page.getByTestId('trace')).toContainText('REJECTED');
    await page.getByTestId('replay-timeline').click({ position: { x: 30, y: 28 } });
    await expect(page).toHaveURL(/at=/);
  });

  test('research and evidence filters', async ({ page }) => {
    await ready(page, '/research');
    const cmp = page.getByTestId('strategy-comparison');
    await expect(cmp.locator('tbody tr')).toHaveCount(4);
    await expect(cmp).toContainText('n/a');
    await page.getByRole('radio', { name: 'stress' }).click();
    await expect(page.getByRole('radio', { name: 'stress' })).toHaveAttribute('aria-checked', 'true');
    await expect(page.getByTestId('llm-attribution')).toContainText('Orders (FakeBroker)');

    await page.goto('/evidence');
    const list = page.getByTestId('library-list').locator('li');
    await expect(list.first()).toBeVisible();
    const all = await list.count();
    await page.getByLabel('Document kind').selectOption('DECISION_RECORD');
    await expect(list).toHaveCount(6);
    expect(all).toBeGreaterThan(6);
    await page.getByLabel('Search documents').fill('zzzz-no-match');
    await expect(page.getByTestId('evidence')).toContainText('NO_DATA');
    await expect(page.getByTestId('evidence-graph').locator('circle').first()).toBeVisible();
    await page.getByLabel('Focus decision').selectOption(id('long'));
    await expect(page.getByTestId('evidence-graph')).toContainText('ORDER');
    await expect(page.getByTestId('evidence-graph')).toContainText('FILL');
  });

  test('loading and error states are explicit', async ({ page }) => {
    await page.route('**/api/theses', async (route) => {
      await new Promise((r) => setTimeout(r, 1500));
      await route.continue();
    });
    await page.goto('/thesis');
    await expect(page.getByText('LOADING…').first()).toBeVisible();
    await expect(page.getByTestId('thesis-board')).toBeVisible();

    await page.route('**/api/orders', (route) => route.fulfill({ status: 503, contentType: 'application/json', body: JSON.stringify({ status: 'ERROR', error: 'BACKEND_UNREACHABLE' }) }));
    await page.goto('/health');
    await page.getByTestId('dock').getByRole('tab', { name: /Orders/ }).click();
    await expect(page.getByTestId('dock').getByRole('alert')).toContainText('BACKEND_UNREACHABLE');
    await expect(page.getByTestId('dock')).toContainText('trading engine is unaffected');
  });

  test('stream reconnects after an outage and does not duplicate events', async ({ page, context }) => {
    await ready(page);
    await context.setOffline(true);
    await expect(page.getByTestId('stream-conn')).not.toHaveText('LIVE', { timeout: 20_000 });
    await context.setOffline(false);
    await expect(page.getByTestId('stream-conn')).toHaveText('LIVE', { timeout: 30_000 });
    await page.getByTestId('dock').getByRole('tab', { name: /Orders/ }).click();
    await expect(page.getByTestId('orders-table').locator('tbody tr')).toHaveCount(3); // same 3 orders, none re-created
    await page.getByTestId('dock').getByRole('tab', { name: /Decisions/ }).click();
    await expect(page.getByTestId('decision-row')).toHaveCount(6);
  });

  test('browser is read-only and never receives the token', async ({ page, request }) => {
    const methods = new Set<string>();
    const bodies: string[] = [];
    page.on('request', (r) => methods.add(r.method()));
    page.on('response', async (r) => {
      if (r.url().includes('/api/') && !r.url().includes('/api/stream')) bodies.push(await r.text().catch(() => ''));
    });
    for (const path of ['/', '/thesis', '/replay', '/research', '/evidence', '/health']) {
      await page.goto(path);
      await page.waitForLoadState('networkidle').catch(() => {});
      expect(await page.content()).not.toContain(TOKEN);
    }
    expect([...methods]).toEqual(['GET']);
    expect(bodies.length).toBeGreaterThan(10);
    for (const b of bodies) expect(b).not.toContain(TOKEN);
    const storage = await page.evaluate(() => JSON.stringify({ ...localStorage }) + document.cookie);
    expect(storage).not.toContain(TOKEN);
    // write attempts through the frontend proxy and straight at the backend
    for (const method of ['post', 'put', 'delete'] as const) expect((await request[method]('/api/orders')).status()).toBe(405);
    expect((await request.get('http://127.0.0.1:8711/api/status')).status()).toBe(401);
    expect((await request.post('http://127.0.0.1:8711/api/orders', { headers: { 'x-terminal-token': TOKEN } })).status()).toBe(405);
    // no control on any screen submits an order
    await page.goto('/');
    await expect(page.getByRole('button', { name: /buy|sell|submit|place order|cancel order/i })).toHaveCount(0);
  });

  test('two tabs and refreshes never create orders', async ({ context }) => {
    const a = await context.newPage();
    const b = await context.newPage();
    for (const p of [a, b]) await p.goto('/');
    for (let i = 0; i < 3; i++) await Promise.all([a.reload(), b.reload()]);
    for (const p of [a, b]) {
      await p.getByTestId('dock').getByRole('tab', { name: /Orders/ }).click();
      await expect(p.getByTestId('orders-table').locator('tbody tr')).toHaveCount(3);
    }
  });
});

test.describe('mobile 390x844', () => {
  test.use({ viewport: { width: 390, height: 844 } });

  test('priority order, all trading state reachable, no horizontal overflow', async ({ page }) => {
    await ready(page);
    await expect(page.getByTestId('sample-banner')).toBeVisible();
    await expect(page.getByTestId('feed-status')).toBeVisible(); // 1. connection state first
    for (const t of ['feed-status', 'llm-status', 'stream-conn']) {
      const b = await box(page, t);
      expect(b.x).toBeGreaterThanOrEqual(0);
      expect(b.x + b.width).toBeLessThanOrEqual(390); // on screen without horizontal scrolling
      expect(b.y).toBeLessThan(120);
    }
    const order = ['chart-panel', 'llm-decision', 'execution-monitor', 'strategy-signals', 'event-monitor'];
    const ys: number[] = [];
    for (const t of order) {
      await page.getByTestId(t).scrollIntoViewIfNeeded();
      ys.push(await page.getByTestId(t).evaluate((el) => el.getBoundingClientRect().top + document.querySelector('[data-testid=main]')!.scrollTop));
    }
    expect([...ys].sort((x, y) => x - y)).toEqual(ys);
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
    const chart = await box(page, 'chart-panel');
    expect(chart.width).toBeGreaterThan(360);
    await page.getByTestId('inspect-decision').click();
    await expect(page.getByTestId('inspector')).toBeVisible();
    await page.keyboard.press('Escape');
    // orders, fills and positions stay reachable on a phone
    await page.getByTestId('dock').scrollIntoViewIfNeeded();
    await page.getByTestId('dock').getByRole('tab', { name: /Fills/ }).click();
    await expect(page.getByTestId('fills-table').locator('tbody tr')).toHaveCount(2);
    await page.getByRole('link', { name: 'Replay' }).click();
    await expect(page.getByTestId('replay')).toBeVisible();
    await page.getByRole('link', { name: 'Thesis' }).click();
    await expect(page.getByTestId('thesis-board')).toBeVisible();
  });
});
