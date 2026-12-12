// @trace scaffold:identity
import { DomainError } from '../../shared/domain/domain-error';

const PATTERN = /^[A-Za-z0-9._@-]{3,64}$/;

/** Value object: the name a user signs in with. Compared case-insensitively. */
export class LoginId {
  private constructor(readonly value: string) {}

  static of(raw: string): LoginId {
    const value = raw.trim().toLowerCase();
    if (!PATTERN.test(value)) {
      throw new DomainError('identity.invalid_login_id', 'login id must be 3-64 letters, digits or ._@-');
    }
    return new LoginId(value);
  }

  equals(other: LoginId): boolean {
    return this.value === other.value;
  }
}
