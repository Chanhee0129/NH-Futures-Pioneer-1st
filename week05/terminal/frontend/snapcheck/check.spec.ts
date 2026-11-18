import { expect, test } from '@playwright/test';
import path from 'node:path';
import fs from 'node:fs';
const FILE = 'file:///' + path.resolve(__dirname, '..', '..', 'snapshot', 'THESIS_TERMINAL_snapshot_ko.html').split(path.sep).join('/');
const SHOTS = path.resolve(__dirname, '..', '..', 'snapshot');
test.use({ baseURL: undefined });
// Run export_snapshot.py first: npx playwright test --config=snapcheck/pw.config.ts
test.skip(!fs.existsSync(FILE.replace('file:///', '')), 'no exported snapshot');
test('snapshot opens offline and every view renders', async ({ page, context }) => {
  const errors: string[] = [];
  page.on('pageerror', (e) => errors.push(e.message));
  page.on('console', (m) => m.type() === 'error' && errors.push(m.text()));
  const net: string[] = [];
  page.on('request', (r) => { if (!r.url().startsWith('file:') && !r.url().startsWith('data:')) net.push(r.url()); });
  await context.setOffline(true);
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto(FILE);
  await expect(page.locator('#chart canvas').first()).toBeVisible();
  await page.screenshot({ path: path.join(SHOTS, 'v-cockpit.png') });
  for (const v of ['thesis', 'replay', 'research', 'evidence', 'health']) {
    await page.locator(`#tabs button[data-v=${v}]`).click();
    await expect(page.locator(`#v-${v}`)).toBeVisible();
    await page.waitForTimeout(300);
    await page.screenshot({ path: path.join(SHOTS, `v-${v}.png`) });
  }
  await page.locator('#tabs button[data-v=replay]').click();
  await expect(page.locator('#rinsp')).toContainText('6. 위험 판정');
  const before = await page.locator('#rknown').innerText();
  await page.locator('#rprev').click();
  await expect.poll(() => page.locator('#rknown').innerText()).not.toBe(before);
  await expect(page.locator('#rchart canvas').first()).toBeVisible();
await page.setViewportSize({ width: 390, height: 844 });
  await page.locator('#tabs button[data-v=cockpit]').click();
  await page.screenshot({ path: path.join(SHOTS, 'v-mobile.png') });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
  expect(errors).toEqual([]);
  expect(net).toEqual([]);
});
