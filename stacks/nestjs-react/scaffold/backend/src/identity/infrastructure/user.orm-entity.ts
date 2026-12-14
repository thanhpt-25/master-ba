// @trace scaffold:identity
import { Column, Entity, PrimaryColumn } from 'typeorm';

@Entity({ name: 'users' })
export class UserRecord {
  @PrimaryColumn('uuid')
  id!: string;

  @Column({ name: 'login_id', unique: true, length: 64 })
  loginId!: string;

  @Column({ name: 'password_hash' })
  passwordHash!: string;

  @Column('simple-array')
  roles!: string[];

  @Column({ default: true })
  active!: boolean;
}
