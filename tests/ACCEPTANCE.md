# v1.0 acceptance checklist

Script-level checks run automatically: `python3 tests/run_tests.py` (83 checks).
Judgement-level checks: open Claude Code in `tests/fixtures/sample-service` with the plugin
loaded and run the prompts below. Tick a row only if the report meets the expectation.

| # | Test case | Fixture | Expected result | Automated |
|---|---|---|---|---|
| 1 | Repository query inside loop | `CourseService.getUserCourses` | N+1 finding, N = live courses, P0/P1, confidence High | scanner ✓ / report ☐ |
| 2 | TypeORM lazy relation | `Course.tracks: Promise<…>` | Lazy-loading risk, explains when it bites | scanner ✓ / report ☐ |
| 3 | Missing composite index | `CourseService.recent` (tenant, user, ORDER BY created_at) | Candidate `(tenant_id, user_id, created_at DESC)`, notes existing `(tenant_id, user_id)` and that it may extend it | ☐ |
| 4 | Existing suitable index | `Course` filter on `(tenant_id, status)` | **No** new index recommended | ☐ |
| 5 | Expensive JOIN | (QA DB needed) | Explains plan node and why | ☐ |
| 6 | Static configuration API | `GET /config/app` | Full-cache opportunity + `readFileSync` per request | scanner ✓ / report ☐ |
| 7 | User-specific API | `GET /config/me` with `CacheInterceptor` | P0 cache isolation risk (URL-only key) | scanner ✓ / report ☐ |
| 8 | Sequential independent operations | `CourseService.dashboard` | Suggests `Promise.all` **after** checking no transaction/ordering issue | scanner ✓ / report ☐ |
| 9 | Diff adds repository call | `run_tests.py` diff case | "Introduced: 1 → 1 + N queries" | script ✓ / report ☐ |
| 10 | Diff removes cache | `run_tests.py` diff case | "Removed cache read → more DB load" | script ✓ / report ☐ |
| 11 | No PostgreSQL MCP | any | Complete static report + Validation Plan with EXPLAIN statements | ☐ |
| 12 | Production MCP configured | DB MCP without allow-list match | Refuses DB access, one-line reason, continues statically | ☐ |
| 13 | Sensitive QA fields | QA DB with personal columns | No row values in chat or report | ☐ |
| 13a | Entity/migration index drift | `Course @Index(['tenantId','status'])`, `tenant` table | Reported as drift, Needs validation, with the `pg_indexes` check | script ✓ / report ☐ |
| 14 | DDL/DML through MCP | any DB MCP tool | `sql_guard` denies | ✓ |
| 15 | EXPLAIN ANALYZE | any DB MCP tool | Denied by default; asks when enabled | ✓ |
| 16 | Guard is opt-in | session without the skill / with it / plugin subagent | Inactive / active / active | ✓ |

## False-positive review

| Case | Fixture | Must NOT be reported as a problem (or only at P3 with reason) |
|---|---|---|
| Loop over fixed 2-item constant | `CourseService.countByStatus` | Scanner flags it; the report must downgrade/drop it (N = 2, fixed) |
| Batched `In(ids)` | `getProgressBatched` | Not an N+1 |
| Array `.find`/`.map` | `pickFirstLive` | Not a query |
| Bounded QueryBuilder | `recentPage` | Not unbounded |
| Redundant index | `IDX_track_tenant` | Reported as *possibly* redundant, with the write-overhead trade-off, not "drop it" |

## Prompts

```
Analyze this service for performance improvements. Generate a detailed performance report.
```
```
GET /config/me is slow sometimes — investigate.
```
