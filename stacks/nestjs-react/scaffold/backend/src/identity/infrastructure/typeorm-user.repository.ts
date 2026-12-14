// @trace scaffold:identity
import { Repository } from 'typeorm';
import { LoginId } from '../domain/login-id';
import { User } from '../domain/user';
import { UserRepository } from '../domain/user-repository';
import { UserRecord } from './user.orm-entity';

export class TypeOrmUserRepository implements UserRepository {
  constructor(private readonly records: Repository<UserRecord>) {}

  async findByLoginId(loginId: LoginId): Promise<User | null> {
    const record = await this.records.findOneBy({ loginId: loginId.value });
    return record ? toDomain(record) : null;
  }

  async findById(id: string): Promise<User | null> {
    const record = await this.records.findOneBy({ id });
    return record ? toDomain(record) : null;
  }

  async save(user: User): Promise<void> {
    await this.records.save({
      id: user.id,
      loginId: user.loginId.value,
      passwordHash: user.passwordHash,
      roles: [...user.roles],
      active: user.active,
    });
  }
}

export function toDomain(record: UserRecord): User {
  return User.restore({
    id: record.id,
    loginId: LoginId.of(record.loginId),
    passwordHash: record.passwordHash,
    roles: record.roles,
    active: record.active,
  });
}
