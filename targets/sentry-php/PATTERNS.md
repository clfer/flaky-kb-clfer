# Flaky-test patterns: getsentry/sentry-php

Seen in this target. Patterns that hold for any target: `PATTERNS.md` at the repository's root (its section 1 gives the
format of a row). `flaky_scan.py candidates` matches the rows of both.

## 1. Classification patterns

| Signature | Cause | Usual fix |
|---|---|---|
| `'insufficient_data' => 1` where no client report is expected, or one Excimer sample too many, in `ContinuousProfilerTest`, 2026-11..12 | Excimer takes its first sample after a random part of its 10.1 ms period, so a sample can fall in any window, however short, while the profiler runs (sen-01, `repro/excimer-first-sample/README.md`) | never expect "no sample yet": start with `new ContinuousProfiler(1)` before a client is bound, so that each early sample is discarded at once, then `onClientBound()` |
| `Expectation failed for method name is "captureEvent" when invoked 1 time(s)`, called 0 times, in a test with `traces_sample_rate` 1 | product bug: `sample_rand` was rounded to 6 decimals and could be 1.0, so the transaction was not sampled, about once in 2 million (sen-02, `repro/sample-rand-rounding/README.md`) | cut off the decimals instead of rounding |
