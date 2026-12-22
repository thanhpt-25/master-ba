// @trace scaffold
// Two projects: `unit` (no I/O, runs with no network) and `it` (needs PostgreSQL).
// Reports go to reports/ as JUnit XML and coverage JSON: MasterBA reads only those files.
const common = {
  rootDir: __dirname,
  moduleFileExtensions: ['ts', 'js', 'json'],
  transform: { '^.+\\.ts$': ['ts-jest', { tsconfig: 'tsconfig.json' }] },
  testEnvironment: 'node',
};

module.exports = {
  projects: [
    { ...common, displayName: 'unit', testMatch: ['<rootDir>/test/unit/**/*.spec.ts'] },
    {
      ...common,
      displayName: 'it',
      testMatch: ['<rootDir>/test/it/**/*.it-spec.ts'],
      // Every IT file starts on an empty database (see test/support/reset-database.ts).
      setupFilesAfterEnv: ['<rootDir>/test/support/reset-database.ts'],
    },
  ],
  collectCoverageFrom: ['src/**/*.ts', '!src/main.ts'],
  coverageDirectory: 'reports/coverage',
  coverageReporters: ['json-summary', 'json', 'text-summary'],
  reporters: [
    'default',
    ['jest-junit', { outputDirectory: 'reports/junit', addFileAttribute: 'true' }],
  ],
};
