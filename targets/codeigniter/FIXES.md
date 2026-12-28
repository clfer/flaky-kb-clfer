# Finished fixes: codeigniter4/CodeIgniter4

One line per fix in a final state (merged, closed, rejected, dropped, already fixed), newest id first. Open fixes are on the board only. Cause and usual fix: `PATTERNS.md`; repro notes: `repro/<slug>/` at the repository's root.

| Id | Test | Branch | Outcome | Notes |
|---|---|---|---|---|
| cig-01 | Random-order victims of a half-written `system/CodeIgniter.php` (12 tests; culprit `CreateNewChangelogTest`) | develop | merged 2026-12-28, [codeigniter4/CodeIgniter4#10977](https://github.com/codeigniter4/CodeIgniter4/pull/10977) | Test-only: the test rewrote a file of the checkout that parallel tests were loading; it now runs the release script on a temporary copy. `repro/changelog-test-copy` |
