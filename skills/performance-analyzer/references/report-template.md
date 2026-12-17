# Performance report template

## Grading

**Priority** — impact if real:

| Priority | Meaning |
|---|---|
| P0 – Critical | Strong evidence of a significant issue on a hot or growing path (or a cache isolation security issue) |
| P1 – High | Likely meaningful improvement |
| P2 – Medium | Optimisation opportunity |
| P3 – Low | Minor improvement or maintainability concern |

**Confidence** — strength of evidence:

| Confidence | Requires |
|---|---|
| Confirmed | Direct measurement (query logs, `EXPLAIN ANALYZE`, APM, benchmark) |
| High | The code alone proves the harm (no runtime facts needed), or an estimated plan shows the problem |
| Potential | The pattern is proven, but whether it matters depends on data size, traffic or caller-supplied N |
| Needs validation | Depends on runtime facts we don't have (data volume, traffic, hit rate) |

**Effort**: S (< ½ day) · M (≤ 2 days) · L (more, or cross-team).

The full grading rules, with category limits, P0 conditions and the ban on split grades, are in
`SKILL.md` → *Grading rules*. In short: one priority and one confidence per finding. P0 needs
proven significant impact or a correctness/security/availability defect. Index, event-loop and
caching-speed-up findings are Potential at most without a plan or measurement.

## Finding format

```
### F-NN — <short title>
Priority: P? · Confidence: ? · Effort: ? · Category: N+1 | SQL | Index | Cache | Node.js | API | Connections
Location: <file:line> (<method>)  [+ other affected locations]
Call path: <METHOD /path> → Controller.method → Service.method → repo call
Evidence: <what the code / plan / metric shows — cite it>
Execution condition: <N = …, path frequency, data size>
Impact: <as a function of N or as measured — never invented numbers>
Recommendation: <specific change; short code/SQL sketch if useful>
Risk of change: <correctness, consistency, write overhead, security>
Validation: <exact measurement to prove it>
```

## Report — modes A and B

```markdown
# Performance Report — <service> (<mode>) — <YYYY-MM-DD>

## 1. Executive summary
3–6 bullets: overall assessment, count of findings by priority, top 3 actions, evidence level
("static analysis only" / "QA EXPLAIN" / "runtime metrics").

## 2. Service overview
Stack and versions seen, endpoints in scope, DB/Redis/external dependencies, pool config,
evidence sources used and NOT used.

## 3. Critical findings (P0)
## 4. N+1 and query-count analysis
Table: endpoint | queries per request (formula) | finding
## 5. SQL analysis
## 6. Index analysis
Existing indexes (source: migrations | QA catalog), proposals, rejected proposals (and why).
## 7. Caching analysis
Table: endpoint | class | key | TTL basis | invalidation | risk
## 8. Node.js analysis
## 9. API analysis
Bottleneck class per endpoint (hypothesis | measured).
## 10. Connections and configuration
## 11. Recommendations — prioritised
Table: ID | title | priority | confidence | effort | owner (blank)
## 12. Validation plan
Per finding: metric, how to measure, exact EXPLAIN/queries to run on QA.
## 13. Limitations
What wasn't available (DB, runtime data, traffic), assumptions, data-size caveats,
lower-confidence observations.
```

## Report — mode C (diff)

```markdown
# Performance review — <branch> vs <base> (merge-base <sha>) — <YYYY-MM-DD>
Verdict: No performance concerns | Concerns — review recommended | Likely regression — address before merge
Scope: N files, M methods, K query changes

## Introduced
## Worsened
## Pre-existing (not caused by this diff)
## Checked, no concern
## Validation before merge
## Limitations
```

## Report — mode D (validation)

Use the comparison table and verdict from `validation-benchmarking.md`, with a source for every value.
