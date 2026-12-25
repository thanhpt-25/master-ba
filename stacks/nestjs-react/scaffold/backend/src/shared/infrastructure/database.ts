// @trace scaffold
import { readdirSync } from 'node:fs';
import { join } from 'node:path';
import type { DataSourceOptions } from 'typeorm';

// `backend/migrations`, seen from `src/` (tests) and from `dist/` (the running system) alike.
const MIGRATIONS = join(__dirname, '..', '..', '..', 'migrations');

function migrationFiles(folder: string): string[] {
  try {
    return readdirSync(folder)
      .filter((name) => name.endsWith('.js'))
      .sort()
      .map((name) => join(folder, name));
  } catch {
    return [];
  }
}

/**
 * How the application reaches its database and creates its tables. With migrations it applies the
 * pending ones at start; without any (or with DB_SYNC=true, a throw-away test database) the tables
 * come from the entities.
 */
export function databaseOptions(folder: string = MIGRATIONS): DataSourceOptions & { autoLoadEntities: boolean } {
  const files = migrationFiles(folder);
  const setting = process.env.DB_SYNC;
  const synchronize = setting === 'true' || (setting !== 'false' && files.length === 0);
  return {
    type: 'postgres',
    url: process.env.DATABASE_URL,
    autoLoadEntities: true,
    synchronize,
    migrations: synchronize ? [] : files,
    migrationsRun: !synchronize,
    migrationsTransactionMode: 'each',
  };
}
