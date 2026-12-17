"""Small, dependency-free helpers for scanning TypeScript/JavaScript source heuristically.

Not a parser. Good enough to strip comments, match brackets while skipping string literals,
and map offsets to line numbers. Every result built on this is a *candidate* for a human or
model to verify.
"""
from __future__ import annotations

import bisect
import os
import re
from typing import Iterator

SKIP_DIRS = {"node_modules", "dist", "build", "coverage", ".git", ".next", "out", "tmp"}
SOURCE_EXT = (".ts", ".js", ".mts", ".cts", ".mjs", ".cjs")
TEST_RE = re.compile(r"(\.spec\.|\.test\.|\.e2e-spec\.|/__tests__/|/test/|/tests/)")


def iter_source_files(root: str, include_tests: bool = False) -> Iterator[str]:
    if os.path.isfile(root):
        yield root
        return
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.startswith("."))
        for name in sorted(filenames):
            if not name.endswith(SOURCE_EXT) or name.endswith(".d.ts"):
                continue
            path = os.path.join(dirpath, name)
            rel = "/" + os.path.relpath(path, root).replace(os.sep, "/")
            if not include_tests and TEST_RE.search(rel):
                continue
            yield path


def strip_comments(src: str) -> str:
    """Replace // and /* */ comments with spaces, preserving offsets and newlines."""
    out = list(src)
    i, n = 0, len(src)
    while i < n:
        c = src[i]
        if c in "'\"`":
            i = skip_string(src, i)
            continue
        if src.startswith("//", i):
            j = src.find("\n", i)
            j = n if j == -1 else j
            for k in range(i, j):
                out[k] = " "
            i = j
            continue
        if src.startswith("/*", i):
            j = src.find("*/", i + 2)
            j = n if j == -1 else j + 2
            for k in range(i, j):
                if out[k] != "\n":
                    out[k] = " "
            i = j
            continue
        i += 1
    return "".join(out)


def skip_string(src: str, i: int) -> int:
    """Given src[i] is a quote, return the index just past the closing quote."""
    q = src[i]
    i += 1
    n = len(src)
    depth = 0  # for ${ } inside template literals
    while i < n:
        c = src[i]
        if c == "\\":
            i += 2
            continue
        if q == "`":
            if src.startswith("${", i):
                depth += 1
                i += 2
                continue
            if c == "}" and depth:
                depth -= 1
                i += 1
                continue
            if c == "`" and not depth:
                return i + 1
        elif c == q:
            return i + 1
        elif c == "\n":  # unterminated simple string; bail out
            return i
        i += 1
    return n


def match_bracket(src: str, i: int) -> int:
    """src[i] is an opening bracket; return index of its matching closer (or len(src)-1)."""
    pairs = {"(": ")", "{": "}", "[": "]"}
    stack = [pairs[src[i]]]
    j = i + 1
    n = len(src)
    while j < n:
        c = src[j]
        if c in "'\"`":
            j = skip_string(src, j)
            continue
        if c in pairs:
            stack.append(pairs[c])
        elif c in ")}]":
            if stack and c == stack[-1]:
                stack.pop()
                if not stack:
                    return j
        j += 1
    return n - 1


class LineMap:
    def __init__(self, src: str):
        self.starts = [0] + [m.end() for m in re.finditer(r"\n", src)]
        self.lines = src.split("\n")

    def line(self, offset: int) -> int:
        return bisect.bisect_right(self.starts, offset)

    def text(self, line: int) -> str:
        return self.lines[line - 1].strip() if 0 < line <= len(self.lines) else ""


def statement_start(src: str, i: int) -> int:
    """Rough start of the statement containing offset i (after previous ; { or })."""
    j = i
    while j > 0 and src[j - 1] not in ";{}":
        j -= 1
    return j
