// @trace scaffold:identity
import { Inject, Injectable, OnApplicationBootstrap } from '@nestjs/common';
import { SeedAdminService } from '../application/seed-admin.service';

/** Creates ADMIN_LOGIN_ID / ADMIN_PASSWORD at start-up when both are set. */
@Injectable()
export class AdminSeeder implements OnApplicationBootstrap {
  constructor(@Inject(SeedAdminService) private readonly seed: SeedAdminService) {}

  async onApplicationBootstrap(): Promise<void> {
    const loginId = process.env.ADMIN_LOGIN_ID;
    const password = process.env.ADMIN_PASSWORD;
    if (loginId && password) {
      await this.seed.ensure(loginId, password);
    }
  }
}
