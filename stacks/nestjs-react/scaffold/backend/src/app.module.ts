// @trace scaffold
import { Module } from '@nestjs/common';
import { TypeOrmModule } from '@nestjs/typeorm';
import { HealthController } from './health/health.controller';
import { IdentityModule } from './identity/interface/identity.module';

@Module({
  imports: [
    TypeOrmModule.forRootAsync({
      useFactory: () => ({
        type: 'postgres',
        url: process.env.DATABASE_URL,
        autoLoadEntities: true,
        // The scaffold creates tables from the entities; a real release adds migrations.
        synchronize: process.env.DB_SYNC !== 'false',
      }),
    }),
    IdentityModule,
  ],
  controllers: [HealthController],
})
export class AppModule {}
