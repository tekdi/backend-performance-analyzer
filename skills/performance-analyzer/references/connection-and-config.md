# Connections, timeouts, transactions and database configuration

## From code (always available)

| Check | Where | What to look for |
|---|---|---|
| Pool size | `TypeOrmModule.forRoot*`, DataSource `extra: { max, min, idleTimeoutMillis, connectionTimeoutMillis }`, `poolSize` | Default `pg` pool is 10. Pool × replicas (pods/tasks) must stay below `max_connections` (or PgBouncer limits) with headroom |
| Connection acquisition timeout | `extra.connectionTimeoutMillis` | Unset → requests can hang waiting for a connection |
| Statement timeout | `extra.statement_timeout`, `extra.options: '-c statement_timeout=…'`, per-query `SET LOCAL` | Unset → runaway queries hold connections |
| Idle-in-transaction timeout | `idle_in_transaction_session_timeout` | Protects against leaked transactions |
| Leaks | `createQueryRunner()` without `release()` in `finally`; manual `connect()` | P0 if on a request path |
| Long transactions | `transaction()` / `queryRunner.startTransaction()` that wrap HTTP calls, queue publishes, loops, file I/O | Connection and locks held for the whole duration |
| Lock contention | `SELECT … FOR UPDATE`, `pessimistic_write`, counter updates on hot rows (`UPDATE stats SET n = n + 1`), large `UPDATE`s | Serialisation on hot rows; propose batching/append-only counters |
| Deadlock risk | Two code paths locking the same tables/rows in different orders | Report the two orders |
| Multiple DataSources / replicas | `replication: { master, slaves }` | Are reads that could go to replicas going to the writer? Is replica lag acceptable for them? |

## Aurora PostgreSQL / PgBouncer (only from supplied, sanitised reports)

Do not connect to monitoring systems or production. If the user supplies CloudWatch /
Performance Insights / PgBouncer exports, interpret:

- **Aurora Serverless v2 ACU**: sustained max ACU or frequent scaling spikes correlated with
  specific queries → query cost, not capacity, is usually the lever. Min ACU too low → cold
  buffer cache after scale-down.
- **DBLoad / DBLoadCPU / DBLoadNonCPU** vs vCPU: non-CPU load dominated by `IO:DataFileRead`
  → missing indexes / large scans; `Lock:*` waits → contention; `Client:ClientRead` → app holds
  connections idle.
- **CommitLatency** rising with write volume → many small transactions; batch writes.
- **Read/Write IOPS** spikes → scans, bulk jobs, vacuum.
- **DatabaseConnections** near the limit → pool × replicas too high, leaks, or missing PgBouncer.
- **PgBouncer**: `pool_mode=transaction` breaks session features (prepared statements by name,
  `SET` without `LOCAL`, advisory session locks, `LISTEN`) — check the code for them;
  `cl_waiting` > 0 sustained → pool too small or slow queries.

Every conclusion from these is **Needs validation** unless the report ties a metric to a
specific query or endpoint.
