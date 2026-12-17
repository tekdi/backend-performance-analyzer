# Caching feasibility and Redis implementation

Caching is a correctness and security decision first and a performance decision second.
A recommendation here is a **feasibility assessment**, never a verified improvement.

## 1. Classify each endpoint

| Class | Meaning |
|---|---|
| **Full** | The whole response can be cached for a key derived from the request |
| **Partial** | Cache an expensive sub-result (a DB aggregate, a config lookup, an external call) |
| **Conditional** | Cacheable only per user / tenant / role / locale / feature flag — those must be in the key |
| **None** | Transactional, highly dynamic, or must be read-your-writes consistent (balances, checkout, auth decisions) |

## 2. Questions to answer for each candidate (write the answers into the finding)

1. Is the response deterministic for its inputs?
2. Does it depend on user identity? (JWT subject, `@Req().user`, guards that filter data)
3. Does it depend on tenant? (header, subdomain, token claim)
4. Does it depend on role/permissions, locale, query params, feature flags?
5. How often does the underlying data change, and who changes it (which endpoints/jobs)?
6. What TTL follows from that? (state the reasoning, not a magic number)
7. How will invalidation work — which write paths must evict, and are they all in this service?
8. Is stale data acceptable, and for how long? (ask the user if the code can't tell you)
9. What happens when Redis is slow or down? (fallback to DB, timeouts on the client, no crash)
10. Is the cost worth it? (a 2 ms indexed lookup rarely deserves a cache)

## 3. Redis implementation checks (existing caching code)

| Check | What to look for |
|---|---|
| Key uniqueness | All inputs that change the response are in the key (params, pagination, filters, locale) |
| **Tenant isolation** | Tenant id in every key of tenant data — missing it is a **data-leak bug, report as P0 security** |
| **User-specific data** | User id in the key, or the cached data is user-independent and filtered after |
| NestJS `CacheInterceptor` | Default key is the request URL only — unsafe for any user/tenant-dependent GET |
| TTL | Every key has a TTL; no `set` without expiry for unbounded key spaces |
| Invalidation | Every create/update/delete path evicts or versions the key; look for writes in *other* services/jobs too |
| Stampede | Popular keys expiring together → many concurrent DB rebuilds; use lock/single-flight, jittered TTL, or stale-while-revalidate |
| Penetration | Repeated misses for non-existent ids hit the DB; cache negative results briefly |
| Serialization | Large JSON values serialized on every request; huge values (> ~100 KB) are slow and fragment memory |
| Commands | `KEYS *` (blocks Redis) → `SCAN`; many sequential `GET`s → `MGET`/pipeline; `DEL` of big keys → `UNLINK` |
| Connections | One client per request vs. shared client; missing `maxRetriesPerRequest`/timeouts; no error handler |
| Memory | Unbounded key families, missing `maxmemory-policy` (if config is visible) |
| Hit ratio | Only from supplied metrics (`INFO stats` keyspace_hits/misses, app metrics) — never guess |

## 4. Finding format (caching)

```
Finding F-0X: Caching opportunity — GET /api/v1/courses
Classification: Conditional (tenant) — Full response cache
Deterministic: yes for (tenantId, page, limit, status filter)
User-dependent: no — CourseController.list does not read req.user beyond tenant guard (course.controller.ts:41)
Data change rate: courses change via POST/PATCH/DELETE /courses and the import job (import.processor.ts:20)
Proposed key: course:list:v1:{tenantId}:{status}:{page}:{limit}
TTL: short (minutes) — staleness acceptable? → ask product owner
Invalidation: evict `course:list:v1:{tenantId}:*` via a tenant version key on every course write (3 paths listed)
Redis failure: fall back to DB with a 50–100 ms client timeout
Risk: stale lists after writes from paths outside this service; tenant key must be mandatory
Priority: P1 · Confidence: Potential (no traffic/hit-rate data) · Effort: M
Validation: response time p50/p95 and DB calls for this endpoint before/after under the same load
```
