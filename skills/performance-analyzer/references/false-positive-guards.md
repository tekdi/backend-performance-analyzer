# False-positive guards

Read before reporting. A report that flags every loop teaches the team to ignore it.

| Candidate | It is NOT a finding (or is downgraded) when… |
|---|---|
| Query inside a loop | N is small and fixed (enum values, a 3-item config), the loop runs in a cold path (startup, migration, nightly job on few rows), a cache short-circuits it, or the call is already batched (DataLoader, `In()`) |
| Call in a loop to a stub / empty method | Always dropped from findings: the callee does nothing here. Note it under Limitations ("recheck once implemented") |
| `await` in a loop | Steps depend on each other, order matters, it runs inside a single transaction, or it deliberately throttles an external API |
| `Promise.all` | The array is bounded and small; flag only data-driven unbounded arrays |
| `Seq Scan` | Table is small, or the query returns a large fraction of the table; a seq scan is then the right plan |
| Missing index | An existing index already has the needed leading columns; the column is low-selectivity; the table is tiny; the query is rare and write volume is high |
| Unused index | Stats come from QA, were reset recently, or the index enforces uniqueness / a constraint |
| `SELECT *` | The table is narrow and every column is used |
| No pagination | The result set is structurally bounded (e.g. a user's 5 roles) |
| No caching | The endpoint is cheap, rarely called, or must be strongly consistent |
| `JSON.stringify` / transforms | Payloads are small |
| `findAndCount` | The table/filtered set is small |
| Sync file I/O | Runs only at bootstrap |
| Eager relation | The relation is tiny and always needed by every reader |
| Request-scoped provider | It's genuinely needed and the chain is shallow — still mention the cost, at P3 |

## Rules

1. Each finding names the **execution condition** that makes it real (N, path, frequency).
2. If you couldn't establish the condition, the finding is **Potential** or **Needs validation**
   — not High, not Confirmed.
3. Never report the same root cause twice under different headings.
4. Prefer five well-evidenced findings over thirty speculative ones; put speculative items in a
   short "Lower-confidence observations" list.
5. "Confirmed" requires measurement: query logs, plans with ANALYZE, APM, benchmarks.
