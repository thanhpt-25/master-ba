// @trace scaffold:identity
import { SetMetadata } from '@nestjs/common';

export const IS_PUBLIC = 'isPublic';

/** Marks a route that needs no token. Every other route is protected by JwtAuthGuard. */
export const Public = () => SetMetadata(IS_PUBLIC, true);
