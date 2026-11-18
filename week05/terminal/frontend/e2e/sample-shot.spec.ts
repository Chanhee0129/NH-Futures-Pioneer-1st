import { expect, test } from '@playwright/test';
import path from 'node:path';

// One clearly labelled SAMPLE DATA screenshot: the only place where the full
// ENTER -> risk -> order -> fill chain can be shown, because the real engine has not traded.
test('screenshot sample_data_cockpit.png (SAMPLE DATA)', async ({ page }) => {
  await page.goto('/');
  await expect(page.getByTestId('sample-banner')).toBeVisible();
  await expect(page.getByTestId('stream-conn')).toHaveAttribute('data-state', 'LIVE', { timeout: 20_000 });
  await page.waitForTimeout(2500);
  await page.screenshot({ path: path.resolve(__dirname, '..', '..', 'screenshots', 'sample_data_cockpit.png') });
});
