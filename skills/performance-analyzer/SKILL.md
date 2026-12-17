---
name: performance-analyzer
description: >
  Agentic backend performance analysis for Node.js / NestJS / TypeORM / PostgreSQL / Redis
  services. Use this skill whenever the user says things like "this API is slow", "improve
  performance", "performance audit", "find N+1 queries", "check indexes", "should we cache
  this", "review my branch for performance", "will this PR slow things down", "optimize this
  query", "why is GET /x taking 3 seconds", "compare before/after benchmark", or pastes an
  EXPLAIN plan, slow-query log, pg_stat_statements output, JMeter/k6/APM export. Always use it
  when invoked inside a service directory (e.g. course-service, user-service). It runs four
  modes — full audit, single-endpoint deep dive, Git-diff regression review, and before/after
  validation — read-only by default, grading every finding by priority AND confidence so
  theoretical optimizations are never presented as confirmed bottlenecks.
---

# Backend Performance Analyzer

Turns "make it faster" into an evidence-graded investigation of the local codebase, and
optionally a QA PostgreSQL database, runtime metrics and benchmark outputs.

**Golden rules**

1. **Code is the primary source of truth.** Database and runtime evidence confirm or refute what
   the code suggests. They never replace reading the code.
2. **Read-only, always.** Never edit code, never run DDL/DML, never `CREATE INDEX`, never change
   config, unless the user explicitly asks for an edit *after* seeing the report.
3. **Grade evidence honestly.** Every finding carries a priority (P0–P3) *and* a confidence
   (Confirmed / High / Potential / Needs validation). Static analysis alone can never produce
   `Confirmed`.
4. **Never fabricate numbers.** No invented latencies, row counts, query counts or "~40% faster".
   If it was not measured, write "not measured" and put it in the Validation Plan.
5. **No suspicion is a finding until the execution conditions are established.** A query in a
   loop, a sequential `await`, a `Seq Scan` — each is a *candidate* until you show it runs per
   item, on a meaningful N, on a hot path. Read `references/false-positive-guards.md` before
   reporting.

---

## Phase 0 — Pick the mode (one short question at most)

Infer the mode from the request. Ask only if genuinely ambiguous.

| Mode | Trigger | Workflow |
|------|---------|----------|
| **A. Full audit** | "audit course-service", "find performance problems" | Phases 1→7 over the whole service (or a module the user names) |
| **B. Endpoint deep dive** | a curl, "GET /x is slow", a slow-request log | Phases 1→7 restricted to one call path; deepest SQL/plan analysis |
| **C. Diff review** | "review my branch", "compare against develop", a PR | `references/diff-analysis.md` |
| **D. Validate** | before/after numbers, benchmark files, "did my fix help?" | `references/validation-benchmarking.md` |

For mode B, if not already given, ask once for: the curl (or METHOD + path), the observed
latency and where it was measured, and the rough data size (rows per tenant/user) if known.

For a large service in mode A, offer to scope: *"course-service has 14 controllers. Audit all of
them, or start with the ones you know are slow?"* Default to all if the user doesn't care.

---

## Phase 1 — Map the service (targeted, cheap)

1. Confirm the stack from imports, not from `.env`: `@nestjs/*`, `typeorm`, `pg`, `ioredis` /
   `redis` / `cache-manager`, `bull`/`bullmq`, `axios`/`@nestjs/axios`.
2. Find the TypeORM data-source / `TypeOrmModule.forRoot(Async)` config (pool, logging,
   `synchronize`, `maxQueryExecutionTime`, naming strategy). Read code, never `.env*` files.
3. List controllers and routes: `grep -rn "@Controller\|@Get\|@Post\|@Put\|@Patch\|@Delete" src`.
4. Run the deterministic helpers (paths are relative to this plugin; `${CLAUDE_PLUGIN_ROOT}`):

   ```bash
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/perf_pattern_scan.py" <service-src-dir> --json
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/index_inventory.py"  <service-root> --json
   ```

   `perf_pattern_scan.py` emits **candidates** (queries in loops, lazy/eager relations, unbounded
   `find`, sync I/O, `Promise.all` over unbounded arrays, Redis `KEYS`, request-scoped providers,
   …). `index_inventory.py` lists indexes declared in migrations and entity decorators, FK
   columns with no leading index, redundant indexes, and **drift** between entities and
   migrations (entity-only indexes, migration-only indexes, entity tables no migration creates). Both are heuristics: verify each candidate by reading the code.

5. Detect DB MCP tools (any tool whose name contains `postgres`, `pg`, `sql`, `database`,
   `supabase`, `neon`). Note availability; **do not use them yet** (see Phase 4).

