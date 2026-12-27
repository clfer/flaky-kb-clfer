# pd-04: ACL_Test::testSetModuleCommandPrivileges, ACL_Test::testSetModuleCategoryPrivileges and CLIENT_Test::testSetInfoToCurrentClientConnection

- Board record: `pd-04` · repository: `predis/predis` · base branch: `main` · not flaky: every run since the Relay nightly built on 2026-12-25 at 10:07 UTC (0.64.0-dev) fails; Relay 0.63.1 passes
- CI failures: run 51861623577, jobs PHP 8.0 and 8.6 with Redis 8.2 and 8.12, Relay suite: `NOPERM User testUser has no permissions to run the 'client|tracking' command`; `-'lib' +''`

## Intent
ACL: a user is refused a module's commands until they are granted, one by one or by category. CLIENT: SETINFO sets the library name and version of the current connection. Read in the test bodies.

## Mechanism
- ACL: the tests log in as a user with no permission. For a new user Relay opens a connection and sends CLIENT TRACKING (cache on) and INFO itself (MONITOR and ACL LOG). The nightly does it at AUTH and throws there. 0.63.1 does it at the next command: the ServerException the tests caught was about `client|tracking`, not FT.CREATE. With only one of the two granted, or the cache off, the other refusal gives `Unknown error (RELAY_ERR_OTHER)`.
- CLIENT: the test reads `list()[0]`. The nightly opens a connection with no library name before the client's own.

## Repro
Images: `../saddex-relay-expired-members/relay80.Dockerfile`, build argument `RELAY` = `dev` or `v0.63.1`. Run both test classes with `phpunit.relay.xml`: 3 failures on the base with the nightly, none with 0.63.1.

## Fix and verification
Commit 1beb909e. ACL: `+info` and `+client|tracking` granted, and the refusal must name FT.CREATE (stricter than before). CLIENT: the connection is looked up by CLIENT ID. No assertion removed or weakened.
- Both classes pass with the nightly, with 0.63.1 and without Relay, on Redis 8.12.0 and 8.2.2, PHP 8.0.
- Mutations: `+ft.create` granted from the start fails both ACL tests; a wrong value sent by CLIENT SETINFO fails the CLIENT test.
- Whole suites, PHP 8.0, Redis 8.12.0: only pub/sub (3) and, without Relay, SSL (4) tests fail, which need a setup not run locally. php-cs-fixer and PHPStan clean on both files.
- Left as it is: in both ACL tests nothing runs after the first expected exception, so the grants that follow are never checked.

## Outcome
Fixed upstream by predis/predis#1832, merged 2026-12-26, before our fix was reviewed or pushed; commit 1beb909e stays local.
- CLIENT: the same fix as ours. ACL: the two tests leave the Relay suite (`relay-incompatible`), and the grants after the first refusal are now checked, which ours left out.
- CI on `main`, Relay jobs PHP 8.0 and 8.6 with Redis 8.2 and 8.12: the three tests fail in run 51997340643 (without it), all green in run 52001430857 (its merge commit).
