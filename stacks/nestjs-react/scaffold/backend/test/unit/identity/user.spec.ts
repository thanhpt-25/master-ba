// @trace scaffold:identity
import { LoginId } from '../../../src/identity/domain/login-id';
import { User } from '../../../src/identity/domain/user';
import { DomainError } from '../../../src/shared/domain/domain-error';

const base = { id: 'u1', loginId: LoginId.of('alice'), passwordHash: 'h', roles: ['admin'], active: true };

describe('SCAFFOLD identity domain', () => {
  it('normalises login ids and compares them by value', () => {
    expect(LoginId.of('  Alice ').value).toBe('alice');
    expect(LoginId.of('alice').equals(LoginId.of('ALICE'))).toBe(true);
  });

  it.each(['ab', 'has space', 'x'.repeat(65), 'semi;colon'])('refuses the login id %p', (raw) => {
    expect(() => LoginId.of(raw)).toThrow(DomainError);
  });

  it('keeps roles unique and answers hasRole', () => {
    const user = User.restore({ ...base, roles: ['admin', 'admin', 'staff'] });
    expect(user.roles).toEqual(['admin', 'staff']);
    expect(user.hasRole('staff')).toBe(true);
    expect(user.hasRole('auditor')).toBe(false);
  });

  it('needs at least one role and a password hash', () => {
    expect(() => User.restore({ ...base, roles: [] })).toThrow('at least one role');
    expect(() => User.restore({ ...base, passwordHash: '' })).toThrow('password hash');
  });

  it('deactivates without changing the original', () => {
    const user = User.restore(base);
    const inactive = user.deactivate();
    expect(inactive.active).toBe(false);
    expect(user.active).toBe(true);
    expect(inactive.id).toBe('u1');
  });
});
