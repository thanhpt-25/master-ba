// @trace scaffold:identity
import { DomainError } from '../../shared/domain/domain-error';
import { LoginId } from '../domain/login-id';
import { UserRepository } from '../domain/user-repository';
import { PasswordHasher, TokenIssuer } from './ports';

export interface LoginResult {
  accessToken: string;
  roles: readonly string[];
}

/** Use case: sign in with a login id and a password. One error for every failure. */
export class LoginService {
  constructor(
    private readonly users: UserRepository,
    private readonly hasher: PasswordHasher,
    private readonly tokens: TokenIssuer,
  ) {}

  async login(rawLoginId: string, password: string): Promise<LoginResult> {
    const invalid = new DomainError('identity.invalid_credentials', 'invalid login id or password');
    let loginId: LoginId;
    try {
      loginId = LoginId.of(rawLoginId);
    } catch {
      throw invalid;
    }
    const user = await this.users.findByLoginId(loginId);
    if (!user || !user.active || !(await this.hasher.verify(password, user.passwordHash))) {
      throw invalid;
    }
    const accessToken = await this.tokens.issue({
      sub: user.id,
      loginId: user.loginId.value,
      roles: user.roles,
    });
    return { accessToken, roles: user.roles };
  }
}
