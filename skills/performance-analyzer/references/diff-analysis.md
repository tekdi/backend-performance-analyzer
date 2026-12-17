# Mode C — Git diff performance review

Read-only. Never modify code, never commit, never push, never comment on a PR unless asked.

## Workflow

1. **Branches.** Current branch: `git rev-parse --abbrev-ref HEAD`. Base: what the user named;
   otherwise the first of `develop`, `main`, `master` that exists (`git rev-parse --verify`),
   and say which you picked. Use the merge-base so unrelated base-branch changes are excluded.
   Include uncommitted changes only if the user asks (`--include-worktree`).
2. **Scope the diff deterministically:**

   ```bash
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/diff_scope.py" --base <base> [--repo <service-root>] --json
   ```

   It returns changed files, changed line ranges, the enclosing functions/methods of those
   lines, query-related lines added/removed, and the call sites of changed methods across `src/`.
3. **Read surrounding code, not just hunks.** For each changed method, read the whole method,
   its callers (from `callers` in the script output — a changed repository method may be called
   by many services), and any loop that now encloses it.
4. **Analyse new and modified queries** with the SQL, index, N+1 and caching references. For
   new `WHERE`/`ORDER BY` columns, check `index_inventory.py` output for a supporting index.
5. **Compare before vs after.** `git show <merge-base>:<path>` for the old version. Express the
   change as a delta: "queries per request 1 → 1 + N", "adds 2 sequential HTTP calls",
   "removes `take`", "cache eviction removed on update path".
6. **Classify every finding** as:
   - **Introduced** — did not exist before this diff.
   - **Worsened** — existed, materially worse now (state how).
   - **Pre-existing** — touched or adjacent, not changed in cost. Listed separately, briefly.
   Do not mix pre-existing issues into the regression verdict.
7. **Report** with the diff section of `report-template.md` — PR-ready, ordered by severity, with
   an overall verdict: *No performance concerns* / *Concerns — review recommended* /
   *Likely regression — address before merge*.

## Change → implication table

| Change | Possible implication | What to verify |
|---|---|---|
| New repository / query call | +1 query per call | Is it in a loop or a hot path? |
| New loop around existing calls | N+1 | What is N? |
| Added JOIN / relation | Query complexity, row explosion | Cardinality of the relation, indexes on join keys |
| New `WHERE` clause / filter | Index effectiveness | Leading index column exists? |
| New `ORDER BY` | Sort cost | Index matches sort + filter? |
| Removed `take`/`limit`/pagination | Unbounded result | Table growth |
| Removed or bypassed cache / eviction | Higher DB load / stale data | All write paths still evict? |
| New cache | Isolation, invalidation, staleness | See `caching-strategy.md` |
| New external HTTP call | Network latency, failure modes | Timeout, sequential?, in transaction? |
| New aggregation / `COUNT` / `GROUP BY` | Expensive on large sets | Filtered by indexed columns? |
| `eager: true` / new `relations` | More data per read | Used by every caller? |
| New `@Index` / migration | Write overhead, lock during build | `CONCURRENTLY`? large table? |
| Transaction scope widened | Longer connection/lock hold | What's inside it now? |
| `Scope.REQUEST` introduced | Per-request instantiation of a dependency chain | Which providers inherit it? |
| Sync API added (`*Sync`, big JSON) | Event-loop blocking | On request path? |
| Pool / timeout config changed | Saturation / runaway queries | Replica count × pool |

## Output sketch

```
## Performance review — feature/course-progress vs develop (merge-base a1b2c3d)
Verdict: Concerns — review recommended
Changed: 7 files, 12 methods; 3 query changes

### Introduced
F-01 [P0 · High] N+1 — progress lookup per course in CourseService.getUserCourses (course.service.ts:125)
     Before: 1 query (JOIN). After: 1 + N queries (findOne inside loop). N = user's enrolments.
### Worsened
...
### Pre-existing (not caused by this diff)
- ...
### No concern
- New `@Index(['tenantId','userId'])` on CourseTrack — matches the new filter.
```
