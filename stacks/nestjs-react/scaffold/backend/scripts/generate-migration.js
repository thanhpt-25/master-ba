// @trace scaffold
// Writes the difference between the migrations and the entities as one new file in `migrations/`,
// then proves it: an application started on an empty database from the migrations alone has
// exactly the tables of its entities. Needs an EMPTY database in DATABASE_URL (it is emptied again)
// and a build in `dist/`.
const fs = require('node:fs');
const path = require('node:path');
const { NestFactory } = require('@nestjs/core');
const { DataSource } = require('typeorm');
const { Query } = require('typeorm/driver/Query');
const { PostgresQueryRunner } = require('typeorm/driver/postgres/PostgresQueryRunner');

const FOLDER = path.join(__dirname, '..', 'migrations');
// Types PostgreSQL converts by itself; it refuses a value that does not fit the new one.
const FAMILIES = [
  ['character varying', 'character', 'text', 'varchar', 'char'],
  ['smallint', 'integer', 'bigint', 'int', 'int2', 'int4', 'int8', 'numeric', 'decimal'],
];

const convertible = (from, to) =>
  !from.isArray &&
  !to.isArray &&
  !from.generatedType &&
  !to.generatedType &&
  !from.isGenerated &&
  !to.isGenerated &&
  (from.type === to.type
    ? !['enum', 'simple-enum'].includes(from.type)
    : FAMILIES.some((family) => family.includes(from.type) && family.includes(to.type)));

// TypeORM drops and re-creates a column whose type or length changes, and its data with it.
const changeColumn = PostgresQueryRunner.prototype.changeColumn;
PostgresQueryRunner.prototype.changeColumn = async function (tableOrName, oldOrName, next) {
  const table = typeof tableOrName === 'string' ? await this.getCachedTable(tableOrName) : tableOrName;
  const old = typeof oldOrName === 'string' ? table.findColumnByName(oldOrName) : oldOrName;
  const changed = old && (old.type !== next.type || old.length !== next.length);
  if (!changed || !convertible(old, next)) {
    return changeColumn.call(this, tableOrName, oldOrName, next);
  }
  const alter = (column) =>
    new Query(
      `ALTER TABLE ${this.escapePath(table)} ALTER COLUMN "${old.name}" TYPE ${this.driver.createFullType(column)}`,
    );
  await this.executeQueries([alter(next)], [alter(old)]);
  const same = { type: next.type, length: next.length, precision: next.precision, scale: next.scale };
  const converted = Object.assign(old.clone(), same);
  const column = table.findColumnByName(old.name);
  if (column) {
    Object.assign(column, same);
  }
  return changeColumn.call(this, table, converted, next);
};

/** A statement that stops the migration while the column or table it is about still holds data. */
function guard(query) {
  const column = /^ALTER TABLE (\S+) DROP COLUMN "([^"]+)"$/.exec(query);
  const table = /^DROP TABLE (\S+)$/.exec(query);
  if (!column && !table) {
    return null;
  }
  const from = column ? column[1] : table[1];
  const where = column ? ` WHERE "${column[2]}" IS NOT NULL` : '';
  const name = (column ? `${from}."${column[2]}"` : from).replaceAll('"', '');
  const sql =
    `DO $guard$ BEGIN IF current_setting('app.allow_data_loss', true) IS DISTINCT FROM 'true' ` +
    `AND EXISTS (SELECT 1 FROM ${from}${where}) THEN RAISE EXCEPTION ` +
    `'${name.replaceAll("'", "''")} にデータが残っています。保存してから PGOPTIONS=-c app.allow_data_loss=true で一度起動してください。'; ` +
    `END IF; END $guard$`;
  return { name, sql };
}

const call = ({ query, parameters }) =>
  `    await queryRunner.query(${JSON.stringify(query)}${parameters?.length ? `, ${JSON.stringify(parameters)}` : ''});`;

function render(name, up, down) {
  const guards = up.map((q) => guard(q.query)).filter(Boolean);
  return [
    '// @trace scaffold',
    '// MasterBA が生成しました。変更しないでください。',
    ...guards.map((g) => `// @data-loss ${g.name}`),
    `module.exports.${name} = class ${name} {`,
    `  name = '${name}';`,
    '',
    '  async up(queryRunner) {',
    ...guards.map((g) => call({ query: g.sql })),
    ...up.map(call),
    '  }',
    '',
    '  async down(queryRunner) {',
    ...[...down].reverse().map(call),
    '  }',
    '};',
    '',
  ].join('\n');
}

/** Starts the application on the migrations; returns what its entities still need. */
async function difference({ seeds }) {
  const { AppModule } = require('../dist/app.module');
  const app = await NestFactory.create(AppModule, { logger: ['error'], abortOnError: false });
  try {
    if (seeds) {
      await app.init();
    }
    return await app.get(DataSource).driver.createSchemaBuilder().log();
  } finally {
    await app.close();
  }
}

async function onDatabase(work) {
  const source = await new DataSource({ type: 'postgres', url: process.env.DATABASE_URL }).initialize();
  try {
    return await work(source);
  } finally {
    await source.destroy();
  }
}

async function main() {
  process.env.DB_SYNC = 'false';
  const tables = await onDatabase((s) => s.query(`SELECT 1 FROM pg_tables WHERE schemaname = 'public'`));
  if (tables.length > 0) {
    throw new Error('DATABASE_URL must name an empty database: this command deletes every table in it');
  }
  const { upQueries, downQueries } = await difference({ seeds: false });
  let file = null;
  if (upQueries.length > 0) {
    fs.mkdirSync(FOLDER, { recursive: true });
    const last = fs
      .readdirSync(FOLDER)
      .filter((name) => name.endsWith('.js'))
      .map((name) => Number.parseInt(name, 10));
    const stamp = Math.max(Date.now(), ...last.map((n) => n + 1)); // TypeORM orders by it
    file = path.join(FOLDER, `${stamp}-schema.js`);
    fs.writeFileSync(file, render(`Schema${stamp}`, upQueries, downQueries));
  }
  try {
    await onDatabase((s) => s.query('DROP SCHEMA public CASCADE; CREATE SCHEMA public'));
    const left = await difference({ seeds: true });
    if (left.upQueries.length > 0) {
      const lines = left.upQueries.map((q) => q.query).join('\n');
      throw new Error(`the migrations do not give the tables of the entities; still needed:\n${lines}`);
    }
  } catch (error) {
    if (file) {
      fs.rmSync(file);
    }
    throw error;
  }
  console.log(file ? `written: ${path.basename(file)}` : 'no change of the tables');
}

main().then(
  () => process.exit(0),
  (error) => {
    console.error(error);
    process.exit(1);
  },
);
