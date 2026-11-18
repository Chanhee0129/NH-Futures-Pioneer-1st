import { defineConfig } from '@playwright/test';
import os from 'node:os';
import path from 'node:path';

// E2E runs against a SAMPLE DATA stack on its own ports (8711 / 3006) so the live terminal
// (8710 / 3005) and the trading engine are never touched. live.spec.ts only reads the live stack.
const repoRoot = path.resolve(__dirname, '..', '..', '..');
const python = path.join(repoRoot, 'week05', 'terminal', '.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python');
export const SAMPLE_TOKEN = 'e2e-sample-token-not-a-secret';

export default defineConfig({
  testDir: './e2e',
  timeout: 45_000,
  expect: { timeout: 10_000 },
  fullyParallel: false,
  workers: 1,
  retries: 1, // a second Next dev instance may trigger one reload of the first while it boots
  reporter: [['list'], ['json', { outputFile: '../results/e2e_results.json' }]],
  // installed Chrome is used so no browser download is needed; set PW_CHANNEL= to use Playwright's bundled Chromium
  use: { baseURL: 'http://127.0.0.1:3006', viewport: { width: 1440, height: 900 }, trace: 'off', channel: process.env.PW_CHANNEL ?? 'chrome' },
  webServer: [
    {
      command: `"${python}" -m week05.terminal.tests.sample_server`,
      cwd: repoRoot,
      url: 'http://127.0.0.1:8711/api/health',
      reuseExistingServer: true,
      timeout: 60_000,
      env: {
        THESIS_BACKEND_PORT: '8711',
        THESIS_TERMINAL_TOKEN: SAMPLE_TOKEN,
        THESIS_RUNTIME_DIR: path.join(os.tmpdir(), 'thesis-sample-runtime'),
      },
    },
    {
      command: 'node node_modules/next/dist/bin/next dev -H 127.0.0.1 -p 3006',
      url: 'http://127.0.0.1:3006',
      reuseExistingServer: true,
      timeout: 120_000,
      env: {
        THESIS_BACKEND_URL: 'http://127.0.0.1:8711',
        THESIS_FRONTEND_PORT: '3006',
        THESIS_TERMINAL_TOKEN: SAMPLE_TOKEN,
        THESIS_DIST_DIR: '.next-sample',
      },
    },
  ],
});
