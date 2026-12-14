// @trace scaffold:identity
import { DomainError } from '../../shared/domain/domain-error';
import { LoginId } from './login-id';

export interface UserProps {
  id: string;
  loginId: LoginId;
  passwordHash: string;
  roles: readonly string[];
  active: boolean;
}

/** Aggregate root of the identity context. Invariant: a user always has at least one role. */
export class User {
  private constructor(private readonly props: UserProps) {}

  static restore(props: UserProps): User {
    if (props.roles.length === 0) {
      throw new DomainError('identity.no_role', 'a user needs at least one role');
    }
    if (!props.passwordHash) {
      throw new DomainError('identity.no_password', 'a user needs a password hash');
    }
    return new User({ ...props, roles: [...new Set(props.roles)] });
  }

  get id(): string {
    return this.props.id;
  }

  get loginId(): LoginId {
    return this.props.loginId;
  }

  get passwordHash(): string {
    return this.props.passwordHash;
  }

  get roles(): readonly string[] {
    return this.props.roles;
  }

  get active(): boolean {
    return this.props.active;
  }

  hasRole(role: string): boolean {
    return this.props.roles.includes(role);
  }

  deactivate(): User {
    return new User({ ...this.props, active: false });
  }
}
