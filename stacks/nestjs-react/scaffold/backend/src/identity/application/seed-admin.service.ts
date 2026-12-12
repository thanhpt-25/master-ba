// @trace scaffold:identity
import { randomUUID } from 'node:crypto';
import { LoginId } from '../domain/login-id';
import { User } from '../domain/user';
import { UserRepository } from '../domain/user-repository';
import { PasswordHasher } from './ports';

/** Use case: make sure the first administrator exists (from the environment at start-up). */
export class SeedAdminService {
  constructor(
    private readonly users: UserRepository,
    private readonly hasher: PasswordHasher,
  ) {}

  async ensure(rawLoginId: string, password: string, roles: readonly string[] = ['admin']): Promise<User> {
    const loginId = LoginId.of(rawLoginId);
    const existing = await this.users.findByLoginId(loginId);
    if (existing) {
      return existing;
    }
    const user = User.restore({
      id: randomUUID(),
      loginId,
      passwordHash: await this.hasher.hash(password),
      roles,
      active: true,
    });
    await this.users.save(user);
    return user;
  }
}
