// @trace scaffold:identity
import { PasswordHasher, TokenClaims, TokenIssuer } from '../../../src/identity/application/ports';
import { LoginId } from '../../../src/identity/domain/login-id';
import { User } from '../../../src/identity/domain/user';
import { UserRepository } from '../../../src/identity/domain/user-repository';

/** Test doubles for the identity ports: no database, no crypto. */
export class InMemoryUserRepository implements UserRepository {
  readonly users = new Map<string, User>();

  async findByLoginId(loginId: LoginId): Promise<User | null> {
    return [...this.users.values()].find((u) => u.loginId.equals(loginId)) ?? null;
  }

  async findById(id: string): Promise<User | null> {
    return this.users.get(id) ?? null;
  }

  async save(user: User): Promise<void> {
    this.users.set(user.id, user);
  }
}

export class PlainHasher implements PasswordHasher {
  async hash(plain: string): Promise<string> {
    return `hashed:${plain}`;
  }

  async verify(plain: string, hash: string): Promise<boolean> {
    return hash === `hashed:${plain}`;
  }
}

export class RecordingIssuer implements TokenIssuer {
  readonly issued: TokenClaims[] = [];

  async issue(claims: TokenClaims): Promise<string> {
    this.issued.push(claims);
    return `token-for-${claims.sub}`;
  }
}
