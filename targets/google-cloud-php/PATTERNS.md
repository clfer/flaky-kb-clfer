# Flaky-test patterns: googleapis/google-cloud-php

Seen in this target. Patterns that hold for any target: `PATTERNS.md` at the repository's root (its section 1 gives the
format of a row). `flaky_scan.py candidates` matches the rows of both.

## 1. Classification patterns

| Signature | Cause | Usual fix |
|---|---|---|
| `Some predictions failed` with `Expected exactly 15 calls` in `CachedKeySetTest::testRateLimitWithExpiresAfter` (8 failures, 2026-09..12) | the test's in-memory cache compares whole seconds, so a 1-second entry expires at the next change of second, sometimes a few ms later, in the middle of the counted calls | give the cache a clock that only the test moves, instead of `sleep(1)` (`repro/jwt-rate-limit-clock/`) |
