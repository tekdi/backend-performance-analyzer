#!/usr/bin/env python3
"""PreToolUse hook: allow only read-only SQL through database MCP tools — opt-in.

When it is active (see "Activation"), for tools whose name looks like a database tool, any
SQL-looking string argument is checked:
  - allowed statements: SELECT, WITH (no data-modifying CTE), EXPLAIN without ANALYZE, SHOW,
    VALUES, TABLE, BEGIN/START TRANSACTION, ROLLBACK, COMMIT, SET LOCAL statement_timeout/lock_timeout
  - DDL, DML, privilege changes, maintenance, locking reads, dangerous functions → deny
  - EXPLAIN ANALYZE → deny, or "ask" when PERF_ANALYZER_EXPLAIN_ANALYZE=ask
Non-database tools and non-SQL arguments pass through untouched.

Activation (PERF_ANALYZER_GUARD):
  auto (default)  active only in sessions where the performance-analyzer skill was invoked
                  (found in the session transcript), or for this plugin's own subagents.
                  Every other session is left alone, so installing the plugin org-wide does
                  not restrict anyone's unrelated database work.
  on              active in every session (e.g. a lead's machine used only against QA)
  off             never active

Other env:
  PERF_ANALYZER_EXPLAIN_ANALYZE   off (default) | ask
  PERF_ANALYZER_DB_TOOL_REGEX     override which tool names are treated as database tools

This is a safety net, not a security boundary: use a read-only QA role behind a gateway.
"""
from __future__ import annotations

import json
import os
import re
import sys

DEFAULT_DB_TOOL = r"^mcp__.*(postgres|postgre|pgsql|psql|_pg_|__pg|pg__|sql|database|_db_|__db|db__|supabase|neon|aurora|rds|redshift|timescale|cockroach)"
EXCLUDED_TOOL = re.compile(r"^mcp__(claude-artifacts|claude_ai_)", re.I)
SQL_ARG_KEYS = {"sql", "query", "statement", "statements", "text", "command", "q", "sql_query", "querystring"}

ALLOWED_FIRST = {"SELECT", "WITH", "EXPLAIN", "SHOW", "VALUES", "TABLE", "BEGIN", "START", "ROLLBACK", "COMMIT", "END", "SET"}
KNOWN_SQL_FIRST = ALLOWED_FIRST | {
    "INSERT", "UPDATE", "DELETE", "MERGE", "TRUNCATE", "CREATE", "ALTER", "DROP", "GRANT", "REVOKE", "VACUUM",
    "ANALYZE", "ANALYSE", "REINDEX", "CLUSTER", "COPY", "CALL", "DO", "LOCK", "REFRESH", "COMMENT", "SECURITY",
    "LISTEN", "NOTIFY", "UNLISTEN", "PREPARE", "EXECUTE", "DEALLOCATE", "DISCARD", "RESET", "IMPORT", "LOAD",
    "CHECKPOINT", "REASSIGN", "SAVEPOINT", "RELEASE", "DECLARE", "FETCH", "MOVE", "CLOSE", "ABORT", "UPSERT", "REPLACE",
}
DENY_WORDS = re.compile(
    r"\b(INSERT|UPDATE|DELETE|MERGE|TRUNCATE|CREATE|ALTER|DROP|GRANT|REVOKE|VACUUM|REINDEX|CLUSTER|COPY|CALL|"
    r"LOCK|REFRESH|SECURITY\s+LABEL|COMMENT\s+ON|LISTEN|NOTIFY|PREPARE|EXECUTE|DISCARD|IMPORT|REASSIGN|CHECKPOINT)\b"
)
DENY_PATTERNS = [
    (re.compile(r"\bFOR\s+(NO\s+KEY\s+)?(UPDATE|SHARE|KEY\s+SHARE)\b"), "locking read (FOR UPDATE/SHARE)"),
    (re.compile(r"\bSELECT\b[^;]*\bINTO\b(?!\s*@)"), "SELECT … INTO creates a table"),
    (re.compile(r"\b(PG_TERMINATE_BACKEND|PG_CANCEL_BACKEND|PG_SLEEP\w*|PG_RELOAD_CONF|PG_ROTATE_LOGFILE|PG_READ_FILE|"
                r"PG_READ_BINARY_FILE|PG_LS_DIR|PG_STAT_FILE|LO_IMPORT|LO_EXPORT|LO_UNLINK|DBLINK\w*|SET_CONFIG|NEXTVAL|SETVAL|"
                r"PG_ADVISORY\w*|PG_TRY_ADVISORY\w*|PG_STAT_STATEMENTS_RESET|PG_STAT_RESET\w*|PG_SWITCH_WAL|PG_CREATE\w*|"
                r"PG_DROP\w*|TXID_CURRENT|PG_CURRENT_XACT_ID)\s*\("), "side-effecting or unsafe function"),
]


