import { Injectable, Scope } from '@nestjs/common';
import { DataSource } from 'typeorm';
import Redis from 'ioredis';

@Injectable({ scope: Scope.REQUEST })
export class UserService {
  constructor(private readonly dataSource: DataSource, private readonly redis: Redis) {}

  async clearUserCache(userId: number) {
    const keys = await this.redis.keys(`user:${userId}:*`);
    if (keys.length) await this.redis.del(...keys);
  }

  async transfer(a: number, b: number) {
    const qr = this.dataSource.createQueryRunner();
    await qr.connect();
    await qr.startTransaction();
    await qr.query('UPDATE wallet SET balance = balance - 1 WHERE user_id = $1', [a]);
    await qr.query('UPDATE wallet SET balance = balance + 1 WHERE user_id = $1', [b]);
    await qr.commitTransaction();
    // missing release() in finally
  }

  clone(o: object) {
    return JSON.parse(JSON.stringify(o));
  }
}
