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
  use: { baseURL: process.env.APP_URL ?? 'http://localhost:5173', locale: 'ja-JP' },
});
