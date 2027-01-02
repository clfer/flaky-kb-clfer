# Flaky-test patterns: cakephp/cakephp

Seen in this target. Patterns that hold for any target: `PATTERNS.md` at the repository's root (its section 1 gives the
format of a row). `flaky_scan.py candidates` matches the rows of both.

## 1. Classification patterns

| Signature | Cause | Usual fix |
|---|---|---|
| "two arrays are equal" or "identical" with the same rows in another order, or a NULL association on `first()`, in a pgsql job only (no backticks: generic messages), 2026-10..12 | no `ORDER BY`: autovacuum analyzes some of the fixture tables, the plan changes, the rows come in another order (cake-01, `repro/pgsql-row-order/README.md`) | `orderBy()` on the query, `setSort()` on each association where the test sets it up (or `'sort'` in `contain()`), a second column where rows tie; `epilog('ORDER BY …')` on a union (`targets/cakephp/README.md`, "Lessons") |
