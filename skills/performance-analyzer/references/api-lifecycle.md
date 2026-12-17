# API lifecycle analysis and bottleneck classification

## Walk the request

| Stage | Checks |
|---|---|
| Middleware / guards | Auth that hits DB or an identity provider per request; JWKS fetched per request instead of cached; tenant resolution queries |
| Pipes / validation | Heavy `class-validator`/`class-transformer` on large bodies |
| Controller | Work that belongs in SQL (filtering/sorting/paginating in memory); multiple service calls that repeat lookups |
| Service | Repeated queries for the same data; sequential independent calls; per-item external calls |
| Repository | Query count (as a function of N) and complexity — see SQL and N+1 references |
| External APIs | Sequential calls, no timeouts, no retry budget, no connection keep-alive (`httpAgent` keepAlive), calls inside DB transactions |
| Queues / events | Sync work that could be deferred (emails, notifications, analytics) — recommend only if the response doesn't need it |
| Serialization | Deep nested entities, unused fields, base64 payloads, class-transformer over large arrays |
| Response | Payload size, missing pagination, missing compression (check the gateway first), no `ETag`/`Cache-Control` for public/static data |

## Bottleneck classes

| Class | Typical static signals | Evidence that confirms |
|---|---|---|
| Database-bound | many queries, scans, big joins, no limits | query time share in APM, `pg_stat_statements`, query logs |
| CPU-bound | big transforms, sync crypto, JSON of large payloads, regex | CPU profile, event-loop delay |
| Network-bound | large payloads, chatty external calls, cross-region calls | response size, APM spans |
| Memory-bound | loading whole tables/files, unbounded caches | heap growth, GC pauses, OOM restarts |
| External-service-bound | sequential third-party calls, no timeouts | APM external spans |

Without runtime measurements, the class is a **hypothesis**. Write it as
"Likely database-bound (hypothesis): 1 + 2N queries, no runtime data."

## Latency budget (when the user supplies a target)

If the user states a target (e.g. p95 < 300 ms), list the stages and which are expected to be
the largest contributors, marked as estimates. Do not invent numbers for each stage.
