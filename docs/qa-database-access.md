# QA PostgreSQL access for the performance analyzer (Phase 2)

The plugin is fully useful **without** a database. This document is for the team lead / DBA who
sets up optional, read-only QA evidence.

## Layers of protection

| Layer | Enforced by | Stops |
|---|---|---|
| 1. Network/gateway | Gateway or MCP server with a **hard-coded QA endpoint**, network allow-listing | Pointing at production, at all |
| 2. Database role | `performance_analyzer` role: read-only, statement timeout, no superuser | Writes, runaway queries |
| 3. `sql_guard` hook | This plugin (PreToolUse on DB MCP tools; active in performance-analyzer sessions, or everywhere with `PERF_ANALYZER_GUARD=on`) | DDL/DML, locking reads, unsafe functions, `EXPLAIN ANALYZE` by default |
| 4. Skill protocol | `references/database-safety.md` | Unverified environments, data exposure in reports |

Layers 3 and 4 run on the developer's machine and can be bypassed by someone who configures
their own MCP server. **Layers 1 and 2 are the security boundary.**

## 1. Dedicated read-only role (run by a DBA on QA only)

```sql
CREATE ROLE performance_analyzer LOGIN PASSWORD '<from secrets manager>'
  NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS
  CONNECTION LIMIT 3;

ALTER ROLE performance_analyzer SET default_transaction_read_only = on;
ALTER ROLE performance_analyzer SET statement_timeout = '5s';
ALTER ROLE performance_analyzer SET idle_in_transaction_session_timeout = '30s';
ALTER ROLE performance_analyzer SET lock_timeout = '1s';

GRANT CONNECT ON DATABASE course_qa TO performance_analyzer;
GRANT USAGE ON SCHEMA public TO performance_analyzer;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO performance_analyzer;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO performance_analyzer;

-- Optional: query statistics (requires the extension)
GRANT pg_read_all_stats TO performance_analyzer;
```

Prefer granting `SELECT` only on non-sensitive tables, or on masked views, when QA data is
production-derived. Enable audit logging for the role (`pgaudit.role` or
`log_statement = 'all'` via `ALTER ROLE … SET log_statement = 'all'`).

## 2. MCP server

Do not build a custom server first. Evaluate an existing PostgreSQL MCP server that:
- takes its connection string from the environment of the **gateway**, not from the developer;
- runs every statement in a read-only transaction;
- caps returned rows;
- exposes schema/index inspection and `EXPLAIN`.

Example developer-side config (`.mcp.json` in the service repo, **not** shipped enabled by this
plugin). The URL points at the gateway, which holds the credentials and the hard-coded QA target:

```json
{
  "mcpServers": {
    "qa-postgres": {
      "type": "http",
      "url": "https://mcp-gateway.internal.example/qa-postgres/mcp"
    }
  }
}
```

## 3. QA allow-list (per developer machine, maintained by the team lead)

`~/.claude/backend-performance-analyzer/qa-allowlist.json`:

```json
{
  "databases": ["course_qa", "user_qa"],
  "roles": ["performance_analyzer"],
  "server_addrs": [],
  "require_read_only": true
}
```

Without this file the skill refuses all database operations and continues statically.

## 4. `EXPLAIN ANALYZE`

Disabled by default (`sql_guard` denies it). Enable only once a safe QA procedure exists:

```bash
export PERF_ANALYZER_EXPLAIN_ANALYZE=ask   # each EXPLAIN ANALYZE then needs explicit approval
```

## Residual risks

- A developer configures an MCP server with production credentials → layers 3–4 will try to
  verify and refuse, but only layers 1–2 can prevent it. Don't distribute production credentials.
- QA data is production-derived and unmasked → read-only access still exposes it. Mask QA data.
- The guard recognises DB tools by name (`postgres`, `sql`, `db`, …). Unusually named servers:
  set `PERF_ANALYZER_DB_TOOL_REGEX`.
