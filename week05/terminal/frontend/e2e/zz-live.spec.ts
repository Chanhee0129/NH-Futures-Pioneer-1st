import { expect, test } from '@playwright/test';
import path from 'node:path';

// Read-only checks and screenshots of the LIVE stack (real engine files; ports 8710 / 3005).
// Skipped when the live terminal is not running. Nothing here can reach the engine or NH.
const LIVE = 'http://127.0.0.1:3005';
const SHOTS = path.resolve(__dirname, '..', '..', 'screenshots');
const FEED_STATES = ['LIVE', 'STALE', 'DISCONNECTED', 'MARKET_CLOSED', 'NO_DATA', 'SNAPSHOT'];

test.beforeEach(async ({ request }) => {
  const up = await request.get(`${LIVE}/api/health`).then((r) => r.ok()).catch(() => false);
  test.skip(!up, 'live terminal (3005/8710) is not running');
});

test('live stack shows real engine state, no sample banner, honest empty states', async ({ page, request }) => {
  const status = (await (await request.get(`${LIVE}/api/status`)).json()).data;
  expect(status.sample_data).toBe(false);
  expect(status.read_only).toBe(true);
  expect(status.account.nh_live_orders ?? 0).toBe(0);
  await page.goto(`${LIVE}/`);
  await expect(page.getByTestId('stream-conn')).toHaveAttribute('data-state', 'LIVE', { timeout: 20_000 });
  await expect(page.getByTestId('sample-banner')).toHaveCount(0);
  expect(FEED_STATES).toContain(await page.getByTestId('feed-status').getAttribute('data-state'));
  const orders = (await (await request.get(`${LIVE}/api/orders`)).json());
  await page.getByTestId('dock').getByRole('tab', { name: /주문/ }).click();
  if (orders.data.orders.length === 0) await expect(page.getByTestId('dock')).toContainText('주문 미제출');
  else await expect(page.getByTestId('orders-table').locator('tbody tr')).toHaveCount(orders.data.orders.length);
  await page.getByTestId('dock').getByRole('tab', { name: /결정/ }).click();
  const decisions = (await (await request.get(`${LIVE}/api/decisions`)).json()).data;
  await expect(page.getByTestId('decision-row')).toHaveCount(decisions.length);
});

test('page refresh restores the same server-owned state', async ({ page, request }) => {
  await page.goto(`${LIVE}/`);
  await expect(page.getByTestId('stream-conn')).toHaveAttribute('data-state', 'LIVE', { timeout: 20_000 });
  const before = (await (await request.get(`${LIVE}/api/decisions`)).json()).data.length;
  await page.reload();
  await expect(page.getByTestId('stream-conn')).toHaveAttribute('data-state', 'LIVE', { timeout: 20_000 });
  await expect.poll(async () => page.getByTestId('decision-row').count()).toBeGreaterThanOrEqual(before);
  const after = (await (await request.get(`${LIVE}/api/orders`)).json()).data;
  expect(after.nh_orders_submitted).toBe(0);
});

const pages: [string, string, string][] = [
  ['/', 'trading_cockpit_desktop.png', 'chart-panel'],
  ['/thesis?id=TH-UKCPI-2026-10', 'thesis_board.png', 'thesis-board'],
  ['/replay', 'decision_replay.png', 'replay'],
  ['/research', 'strategy_research.png', 'research'],
  ['/evidence', 'evidence_library.png', 'evidence'],
  ['/health', 'system_health.png', 'health'],
];
for (const [url, file, testId] of pages) {
  test(`screenshot ${file} (real data)`, async ({ page }) => {
    await page.goto(`${LIVE}${url}`);
    await expect(page.getByTestId(testId)).toBeVisible();
    await expect(page.getByTestId('stream-conn')).toHaveAttribute('data-state', 'LIVE', { timeout: 20_000 });
    await page.waitForTimeout(2500);
    await page.screenshot({ path: path.join(SHOTS, file) });
  });
}

test.describe('mobile', () => {
  test.use({ viewport: { width: 390, height: 844 } });
  test('screenshot trading_cockpit_mobile.png (real data)', async ({ page }) => {
    await page.goto(`${LIVE}/`);
    await expect(page.getByTestId('cockpit-mobile')).toBeVisible();
    await expect(page.getByTestId('stream-conn')).toHaveAttribute('data-state', 'LIVE', { timeout: 20_000 });
    await page.waitForTimeout(2500);
    await page.screenshot({ path: path.join(SHOTS, 'trading_cockpit_mobile.png') });
  });
});