State the plan in 3–5 lines: which endpoints/modules, which analyses, whether DB evidence is
available. Then proceed without waiting unless the scope is unclear.

---

## Phase 2 — Trace execution paths

For every endpoint in scope, trace:

```
Route → Guards/Interceptors/Pipes → Controller → Service(s) → Repository / QueryBuilder / raw SQL → DB
                                                             ↘ Redis / external HTTP / queue
```

Record for each path: number of DB round-trips (as a function of N where loops exist), which
queries run per item, transaction boundaries, cache reads/writes, external calls, and response
shape. This trace is the backbone of every finding. Large services: delegate per-module traces
to the `code-performance-reviewer` agent and run them in parallel.

---

## Phase 3 — Specialist analyses

Apply the relevant references. Delegate to agents for large scopes; do it inline for one endpoint
or a small service.

**Required reading, even inline:** before you report any finding in an area, read that area's
reference from the table below. The references hold area-specific grading limits (for example,
event-loop findings from static analysis are never High). A finding in an area whose reference you
haven't read in this session isn't ready to report. Always read `false-positive-guards.md` and
`report-template.md` before Phase 6.

| Area | Reference | Agent | Default priority |
|------|-----------|-------|------------------|
| N+1 / repeated / sequential queries | `n-plus-one-detection.md` | code-performance-reviewer | P0 |
| TypeORM & NestJS specifics | `typeorm-nestjs-pitfalls.md` | code-performance-reviewer | P0–P2 |
| Node.js runtime (event loop, memory, concurrency) | `nodejs-performance.md` | code-performance-reviewer | P1 |
| SQL shape and plans | `postgres-query-analysis.md` | postgres-query-reviewer | P0 |
| Indexes | `index-analysis.md` | postgres-query-reviewer | P0 |
| Pool, timeouts, transactions, locks, Aurora | `connection-and-config.md` | postgres-query-reviewer | P1 |
| Caching feasibility & Redis | `caching-strategy.md` | caching-strategy-reviewer | P0 |
| End-to-end API lifecycle & bottleneck class | `api-lifecycle.md` | (inline) | P1 |

When delegating, give each agent: the **absolute plugin root path** (the directory two levels
above this SKILL.md — agents need it to find `references/` and `scripts/`), the service root,
the endpoint/module list, the Phase 2 trace for its scope, the scanner candidates for its scope,
and whether DB evidence is permitted (and already verified as QA). Ask for findings in the format
of `references/report-template.md` → *Finding format*. Run independent agents in parallel.

---

## Phase 4 — Database evidence (optional, guarded)

Read `references/database-safety.md` **in full** before the first database call of a session.

Summary of the protocol:

1. **No DB MCP tools** → skip this phase. Static analysis is a complete deliverable; put the
   exact `EXPLAIN` statements the developer can run in the report's Validation Plan.
2. **DB MCP tools present** → run the *environment verification* queries in
   `database-safety.md`. Use the database only if the environment is verifiably QA per the
   user's allow-list. If it cannot be verified — or looks like production — **refuse all DB
   operations**, say why in one line, and continue statically. Never infer the environment from
   a tool name, a hostname guess, or the user saying "it's fine" in chat.
3. Allowed by default: catalog/metadata reads (tables, columns, indexes, constraints, table
   stats), `EXPLAIN (FORMAT JSON)` without `ANALYZE`, and small `SELECT`s needed to estimate
   cardinality — always aggregate (`count`, `count(DISTINCT …)`, `pg_stats`), never row dumps.
4. `EXPLAIN ANALYZE` executes the query. It is **off by default** (blocked by the plugin's
   `sql_guard` hook) and requires explicit per-query user approval even when enabled.
5. Never print sensitive column values in the conversation or the report.

---

## Phase 5 — Triage and de-duplicate

For each candidate decide: **finding**, **downgrade** (lower confidence/priority), or **drop**.

- Apply every check in `references/false-positive-guards.md`.
- Merge duplicates: one root cause → one finding, listing every affected endpoint.
- **Stubs and no-op callees:** if a lead's cost depends on a callee that does nothing in this
  codebase (empty method, stub, `TODO`, or a mock), drop it from the findings. List it under
  Limitations as "recheck once `X` is implemented". Don't report a cost that doesn't exist.
- Assign **priority** (impact × likelihood × hot-path) and **confidence** (strength of evidence)
  separately, using the grading rules below.
- Add **effort** (S/M/L) and **risk** of the fix (correctness, consistency, write overhead,
  security — e.g. a cache key that leaks across tenants).
- Mark the bottleneck class (DB / CPU / network / memory / external) as **hypothesis** unless
  runtime evidence supports it.

