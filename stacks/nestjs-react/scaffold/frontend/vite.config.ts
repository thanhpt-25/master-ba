// @trace scaffold
import react from '@vitejs/plugin-react';
import { defineConfig } from 'vitest/config';

// Reports go to reports/ (JUnit XML, coverage JSON): MasterBA reads only those files.
export default defineConfig({
  plugins: [react()],
  // Inside the sandbox node_modules is read-only, so the cache lives in the workspace.
  cacheDir: '.vite-cache',
  server: { port: 5173, host: true },
  test: {
    environment: 'jsdom',
    globals: true,
    setupFiles: ['./src/test-setup.ts'],
    include: ['src/**/*.test.{ts,tsx}'],
    reporters: ['default', 'junit'],
    outputFile: { junit: 'reports/junit/frontend-unit.xml' },
    coverage: {
      provider: 'v8',
      include: ['src/**/*.{ts,tsx}'],
      exclude: ['src/main.tsx', 'src/test-setup.ts', 'src/**/*.test.{ts,tsx}'],
      reporter: ['json-summary', 'json', 'text-summary'],
      reportsDirectory: 'reports/coverage',
    },
  },
});
