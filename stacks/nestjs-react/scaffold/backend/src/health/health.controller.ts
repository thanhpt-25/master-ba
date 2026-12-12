// @trace scaffold
import { Controller, Get } from '@nestjs/common';
import { Public } from '../identity/interface/public.decorator';

@Controller('health')
export class HealthController {
  @Public()
  @Get()
  health(): { status: string } {
    return { status: 'ok' };
  }
}
