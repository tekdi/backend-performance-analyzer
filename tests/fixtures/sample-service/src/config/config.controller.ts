import { Controller, Get, UseInterceptors, Req } from '@nestjs/common';
import { CacheInterceptor } from '@nestjs/cache-manager';
import { readFileSync } from 'fs';

@Controller('config')
export class ConfigController {
  // CASE: static configuration -> caching opportunity (and sync read per request)
  @Get('app')
  getAppConfig() {
    return JSON.parse(readFileSync('./app-config.json', 'utf8'));
  }

  // CASE: user-specific response behind URL-keyed CacheInterceptor -> isolation risk
  @Get('me')
  @UseInterceptors(CacheInterceptor)
  getMyPrefs(@Req() req: any) {
    return { userId: req.user.id, prefs: req.user.prefs };
  }
}
