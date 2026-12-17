#!/usr/bin/env python3
"""Deterministic tests for the plugin's helper scripts. Run: python3 tests/run_tests.py

Covers the script-level parts of the v1.0 acceptance criteria. The judgement-level criteria
(false-positive review, caching classification, report quality) are in tests/ACCEPTANCE.md and
are checked by running the skill against tests/fixtures/sample-service.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SCRIPTS = os.path.join(ROOT, "scripts")
FIXTURE = os.path.join(HERE, "fixtures", "sample-service")
sys.path.insert(0, SCRIPTS)

import sql_guard  # noqa: E402

failures = []


def check(cond, msg):
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        failures.append(msg)


def run_json(*args):
    out = subprocess.run([sys.executable, *args, "--json"], capture_output=True, text=True, check=True).stdout
    return json.loads(out)


# ---------------------------------------------------------------- scanner
print("perf_pattern_scan")
scan = run_json(os.path.join(SCRIPTS, "perf_pattern_scan.py"), os.path.join(FIXTURE, "src"))["candidates"]


def hits(rule, file_part=None, line=None):
    return [c for c in scan if c["rule"] == rule and (file_part is None or file_part in c["file"])
            and (line is None or c["line"] == line)]


check(hits("query-in-loop", "course.service", 22), "repository query inside for-loop → query-in-loop")
check(hits("query-in-parallel-map", "course.service", 30), "Promise.all(ids.map(findOneBy)) → query-in-parallel-map")
check(hits("write-in-loop", "course.service", 77), "save() in loop → write-in-loop")
check(hits("service-call-in-loop", "course.service", 56), "awaited service call in loop → service-call-in-loop")
check(hits("lazy-relation", "course.entity"), "Promise<T> relation → lazy-relation")
check(hits("eager-relation", "course.entity"), "eager: true → eager-relation")
check(hits("unbounded-find", "course.service", 19), "find() without take → unbounded-find")
check(hits("unbounded-querybuilder", "course.service"), "getMany() without take → unbounded-querybuilder")
check(hits("sequential-independent-queries", "course.service", 48), "two independent awaited counts → sequential-independent-queries")
check(hits("sync-blocking-call", "config.controller"), "readFileSync in handler → sync-blocking-call")
check(hits("cache-interceptor", "config.controller", 15), "URL-keyed CacheInterceptor on user route → cache-interceptor")
check(hits("redis-keys", "user.service"), "redis.keys() → redis-keys")
check(hits("query-runner-release", "user.service"), "createQueryRunner without release → query-runner-release")
check(hits("request-scoped-provider", "user.service"), "Scope.REQUEST → request-scoped-provider")
check(hits("synchronize-true") and hits("logging-all"), "synchronize: true and logging: 'all' flagged")
# false-positive guards at script level
check(not [c for c in scan if c["file"].endswith("course.service.ts") and 34 <= c["line"] <= 38
           and c["rule"] in ("query-in-loop", "unbounded-find")], "batched In(ids) + take → not flagged")
check(not [c for c in scan if c["file"].endswith("course.service.ts") and 41 <= c["line"] <= 44],
      "array .map/.find without queries → not flagged")
check(not hits("unbounded-querybuilder", "course.service", 71), "QueryBuilder with take(20) → not flagged")

# ---------------------------------------------------------------- index inventory
print("index_inventory")
inv = {t["table"]: t for t in run_json(os.path.join(SCRIPTS, "index_inventory.py"), FIXTURE)["tables"]}
check(set(inv) >= {"course", "course_track", "tenant"}, "tables discovered from entities and migrations")
check(inv["course_track"]["unindexed_fk_columns"] == ["course_id"], "course_track.course_id FK has no index")
check(inv["course"]["unindexed_fk_columns"] == [], "course.tenant_id FK is covered by (tenant_id, status)")
check(any(r["index"] == "IDX_track_tenant" for r in inv["course_track"]["redundant_candidates"]),
      "IDX_track_tenant is a prefix of IDX_track_tenant_user")
check(any(ix.get("where") == "status = 'live'" for ix in inv["course"]["indexes"]), "partial index WHERE parsed")
check(sum(1 for ix in inv["course"]["indexes"] if ix["kind"] == "primary") == 1, "PK declared twice is de-duplicated")

# drift between entity decorators and migrations
drift_doc = run_json(os.path.join(SCRIPTS, "index_inventory.py"), FIXTURE)
check(drift_doc["drift"]["checked"] and drift_doc["drift"]["tables_with_drift"] == ["course", "course_track", "tenant"],
      "drift summary lists course, course_track, tenant")
check([ix["columns"] for ix in inv["course"]["drift"]["entity_only"]] == [["tenant_id", "status"]],
      "course (tenant_id, status) is entity-only drift")
check(any(ix.get("name") == "IDX_course_live" for ix in inv["course"]["drift"]["migration_only"]),
      "partial IDX_course_live is migration-only drift")
check(inv["tenant"]["drift"]["table_missing_from_migrations"], "tenant table missing from migrations")
check(not inv["course"]["drift"]["table_missing_from_migrations"], "course table is in migrations")

tmp = tempfile.mkdtemp(prefix="perf-drift-")
try:
    os.makedirs(os.path.join(tmp, "src", "migrations"))
    open(os.path.join(tmp, "src", "item.entity.ts"), "w").write(
        "import { Entity, PrimaryGeneratedColumn, Column, Index, Unique } from 'typeorm';\n"
        "@Entity('item')\n@Unique(['tenantId', 'sku'])\n@Index(['tenantId', 'createdAt'])\n"
        "export class Item {\n  @PrimaryGeneratedColumn() id: number;\n"
        "  @Column({ name: 'tenant_id' }) tenantId: number;\n  @Column() sku: string;\n"
        "  @Column({ name: 'created_at' }) createdAt: Date;\n}\n")
    open(os.path.join(tmp, "src", "migrations", "1-Init.ts"), "w").write(
        "import { MigrationInterface, QueryRunner } from 'typeorm';\n"
        "export class Init1 implements MigrationInterface {\n  async up(q: QueryRunner) {\n"
        "    await q.query(`CREATE TABLE \"item\" (\"id\" SERIAL NOT NULL, CONSTRAINT \"PK_item\" PRIMARY KEY (\"id\"))`);\n"
        "    await q.query(`ALTER TABLE \"item\" ADD CONSTRAINT \"UQ_item\" UNIQUE (\"tenant_id\", \"sku\")`);\n"
        "    await q.query(`CREATE INDEX \"IDX_item_tenant_created\" ON \"item\" (\"tenant_id\", \"created_at\" DESC)`);\n"
        "  }\n  async down() {}\n}\n")
    item = run_json(os.path.join(SCRIPTS, "index_inventory.py"), tmp)["tables"][0]
    d = item["drift"]
    check(not d["entity_only"] and not d["migration_only"] and not d["table_missing_from_migrations"],
          f"matching entity + migration (incl. @Unique and DESC column) → no drift: {d}")
    check(sum(1 for ix in item["indexes"] if ix["unique"] and len(ix["columns"]) == 2) == 1,
          "entity @Unique not double-counted as a migration constraint")
    os.remove(os.path.join(tmp, "src", "migrations", "1-Init.ts"))
    nomig = run_json(os.path.join(SCRIPTS, "index_inventory.py"), tmp)
    check(not nomig["drift"]["checked"], "no migrations → drift check skipped, not everything flagged")
finally:
    shutil.rmtree(tmp, ignore_errors=True)

# ---------------------------------------------------------------- sql guard
print("sql_guard")
os.environ.pop("PERF_ANALYZER_EXPLAIN_ANALYZE", None)
os.environ["PERF_ANALYZER_GUARD"] = "on"  # SQL classification tests; activation is tested below


def guard(tool, sql, key="sql"):
    return sql_guard.decide({"tool_name": tool, "tool_input": {key: sql}})


PG = "mcp__postgres__query"
allowed = [
    "SELECT id FROM course WHERE tenant_id = 10 LIMIT 5",
    "EXPLAIN (FORMAT JSON) SELECT * FROM course_track WHERE tenant_id = 10 AND user_id = 100",
    "SELECT indexname, indexdef FROM pg_indexes WHERE tablename = 'course_track'",
    "WITH x AS (SELECT 1) SELECT * FROM x",
    "SELECT 'DROP TABLE x; DELETE FROM y' AS harmless_literal",
    'SELECT "update", "delete" FROM t',
    "SELECT last_updated_at FROM course",
    "SHOW statement_timeout",
    "EXPLAIN (ANALYZE false, FORMAT JSON) SELECT 1",
]
denied = [
    "DELETE FROM course",
    "UPDATE course SET status = 'x'",
    "CREATE INDEX CONCURRENTLY idx ON course_track (tenant_id, user_id)",
    "DROP INDEX idx",
    "SELECT 1; DROP TABLE course",
    "WITH d AS (DELETE FROM course RETURNING *) SELECT * FROM d",
    "SELECT * FROM course FOR UPDATE",
    "SELECT * INTO course_copy FROM course",
    "SELECT pg_terminate_backend(123)",
    "SELECT pg_sleep(100)",
    "SET ROLE postgres",
    "ANALYZE course",
    "VACUUM course",
    "TRUNCATE course",
    "GRANT ALL ON course TO public",
    "COPY course TO '/tmp/x'",
    "DO $$ BEGIN DELETE FROM course; END $$",
    "BEGIN READ WRITE",
]
for q in allowed:
    check(guard(PG, q) is None, f"allow: {q[:60]}")
for q in denied:
    r = guard(PG, q)
    check(r is not None and r[0] == "deny", f"deny:  {q[:60]}")
ea = "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) SELECT * FROM course_track WHERE tenant_id = 10"
check(guard(PG, ea)[0] == "deny", "EXPLAIN ANALYZE denied by default")
os.environ["PERF_ANALYZER_EXPLAIN_ANALYZE"] = "ask"
check(guard(PG, ea)[0] == "ask", "EXPLAIN ANALYZE → ask when PERF_ANALYZER_EXPLAIN_ANALYZE=ask")
check(guard(PG, "EXPLAIN ANALYZE DELETE FROM course")[0] == "deny", "EXPLAIN ANALYZE of DML still denied")
os.environ.pop("PERF_ANALYZER_EXPLAIN_ANALYZE")
check(guard("mcp__atlassian__searchJiraIssuesUsingJql", "DELETE FROM x", "query") is None, "non-DB tool ignored")
check(guard("mcp__postgres__list_tables", "find slow tables", "query") is None, "non-SQL text on DB tool ignored")
check(guard("mcp__claude-artifacts__db_write", "DELETE FROM x") is None, "artifact DB tools excluded")
proc = subprocess.run([sys.executable, os.path.join(SCRIPTS, "sql_guard.py")], input=json.dumps(
    {"tool_name": PG, "tool_input": {"sql": "DROP TABLE course"}}), capture_output=True, text=True,
    env={**os.environ, "PERF_ANALYZER_GUARD": "on"})
out = json.loads(proc.stdout)
check(out["hookSpecificOutput"]["permissionDecision"] == "deny", "hook emits PreToolUse deny JSON")
proc = subprocess.run([sys.executable, os.path.join(SCRIPTS, "sql_guard.py")], input="not json",
                      capture_output=True, text=True)
check(proc.returncode == 0 and proc.stdout == "", "malformed payload passes through silently")

# activation: opt-in per session
print("sql_guard activation")
os.environ.pop("PERF_ANALYZER_GUARD", None)  # default = auto
tdir = tempfile.mkdtemp(prefix="perf-guard-")
try:
    def transcript(name, records):
        path = os.path.join(tdir, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as fh:
            for r in records:
                fh.write(json.dumps(r) + "\n")
        return path

    listing_only = transcript("listing.jsonl", [
        {"type": "attachment", "attachment": {"type": "skill_listing", "content":
         "- backend-performance-analyzer:performance-analyzer: Agentic backend performance analysis"}},
        {"type": "user", "message": {"role": "user", "content": "tell me about the performance-analyzer skill"}}])
    invoked = transcript("sess1.jsonl", [
        {"type": "assistant", "message": {"role": "assistant", "content": [
            {"type": "tool_use", "name": "Skill", "id": "t1",
             "input": {"skill": "backend-performance-analyzer:performance-analyzer"}}]}}])
    slash = transcript("slash.jsonl", [
        {"type": "user", "isMeta": True, "message": {"role": "user", "content": [{"type": "text", "text":
         "Base directory for this skill: /x/plugins/backend-performance-analyzer/skills/performance-analyzer\n\n# Backend..."}]}}])
    other_skill = transcript("other.jsonl", [
        {"type": "assistant", "message": {"role": "assistant", "content": [
            {"type": "tool_use", "name": "Skill", "id": "t2", "input": {"skill": "backend-bug-solver:backend-bug-solver"}}]}}])
    sub = transcript(os.path.join("sess1", "subagents", "agent-a1.jsonl"), [
        {"type": "user", "message": {"role": "user", "content": "inspect indexes"}}])

    def gp(path, sid="x", **extra):
        return sql_guard.decide({"tool_name": PG, "tool_input": {"sql": "DELETE FROM course"},
                                 "transcript_path": path, "session_id": sid, **extra})

    check(gp(listing_only) is None, "auto: skill only listed / mentioned → guard inactive")
    check(gp(other_skill) is None, "auto: a different skill invoked (bug-solver) → guard inactive")
    check(gp(invoked) is not None and gp(invoked)[0] == "deny", "auto: performance-analyzer invoked → guard active")
    check(gp(slash) is not None, "auto: skill loaded via slash command → guard active")
    check(gp(sub, sid="sess1") is not None, "auto: subagent of an analyzer session → guard active (parent transcript)")
    check(gp(listing_only, agent_type="backend-performance-analyzer:postgres-query-reviewer") is not None,
          "auto: plugin's own subagent type → guard active")
    check(gp(os.path.join(tdir, "missing.jsonl")) is None, "auto: unreadable transcript → inactive, no crash")
    os.environ["PERF_ANALYZER_GUARD"] = "on"
    check(gp(listing_only) is not None, "PERF_ANALYZER_GUARD=on → active everywhere")
    os.environ["PERF_ANALYZER_GUARD"] = "off"
    check(gp(invoked) is None, "PERF_ANALYZER_GUARD=off → never active")
    os.environ.pop("PERF_ANALYZER_GUARD")
    proc = subprocess.run([sys.executable, os.path.join(SCRIPTS, "sql_guard.py")], input=json.dumps(
        {"tool_name": PG, "tool_input": {"sql": "DROP TABLE course"}, "transcript_path": invoked, "session_id": "x"}),
        capture_output=True, text=True, env={k: v for k, v in os.environ.items() if k != "PERF_ANALYZER_GUARD"})
    check(json.loads(proc.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny",
          "hook end-to-end: auto mode denies DDL in an analyzer session")
finally:
    shutil.rmtree(tdir, ignore_errors=True)

# ---------------------------------------------------------------- diff scope
print("diff_scope")
tmp = tempfile.mkdtemp(prefix="perf-diff-")
try:
    def g(*a):
        subprocess.run(["git", "-C", tmp, *a], check=True, capture_output=True)
    g("init", "-q", "-b", "develop")
    g("config", "user.email", "test@example.invalid")
    g("config", "user.name", "test")
    os.makedirs(os.path.join(tmp, "src"))
    svc = os.path.join(tmp, "src", "course.service.ts")
    ctl = os.path.join(tmp, "src", "course.controller.ts")
    open(svc, "w").write(
        "export class CourseService {\n"
        "  async getUserCourses(userId: number) {\n"
        "    const courses = await this.courseRepository.find({ where: { userId }, relations: ['progress'], take: 50 });\n"
        "    return courses;\n"
        "  }\n"
        "\n"
        "  async listCourses(tenantId: number) {\n"
        "    const cached = await this.cache.get(`course:list:${tenantId}`);\n"
        "    if (cached) return cached;\n"
        "    return this.courseRepository.find({ where: { tenantId }, take: 20 });\n"
        "  }\n"
        "}\n")
    open(ctl, "w").write("export class CourseController {\n  mine(u) { return this.courseService.getUserCourses(u); }\n}\n")
    g("add", "-A")
    g("commit", "-qm", "base")
    g("checkout", "-qb", "feature/progress")
    open(svc, "w").write(
        "export class CourseService {\n"
        "  async getUserCourses(userId: number) {\n"
        "    const courses = await this.courseRepository.find({ where: { userId }, take: 50 });\n"
        "    for (const c of courses) {\n"
        "      c.progress = await this.progressRepository.findOne({ where: { courseId: c.id, userId } });\n"
        "    }\n"
        "    return courses;\n"
        "  }\n"
        "\n"
        "  async listCourses(tenantId: number) {\n"
        "    return this.courseRepository.find({ where: { tenantId } });\n"
        "  }\n"
        "}\n")
    g("commit", "-qam", "change")
    d = run_json(os.path.join(SCRIPTS, "diff_scope.py"), "--repo", tmp)
    check(d["base"] == "develop", "base auto-detected as develop")
    f = next(x for x in d["files"] if x["path"].endswith("course.service.ts"))
    names = {m["name"] for m in f["changed_methods"]}
    check({"getUserCourses", "listCourses"} <= names, f"enclosing methods found: {sorted(names)}")
    added = {s for x in f["perf_signals_added"] for s in x["signals"]}
    removed_txt = " ".join(x["text"] for x in f["perf_signals_removed"])
    check({"loop", "query"} <= added, "new loop + query detected in added lines")
    check("cache.get" in removed_txt, "removed cache read detected")
    check("take: 20" in removed_txt, "removed pagination (take) detected")
    callers = d["callers"].get("getUserCourses", {})
    check(any("course.controller.ts" in s["file"] for s in callers.get("sites", [])), "caller in controller found")
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print()
if failures:
    print(f"{len(failures)} FAILED")
    sys.exit(1)
print("all passed")
