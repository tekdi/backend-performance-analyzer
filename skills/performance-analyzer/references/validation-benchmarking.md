# Mode D — Validation and benchmarking

Purpose: decide, from real measurements, whether an optimisation helped.

**Never fabricate a number.** Every value in the comparison table must come from a file or
output the user supplied (or a query you ran with permission), cited by source. Missing →
"not measured".

## Accepted evidence

Application logs (request duration), TypeORM query logs, `pg_stat_statements` snapshots,
`EXPLAIN (ANALYZE, BUFFERS)` outputs, slow-query logs, JMeter `.jtl`/CSV, k6 JSON summaries,
autocannon output, APM exports (Datadog/New Relic/Elastic/OpenTelemetry), CloudWatch /
Performance Insights exports, Redis `INFO stats`.

## Comparability checklist — check before comparing

- Same endpoint(s), same request mix, same parameters/tenant/data size.
- Same environment and instance size; same build mode (no debug logging in one run only).
- Same load profile (concurrency, duration, ramp-up), warm-up excluded or equal.
- Same cache state (both cold or both warm).
- Enough samples: report count; prefer p50/p95/p99 over averages; note variance.
- `pg_stat_statements`: compare **deltas** between snapshots, normalised per call; note any
  `pg_stat_statements_reset()` between them.

If a check fails, still compare, but mark the result **inconclusive** and say which check failed.

## Comparison table

| Metric | Before | After | Change | Source |
|---|---|---|---|---|
| API p50 / p95 / p99 | | | | |
| Throughput (req/s) at the same error rate | | | | |
| DB queries per request | | | | |
| DB execution time (total / mean per call) | | | | |
| Rows scanned / buffers read | | | | |
| Cache hit ratio | | | | |
| Memory (RSS / heap) | | | | |
| Error rate | | | | |

Verdict: **Improved** / **No significant change** / **Regressed** / **Inconclusive** — with the
reasoning, and any metric that moved the wrong way (e.g. latency down but write latency up after
an index).

## Baselines

If the user wants a baseline saved for later comparison, write the raw evidence they supplied
plus a short `baseline.md` (date, commit SHA, environment, load profile) into
`perf-reports/baselines/<date>-<endpoint>/` — only with their agreement.

## Helping the user measure (instructions, not actions)

- Query count per request: enable TypeORM `logging: ['query']` locally and count, or take
  `pg_stat_statements` `calls` deltas on QA around a single request.
- Latency: `autocannon -c 10 -d 30 <url>` or k6 with a fixed scenario, before and after,
  same machine.
- Event loop / CPU: `node --cpu-prof`, clinic.js, `monitorEventLoopDelay`.
The user runs these; you don't start load tests on your own.
