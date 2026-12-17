# N+1 and repeated-query detection

Goal: find places where the number of database round-trips grows with the data, and prove it.

## 1. Trace, don't pattern-match

Follow the full path `Controller → Service → Repository → Entity/QueryBuilder → DB`. A query
inside a loop in a helper is only an N+1 if the helper is *called* with a collection whose size
grows with data. Follow callers up to the controller to learn what N is.

## 2. Query-issuing calls to recognise (TypeORM)

Repository / EntityManager: `find`, `findOne`, `findBy`, `findOneBy`, `findOneOrFail`,
`findAndCount`, `findByIds`, `count`, `countBy`, `exist`/`exists`, `sum`/`average`/`minimum`/`maximum`,
`save`, `insert`, `update`, `upsert`, `delete`, `softDelete`, `remove`, `increment`, `decrement`,
`preload`, `query`.
QueryBuilder terminals: `getMany`, `getOne`, `getOneOrFail`, `getRawMany`, `getRawOne`,
`getManyAndCount`, `getCount`, `getExists`, `execute`, `stream`.
Also: `manager.query()`, `dataSource.query()`, `queryRunner.query()`, `pool.query()` (raw `pg`),
and **lazy relation access** — `await entity.relation` where the property is typed `Promise<T>`.
Hidden query issuers: other service methods that themselves query (follow them),
`@RelationId`, `loadRelationCountAndMap`, entity listeners (`@AfterLoad` that queries),
class-transformer getters that touch lazy relations during serialization.

## 3. Detection rules

| Pattern | What to establish before reporting |
|---|---|
| Query inside `for`/`for…of`/`while`/`forEach`/`map`/`reduce`/`flatMap` | It runs once per element; N is data-driven (not a fixed 3-item config list) |
| `Promise.all(items.map(async i => repo.findOne(...)))` | Still N queries (parallel, not batched) — and N pool connections contending |
| Nested loops with a query inside | Cost is N×M; state both |
| Lazy relations (`Promise<T>` property, `lazy: true`) | Accessed inside a loop or during serialization of a list |
| Repeated identical query | Same query with the same params executed more than once per request (e.g. `getTenantConfig()` in several services) |
| Per-ID fetching | `findOne({ where: { id } })` per item where `In(ids)` / one JOIN would do |
| Excess eager loading | `relations: [...]` / `eager: true` loading data the response never uses |
| Sequential independent queries | Two+ awaited queries with no data dependency between them — latency is the sum (see `nodejs-performance.md` before recommending parallelism) |
| Write N+1 | `save()` per item in a loop instead of `insert`/`save([...])` chunked; also `save()` issues a SELECT first |

## 4. Establish execution conditions

For each candidate answer:
1. **What is N?** Page size, user's enrolments, tenant's courses… bounded or unbounded?
2. **How hot is the path?** Listing endpoint on a dashboard vs. nightly admin job.
3. **Is there short-circuiting?** Cache hit before the query, early `continue`/`break`, guard
   clause that makes the query rare.
4. **Is it already batched below?** DataLoader, a custom cache map, `In()` inside the helper.

Downgrade or drop when N is small and fixed, the path is cold, or batching already exists.

## 5. Recommendations (pick the one that fits, explain why)

- `In(ids)` batch fetch + `Map` lookup in memory.
- A single JOIN / `leftJoinAndSelect` when the relation is 1:1 or small 1:N.
- `relationLoadStrategy: 'query'` when JOINs would explode rows (many 1:N relations).
- Aggregate in SQL (`GROUP BY`, `count(*) FILTER (WHERE …)`) instead of counting per item.
- Request-scoped memoisation / DataLoader for repeated identical lookups.
- For writes: `insert([...])` / `save(array, { chunk: 500 })`, or `INSERT … ON CONFLICT`.

## 6. Finding wording

```
Finding F-0X: N+1 query — per-course progress lookup
Location: src/course/course.service.ts:125 (getUserCourses)
Path: GET /courses/me → CourseController.mine → CourseService.getUserCourses → progressRepo.findOne
Evidence: progressRepo.findOne() is awaited inside `for (const c of courses)`; courses is the
          user's full enrolment list (no pagination, course.service.ts:118).
Impact: 1 + N queries per request, N = enrolments per user (unbounded).
Recommendation: fetch all progress rows with `In(courseIds)` once, map by courseId.
Validation: count queries for one request before/after (TypeORM logging or pg_stat_statements calls delta).
Priority: P0 · Confidence: High (static, execution path proven) · Effort: S
```

Static analysis yields at most **High**. Only measured query counts make it **Confirmed**.
