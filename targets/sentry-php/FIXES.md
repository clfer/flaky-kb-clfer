# Finished fixes: getsentry/sentry-php

One line per fix in a final state (merged, closed, rejected, dropped, already fixed), newest id first. Open fixes are on the board only. Cause and usual fix: `PATTERNS.md`; repro notes: `repro/<slug>/` at the repository's root.

| Id | Test | Branch | Outcome | Notes |
|---|---|---|---|---|
| sen-01 | `ContinuousProfilerTest::testStopDiscardsProfileChunkWithOnlyIdleSamples` | master | merged 2026-12-28, [getsentry/sentry-php#2553](https://github.com/getsentry/sentry-php/pull/2553) | Test-only: Excimer's first sample comes after a random delay; any early sample is now discarded. `repro/excimer-first-sample` |
