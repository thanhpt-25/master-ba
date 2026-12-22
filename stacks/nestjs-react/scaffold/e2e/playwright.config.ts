// @trace scaffold
import { defineConfig } from '@playwright/test';

// ST (システムテスト) runs against the whole system started by compose.yaml.
export default defineConfig({
  testDir: './tests',
  testMatch: '**/*.e2e.ts',
  timeout: 30_000,
  // The tests share one database: they run one after the other (spec 44 10.13).
  workers: 1,
  fullyParallel: false,
  reporter: [['list'], ['junit', { outputFile: 'reports/junit/st.xml' }]],
  use: {
    baseURL: process.env.APP_URL ?? 'http://localhost:5173',
    locale: 'ja-JP',
    // The sandbox may move the clock of the system and of this runner with libfaketime
    // (spec 45 section 6). Chromium must not inherit the preload: it keeps a CPU busy and
    // makes every browser test take tens of seconds. Tests import `test` from
    // `support/base.ts`, which gives the page the runner's time.
    launchOptions: { env: { ...process.env, LD_PRELOAD: '' } as Record<string, string> },
  },
});
