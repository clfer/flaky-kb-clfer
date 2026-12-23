# Flaky-test patterns: predis/predis

Seen in this target. Patterns that hold for any target: `PATTERNS.md` at the repository's root (its section 1 gives the
format of a row). `flaky_scan.py candidates` matches the rows of both.

## 1. Classification patterns

| Signature | Cause | Usual fix |
|---|---|---|
| `Failed asserting that an array does not have the key 'vsim_score'` (or `has the key`) in predis `FTHYBRID_Test` `…ScoreAliases` tests, Redis 8.12, 2026-11..12 | the query vector is an ASCII string: as FLOAT32 its values reach 4.4e24, every squared L2 distance overflows to infinity, all documents tie and the nearest neighbours are arbitrary. Not the approximate search: a larger `ef` or a FLAT field ties as well (pd-01, `repro/fthybrid-query-vector/README.md`) | a real query vector (`VectorUtility::toBlob([1, 2, 7, 8])`) with distinct distances to the data |
