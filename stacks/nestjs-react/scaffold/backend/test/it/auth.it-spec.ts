// @trace scaffold:identity
import { INestApplication } from '@nestjs/common';
import { Test } from '@nestjs/testing';
import request from 'supertest';
import { AppModule } from '../../src/app.module';
import { SeedAdminService } from '../../src/identity/application/seed-admin.service';

// Needs DATABASE_URL (a throw-away PostgreSQL) and JWT_SECRET, set by the sandbox.
describe('SCAFFOLD login through the API', () => {
  let app: INestApplication;

  beforeAll(async () => {
    const module = await Test.createTestingModule({ imports: [AppModule] }).compile();
    app = module.createNestApplication();
    await app.init();
    await app.get(SeedAdminService).ensure('it-admin', 'it password 1');
  });

  afterAll(async () => {
    await app.close();
  });

  it('logs in and reads the profile with the token', async () => {
    const login = await request(app.getHttpServer())
      .post('/auth/login')
      .send({ loginId: 'it-admin', password: 'it password 1' })
      .expect(200);
    const me = await request(app.getHttpServer())
      .get('/auth/me')
      .set('Authorization', `Bearer ${login.body.accessToken}`)
      .expect(200);
    expect(me.body).toMatchObject({ loginId: 'it-admin', roles: ['admin'] });
  });

  it('refuses a wrong password and a missing token', async () => {
    await request(app.getHttpServer())
      .post('/auth/login')
      .send({ loginId: 'it-admin', password: 'wrong' })
      .expect(401);
    await request(app.getHttpServer()).get('/auth/me').expect(401);
    await request(app.getHttpServer()).get('/health').expect(200);
  });
});
