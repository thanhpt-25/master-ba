// @trace scaffold:identity
/** What the application needs from the outside; implemented in infrastructure. */
export interface PasswordHasher {
  hash(plain: string): Promise<string>;
  verify(plain: string, hash: string): Promise<boolean>;
}

export interface TokenClaims {
  sub: string;
  loginId: string;
  roles: readonly string[];
}

export interface TokenIssuer {
  issue(claims: TokenClaims): Promise<string>;
}

export const PASSWORD_HASHER = Symbol('PasswordHasher');
export const TOKEN_ISSUER = Symbol('TokenIssuer');