def strip_sql(sql: str) -> str:
    """Remove comments, string literals, dollar-quoted bodies and quoted identifiers."""
    out, i, n = [], 0, len(sql)
    while i < n:
        c = sql[i]
        if sql.startswith("--", i):
            j = sql.find("\n", i)
            i = n if j == -1 else j
            continue
        if sql.startswith("/*", i):
            j = sql.find("*/", i + 2)
            i = n if j == -1 else j + 2
            out.append(" ")
            continue
        if c == "'" or (c in "eE" and i + 1 < n and sql[i + 1] == "'"):
            i += 2 if c != "'" else 1
            while i < n:
                if sql[i] == "\\" and c in "eE":
                    i += 2
                    continue
                if sql[i] == "'":
                    if i + 1 < n and sql[i + 1] == "'":
                        i += 2
                        continue
                    break
                i += 1
            i += 1
            out.append(" '' ")
            continue
        if c == '"':
            j = sql.find('"', i + 1)
            i = n if j == -1 else j + 1
            out.append(" ident ")
            continue
        m = re.match(r"\$([A-Za-z_]\w*)?\$", sql[i:])
        if m:
            tag = m.group(0)
            j = sql.find(tag, i + len(tag))
            i = n if j == -1 else j + len(tag)
            out.append(" '' ")
            continue
        out.append(c)
        i += 1
    return "".join(out).upper()


def classify(sql: str):
    """Return (decision, reason): decision in allow | deny | ask."""
    clean = strip_sql(sql)
    statements = [s.strip() for s in clean.split(";") if s.strip()]
    if not statements:
        return "allow", ""
    explain_analyze = False
    for st in statements:
        first = re.match(r"\(*\s*([A-Z]+)", st)
        first = first.group(1) if first else ""
        if first not in ALLOWED_FIRST:
            return "deny", f"statement type {first or '?'} is not read-only"
        if first == "SET":
            if not re.fullmatch(r"SET\s+LOCAL\s+(STATEMENT_TIMEOUT|LOCK_TIMEOUT|IDLE_IN_TRANSACTION_SESSION_TIMEOUT)\s*(=|TO)\s*\S+", st):
                return "deny", "only SET LOCAL statement_timeout / lock_timeout is allowed"
            continue
        if first in ("BEGIN", "START") and re.search(r"\bREAD\s+WRITE\b", st):
            return "deny", "read-write transaction"
        m = DENY_WORDS.search(st)
        if m:
            return "deny", f"contains {m.group(1)}"
        for rx, why in DENY_PATTERNS:
            if rx.search(st):
                return "deny", why
        if first == "EXPLAIN":
            opts = re.match(r"EXPLAIN\s*\(([^)]*)\)", st)
            if re.match(r"EXPLAIN\s+(VERBOSE\s+)?ANALY[SZ]E\b", st) or (
                opts and re.search(r"\bANALY[SZ]E\b(?!\s*(FALSE|OFF|0)\b)", opts.group(1))):
                explain_analyze = True
        if first == "ANALYZE":
            return "deny", "ANALYZE updates table statistics"
    if explain_analyze:
        if os.environ.get("PERF_ANALYZER_EXPLAIN_ANALYZE", "off").lower() == "ask":
            return "ask", ("EXPLAIN ANALYZE executes the query. Approve only on a verified QA database, "
                           "inside BEGIN READ ONLY with SET LOCAL statement_timeout.")
        return "deny", ("EXPLAIN ANALYZE executes the query and is disabled by default "
                        "(set PERF_ANALYZER_EXPLAIN_ANALYZE=ask to allow with per-query approval)")
    return "allow", ""


def looks_like_sql(s: str) -> bool:
    m = re.match(r"\s*(?:--[^\n]*\n\s*|/\*.*?\*/\s*)*\(*\s*([A-Za-z]+)", s, re.S)
    return bool(m) and m.group(1).upper() in KNOWN_SQL_FIRST