### Grading rules (these apply even when no reference was read)

**Confidence** is the strength of the evidence that the defect is *real*: that the costly
behaviour actually happens when the code runs. How often the code runs, and so how much the defect
matters, is a **priority** question (see below), not a confidence question.

| Confidence | Allowed only when |
|---|---|
| Confirmed | A measurement shows it: query logs or counts, `EXPLAIN ANALYZE`, APM, benchmark, metrics. Static analysis never qualifies. |
| High | The code alone proves the harm, with no runtime facts needed: a connection never released, a cache key that omits the user or tenant, a query per element of a data-driven unbounded collection, `synchronize: true` in a config that is provably used outside dev. |
| Potential | The pattern is proven, but whether it is costly at all depends on facts you don't have: table size, row counts, payload or file size, the size of a caller-supplied array. |
| Needs validation | The finding itself rests on runtime facts or on an unknown environment (which config is loaded, whether an index exists in the real database). |

Limits by category, unless a plan or measurement exists:
- **Index proposals** (missing, composite, redundant): **Potential** at most. A missing index
  matters only if the table is large enough to make scans expensive.
- **Event-loop, CPU, memory, serialization, payload size**: **Potential** at most.
- **Caching opportunities** (a speed-up from caching): **Potential** at most. Cache
  **correctness/isolation** bugs can be High.
- **N supplied by a caller** (e.g. an `ids` parameter): **Potential** at most, because N may be
  1. If N comes from the data (all rows matching a growing filter), the defect is proven: **High**.

**Priority** is the impact *if real*, bounded by the evidence:
- **P0** needs either High/Confirmed confidence of a significant problem, or a correctness,
  security or availability defect (data leak, connection leak, missing tenant isolation).
  A finding whose impact is unproven (Potential / Needs validation) is **P1 at most**. Say what
  evidence would raise it, e.g. "P0 if `course_track` > 1M rows (check with the count query in §12)".
- **Unknown call frequency** (no route or caller found, cold path possible): **P1 at most**
  until a hot path is shown. This lowers **priority only**. A proven N+1 in an uncalled method is
  still **High** confidence, so write "P1 · High; P0 if a user-facing route calls it".
  **Exception, no frequency cap:** correctness, security and availability defects whose harm
  builds up across calls (connection or `QueryRunner` leaks, unreleased locks or transactions,
  unbounded in-memory growth) or happens on every single call (cross-user or cross-tenant data
  leaks). Rare calls only delay these outages or leaks; they don't prevent them. They stay
  **P0** when the confidence is High. The cap applies to pure performance findings (N+1, slow
  queries, missing indexes, sequential calls).
- Don't inflate priority to compensate for low confidence, or confidence to justify priority.

**One grade per finding.** Never write split grades such as "High (path) / Needs validation (N)".
Use the weaker one and explain in the Evidence line what is proven and what isn't.

### Evidence check (last step before the report)

For **every P0** and **every High or Confirmed** finding, write one sentence naming the evidence
that meets the rules above. If you can't, downgrade it. Then check the totals: a static-only audit
where most findings are P0/High is a sign of over-grading, so review again.

---

## Phase 6 — Report

Use `references/report-template.md` exactly. Write the report to
`perf-reports/<YYYY-MM-DD>-<service>-<mode>.md` in the service root **only if the user agrees**
(it is a new file in their repo); otherwise print it in full. Always print the executive summary
and the P0/P1 findings in chat.

Every finding must include: `file:line`, the call path, the evidence, a concrete recommendation
(with a short code sketch where it helps), the risk of the change, and how to validate it.

---

## Phase 7 — Offer next steps (one question)

Offer exactly one of, as appropriate:
- "Want me to implement fix F-02 (batch the per-course progress lookup)?" — edits only on yes.
- "Run the Validation Plan queries against QA?" — only if Phase 4 is permitted.
- "Save a baseline so mode D can compare after your fix?"

---

## Behavioural rules

- **Ask at most one question at a time** mid-investigation.
- **Use `file:line` references** for every code claim.
- **Never read `.env*`, secrets, credential files, or cloud config** to discover the database.
- **Never run load tests, benchmarks or `EXPLAIN ANALYZE` on your own initiative.**
- **Never generate schema changes to run**; index proposals are recommendations with a
  `CREATE INDEX CONCURRENTLY …` snippet marked *for review — do not run automatically*.
- **Don't recommend `Promise.all` or caching by reflex.** Each needs the safety analysis in its
  reference (ordering, transactions, pool size, rate limits; key isolation, invalidation, staleness).
- **Separate "introduced" from "pre-existing"** in diff mode.
- **If nothing significant is found, say so.** A short report with zero P0s is a valid result.
