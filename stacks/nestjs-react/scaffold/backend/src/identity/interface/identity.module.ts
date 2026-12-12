// @trace scaffold:identity
import { Module } from '@nestjs/common';
import { APP_GUARD } from '@nestjs/core';
import { JwtModule, JwtService } from '@nestjs/jwt';
import { TypeOrmModule, getRepositoryToken } from '@nestjs/typeorm';
import { Repository } from 'typeorm';
import { LoginService } from '../application/login.service';
import { SeedAdminService } from '../application/seed-admin.service';
import { PASSWORD_HASHER, PasswordHasher, TOKEN_ISSUER, TokenIssuer } from '../application/ports';
import { USER_REPOSITORY, UserRepository } from '../domain/user-repository';
import { BcryptPasswordHasher } from '../infrastructure/bcrypt-password-hasher';
import { JwtTokenIssuer } from '../infrastructure/jwt-token-issuer';
import { TypeOrmUserRepository } from '../infrastructure/typeorm-user.repository';
import { UserRecord } from '../infrastructure/user.orm-entity';
import { AdminSeeder } from './admin-seeder';
import { AuthController } from './auth.controller';
import { JwtAuthGuard } from './jwt-auth.guard';

export function jwtSecret(): string {
  const secret = process.env.JWT_SECRET;
  if (!secret || secret.length < 32) {
    throw new Error('JWT_SECRET must be set to at least 32 characters');
  }
  return secret;
}

@Module({
  imports: [
    TypeOrmModule.forFeature([UserRecord]),
    JwtModule.registerAsync({
      global: true,
      useFactory: () => ({ secret: jwtSecret(), signOptions: { expiresIn: '1h' } }),
    }),
  ],
  controllers: [AuthController],
  providers: [
    {
      provide: USER_REPOSITORY,
      useFactory: (records: Repository<UserRecord>) => new TypeOrmUserRepository(records),
      inject: [getRepositoryToken(UserRecord)],
    },
    { provide: PASSWORD_HASHER, useFactory: () => new BcryptPasswordHasher() },
    {
      provide: TOKEN_ISSUER,
      useFactory: (jwt: JwtService) => new JwtTokenIssuer(jwt),
      inject: [JwtService],
    },
    {
      provide: LoginService,
      useFactory: (users: UserRepository, hasher: PasswordHasher, tokens: TokenIssuer) =>
        new LoginService(users, hasher, tokens),
      inject: [USER_REPOSITORY, PASSWORD_HASHER, TOKEN_ISSUER],
    },
    {
      provide: SeedAdminService,
      useFactory: (users: UserRepository, hasher: PasswordHasher) => new SeedAdminService(users, hasher),
      inject: [USER_REPOSITORY, PASSWORD_HASHER],
    },
    AdminSeeder,
    { provide: APP_GUARD, useClass: JwtAuthGuard },
  ],
  exports: [USER_REPOSITORY, PASSWORD_HASHER, SeedAdminService],
})
export class IdentityModule {}
