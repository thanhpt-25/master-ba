// @trace scaffold
import { defineConfig } from '@playwright/test';

// ST (システムテスト) runs against the whole system started by compose.yaml.
export default defineConfig({
  testDir: './tests',
  testMatch: '**/*.e2e.ts',
  timeout: 30_000,
  reporter: [['list'], ['junit', { outputFile: 'reports/junit/st.xml' }]],
  use: { baseURL: process.env.APP_URL ?? 'http://localhost:5173', locale: 'ja-JP' },
});