def sql_strings(obj, key=None):
    if isinstance(obj, str):
        if (key or "").lower() in SQL_ARG_KEYS or looks_like_sql(obj):
            if looks_like_sql(obj):
                yield obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield from sql_strings(v, k)
    elif isinstance(obj, list):
        for v in obj:
            yield from sql_strings(v, key)


SKILL_NAME = "performance-analyzer"
PLUGIN_NAME = "backend-performance-analyzer"
SKILL_MARKER = re.compile(r'"skill"\s*:\s*"(?:' + PLUGIN_NAME + r':)?' + SKILL_NAME + r'"')
BASE_DIR_MARKER = "Base directory for this skill:"


def _skill_invoked_in(path: str) -> bool:
    """True if the transcript records a real invocation of the skill (not just its listing)."""
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if SKILL_NAME not in line:
                    continue
                if SKILL_MARKER.search(line):
                    try:
                        e = json.loads(line)
                    except ValueError:
                        continue
                    content = (e.get("message") or {}).get("content")
                    if isinstance(content, list) and any(
                            isinstance(c, dict) and c.get("type") == "tool_use" and c.get("name") == "Skill"
                            and str((c.get("input") or {}).get("skill", "")).split(":")[-1] == SKILL_NAME
                            for c in content):
                        return True
                if BASE_DIR_MARKER in line:  # skill loaded via slash command
                    try:
                        e = json.loads(line)
                    except ValueError:
                        continue
                    content = (e.get("message") or {}).get("content")
                    texts = [content] if isinstance(content, str) else [
                        c.get("text", "") for c in content or [] if isinstance(c, dict) and c.get("type") == "text"]
                    for t in texts:
                        first = t.lstrip().split("\n", 1)[0]
                        if first.startswith(BASE_DIR_MARKER) and first.rstrip().rstrip("/").endswith("/skills/" + SKILL_NAME):
                            return True
    except OSError:
        return False
    return False


def _candidate_transcripts(payload: dict):
    """The session transcript, plus the parent session's transcript when called from a subagent."""
    tp = payload.get("transcript_path") or ""
    sid = payload.get("session_id") or ""
    seen = []
    if tp:
        seen.append(tp)
        # subagent transcripts live under <project>/<session_id>/...; the parent is <project>/<session_id>.jsonl
        d = os.path.dirname(tp)
        while d and d != os.path.dirname(d):
            if sid and os.path.basename(d) == sid:
                seen.append(os.path.join(os.path.dirname(d), sid + ".jsonl"))
                break
            d = os.path.dirname(d)
        if sid:
            seen.append(os.path.join(os.path.dirname(tp), sid + ".jsonl"))
    out = []
    for p in seen:
        if p not in out and os.path.isfile(p):
            out.append(p)
    return out


def guard_active(payload: dict) -> bool:
    mode = os.environ.get("PERF_ANALYZER_GUARD", "auto").strip().lower()
    if mode in ("off", "0", "false", "no"):
        return False
    if mode in ("on", "1", "true", "yes", "always"):
        return True
    if str(payload.get("agent_type", "")).startswith(PLUGIN_NAME + ":"):
        return True
    return any(_skill_invoked_in(p) for p in _candidate_transcripts(payload))


def decide(payload: dict):
    tool = payload.get("tool_name", "")
    if EXCLUDED_TOOL.search(tool):
        return None
    if not re.search(os.environ.get("PERF_ANALYZER_DB_TOOL_REGEX") or DEFAULT_DB_TOOL, tool, re.I):
        return None
    sqls = list(sql_strings(payload.get("tool_input", {})))
    if not sqls or not guard_active(payload):  # cheap checks first; transcript read only when needed
        return None
    verdict, reasons = "allow", []
    for sql in sqls:
        d, why = classify(sql)
        if d == "deny":
            return "deny", f"[backend-performance-analyzer sql_guard] blocked: {why}. Only read-only SQL is permitted."
        if d == "ask":
            verdict = "ask"
            reasons.append(why)
    if verdict == "ask":
        return "ask", "[backend-performance-analyzer sql_guard] " + " ".join(reasons)
    return None


def main():
    try:
        payload = json.load(sys.stdin)
    except Exception:
        return 0  # not our business; never break unrelated tools on malformed input
    result = decide(payload)
    if result:
        decision, reason = result
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                                 "permissionDecision": decision,
                                                 "permissionDecisionReason": reason}}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
