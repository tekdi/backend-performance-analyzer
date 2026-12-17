#!/usr/bin/env python3
"""Heuristic performance-pattern scanner for NestJS / TypeORM / Node.js sources.

Emits CANDIDATES, never findings: each must be verified by reading the code and its callers
(see references/false-positive-guards.md). Read-only; stdlib only.

Usage:
  perf_pattern_scan.py <src-dir-or-file> [--json] [--include-tests] [--rules a,b]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from tsparse import LineMap, iter_source_files, match_bracket, strip_comments  # noqa: E402

REPO_RECEIVER = re.compile(
    r"(repo|repository|manager|entitymanager|\bem\b|datasource|connection|queryrunner|pool|\bdb\b|model|knex|prisma)",
    re.I,
)
REPO_METHODS = (
    "find|findOne|findBy|findOneBy|findOneOrFail|findOneByOrFail|findAndCount|findAndCountBy|findByIds|"
    "count|countBy|exist|exists|existsBy|sum|average|minimum|maximum|save|insert|update|upsert|delete|"
    "softDelete|restore|remove|increment|decrement|preload|query"
)
REPO_CALL = re.compile(r"([\w$.]*?)([\w$]+)\s*\.\s*(" + REPO_METHODS + r")\s*(<[^>()]*>)?\s*\(")
QB_TERMINAL = re.compile(
    r"\.\s*(getMany|getOne|getOneOrFail|getRawMany|getRawOne|getManyAndCount|getRawAndEntities|getCount|getExists|stream)\s*\("
)
QB_EXECUTE = re.compile(r"\.\s*execute\s*\(")
SERVICE_CALL = re.compile(r"await\s+this\.(\w+(?:Service|Repository|Repo|Client|Provider))\.(\w+)\s*\(")
CACHE_CALL = re.compile(r"\b\w*(?:redis|cache|cacheManager)\w*\s*\.\s*(get|set|hget|hgetall|del|mget)\s*\(", re.I)
HTTP_CALL = re.compile(r"\b(?:axios|httpService|this\.http\w*|fetch)\s*(?:\.\s*(?:get|post|put|patch|delete|request))?\s*\(")

LOOP_KEYWORD = re.compile(r"\b(for|while)\s*(?:await\s*)?\(")
LOOP_METHOD = re.compile(r"\.\s*(forEach|map|flatMap|reduce|reduceRight|filter|some|every|find)\s*\(")

SYNC_OPS = re.compile(
    r"\b(readFileSync|writeFileSync|appendFileSync|readdirSync|statSync|existsSync|execSync|spawnSync|execFileSync|"
    r"pbkdf2Sync|scryptSync|randomFillSync|generateKeyPairSync|hashSync|compareSync|genSaltSync|"
    r"gzipSync|gunzipSync|deflateSync|inflateSync|brotliCompressSync)\s*\("
)
DEEP_CLONE = re.compile(r"JSON\.parse\s*\(\s*JSON\.stringify\s*\(|\bcloneDeep\s*\(|\bstructuredClone\s*\(")
PROMISE_ALL_MAP = re.compile(r"Promise\.(all|allSettled)\s*\(\s*([\w$.]+)\s*\.\s*map\s*\(")
REDIS_KEYS = re.compile(r"\b\w*(?:redis|client|cache)\w*\s*\.\s*keys\s*\(", re.I)
REQUEST_SCOPE = re.compile(r"Scope\.REQUEST|@Inject\(\s*REQUEST\s*\)")
SYNCHRONIZE = re.compile(r"\bsynchronize\s*:\s*true")
LOGGING_ALL = re.compile(r"\blogging\s*:\s*(true|['\"]all['\"])")
EAGER = re.compile(r"\beager\s*:\s*true")
LAZY_FLAG = re.compile(r"\blazy\s*:\s*true")
RELATION_DECORATOR = re.compile(r"@(ManyToOne|OneToMany|ManyToMany|OneToOne)\s*\(")
PROMISE_PROP = re.compile(r"^\s*(?:readonly\s+)?(\w+)\s*[?!]?\s*:\s*Promise\s*<", re.M)
QUERY_RUNNER = re.compile(r"createQueryRunner\s*\(")
CACHE_INTERCEPTOR = re.compile(r"\bCacheInterceptor\b")
SEQ_QUERY = re.compile(
    r"(?:const|let)\s+(?:\{[^}]*\}|\[[^\]]*\]|(\w+))\s*=\s*await\s+this\.\w*(?:[Rr]epo\w*|manager|dataSource)\w*\.\w+\s*\("
)
OFFSET = re.compile(r"\bskip\s*:|\.\s*(skip|offset)\s*\(")

SEVERITY = {
    "query-in-loop": "high",
    "query-in-parallel-map": "high",
    "write-in-loop": "high",
    "lazy-relation": "medium",
    "eager-relation": "medium",
    "unbounded-find": "medium",
    "unbounded-querybuilder": "medium",
    "service-call-in-loop": "medium",
    "http-in-loop": "medium",
    "cache-call-in-loop": "low",
    "await-in-loop": "low",
    "promise-all-map": "medium",
    "sync-blocking-call": "medium",
    "deep-clone": "low",
    "redis-keys": "high",
    "request-scoped-provider": "medium",
    "synchronize-true": "high",
    "logging-all": "medium",
    "query-runner-release": "high",
    "cache-interceptor": "medium",
    "offset-pagination": "low",
    "sequential-independent-queries": "low",
}
WRITE_METHODS = {"save", "insert", "update", "upsert", "delete", "softDelete", "remove", "increment", "decrement", "restore"}
ARRAY_FIND_HINT = re.compile(r"\b(\w+s|list|items|arr|array|rows|results|data|records)\s*$", re.I)


def loop_ranges(src: str):
    """Yield (start, end, kind, header_offset) for loop bodies."""
    for m in LOOP_KEYWORD.finditer(src):
        paren = src.find("(", m.start())
        close = match_bracket(src, paren)
        j = close + 1
        while j < len(src) and src[j] in " \t\r\n":
            j += 1
        if j < len(src) and src[j] == "{":
            yield (j, match_bracket(src, j), m.group(1), m.start())
        else:
            end = src.find(";", j)
            yield (j, end if end != -1 else len(src), m.group(1), m.start())
    for m in LOOP_METHOD.finditer(src):
        # `.find(` on an array is a loop; on a repository it's a query — skip repo receivers.
        if m.group(1) == "find":
            before = src[max(0, m.start() - 60):m.start()]
            if REPO_RECEIVER.search(before.split()[-1] if before.split() else ""):
                continue
        paren = src.find("(", m.start())
        yield (paren, match_bracket(src, paren), m.group(1), m.start())


def is_repo_call(m: re.Match) -> bool:
    receiver = (m.group(1) or "") + m.group(2)
    if not REPO_RECEIVER.search(receiver):
        return False
    method = m.group(3)
    # `.find(` / `.count(` etc. on obvious arrays are not queries
    if method in {"find", "count", "remove"} and ARRAY_FIND_HINT.search(m.group(2)) and "repo" not in receiver.lower():
        return False
    return True


def scan_file(path: str, rules: set[str] | None):
    raw = open(path, encoding="utf-8", errors="replace").read()
    src = strip_comments(raw)
    lm = LineMap(raw)
    out = []

    def add(rule, offset, detail, extra=None):
        if rules and rule not in rules:
            return
        line = lm.line(offset)
        item = {"rule": rule, "severity_hint": SEVERITY[rule], "file": path, "line": line,
                "snippet": lm.text(line)[:200], "detail": detail}
        if extra:
            item.update(extra)
        out.append(item)

    loops = list(loop_ranges(src))

    def enclosing_loop(off):
        best = None
        for s, e, kind, hdr in loops:
            if s < off < e and (best is None or s > best[0]):
                best = (s, e, kind, hdr)
        return best

    def in_promise_all(hdr):
        window = src[max(0, hdr - 120):hdr]
        return re.search(r"Promise\.(all|allSettled)\s*\(\s*[\w$.]*\s*$", window) is not None

    flagged_lines = set()

    # --- queries / calls inside loops ---------------------------------------------------
    query_hits = []
    for m in REPO_CALL.finditer(src):
        if is_repo_call(m):
            query_hits.append((m.start(), f"{m.group(2)}.{m.group(3)}()", m.group(3)))
    for m in QB_TERMINAL.finditer(src):
        query_hits.append((m.start(), f"QueryBuilder.{m.group(1)}()", m.group(1)))
    for m in QB_EXECUTE.finditer(src):
        if "createQueryBuilder" in src[max(0, m.start() - 1500):m.start()]:
            query_hits.append((m.start(), "QueryBuilder.execute()", "execute"))

    for off, label, method in query_hits:
        loop = enclosing_loop(off)
        if not loop:
            continue
        s, e, kind, hdr = loop
        loop_line = lm.line(hdr)
        if kind in ("map", "flatMap") and in_promise_all(hdr):
            rule = "query-in-parallel-map"
            detail = f"{label} per element inside Promise.all(... .{kind}()) at line {loop_line}: N parallel queries competing for the pool"
        elif method in WRITE_METHODS:
            rule = "write-in-loop"
            detail = f"{label} per element inside {kind} loop at line {loop_line}: consider a bulk insert/update"
        else:
            rule = "query-in-loop"
            detail = f"{label} inside {kind} loop at line {loop_line}: possible N+1 — establish N and path frequency"
        add(rule, off, detail, {"loop_line": loop_line, "loop_kind": kind})
        flagged_lines.add(lm.line(off))

    for m in SERVICE_CALL.finditer(src):
        loop = enclosing_loop(m.start())
        if loop and lm.line(m.start()) not in flagged_lines:
            add("service-call-in-loop", m.start(),
                f"this.{m.group(1)}.{m.group(2)}() awaited inside {loop[2]} loop at line {lm.line(loop[3])}: follow it — may issue queries/HTTP per element",
                {"loop_line": lm.line(loop[3])})
            flagged_lines.add(lm.line(m.start()))
    for m in HTTP_CALL.finditer(src):
        loop = enclosing_loop(m.start())
        if loop and lm.line(m.start()) not in flagged_lines:
            add("http-in-loop", m.start(), f"HTTP call inside {loop[2]} loop at line {lm.line(loop[3])}",
                {"loop_line": lm.line(loop[3])})
            flagged_lines.add(lm.line(m.start()))
    for m in CACHE_CALL.finditer(src):
        loop = enclosing_loop(m.start())
        if loop and lm.line(m.start()) not in flagged_lines:
            add("cache-call-in-loop", m.start(), f"cache {m.group(1)}() per element (consider MGET/pipeline)",
                {"loop_line": lm.line(loop[3])})
            flagged_lines.add(lm.line(m.start()))
    for m in re.finditer(r"\bawait\b", src):
        loop = enclosing_loop(m.start())
        if loop and loop[2] in ("for", "while") and lm.line(m.start()) not in flagged_lines:
            add("await-in-loop", m.start(),
                f"sequential await inside {loop[2]} loop at line {lm.line(loop[3])}: check independence before suggesting concurrency",
                {"loop_line": lm.line(loop[3])})
            flagged_lines.add(lm.line(m.start()))

    # --- unbounded reads ------------------------------------------------------------------
    for m in REPO_CALL.finditer(src):
        if not is_repo_call(m) or m.group(3) not in ("find", "findAndCount", "findBy", "findAndCountBy"):
            continue
        paren = src.find("(", m.end() - 1)
        args = src[paren:match_bracket(src, paren) + 1]
        if m.group(3) in ("findBy", "findAndCountBy") or not re.search(r"\b(take|limit)\s*:", args):
            add("unbounded-find", m.start(), f"{m.group(2)}.{m.group(3)}() without take/limit — bounded by data?")
    for m in QB_TERMINAL.finditer(src):
        if m.group(1) not in ("getMany", "getRawMany", "getManyAndCount", "getRawAndEntities"):
            continue
        start = src.rfind("createQueryBuilder", max(0, m.start() - 4000), m.start())
        if start == -1:
            continue
        chain = src[start:m.start()]
        if not re.search(r"\.\s*(take|limit)\s*\(", chain):
            add("unbounded-querybuilder", m.start(), f"QueryBuilder.{m.group(1)}() without take()/limit() — bounded by data?")

    for m in OFFSET.finditer(src):
        add("offset-pagination", m.start(), "offset pagination: fine for shallow pages, costly for deep pages / infinite scroll")

    # --- entity relations -------------------------------------------------------------------
    for m in EAGER.finditer(src):
        add("eager-relation", m.start(), "eager relation: loaded on every find of this entity")
    if RELATION_DECORATOR.search(src):
        for m in LAZY_FLAG.finditer(src):
            add("lazy-relation", m.start(), "lazy relation: hidden query on each access")
        for m in PROMISE_PROP.finditer(src):
            window = src[max(0, m.start() - 400):m.start()]
            if RELATION_DECORATOR.search(window.split(";")[-1]):
                add("lazy-relation", m.start(), f"lazy relation '{m.group(1)}' (Promise<…>): hidden query on access, N+1 in loops/serialization")

    # --- Node.js runtime ------------------------------------------------------------------
    for m in SYNC_OPS.finditer(src):
        add("sync-blocking-call", m.start(), f"{m.group(1)}() blocks the event loop — fine at bootstrap, costly per request")
    for m in DEEP_CLONE.finditer(src):
        add("deep-clone", m.start(), "deep clone — costly for large objects in hot paths")
    for m in PROMISE_ALL_MAP.finditer(src):
        add("promise-all-map", m.start(), f"Promise.{m.group(1)} over {m.group(2)}.map(): unbounded concurrency if {m.group(2)} is data-driven")

    # --- Redis / Nest / TypeORM config ------------------------------------------------------
    for m in REDIS_KEYS.finditer(src):
        add("redis-keys", m.start(), "Redis KEYS blocks the server — use SCAN")
    for m in REQUEST_SCOPE.finditer(src):
        add("request-scoped-provider", m.start(), "request-scoped provider: its dependency chain is instantiated per request")
    for m in SYNCHRONIZE.finditer(src):
        add("synchronize-true", m.start(), "TypeORM synchronize: true — must be off outside local dev")
    for m in LOGGING_ALL.finditer(src):
        add("logging-all", m.start(), "TypeORM logs every query — check which environments use this config")
    for m in re.finditer(r"@UseInterceptors\s*\([^)]*CacheInterceptor|APP_INTERCEPTOR[\s\S]{0,80}CacheInterceptor", src):
        add("cache-interceptor", m.start(), "CacheInterceptor keys by URL by default — verify user/tenant isolation for this route")

    # --- sequential independent awaited queries -------------------------------------------
    lines = src.split("\n")
    for i, ln in enumerate(lines[:-1]):
        a = SEQ_QUERY.search(ln)
        if not a or not a.group(1):
            continue
        j = i + 1
        while j < len(lines) and not lines[j].strip():
            j += 1
        b = SEQ_QUERY.search(lines[j]) if j < len(lines) else None
        if b and b.group(1) and not re.search(r"\b" + re.escape(a.group(1)) + r"\b", lines[j]) and (i + 1) not in flagged_lines:
            add("sequential-independent-queries", lm.starts[i],
                f"'{a.group(1)}' and '{b.group(1)}' are awaited one after another with no visible data dependency (line {j + 1}): "
                "latency adds up — check transaction/ordering before suggesting Promise.all")
    qr = list(QUERY_RUNNER.finditer(src))
    if qr and len(re.findall(r"\.release\s*\(", src)) < len(qr):
        for m in qr:
            add("query-runner-release", m.start(), "createQueryRunner() count exceeds release() count in file — check release() in finally")
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("path")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--include-tests", action="store_true")
    ap.add_argument("--rules", help="comma-separated subset of rules")
    a = ap.parse_args(argv)
    rules = set(a.rules.split(",")) if a.rules else None
    root = os.path.abspath(a.path)
    results = []
    for f in iter_source_files(root, a.include_tests):
        for item in scan_file(f, rules):
            item["file"] = os.path.relpath(item["file"], root if os.path.isdir(root) else os.path.dirname(root))
            results.append(item)
    if a.json:
        json.dump({"root": root, "note": "candidates only — verify each before reporting",
                   "summary": dict(Counter(r["rule"] for r in results)), "candidates": results}, sys.stdout, indent=2)
        print()
        return 0
    if not results:
        print("No candidates.")
        return 0
    by_rule = {}
    for r in results:
        by_rule.setdefault(r["rule"], []).append(r)
    order = {"high": 0, "medium": 1, "low": 2}
    for rule in sorted(by_rule, key=lambda k: (order[SEVERITY[k]], k)):
        items = by_rule[rule]
        print(f"\n## {rule} [{SEVERITY[rule]}] — {len(items)}")
        for r in items:
            print(f"  {r['file']}:{r['line']}  {r['detail']}\n      {r['snippet']}")
    print(f"\n{len(results)} candidates. Candidates are leads, not findings — verify each.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
