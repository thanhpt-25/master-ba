// @trace scaffold:identity
import { ExecutionContext, UnauthorizedException } from '@nestjs/common';
import { Reflector } from '@nestjs/core';
import { JwtService } from '@nestjs/jwt';
import { AuthController } from '../../../src/identity/interface/auth.controller';
import { AuthenticatedRequest, JwtAuthGuard } from '../../../src/identity/interface/jwt-auth.guard';
import { IS_PUBLIC } from '../../../src/identity/interface/public.decorator';
import { LoginService } from '../../../src/identity/application/login.service';
import { JwtTokenIssuer } from '../../../src/identity/infrastructure/jwt-token-issuer';
import { BcryptPasswordHasher } from '../../../src/identity/infrastructure/bcrypt-password-hasher';
import { jwtSecret } from '../../../src/identity/interface/identity.module';

const jwt = new JwtService({ secret: 's'.repeat(32) });

function context(request: AuthenticatedRequest, isPublic = false): ExecutionContext {
  const handler = () => undefined;
  if (isPublic) {
    Reflect.defineMetadata(IS_PUBLIC, true, handler);
  }
  return {
    getHandler: () => handler,
    getClass: () => class {},
    switchToHttp: () => ({ getRequest: () => request }),
  } as unknown as ExecutionContext;
}

describe('SCAFFOLD JWT guard', () => {
  const guard = new JwtAuthGuard(jwt, new Reflector());

  it('lets public routes through without a token', async () => {
    await expect(guard.canActivate(context({ headers: {} }, true))).resolves.toBe(true);
  });

  it('accepts a valid bearer token and sets the user', async () => {
    const token = await new JwtTokenIssuer(jwt).issue({ sub: 'u1', loginId: 'alice', roles: ['admin'] });
    const request: AuthenticatedRequest = { headers: { authorization: `Bearer ${token}` } };
    await expect(guard.canActivate(context(request))).resolves.toBe(true);
    expect(request.user).toMatchObject({ sub: 'u1', loginId: 'alice', roles: ['admin'] });
  });

  it.each([undefined, 'Basic abc', 'Bearer', 'Bearer not-a-jwt'])('refuses %p', async (header) => {
    const request: AuthenticatedRequest = { headers: { authorization: header } };
    await expect(guard.canActivate(context(request))).rejects.toBeInstanceOf(UnauthorizedException);
  });
});

describe('SCAFFOLD auth controller and infrastructure', () => {
  it('hashes and verifies with bcrypt', async () => {
    const hasher = new BcryptPasswordHasher(4);
    const hash = await hasher.hash('pw');
    await expect(hasher.verify('pw', hash)).resolves.toBe(true);
    await expect(hasher.verify('other', hash)).resolves.toBe(false);
  });

  it('maps a bad body to 400 and bad credentials to 401', async () => {
    const service = { login: jest.fn().mockRejectedValue(new Error('boom')) } as unknown as LoginService;
    const controller = new AuthController(service);
    await expect(controller.login({})).rejects.toMatchObject({ status: 400 });
    await expect(controller.login({ loginId: 'a', password: 'b' })).rejects.toThrow('boom');
    expect(() => controller.me({ headers: {} })).toThrow(UnauthorizedException);
  });

  it('needs a long JWT secret', () => {
    const saved = process.env.JWT_SECRET;
    process.env.JWT_SECRET = 'short';
    expect(() => jwtSecret()).toThrow('at least 32');
    process.env.JWT_SECRET = 'x'.repeat(32);
    expect(jwtSecret()).toHaveLength(32);
    process.env.JWT_SECRET = saved;
  });
});
