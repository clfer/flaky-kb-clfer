# Finished fixes: infection/infection

One line per fix in a final state (merged, closed, rejected, dropped, already fixed), newest id first. Open fixes are on the board only. Cause and usual fix: `PATTERNS.md`; repro notes: `repro/<slug>/` at the repository's root.

| Id | Test | Branch | Outcome | Notes |
|---|---|---|---|---|
| inf-01 | e2e SymfonyBridge (`E2ETest::test_it_runs_an_e2e_test_with_success`) | master | merged 2026-12-27, [infection/infection#4050](https://github.com/infection/infection/pull/4050) | The fixture declared a schema on schema.phpunit.de, downloaded at each run; it now declares the one `simple-phpunit` installs. `repro/e2e-symfony-bridge-schema` |
