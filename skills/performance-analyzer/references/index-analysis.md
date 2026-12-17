# Index analysis

Compare three things and say which ones you actually had:

1. **Query patterns** — from the code (filters, joins, sort, limit, frequency).
2. **Index definitions** — declared (`index_inventory.py` over migrations/entities) and, if
   permitted, actual (QA catalog). Declared ≠ actual: migrations get edited, indexes get added
   by hand. Note which one you used.
3. **Plans** — `EXPLAIN` on QA, or a plan the user supplied.

## Checks

| Check | Rule |
|---|---|
| Missing index | Selective, frequent filter/join column with no index whose **leading** column matches |
| Composite index | Equality columns first (most-used / tenant key usually first), then range column, then `ORDER BY` columns in the same direction; `(tenant_id, user_id, created_at DESC)` serves `WHERE tenant_id=? AND user_id=? ORDER BY created_at DESC LIMIT n` |
| Column order | An index on `(a, b)` does not serve a filter on `b` alone |
| Existing suitable index | If an existing index already has the needed columns as a prefix, **do not recommend a new one** — explain why the planner may not use it instead |
| Duplicate / redundant | Identical definitions, or `(a)` when `(a, b)` exists (unless `(a)` is unique or much smaller and hot) |
| Unused | Only from `pg_stat_user_indexes.idx_scan` on a database with representative traffic **and** a known stats-reset date; QA usage stats are rarely representative — say so |
| Partial index | Filters that always include a constant predicate (`deleted_at IS NULL`, `status = 'active'`) |
| Foreign keys | PostgreSQL does **not** index FK columns automatically; unindexed FKs hurt joins and `ON DELETE` checks on the parent |
| Selectivity | Low-cardinality columns (booleans, small enums) alone rarely deserve an index; combine or use partial |
| Index-only scan | Add `INCLUDE (…)` columns when a hot query reads only a few extra columns |
| Expression index | `LOWER(email)`, `(data->>'key')` filters |
| Text search | `ILIKE '%x%'` → `pg_trgm` GIN; full-text → `tsvector` GIN |
| Entity/migration drift | From `index_inventory.py` → `drift`. **Entity-only** index: missing in every environment built from migrations (`synchronize: false`), so plans differ between environments; fix with a migration or remove the decorator. **Migration-only** index: fine with migrations, but `synchronize: true` may drop it; declare it with `@Index`. **Table missing from migrations**: the entity's table may not exist where only migrations run. Grade **Needs validation** until the real catalog (`pg_indexes`) is checked |
| Write overhead | Every index slows INSERT/UPDATE and adds storage/vacuum work; count existing indexes on write-heavy tables before adding more |

## Finding format (index)

```
Finding F-0X: Composite index opportunity — course_track
Queries: CourseTrackService.findRecent (course-track.service.ts:88) — GET /tracks/recent
  WHERE tenant_id = ? AND user_id = ? ORDER BY created_at DESC LIMIT 20
Existing indexes: <from QA catalog | from migrations: list> (state the source)
Recommendation (for review — do not run automatically):
  CREATE INDEX CONCURRENTLY idx_course_track_tenant_user_created
    ON course_track (tenant_id, user_id, created_at DESC);
Evidence: <plan node / static reasoning>
Risk: extra storage and write overhead on a <write-heavy?> table; build with CONCURRENTLY.
Status: Requires validation — compare EXPLAIN before/after on QA with representative data.
Priority: P1 · Confidence: Potential (no plan) | High (plan shows Seq Scan + Sort)
```

**Never** execute `CREATE INDEX`, `DROP INDEX`, `REINDEX`, `ANALYZE` or `VACUUM`. Recommend
that the developer adds a TypeORM migration and that it be reviewed.
