# PostgreSQL query analysis

## Getting the SQL

1. Raw SQL: read it from `query()` calls and `.sql` files.
2. TypeORM: reconstruct from `find` options / QueryBuilder chains. When uncertain, say so and
   tell the developer how to capture the exact SQL: `qb.getQueryAndParameters()`, or TypeORM
   `logging: ['query']` in a local run.
3. Always note parameters, `ORDER BY`, `LIMIT/OFFSET`, and which filters come from the tenant/user.

## Analysis levels

| Level | Analysis | Database access | Max confidence |
|---|---|---|---|
| 1 | Static SQL inspection | none | Potential / High |
| 2 | `EXPLAIN (FORMAT JSON)` — estimated plan | QA via MCP, verified environment | High |
| 3 | `EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)` — **executes the query** | QA, explicit per-query approval, guard enabled | Confirmed (for that data set) |
| 4 | Runtime statistics (`pg_stat_statements`, slow logs, Performance Insights) | supplied reports or restricted QA view | Confirmed |

Never jump levels without the safety checks in `database-safety.md`.

## Static checks (level 1)

- Missing `LIMIT` / pagination on growing tables; large `OFFSET`.
- `SELECT *` / wide rows (JSONB, text) when few columns are used.
- Functions on indexed columns in `WHERE` (`LOWER(email)`, `DATE(created_at)`, `col::text`),
  leading-wildcard `LIKE '%x'`, implicit casts between param and column types.
- `OR` across different columns (often defeats index use) — consider `UNION ALL` or separate indexes.
- `NOT IN (subquery)` (null semantics + poor plans) → `NOT EXISTS`.
- Correlated subqueries in the select list executed per row → JOIN/LATERAL/aggregate once.
- `DISTINCT` used to hide join duplication → fix the join or use `EXISTS`.
- `COUNT(*)` over large filtered sets on every request.
- `ORDER BY` on a non-indexed expression with a `LIMIT` (top-N sort over the whole set).
- Join conditions missing a tenant key (also a correctness/security bug — report it).
- Aggregations over unbounded ranges (no date filter) on hot endpoints.

## Reading a plan (levels 2–3) — explain *why*, don't just say "Seq Scan"

| Plan signal | Interpretation |
|---|---|
| `Seq Scan` on a small table, or returning a large fraction of rows | Usually **correct** — not a finding |
| `Seq Scan` with a selective `Filter` and `Rows Removed by Filter` ≫ rows returned on a large table | Missing/unused index — candidate |
| Estimated rows vs actual rows off by 10× or more | Stale stats or correlated columns → bad join choice; suggest `ANALYZE` (by DBA) or extended statistics |
| `Nested Loop` with a large outer side and inner `Seq Scan` | Missing index on the inner join key |
| `Hash Join` / `Sort` with `Disk:` / external merge | `work_mem` too small for this query, or too many rows reaching the node |
| `Sort` above a `Limit` | An index matching `ORDER BY` could return rows pre-sorted (top-N) |
| `Bitmap Heap Scan` with many `Recheck` / lossy blocks | Low selectivity or `work_mem` pressure |
| `Index Scan` with high `Heap Fetches` where an index-only scan was possible | Visibility map stale (vacuum) or index missing `INCLUDE` columns |
| `BUFFERS: shared read` ≫ `shared hit` | Cold cache / I/O-bound; note the run conditions |
| `SubPlan` executed `loops=N` | Correlated subquery running per row |
| `Planning Time` ≫ `Execution Time` | Very complex query / many partitions / huge IN-lists |

Always state: total cost or time, the dominant node, why it dominates, and what change would
alter it. Record the data size the plan was taken on — a QA plan on 1 000 rows does not predict
a production plan on 10 M rows. Say so in the finding's Limitations.

## Templates for the Validation Plan (for the developer to run)

```sql
-- Estimated plan only, does not execute
EXPLAIN (FORMAT JSON) <query with representative literal parameters>;

-- Executes the query. Run only on QA, with a statement_timeout, in a read-only transaction:
BEGIN READ ONLY;
SET LOCAL statement_timeout = '5s';
EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) <query>;
ROLLBACK;
```
