# TypeORM and NestJS performance pitfalls

Framework behaviours that cost performance without being obvious in the code. Each is a
*candidate*; confirm the conditions before reporting.

## TypeORM

| Pitfall | Why it costs | Check / recommendation |
|---|---|---|
| `skip`/`take` combined with joined relations | TypeORM runs two queries (a `SELECT DISTINCT` of ids, then the data) and the DISTINCT over a wide join can be slow | Prefer `take`/`skip` on the root with `relationLoadStrategy: 'query'`, or keyset pagination |
| `skip`/`offset` on deep pages | Postgres reads and discards OFFSET rows | Keyset (cursor) pagination on an indexed sort key for deep or infinite lists |
| `find()` / `getMany()` with no `take` on a growing table | Unbounded result set: memory, serialization, network | Require pagination or a hard limit |
| `relations: [...]` with several 1:N relations | Cartesian row explosion (rows = product of child counts) | `relationLoadStrategy: 'query'`, or load children separately with `In()` |
| `eager: true` on entity relations | Loaded on *every* `find` of that entity, even when unused | Remove eager; load explicitly where needed |
| Lazy relations (`Promise<T>`) | Hidden query on each access; N+1 in loops and during serialization | Explicit relations or batch fetch |
| `select` missing / `SELECT *` of wide rows (JSONB, text blobs) | I/O, memory and serialization of unused columns | `select: [...]` or `addSelect` only needed columns; consider `select: false` on heavy columns |
| `save()` for updates | Issues a SELECT to diff before UPDATE; cascades may touch relations | `update()` / QueryBuilder `update` when you don't need entity hooks |
| `save()` in a loop / huge array without `chunk` | N round-trips or one giant statement | `insert()` batches, `save(arr, { chunk })` |
| `findAndCount` / `getManyAndCount` on big filtered sets | The count runs the full filter every request | Cache the count, estimate, or drop exact totals for "load more" UIs |
| `count()` with joins | DISTINCT count over a join | Count on the root table with EXISTS filters |
| `where` on relation fields via `find` | Generates joins you might not expect | Inspect generated SQL (`.getQuery()` / logging) |
| `In([...])` with thousands of ids | Huge parameter lists, poor plans | Chunk, or `= ANY($1::int[])` via QueryBuilder, or JOIN to a source query |
| `ILIKE '%term%'` / `LOWER(col) =` | Cannot use a btree index | `pg_trgm` GIN index or expression index — recommend, don't run |
| `synchronize: true` outside local dev | Schema diff on startup; dangerous | Flag (also a safety issue) |
| `logging: true` / `'all'` in non-dev config | Every query string logged — CPU and I/O | Log only `error`, `warn`, and slow queries (`maxQueryExecutionTime`) |
| No `maxQueryExecutionTime` | No visibility of slow queries | Recommend setting it for QA/prod observability |
| Transactions wrapping external HTTP calls or long loops | Connection held, locks held | Narrow the transaction to the DB writes |
| `QueryRunner` not released in `finally` | Connection leak → pool exhaustion | Flag with high priority |

## NestJS

| Pitfall | Why it costs | Check / recommendation |
|---|---|---|
| `Scope.REQUEST` providers (or injecting `REQUEST`) | The whole dependency chain is re-instantiated on every request | Keep request scope at the edge; pass context explicitly or use `AsyncLocalStorage`/`nestjs-cls` |
| Guards/interceptors that query the DB on every request | Adds a query to every endpoint (e.g. loading the user + roles + tenant) | Cache per token/session with a short TTL; include in N+1 counts |
| Global `CacheInterceptor` / `@CacheKey` without user/tenant in the key | Default key is the URL — **can serve one user's data to another** | Security risk first, performance second; see `caching-strategy.md` |
| `ValidationPipe({ transform: true })` / `class-transformer` on large payloads or responses | `plainToInstance` / `instanceToPlain` over thousands of objects is CPU-heavy | Paginate, use lighter DTO mapping on hot list endpoints |
| `ClassSerializerInterceptor` over entities with lazy relations or getters | Hidden queries / CPU during serialization | Serialize DTOs, not entities |
| No response compression for large JSON (when no proxy compresses) | Network-bound responses | Check whether the gateway/ALB/NGINX already compresses before recommending |
| Synchronous work in `onModuleInit` per request-scoped provider | Startup or per-request cost | Move to singleton init |
| Logging full request/response bodies in an interceptor | CPU, I/O, and PII risk | Log ids and sizes |
