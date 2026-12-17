#!/usr/bin/env python3
"""Inventory of indexes DECLARED in a TypeORM codebase (migrations, .sql files, entity decorators).

Declared is not actual: hand-made or dropped indexes on the real database are invisible here.
Reports per table: indexes, primary/unique keys, FK columns, FK columns with no index whose
leading column matches, redundant (prefix-duplicate) indexes, and DRIFT between entity
decorators and migrations. Read-only; stdlib only.

Drift matters because environments built from migrations (synchronize: false) only have the
migration indexes, while environments using synchronize: true follow the entities, so the same
query can have different plans in different environments.

Usage:
  index_inventory.py <service-root> [--json] [--table course_track]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from tsparse import LineMap, iter_source_files, match_bracket, strip_comments  # noqa: E402

IDENT = r'"?(?:\w+"?\.)?"?(\w+)"?'
CREATE_INDEX = re.compile(
    r"CREATE\s+(UNIQUE\s+)?INDEX\s+(?:CONCURRENTLY\s+)?(?:IF\s+NOT\s+EXISTS\s+)?\"?(\w+)\"?\s+ON\s+(?:ONLY\s+)?"
    + IDENT + r"\s*(?:USING\s+(\w+)\s*)?\(",
    re.I,
)
DROP_INDEX = re.compile(r"DROP\s+INDEX\s+(?:CONCURRENTLY\s+)?(?:IF\s+EXISTS\s+)?" + IDENT, re.I)
ALTER_TABLE = re.compile(r"ALTER\s+TABLE\s+(?:ONLY\s+)?(?:IF\s+EXISTS\s+)?" + IDENT, re.I)
CREATE_TABLE = re.compile(r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?" + IDENT + r"\s*\(", re.I)
PK = re.compile(r"PRIMARY\s+KEY\s*\(([^)]*)\)", re.I)
UNIQUE_C = re.compile(r"(?:CONSTRAINT\s+\"?(\w+)\"?\s+)?UNIQUE\s*\(([^)]*)\)", re.I)
FK = re.compile(r"FOREIGN\s+KEY\s*\(([^)]*)\)\s*REFERENCES\s+" + IDENT, re.I)
TABLE_INDEX = re.compile(r"createIndex\s*\(\s*['\"`](\w+)['\"`]\s*,\s*new\s+TableIndex\s*\(", re.I)

ENTITY = re.compile(r"@Entity\s*\(")
CLASS = re.compile(r"\bclass\s+(\w+)")
PROP = re.compile(r"^\s*(?:@[\s\S]*?\)\s*)*(?:public\s+|readonly\s+)*(\w+)\s*[?!]?\s*:", re.M)


def norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def snake(name: str) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()


def cols(text: str) -> list[str]:
    out = []
    for part in text.split(","):
        part = part.strip().strip("'\"`").strip()
        if not part:
            continue
        m = re.match(r'"?([\w]+)"?(\s+(?:ASC|DESC))?', part, re.I)
        out.append((m.group(1) + (m.group(2) or "").upper()) if m and re.fullmatch(r'"?\w+"?(\s+(ASC|DESC))?(\s+NULLS\s+(FIRST|LAST))?', part, re.I) else part)
    return out


class Inventory:
    def __init__(self):
        self.tables: dict[str, dict] = {}

    def t(self, name: str) -> dict:
        key = norm(name)
        if key not in self.tables:
            self.tables[key] = {"table": name, "indexes": [], "fk_columns": [], "dropped": [], "entity": None}
        return self.tables[key]

    def add_index(self, table, name, columns, unique, source, kind="index", method=None, where=None,
                  origin="migration"):
        self.t(table)["indexes"].append({k: v for k, v in {
            "name": name, "columns": columns, "unique": unique, "kind": kind, "method": method,
            "where": where, "source": source}.items() if v not in (None, False)}
            | {"unique": bool(unique), "origins": [origin]})


def scan_sql_text(inv: Inventory, text: str, path: str, lm: LineMap):
    for m in CREATE_INDEX.finditer(text):
        paren = text.find("(", m.end() - 1)
        close = match_bracket(text, paren)
        rest = text[close + 1:close + 200]
        where = re.match(r"\s*WHERE\s+([^;`]+?)\s*(?:`|;|\n|$)", rest, re.I)
        inv.add_index(m.group(3), m.group(2), cols(text[paren + 1:close]), bool(m.group(1)),
                      f"{path}:{lm.line(m.start())}", method=m.group(4), where=where.group(1).strip() if where else None)
    for m in DROP_INDEX.finditer(text):
        for t in inv.tables.values():
            for ix in t["indexes"]:
                if ix.get("name") == m.group(1):
                    t["dropped"].append(m.group(1))
    for m in CREATE_TABLE.finditer(text):
        paren = text.find("(", m.end() - 1)
        body = text[paren:match_bracket(text, paren)]
        handle_constraints(inv, m.group(1), body, path, lm, m.start())
        # inline column-level PRIMARY KEY / UNIQUE
        for cm in re.finditer(r'"?(\w+)"?\s+[\w ()]+?\s+PRIMARY\s+KEY', body, re.I):
            inv.add_index(m.group(1), None, [cm.group(1)], True, f"{path}:{lm.line(m.start())}", kind="primary")
    for m in ALTER_TABLE.finditer(text):
        end = text.find(";", m.end())
        end = text.find("`", m.end()) if end == -1 else min(end, text.find("`", m.end()) if text.find("`", m.end()) != -1 else end)
        handle_constraints(inv, m.group(1), text[m.end():end if end != -1 else len(text)], path, lm, m.start())


def handle_constraints(inv, table, body, path, lm, off):
    src = f"{path}:{lm.line(off)}"
    for m in PK.finditer(body):
        inv.add_index(table, None, cols(m.group(1)), True, src, kind="primary")
    for m in UNIQUE_C.finditer(body):
        inv.add_index(table, m.group(1), cols(m.group(2)), True, src, kind="unique-constraint")
    for m in FK.finditer(body):
        for c in cols(m.group(1)):
            inv.t(table)["fk_columns"].append({"column": c, "references": m.group(2), "source": src})


def scan_table_index(inv, text, path, lm):
    for m in TABLE_INDEX.finditer(text):
        paren = text.find("(", m.end() - 1)
        body = text[paren:match_bracket(text, paren)]
        cn = re.search(r"columnNames\s*:\s*\[([^\]]*)\]", body)
        name = re.search(r"name\s*:\s*['\"`](\w+)", body)
        if cn:
            inv.add_index(m.group(1), name.group(1) if name else None, cols(cn.group(1)),
                          bool(re.search(r"isUnique\s*:\s*true", body)), f"{path}:{lm.line(m.start())}")


def scan_entity(inv, src, path, lm):
    m = ENTITY.search(src)
    if not m:
        return
    paren = src.find("(", m.start())
    args = src[paren:match_bracket(src, paren) + 1]
    named = re.search(r"^\(\s*['\"`](\w+)['\"`]|name\s*:\s*['\"`](\w+)['\"`]", args)
    cm = CLASS.search(src, m.end())
    if not cm:
        return
    table = (named.group(1) or named.group(2)) if named else snake(cm.group(1))
    t = inv.t(table)
    t["entity"] = {"class": cm.group(1), "file": path, "table_name_assumed": not named}
    src_ref = lambda off: f"{path}:{lm.line(off)}"  # noqa: E731

    # property -> column name map
    colmap = {}
    for dm in re.finditer(r"@(?:Column|PrimaryGeneratedColumn|PrimaryColumn|CreateDateColumn|UpdateDateColumn|DeleteDateColumn)\s*\(", src):
        p = src.find("(", dm.start())
        close = match_bracket(src, p)
        a = src[p:close + 1]
        pm = re.match(r"[\s\S]*?\)\s*(?:@[\s\S]*?\)\s*)*(?:public\s+|readonly\s+)*(\w+)\s*[?!]?\s*:", src[p:p + 600])
        if not pm:
            continue
        prop = pm.group(1)
        nm = re.search(r"name\s*:\s*['\"`](\w+)", a)
        colmap[prop] = nm.group(1) if nm else prop
        if dm.group(0).startswith("@Primary"):
            inv.add_index(table, None, [colmap[prop]], True, src_ref(dm.start()), kind="primary", origin="entity")
        if re.search(r"unique\s*:\s*true", a):
            inv.add_index(table, None, [colmap[prop]], True, src_ref(dm.start()), kind="unique-column",
                          origin="entity")

    def col_of(prop):
        return colmap.get(prop, prop)

    for im in re.finditer(r"@(Index|Unique)\s*\(", src):
        p = src.find("(", im.start())
        close = match_bracket(src, p)
        a = src[p + 1:close]
        name = re.match(r"\s*['\"`](\w+)['\"`]", a)
        arr = re.search(r"\[([^\]]*)\]", a)
        unique = im.group(1) == "Unique" or bool(re.search(r"unique\s*:\s*true", a))
        where = re.search(r"where\s*:\s*['\"`]([^'\"`]+)", a)
        if arr:
            columns = [col_of(c) for c in cols(arr.group(1))]
        else:  # property-level decorator
            pm = re.match(r"\s*(?:@[\s\S]*?\)\s*)*(?:public\s+|readonly\s+)*(\w+)\s*[?!]?\s*:", src[close + 1:close + 600])
            if not pm:
                continue
            columns = [col_of(pm.group(1))]
        inv.add_index(table, name.group(1) if name else None, columns, unique, src_ref(im.start()),
                      kind="decorator", where=where.group(1) if where else None, origin="entity")

    for rm in re.finditer(r"@(ManyToOne|OneToOne)\s*\(", src):
        p = src.find("(", rm.start())
        close = match_bracket(src, p)
        tail = src[close + 1:close + 600]
        jc = re.match(r"\s*(?:@(?!JoinColumn)\w+\s*\([\s\S]*?\)\s*)*@JoinColumn\s*\(([\s\S]*?)\)\s*(?:@[\s\S]*?\)\s*)*(\w+)\s*[?!]?\s*:", tail)
        if rm.group(1) == "OneToOne" and not jc:
            continue  # inverse side of a one-to-one holds no column
        pm = re.match(r"\s*(?:@[\s\S]*?\)\s*)*(?:public\s+|readonly\s+)*(\w+)\s*[?!]?\s*:", tail)
        prop = jc.group(2) if jc else (pm.group(1) if pm else None)
        if not prop:
            continue
        nm = re.search(r"name\s*:\s*['\"`](\w+)", jc.group(1)) if jc else None
        column = nm.group(1) if nm else prop + "Id"
        t["fk_columns"].append({"column": column, "relation": prop, "source": src_ref(rm.start()),
                                "column_name_assumed": nm is None})


def col_key(c: str) -> str:
    return norm(re.sub(r"\s+(ASC|DESC)(\s+NULLS\s+(FIRST|LAST))?$", "", c.strip(), flags=re.I))


def where_key(w):
    return re.sub(r"[\s\"'`()]", "", w).lower() if w else None


def leading(ix):
    return norm(re.sub(r"\s+(ASC|DESC)$", "", ix["columns"][0], flags=re.I)) if ix["columns"] else ""


def analyse(inv: Inventory):
    for t in inv.tables.values():
        live, seen_sig = [], {}
        for ix in t["indexes"]:
            if ix.get("name") in t["dropped"]:
                continue
            key = (tuple(col_key(c) for c in ix["columns"]), ix["unique"], where_key(ix.get("where")))
            if key in seen_sig:  # same index declared in migration and entity
                kept = seen_sig[key]
                kept.setdefault("also_declared_in", []).append(ix["source"])
                kept["origins"] = sorted(set(kept["origins"]) | set(ix["origins"]))
                continue
            seen_sig[key] = ix
            live.append(ix)
        t["indexes"] = live
        leads = {leading(ix) for ix in live}
        seen = set()
        t["unindexed_fk_columns"] = []
        for fk in t["fk_columns"]:
            key = norm(fk["column"])
            if key in seen:
                continue
            seen.add(key)
            if key not in leads:
                t["unindexed_fk_columns"].append(fk["column"])
        redundant = []
        sig = lambda ix: [norm(c) for c in ix["columns"]]  # noqa: E731
        for a in live:
            for b in live:
                if a is b or a.get("where") or b.get("where") or a.get("unique"):
                    continue
                sa, sb = sig(a), sig(b)
                if len(sa) <= len(sb) and sb[:len(sa)] == sa and (sa != sb or id(a) < id(b)):
                    redundant.append({"index": a.get("name") or a["columns"], "covered_by": b.get("name") or b["columns"],
                                      "note": "identical" if sa == sb else "prefix of a wider index"})
        t["redundant_candidates"] = redundant


def analyse_drift(inv: Inventory) -> dict:
    """Compare entity-declared indexes with migration-declared ones, per table."""
    has_migrations = any("migration" in ix["origins"] for t in inv.tables.values() for ix in t["indexes"])
    if not has_migrations:
        return {"checked": False, "reason": "no migration indexes found — drift check skipped"}
    summary = {"checked": True, "tables_with_drift": []}
    for t in inv.tables.values():
        drift = {"table_missing_from_migrations": False, "entity_only": [], "migration_only": []}
        if t["entity"]:
            in_migrations = [ix for ix in t["indexes"] if "migration" in ix["origins"]]
            if not in_migrations:
                drift["table_missing_from_migrations"] = True
            else:
                for ix in t["indexes"]:
                    if ix["origins"] == ["entity"]:
                        drift["entity_only"].append(_drift_item(ix))
                    elif ix["origins"] == ["migration"] and ix["kind"] not in ("primary", "unique-constraint"):
                        drift["migration_only"].append(_drift_item(ix))
        t["drift"] = drift
        if drift["table_missing_from_migrations"] or drift["entity_only"] or drift["migration_only"]:
            summary["tables_with_drift"].append(t["table"])
    summary["tables_with_drift"].sort()
    return summary


def _drift_item(ix):
    return {k: ix[k] for k in ("name", "columns", "unique", "where", "kind", "source") if ix.get(k) not in (None,)}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("root")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--table")
    a = ap.parse_args(argv)
    root = os.path.abspath(a.root)
    inv = Inventory()
    files = list(iter_source_files(root))
    files += [os.path.join(d, f) for d, dn, fs in os.walk(root) for f in fs if f.endswith(".sql")
              and "node_modules" not in d]
    # migrations sorted by name (timestamp prefix) so DROP after CREATE is honoured
    for path in sorted(files, key=lambda p: (0 if "migration" in p.lower() else 1, os.path.basename(p))):
        raw = open(path, encoding="utf-8", errors="replace").read()
        src = raw if path.endswith(".sql") else strip_comments(raw)
        lm = LineMap(raw)
        rel = os.path.relpath(path, root)
        is_migration = path.endswith(".sql") or "MigrationInterface" in src or re.search(r"(^|/)migrations?/", rel.replace(os.sep, "/"))
        if is_migration and re.search(r"CREATE\s+(UNIQUE\s+)?INDEX|FOREIGN\s+KEY|PRIMARY\s+KEY|UNIQUE\s*\(", src, re.I):
            scan_sql_text(inv, src, rel, lm)
        if is_migration and "TableIndex" in src:
            scan_table_index(inv, src, rel, lm)
        if "@Entity" in src:
            scan_entity(inv, src, rel, lm)
    analyse(inv)
    drift = analyse_drift(inv)
    tables = sorted(inv.tables.values(), key=lambda t: t["table"])
    if a.table:
        tables = [t for t in tables if norm(t["table"]) == norm(a.table)]
    if a.json:
        json.dump({"root": root, "note": "declared indexes only — actual database may differ",
                   "drift": drift, "tables": tables},
                  sys.stdout, indent=2)
        print()
        return 0
    for t in tables:
        ent = t["entity"]
        print(f"\n## {t['table']}" + (f"  (entity {ent['class']}{', table name assumed' if ent['table_name_assumed'] else ''})" if ent else ""))
        for ix in t["indexes"]:
            flag = "UNIQUE " if ix["unique"] else ""
            print(f"  - {flag}{ix['kind']} {ix.get('name') or ''} ({', '.join(ix['columns'])})"
                  + (f" WHERE {ix['where']}" if ix.get("where") else "") + f"   [{ix['source']}]")
        if t["unindexed_fk_columns"]:
            print(f"  ! FK columns without a leading index: {', '.join(t['unindexed_fk_columns'])}")
        for r in t["redundant_candidates"]:
            print(f"  ? possibly redundant: {r['index']} — {r['note']} {r['covered_by']}")
        d = t.get("drift") or {}
        if d.get("table_missing_from_migrations"):
            print("  ≠ DRIFT: entity has no CREATE TABLE/indexes in any migration — environments built from migrations may lack this table")
        for ix in d.get("entity_only", []):
            print(f"  ≠ DRIFT entity-only: {ix.get('name') or '(unnamed)'} ({', '.join(ix['columns'])})"
                  + (f" WHERE {ix['where']}" if ix.get("where") else "")
                  + f" [{ix['source']}] — not in any migration; missing where synchronize is off")
        for ix in d.get("migration_only", []):
            print(f"  ≠ DRIFT migration-only: {ix.get('name') or '(unnamed)'} ({', '.join(ix['columns'])})"
                  + f" [{ix['source']}] — not declared in the entity; synchronize: true may drop it")
    if drift["checked"]:
        n = len(drift["tables_with_drift"])
        print(f"\nDrift check: {n} table(s) with entity/migration differences" + (f": {', '.join(drift['tables_with_drift'])}" if n else ""))
    else:
        print(f"\nDrift check: {drift['reason']}")
    print("Declared indexes only — the actual database may differ.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
