// @trace scaffold
import { DataSource } from 'typeorm';

// Integration test files share one throw-away PostgreSQL. Each file starts on an empty database:
// the schema is dropped here, the application re-creates its tables when the file starts it
// (`synchronize`), and the file seeds what it needs (see the login test).
beforeAll(async () => {
  const source = new DataSource({ type: 'postgres', url: process.env.DATABASE_URL });
  await source.initialize();
  try {
    await source.query('DROP SCHEMA public CASCADE');
    await source.query('CREATE SCHEMA public');
  } finally {
    await source.destroy();
  }
});
