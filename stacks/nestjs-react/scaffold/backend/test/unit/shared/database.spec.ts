// @trace scaffold
import { mkdtempSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { databaseOptions } from '../../../src/shared/infrastructure/database';

describe('SCAFFOLD how the tables are created', () => {
  const before = process.env.DB_SYNC;
  let folder: string;

  beforeEach(() => {
    delete process.env.DB_SYNC;
    folder = mkdtempSync(join(tmpdir(), 'migrations-'));
  });
  afterAll(() => {
    if (before === undefined) delete process.env.DB_SYNC;
    else process.env.DB_SYNC = before;
  });

  it('takes them from the entities while there is no migration', () => {
    writeFileSync(join(folder, 'README.md'), '');
    expect(databaseOptions(folder)).toMatchObject({ synchronize: true, migrationsRun: false });
    expect(databaseOptions(join(folder, 'missing'))).toMatchObject({ synchronize: true });
  });

  it('applies the migrations once there is one', () => {
    writeFileSync(join(folder, '2-b.js'), '');
    writeFileSync(join(folder, '1-a.js'), '');
    expect(databaseOptions(folder)).toMatchObject({
      synchronize: false,
      migrationsRun: true,
      migrations: [join(folder, '1-a.js'), join(folder, '2-b.js')],
    });
  });

  it('follows DB_SYNC when it is set', () => {
    process.env.DB_SYNC = 'false';
    expect(databaseOptions(folder)).toMatchObject({ synchronize: false, migrationsRun: true });
    writeFileSync(join(folder, '1-a.js'), '');
    process.env.DB_SYNC = 'true';
    expect(databaseOptions(folder)).toMatchObject({ synchronize: true, migrations: [] });
  });
});
