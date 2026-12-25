// @trace scaffold
import { Module } from '@nestjs/common';
import { TypeOrmModule } from '@nestjs/typeorm';
import { HealthController } from './health/health.controller';
import { IdentityModule } from './identity/interface/identity.module';
import { databaseOptions } from './shared/infrastructure/database';

@Module({
  imports: [
    TypeOrmModule.forRootAsync({ useFactory: () => databaseOptions() }),
    IdentityModule,
  ],
  controllers: [HealthController],
})
export class AppModule {}
