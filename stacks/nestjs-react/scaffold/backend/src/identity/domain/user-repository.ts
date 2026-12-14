// @trace scaffold:identity
import { LoginId } from './login-id';
import { User } from './user';

/** Repository of the User aggregate; the implementation lives in infrastructure. */
export interface UserRepository {
  findByLoginId(loginId: LoginId): Promise<User | null>;
  findById(id: string): Promise<User | null>;
  save(user: User): Promise<void>;
}

export const USER_REPOSITORY = Symbol('UserRepository');
