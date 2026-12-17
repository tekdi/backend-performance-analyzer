# Backend Performance Analyzer — Claude Code plugin (v1.0)

Agentic backend performance engineering for **Node.js · NestJS · TypeORM · PostgreSQL · Redis**.
It is a companion to `backend-bug-solver`: the same "code first, database confirms" approach,
applied to performance.

## What it does

| Mode | Ask it | Output |
|---|---|---|
| **A. Full audit** | "Analyze course-service for performance improvements" | Full report: N+1, SQL, indexes, caching, Node.js, API, connections |
| **B. Endpoint deep dive** | "GET /courses/me takes 3 s" + curl | Report focused on one call path |
| **C. Diff review** | "Review this branch against develop for performance regressions" | PR-ready review: Introduced / Worsened / Pre-existing, with a verdict |
| **D. Validate** | "Here are before/after k6 results. Did the fix help?" | Comparison table with a source for every number |

Principles:
- **Read-only by default.** It never edits code or schema, and never runs `CREATE INDEX`.
- **Evidence-graded.** Every finding has a priority (P0–P3) *and* a confidence (Confirmed /
  High / Potential / Needs validation). Static analysis can't produce "Confirmed".
- **No fabricated numbers.**
- **Works without a database.** QA PostgreSQL through MCP is optional and guarded.

## Layout

```
backend-performance-analyzer/
├── .claude-plugin/plugin.json
├── skills/performance-analyzer/
│   ├── SKILL.md                      # orchestrator: modes, phases, rules
│   └── references/                   # methodology, loaded on demand
│       ├── n-plus-one-detection.md   ├── caching-strategy.md
│       ├── typeorm-nestjs-pitfalls.md├── api-lifecycle.md
│       ├── nodejs-performance.md     ├── diff-analysis.md
│       ├── postgres-query-analysis.md├── validation-benchmarking.md
│       ├── index-analysis.md         ├── database-safety.md
│       ├── connection-and-config.md  ├── false-positive-guards.md
│       └── report-template.md
├── agents/                           # read-only specialists, run in parallel for big audits
│   ├── code-performance-reviewer.md  ├── caching-strategy-reviewer.md
│   ├── postgres-query-reviewer.md    └── diff-performance-reviewer.md
├── scripts/                          # deterministic, stdlib-only Python 3.9+
│   ├── perf_pattern_scan.py          # candidate N+1 / TypeORM / Node / Redis patterns
│   ├── index_inventory.py            # declared indexes, unindexed FKs, entity/migration drift
│   ├── diff_scope.py                 # changed methods, perf signals, callers (read-only git)
│   ├── sql_guard.py                  # PreToolUse hook: read-only SQL on DB MCP tools (opt-in)
│   └── tsparse.py                    # shared helpers
├── hooks/hooks.json                  # registers sql_guard
├── docs/qa-database-access.md        # Phase 2 setup: QA role, gateway, allow-list
└── tests/                            # fixture service + run_tests.py + ACCEPTANCE.md
```

## Install / try it

```bash
# local development
claude --plugin-dir "/path/to/backend-performance-analyzer"

# then, inside a service directory
> Analyze this service for performance improvements
> Review my branch against develop for performance regressions
```

You can run the scripts on their own as well:

```bash
python3 scripts/perf_pattern_scan.py path/to/service/src
python3 scripts/index_inventory.py  path/to/service
python3 scripts/diff_scope.py --repo path/to/service --base develop
python3 tests/run_tests.py
```

## The SQL guard hook

`sql_guard.py` is **opt-in per session**. Installing the plugin org-wide does not restrict anyone's
other database work. The guard only acts in sessions where the `performance-analyzer` skill has
been invoked (it checks the session transcript), and in this plugin's own subagents. There it
checks every call to an MCP tool whose name looks like a database tool (`postgres`, `sql`, `db`, …).

| `PERF_ANALYZER_GUARD` | Behaviour |
|---|---|
| `auto` (default) | Active only in performance-analyzer sessions and in this plugin's subagents |
| `on` | Active in every session, e.g. on a machine that should only ever read QA |
| `off` | Never active |

When active, it allows `SELECT`, `WITH`, `EXPLAIN` (without ANALYZE), `SHOW`, read-only transactions
and `SET LOCAL statement_timeout`. It denies DDL, DML, `FOR UPDATE`, `SELECT … INTO`, unsafe
functions, and `EXPLAIN ANALYZE` unless `PERF_ANALYZER_EXPLAIN_ANALYZE=ask`.
Other env: `PERF_ANALYZER_DB_TOOL_REGEX` (which tool names count as database tools).
Note: a database call made *before* the skill is invoked in a session isn't guarded.
It is a safety net. The security boundary is described in `docs/qa-database-access.md`.

## Roadmap

| Phase | Scope | Status |
|---|---|---|
| 1 | Core plugin, static analysis (N+1, TypeORM, Node.js, caching, API, diff), reports, scripts, guard | **This release** |
| 2 | QA PostgreSQL MCP: role, gateway, allow-list, schema/index inspection, `EXPLAIN` | Docs + guard ready; infra pending |
| 3 | Runtime evidence: `pg_stat_statements`, slow logs, Redis metrics, pool metrics, benchmark comparison | Mode D handles supplied files |
| 4 | Team adoption: PR review integration (GitHub Action / `/code-review`-style comments), shared marketplace, regression baselines | Planned |

## Additions beyond the original spec

- **Mode B (endpoint deep dive)**, mirroring how the bug-solver starts from a curl.
- **TypeORM/NestJS pitfalls reference**: `skip/take` + joins, cartesian `relations`, `save()`
  select-before-update, `findAndCount`, request-scoped providers, URL-keyed `CacheInterceptor`,
  class-transformer cost, `synchronize`/`logging` in non-dev configs, `QueryRunner` leaks.
- **Enforcement in a hook** (`sql_guard`), so database safety doesn't depend on instructions alone.
- **Environment verification protocol** with a lead-maintained QA allow-list.
- **False-positive guards** as their own reference, plus a fixture test suite.
- **Effort and risk-of-change** on each finding; bottleneck class marked as a hypothesis.
- **Aurora / PgBouncer interpretation** from supplied, sanitised exports only.
- **Saved baselines** (`perf-reports/baselines/`) for before/after comparison.
