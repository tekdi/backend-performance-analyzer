# Node.js runtime performance

## What to look for

| Area | Patterns | Notes |
|---|---|---|
| Event-loop blocking | `readFileSync`, `writeFileSync`, `execSync`, `spawnSync`, `crypto.*Sync` (`pbkdf2Sync`, `scryptSync`), `bcrypt.hashSync/compareSync`, `zlib.*Sync`, large `JSON.parse`/`JSON.stringify`, heavy regex (catastrophic backtracking), big sorts in request path | Sync calls at startup are fine; in a request handler they block every concurrent request |
| `await` in loops | `for (…) { await x(item) }` | Only a problem if items are independent; see "Parallelism safety" |
| Unbounded concurrency | `Promise.all(items.map(async …))` where `items` is data-driven | Can exhaust the DB pool, hit rate limits, spike memory; prefer bounded concurrency (`p-limit`, chunks) |
| Memory-heavy transforms | chained `.map().filter().map()` over large arrays, `structuredClone`/`JSON.parse(JSON.stringify(x))` deep clones, `lodash.cloneDeep` in hot paths, spreading large objects in loops (`acc = {...acc, k}` → O(n²)) | Matters only with large N |
| Repeated (de)serialization | Same object stringified for logging, caching and response | Serialize once |
| Leaks / retained references | module-level `Map`/arrays that only grow, event listeners added per request, timers not cleared, closures capturing request objects in caches | Look for growth without eviction |
| Pagination done in memory | fetch all then `.slice()` | Push limits into SQL |
| Excessive logging | logging inside loops, `JSON.stringify` of big objects for debug logs at info level | Also an I/O cost |
| Large responses | returning full entity graphs, base64 blobs, unpaginated lists | Payload size, serialization CPU |
| Streams | loading whole files/exports into memory instead of streaming | Memory-bound |

## Parallelism safety — before recommending `Promise.all`

Recommend parallel execution only after checking **all** of:

1. **No data dependency** — step 2 doesn't need the result of step 1.
2. **Ordering doesn't matter** — no ordered side-effects (sequence numbers, audit trail order).
3. **Transaction boundaries** — queries on the same `QueryRunner`/`EntityManager` transaction
   run on **one connection**; `Promise.all` over them gives no speed-up and can error. Don't
   parallelize inside a transaction.
4. **Resource limits** — concurrent DB queries ≤ a safe fraction of the pool size (check
   `extra.max` / `poolSize`, default 10 for `pg`); external APIs' rate limits.
5. **Error semantics** — `Promise.all` rejects fast and leaves others running; use
   `allSettled` if partial failure must be handled.

Then recommend the right shape:
- 2–5 independent awaits → `Promise.all([...])`.
- Data-driven list → bounded concurrency (e.g. `p-limit(5)`) **or better, a batch query**.
- Inside a transaction → keep sequential; reduce the number of queries instead.

## Confidence

Event-loop and memory findings are almost always **Potential** or **Needs validation** from
static analysis. Name the measurement that would confirm them: `--cpu-prof`, clinic.js
doctor/flame, `perf_hooks.monitorEventLoopDelay`, heap snapshots, `process.memoryUsage()`
trend under load.
