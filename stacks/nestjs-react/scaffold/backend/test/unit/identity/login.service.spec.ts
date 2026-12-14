// @trace scaffold:identity
import { LoginService } from '../../../src/identity/application/login.service';
import { SeedAdminService } from '../../../src/identity/application/seed-admin.service';
import { InMemoryUserRepository, PlainHasher, RecordingIssuer } from './in-memory';

describe('SCAFFOLD login use case', () => {
  async function setup() {
    const users = new InMemoryUserRepository();
    const hasher = new PlainHasher();
    const issuer = new RecordingIssuer();
    const admin = await new SeedAdminService(users, hasher).ensure('admin', 'correct horse');
    return { users, issuer, admin, service: new LoginService(users, hasher, issuer) };
  }

  it('issues a token with the user id, login id and roles', async () => {
    const { service, issuer, admin } = await setup();
    const result = await service.login('ADMIN', 'correct horse');
    expect(result).toEqual({ accessToken: `token-for-${admin.id}`, roles: ['admin'] });
    expect(issuer.issued).toEqual([{ sub: admin.id, loginId: 'admin', roles: ['admin'] }]);
  });

  it.each([
    ['admin', 'wrong'],
    ['nobody', 'correct horse'],
    ['x', 'correct horse'],
  ])('refuses %p / %p with one error', async (loginId, password) => {
    const { service } = await setup();
    await expect(service.login(loginId, password)).rejects.toMatchObject({
      code: 'identity.invalid_credentials',
    });
  });

  it('refuses an inactive user', async () => {
    const { service, users, admin } = await setup();
    await users.save(admin.deactivate());
    await expect(service.login('admin', 'correct horse')).rejects.toThrow('invalid login id');
  });

  it('seeding twice keeps the first user', async () => {
    const { users, admin } = await setup();
    const again = await new SeedAdminService(users, new PlainHasher()).ensure('admin', 'other');
    expect(again.id).toBe(admin.id);
    expect(users.users.size).toBe(1);
  });
});
