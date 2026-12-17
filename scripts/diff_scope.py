#!/usr/bin/env python3
"""Scope a branch diff for performance review. Read-only git commands only.

Reports: base/merge-base, changed files, changed line ranges, enclosing methods of changed lines,
performance-relevant added/removed lines (queries, loops, relations, pagination, cache, HTTP,
transactions), and call sites of changed methods across the repo.

Usage:
  diff_scope.py [--base develop] [--repo .] [--include-worktree] [--json]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from tsparse import SOURCE_EXT  # noqa: E402

SIGNALS = [
    ("query", re.compile(r"\.(find\w*|count\w*|save|insert|update|upsert|delete|softDelete|remove|query|getMany|getOne|getRawMany|getRawOne|getManyAndCount|getCount|execute|createQueryBuilder)\s*\(")),
    ("loop", re.compile(r"\bfor\s*\(|\bwhile\s*\(|\.(forEach|map|flatMap|reduce)\s*\(")),
    ("relations", re.compile(r"\brelations\s*:|leftJoin\w*\(|innerJoin\w*\(|\beager\s*:|\blazy\s*:|@(ManyToOne|OneToMany|ManyToMany|OneToOne)\b")),
    ("filter-sort", re.compile(r"\.(where|andWhere|orWhere|orderBy|addOrderBy|groupBy|having)\s*\(|\b(where|order)\s*:")),
    ("pagination", re.compile(r"\b(take|skip|limit|offset)\b")),
    ("aggregation", re.compile(r"\b(COUNT|SUM|AVG|GROUP BY|DISTINCT)\b|\.(count|sum|average)\s*\(", re.I)),
    ("cache", re.compile(r"cache|redis|CacheInterceptor|@CacheKey|@CacheTTL", re.I)),
    ("http", re.compile(r"\b(axios|httpService|HttpService|fetch)\b")),
    ("transaction", re.compile(r"transaction\s*\(|startTransaction|createQueryRunner|@Transaction")),
    ("concurrency", re.compile(r"Promise\.(all|allSettled|race)|p-limit|pLimit")),
    ("sync-io", re.compile(r"\w+Sync\s*\(|JSON\.(parse|stringify)")),
    ("index-ddl", re.compile(r"@Index\b|CREATE\s+(UNIQUE\s+)?INDEX|DROP\s+INDEX|TableIndex", re.I)),
    ("scope", re.compile(r"Scope\.REQUEST")),
    ("pool-config", re.compile(r"\b(poolSize|max|statement_timeout|connectionTimeoutMillis|idleTimeoutMillis|maxQueryExecutionTime)\s*:")),
]
METHOD_HEADER = re.compile(
    r"^\s*(?:@\w+[^\n]*\n\s*)*(?:(?:public|private|protected|static|async|override|readonly)\s+)*"
    r"(?:(?:async\s+)?function\s*\*?\s*(\w+)|(\w+)\s*(?:<[^>]*>)?\s*\([^;{]*\)\s*(?::\s*[^{;=]+)?\{|"
    r"(?:const|let)\s+(\w+)\s*=\s*(?:async\s*)?(?:\([^)]*\)|\w+)\s*(?::\s*[^=]+)?=>)"
)
NOT_METHODS = {"if", "for", "while", "switch", "catch", "return", "function", "constructor", "super", "else", "do"}
GENERIC = {"get", "set", "find", "findOne", "save", "update", "create", "delete", "remove", "handle", "execute",
           "run", "process", "transform", "validate", "map", "toJSON", "onModuleInit", "use", "canActivate", "intercept"}


def git(repo, *args, check=True):
    r = subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True)
    if check and r.returncode != 0:
        raise SystemExit(f"git {' '.join(args)} failed: {r.stderr.strip()}")
    return r.stdout


def resolve_base(repo, base):
    candidates = [base] if base else ["develop", "origin/develop", "main", "origin/main", "master", "origin/master"]
    for c in candidates:
        if subprocess.run(["git", "-C", repo, "rev-parse", "--verify", "--quiet", c + "^{commit}"],
                          capture_output=True).returncode == 0:
            return c
    raise SystemExit(f"base branch not found (tried {', '.join(candidates)}); pass --base")


def parse_diff(text):
    files = {}
    cur = None
    old_ln = new_ln = 0
    for line in text.splitlines():
        if line.startswith("diff --git"):
            cur = None
        elif line.startswith("+++ "):
            path = line[4:]
            path = None if path == "/dev/null" else path[2:] if path.startswith("b/") else path
            if path:
                cur = files.setdefault(path, {"path": path, "hunks": [], "added": [], "removed": []})
        elif line.startswith("--- ") and cur is None:
            pass
        elif line.startswith("@@") and cur is not None:
            m = re.match(r"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", line)
            old_ln, new_ln = int(m.group(1)), int(m.group(3))
            cur["hunks"].append({"old_start": old_ln, "old_len": int(m.group(2) or 1),
                                 "new_start": new_ln, "new_len": int(m.group(4) if m.group(4) is not None else 1)})
        elif cur is not None and line.startswith("+") and not line.startswith("+++"):
            cur["added"].append((new_ln, line[1:]))
            new_ln += 1
        elif cur is not None and line.startswith("-") and not line.startswith("---"):
            cur["removed"].append((old_ln, line[1:]))
            old_ln += 1
        elif cur is not None and line.startswith(" "):
            old_ln += 1
            new_ln += 1
    return files


def enclosing_method(lines, lineno):
    """Nearest method-like header above lineno with smaller indentation."""
    if not lines or lineno < 1:
        return None
    target = lines[min(lineno, len(lines)) - 1]
    indent = len(target) - len(target.lstrip()) if target.strip() else 10**6
    for i in range(min(lineno, len(lines)) - 1, -1, -1):
        ln = lines[i]
        if not ln.strip():
            continue
        ind = len(ln) - len(ln.lstrip())
        if ind > indent and i != lineno - 1:
            continue
        m = METHOD_HEADER.match(ln + ("{" if ln.rstrip().endswith(")") else ""))
        if m:
            name = next(g for g in m.groups() if g)
            if name not in NOT_METHODS:
                return {"name": name, "line": i + 1}
        if ind < indent:
            indent = ind
        if re.match(r"^\s*(export\s+)?(abstract\s+)?class\s+\w+", ln):
            return None
    return None


def signals(text):
    return [name for name, rx in SIGNALS if rx.search(text)]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base")
    ap.add_argument("--repo", default=".")
    ap.add_argument("--include-worktree", action="store_true", help="include uncommitted changes")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--max-callers", type=int, default=25)
    a = ap.parse_args(argv)
    repo = os.path.abspath(a.repo)
    top = git(repo, "rev-parse", "--show-toplevel").strip()
    head = git(repo, "rev-parse", "--abbrev-ref", "HEAD").strip()
    base = resolve_base(repo, a.base)
    mb = git(repo, "merge-base", base, "HEAD").strip()
    rng = [mb] if a.include_worktree else [mb, "HEAD"]
    diff = git(top, "diff", "-U0", "-M", "--no-color", *rng)
    files = parse_diff(diff)

    changed_methods = {}
    report_files = []
    for path, f in sorted(files.items()):
        is_src = path.endswith(SOURCE_EXT)
        new_text = ""
        if is_src:
            if a.include_worktree and os.path.exists(os.path.join(top, path)):
                new_text = open(os.path.join(top, path), encoding="utf-8", errors="replace").read()
            else:
                new_text = git(top, "show", f"HEAD:{path}", check=False)
        old_text = git(top, "show", f"{mb}:{path}", check=False) if is_src else ""
        new_lines, old_lines = new_text.splitlines(), old_text.splitlines()
        methods = {}
        for ln, _ in f["added"]:
            m = enclosing_method(new_lines, ln)
            if m:
                methods.setdefault(m["name"], {"name": m["name"], "line": m["line"], "side": "new"})
        for ln, _ in f["removed"]:
            m = enclosing_method(old_lines, ln)
            if m and m["name"] not in methods:
                methods[m["name"]] = {"name": m["name"], "line": m["line"], "side": "old-only"}
        sig_added = [{"line": ln, "signals": s, "text": t.strip()[:160]} for ln, t in f["added"] if (s := signals(t))]
        sig_removed = [{"old_line": ln, "signals": s, "text": t.strip()[:160]} for ln, t in f["removed"] if (s := signals(t))]
        for name in methods:
            changed_methods.setdefault(name, []).append(path)
        report_files.append({
            "path": path, "source": is_src, "status": "added" if not old_text and is_src else
            ("deleted" if not new_text and is_src else "modified"),
            "lines_added": len(f["added"]), "lines_removed": len(f["removed"]),
            "hunks": f["hunks"], "changed_methods": list(methods.values()),
            "perf_signals_added": sig_added, "perf_signals_removed": sig_removed,
        })

    callers = {}
    for name, paths in changed_methods.items():
        if name in GENERIC or len(name) < 4:
            callers[name] = {"skipped": "name too generic to grep reliably — trace callers manually"}
            continue
        rev = [] if a.include_worktree else ["HEAD"]
        out = git(top, "grep", "-n", "-E", rf"\.{re.escape(name)}\s*\(", *rev, "--", "*.ts", "*.js", check=False)
        hits = []
        for line in out.splitlines():
            line = line[5:] if line.startswith("HEAD:") else line
            p, ln, txt = (line.split(":", 2) + ["", ""])[:3]
            if "node_modules" in p or "/dist/" in p:
                continue
            hits.append({"file": p, "line": int(ln) if ln.isdigit() else ln, "text": txt.strip()[:140]})
        callers[name] = {"defined_in": paths, "count": len(hits), "sites": hits[:a.max_callers]}

    result = {"repo": top, "head": head, "base": base, "merge_base": mb,
              "includes_worktree": a.include_worktree, "files": report_files, "callers": callers,
              "note": "inspect whole methods and their callers, not just hunks"}
    if a.json:
        json.dump(result, sys.stdout, indent=2)
        print()
        return 0
    print(f"{head} vs {base} (merge-base {mb[:10]}){' + worktree' if a.include_worktree else ''}")
    print(f"{len(report_files)} files changed\n")
    for f in report_files:
        print(f"## {f['path']}  [{f['status']}] +{f['lines_added']} -{f['lines_removed']}")
        if f["changed_methods"]:
            print("   methods: " + ", ".join(f"{m['name']}@{m['line']}" + ("(removed)" if m["side"] == "old-only" else "")
                                          for m in f["changed_methods"]))
        for s in f["perf_signals_added"]:
            print(f"   + L{s['line']} [{','.join(s['signals'])}] {s['text']}")
        for s in f["perf_signals_removed"]:
            print(f"   - old L{s['old_line']} [{','.join(s['signals'])}] {s['text']}")
    print("\n## Callers of changed methods")
    for name, c in callers.items():
        if "skipped" in c:
            print(f"   {name}: {c['skipped']}")
        else:
            print(f"   {name}: {c['count']} call sites" + "".join(f"\n      {s['file']}:{s['line']}  {s['text']}" for s in c["sites"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
