// @trace scaffold:identity
import { JwtService } from '@nestjs/jwt';
import { TokenClaims, TokenIssuer } from '../application/ports';

export class JwtTokenIssuer implements TokenIssuer {
  constructor(private readonly jwt: JwtService) {}

  issue(claims: TokenClaims): Promise<string> {
    return this.jwt.signAsync({ ...claims, roles: [...claims.roles] });
  }
}
