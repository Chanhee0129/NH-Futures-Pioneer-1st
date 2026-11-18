import { expect, test, type Page } from '@playwright/test';
import { createHash } from 'node:crypto';
import path from 'node:path';

// 결정 보고 화면(/report) 캡처 예시. SAMPLE 스택(3006)은 매수→체결 전체 체인, 실제 스택(3005)은 오늘 실제 결정.
const SHOTS = path.resolve(__dirname, '..', '..', 'screenshots');
const LIVE = 'http://127.0.0.1:3005';
const id = (k: string) => createHash('md5').update(k).digest('hex');
test.use({ viewport: { width: 1920, height: 1080 } });

async function capture(page: Page, url: string, file: string) {
  await page.goto(url);
  const report = page.getByTestId('report');
  await expect(report).toBeVisible({ timeout: 20_000 });
  await expect(page.getByTestId('market-chart').locator('canvas').first()).toBeVisible();
  await page.waitForTimeout(1500); // chart lines and markers settle
  expect(await page.evaluate(() => [document.documentElement.scrollWidth, document.documentElement.scrollHeight])).toEqual([1920, 1080]);
  await page.screenshot({ path: path.join(SHOTS, file) });
}

test('report: SAMPLE decision with order and fill, judgement time and post-hoc', async ({ page }) => {
  await capture(page, `/report?decision=${id('long')}&sym=M6BZ26`, 'report_example_sample_post.png');
  await expect(page.getByTestId('report-sample')).toBeVisible();
  await expect(page.getByTestId('report-action')).toHaveText('매수 진입');
  await expect(page.getByTestId('post-hoc-shade')).toBeVisible();
  await capture(page, `/report?decision=${id('long')}&sym=M6BZ26&post=0`, 'report_example_sample_at_t.png');
  await expect(page.getByTestId('post-hoc-shade')).toHaveCount(0);
});

test('report: latest real decision from the live engine', async ({ page, request }) => {
  const up = await request.get(`${LIVE}/api/health`).then((r) => r.ok()).catch(() => false);
  test.skip(!up, 'live terminal is not running');
  const decisions = (await (await request.get(`${LIVE}/api/decisions`)).json()).data;
  test.skip(!decisions.length, 'no real decision yet');
  const last = decisions[decisions.length - 1];
  await capture(page, `${LIVE}/report?decision=${last.decision_id}`, 'report_example_live.png');
  await expect(page.getByTestId('report-sample')).toHaveCount(0);
});
