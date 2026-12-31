# Flaky-test patterns: doctrine/mongodb-odm

Seen in this target. Patterns that hold for any target: `PATTERNS.md` at the repository's root (its section 1 gives the
format of a row). `flaky_scan.py candidates` matches the rows of both.

## 1. Classification patterns

| Signature | Cause | Usual fix |
|---|---|---|
| `Embedding provider rate limit exceeded, retry later`, or `Timed out waiting for search indexes to become queryable after 120000 ms` with `Voyage 429 response body` in the server log, in `VectorSearchTest::testAtlasAutoEmbedding` | the Atlas CI jobs share one Voyage AI account without a payment method, limited to 3 requests a minute, and each job makes 2 (odm-01, `repro/voyage-rate-limit/README.md`) | a local script answers in place of Voyage AI; not a skip nor a retry: the server gives the generic code 8, so only the message tells this error apart, and the refusals of a busy day last over a minute |
