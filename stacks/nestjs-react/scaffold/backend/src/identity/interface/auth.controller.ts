// @trace scaffold:identity
import {
  BadRequestException,
  Body,
  Controller,
  Get,
  HttpCode,
  Inject,
  Post,
  Req,
  UnauthorizedException,
} from '@nestjs/common';
import { DomainError } from '../../shared/domain/domain-error';
import { LoginResult, LoginService } from '../application/login.service';
import { TokenClaims } from '../application/ports';
import { AuthenticatedRequest } from './jwt-auth.guard';
import { Public } from './public.decorator';

interface LoginBody {
  loginId?: unknown;
  password?: unknown;
}

@Controller('auth')
export class AuthController {
  constructor(@Inject(LoginService) private readonly service: LoginService) {}

  @Public()
  @Post('login')
  @HttpCode(200)
  async login(@Body() body: LoginBody): Promise<LoginResult> {
    if (typeof body?.loginId !== 'string' || typeof body?.password !== 'string') {
      throw new BadRequestException('loginId and password are required');
    }
    try {
      return await this.service.login(body.loginId, body.password);
    } catch (error) {
      if (error instanceof DomainError) {
        throw new UnauthorizedException(error.code);
      }
      throw error;
    }
  }

  @Get('me')
  me(@Req() request: AuthenticatedRequest): TokenClaims {
    if (!request.user) {
      throw new UnauthorizedException();
    }
    return request.user;
  }
}
