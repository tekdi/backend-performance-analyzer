# Database access safety (QA-only)

Read this in full before the first database call of a session.

Instructions are not a security boundary. The real boundary is a **dedicated read-only QA role
behind a gateway with a hard-coded QA target** (see the plugin README). This plugin adds a
second layer — the `sql_guard` PreToolUse hook (active automatically once this skill is invoked
in a session, and in this plugin's subagents) that blocks write/DDL statements and
`EXPLAIN ANALYZE` on DB MCP tools — and this protocol is the third.

## 1. Never

- Read `.env*`, secret files, credential stores, `~/.pgpass`, cloud config, or k8s secrets to
  find or build a connection.
- Configure, switch or suggest switching a DB MCP connection from inside a session.
- Infer the environment from a tool name (`mcp__qa_postgres__…` proves nothing), a database
  name, or the user's say-so in chat.
- Run `INSERT/UPDATE/DELETE/MERGE/TRUNCATE`, any DDL, `GRANT/REVOKE`, `VACUUM`, `ANALYZE`,
  `REINDEX`, `CLUSTER`, `COPY`, `SET ROLE`, `DO`/`CALL`, `pg_terminate_backend`, `pg_sleep`,
  `dblink`, or `SELECT … FOR UPDATE`.
- Route around a `sql_guard` refusal (another tool, a shell `psql`, a rewritten statement).
  A refusal is an answer; report it.

## 2. Environment verification (once per session, before any other DB call)

Run, as separate read-only statements:

```sql
SELECT current_database() AS db, current_user AS role,
       inet_server_addr()::text AS server_addr, version();
SELECT rolsuper, rolcreaterole, rolcreatedb, rolbypassrls
  FROM pg_roles WHERE rolname = current_user;
SHOW default_transaction_read_only;
SHOW statement_timeout;
```

Then compare against the **QA allow-list** at
`~/.claude/backend-performance-analyzer/qa-allowlist.json` (maintained by the team lead, not by
you — never create or edit it):

```json
{ "databases": ["course_qa"], "roles": ["performance_analyzer"],
  "server_addrs": ["10.20.30.40"], "require_read_only": true }
```

Proceed **only if all** hold:
- the allow-list file exists and `db`, `role` (and `server_addr`, if listed) match it;
- the role is not superuser and cannot create roles/databases or bypass RLS;
- `default_transaction_read_only = on` when `require_read_only` is true;
- `statement_timeout` is non-zero.

Otherwise: **refuse all further DB operations this session**, tell the user in one or two lines
which check failed, and continue with static analysis. Do not retry with other tools.

## 3. Allowed operations (after verification)

| Operation | Allowed | Notes |
|---|---|---|
| Catalog reads (`information_schema`, `pg_indexes`, `pg_class`, `pg_constraint`, `pg_stats`, `pg_stat_user_tables`, `pg_stat_user_indexes`) | Yes | Prefer these over data reads |
| `EXPLAIN (FORMAT JSON)` without ANALYZE | Yes | Use representative literal params, not real user identifiers you saw in data |
| Aggregate `SELECT` for cardinality (`count`, `count(DISTINCT)`, `min/max` of timestamps) | Yes, restricted | Always with `LIMIT` where rows are returned; never `SELECT *` of user tables |
| `pg_stat_statements` | Optional | Only if the view is granted; never print full query texts containing literals |
| `EXPLAIN ANALYZE` | **Off by default** | Blocked by the hook unless the user sets `PERF_ANALYZER_EXPLAIN_ANALYZE=ask`; even then, explicit per-query approval, inside `BEGIN READ ONLY; SET LOCAL statement_timeout='5s'; … ROLLBACK;` |
| DDL / DML | **Never** | |

## 4. Sensitive data

QA data may be production-derived. Read-only access does not prevent exposure.
- Don't select personal columns (names, emails, phones, addresses, tokens, free text).
- Never paste returned row values into the report; report shapes and counts.
- If a result unexpectedly contains personal data, stop using it, don't repeat it, and tell the
  user the QA data appears unmasked.

## 5. No DB access available or permitted

That's a normal outcome. Finish the static analysis and put the exact `EXPLAIN` / catalog
queries in the Validation Plan for the developer to run.
