# symfony/symfony

The symfony stack also covers its amphp side PRs and symfony/ai. Forks, ids and scan directories: `KNOWLEDGE.md` "This analysis". Upstream PR rules: `CHECKLIST.md`.

## Conventions for flaky tests
- **Base branch** (`PROTOCOL.md` section 1 step 3): the lowest branch in the PR template (7.4, 8.1, 8.2) where the test exists and failed. **6.4 and 5.4 are out of scope** (user rule 2026-11-28): a failure only reachable on them is rejected at triage; when a 7.4 fix also applies to 6.4, the PR body says nothing about 6.4. Confirmed by a maintainer on 2026-12-04 (symfony/symfony#68674, nicolas-grekas: "No need for a 6.4 backport: 6.4 only gets security fixes now"); the earlier one-line backport offer is no longer used.
- **Windows group:** `#[Group('transient-on-windows')]` (PHPUnit attribute, 7.4+; `@group` docblock on 6.4) is excluded by `.github/workflows/windows.yml` (all 3 phpunit invocations).
  - **Since 2026-12-17, only as the Windows-load fallback** (`PROTOCOL.md` section 1): a real fix is tried first, and the group comes as a second commit that reverts it, which a maintainer can ask to drop. The group alone, as in #66077 and #68316, is no longer proposed.
  - Precedent: symfony/symfony#66077, commit d6e861ab69a (7.4 only; its PR table said "Bug fix? no"; the short hash only resolves with enough history, e.g. `--shallow-since=2025-06-01`) "[HttpClient] Skip the timing-sensitive timeout tests on Windows" (Alexandre Daubois, 2026-09-15), which covered AmpHttpClientTest and AsyncDecoratorTraitTest.
  - Rationale used upstream: *"The Windows workflow runs the HttpClient suite concurrently with the rest of src\Symfony on a 2-core runner, and these tests have margins too tight to survive that contention."*
- **Transient on all platforms:** `#[Group('transient')]`.
- **Time-dependent tests:** prefer `ClockMock` with `#[Group('time-sensitive')]` (PhpUnitBridge) or `MockClock` over real `sleep`/`microtime`.
- **Inline skip:** `markTestSkipped('Too transient on Windows')` under `if ('\\' === \DIRECTORY_SEPARATOR)` is an older pattern (see `CurlHttpClientTest::testTimeoutIsNotAFatalError`). Prefer the group attribute.
- **Test servers:** the HttpClient tests use the `TestHttpServer` PHP built-in server on ports 8057/8067/8077 + offset (`self::port()`). This server is single-threaded, so concurrent requests to the same port are serialized.

## Test runs
- **Upstream remote:** `git remote add upstream https://github.com/symfony/symfony && git fetch upstream 7.4 8.1 8.2`.
- **Pitfall — IPv6:** the container has no IPv6. `CurlHttpClientTest::testIPv6Resolve` and `testBindToPortV6` **hang**, and so does `AmpHttpClientTest` (same inherited tests). Exclude them:
  `./phpunit src/Symfony/Component/HttpClient/Tests/CurlHttpClientTest.php --exclude-group network,tty,benchmark --filter '/^(?!.*(IPv6|V6)).*$/'`
- **Pitfall — proxy:** the container's `http(s)_proxy`/`no_proxy` variables make `HttpClient` `testProxy*` fail. Unset them, or expect those 2 failures.
- **6.4 vs 7.4 Windows:** 6.4 runs HttpClient sequentially (windows.yml:119-121, 133-135); 7.4 runs it concurrently, which explains why timing flakes there are 7.4+ only.
- **Pitfall — `AmpHttpClientTest::testUnixSocket`** errors locally (`Connection to 'docker:80' failed`), also on unmodified 7.4. Ignore it.
- **Pitfall — `ProcessTest::testWaitStoppedDeadProcess`** fails in the `sf-php84` container (`255 is identical to 0`, no pcntl in the image), also on unmodified 7.4. Ignore it.
- **Pitfall — shared ports:** never run a second HttpClient test process while a loop runs: both use `TestHttpServer` on 8057/8067 and kill each other's server (`Connection to tcp://localhost:8057 refused`). Discard such a loop.

## Investigation lessons
- **ClockMock is registered per namespace for the whole process.** Once any `time-sensitive` test in `Tests\Resource` has run, `time()` in `Symfony\Component\Config\Resource` is mocked too. A test can then pass alone and fail in the component run (FileResource's same-second hash decision uses `time()`). Always run the whole component, not just the class, after adding ClockMock. Moving the mocked clock *forward* broke it; starting it in the past (`ClockMock::withClockMock(time() - 10)` then `sleep(10)`) keeps it aligned with the real clock.
- **ClockMock can silently miss a namespace in a component run (PHPUnit 9, fix #5).** The listener's `time-sensitive` namespaces in `phpunit.xml.dist` (e.g. `Symfony\Component\HttpFoundation` for HttpKernel) are registered when the listener is built, *after* PHPUnit 9 has run every data provider while building the suite. PHP binds an unqualified `time()` call site to the function it finds on first execution, so a provider that calls `Request::create()` (HttpKernel: the first one to run is `Controller/ArgumentResolver/DateTimeValueResolverTest::provideInvalidDates`; removing `ProfilerListenerTest` and `QueryParameterValueResolverTest` still leaves the failure, per the fix #5 review) binds it to the global `\time()` for the whole process. `HttpFoundation\time()` called directly is still mocked, which hides the problem. The class or directory alone passes, the component fails. Probe: compare `Request::create()->server->get('REQUEST_TIME')` with `\Symfony\Component\HttpFoundation\time()` and `\time()` inside the test, after forcing a real second boundary with fully qualified `\usleep()` (unqualified `usleep` is mocked). The same gap can affect other HttpKernel tests that rely on a frozen `REQUEST_TIME` (e.g. SessionListenerTest, cf. #68244). Review of fix #5: no other HttpKernel test compares `Request::create()`'s REQUEST_TIME, but `Fragment/FragmentHandlerTest::testRender` (not time-sensitive) is a latent sibling: it compares two Request::create() calls ignoring only REQUEST_TIME_FLOAT. 7.4+ (PHPUnit 12, SymfonyExtension `clock-mock-namespaces`) registers the mock early, so the gap is 6.4-only. Fix #10 confirmed it (7.4 high-deps CI failure): that test is *not* time-sensitive, so ClockMock returns the real clock on every branch and the early registration doesn't help; the race is between `setUp()` and the test body on 6.4 and 7.4+ alike.
- **Amp version per branch (review of fix #4):** on 7.4 with PHP 8.3, `composer install` resolves amphp/http-client **4.x** (AmpResponseV4), while 8.2 on PHP 8.4 uses 5.x (AmpResponseV5). A Linux 7.4 run therefore doesn't exercise the V5 code that failed upstream on 8.2. Say which Amp major you tested.
- **Upmerge conflicts:** a test override placed next to methods that later branches changed conflicts on merge-up (fix #4: 7.4 → 8.2 in AmpHttpClientTest). Placing it after a stable method avoids that. It isn't a blocker, since maintainers resolve these.
- **SQLite child process of the AmpSql tests (fix-02, PHP 8.4.1, Windows, fabpot/amphp-sqlite3 v1.1.0):** two messages, `Unable to prepare statement: database is locked` (two connections opening a fresh file) and `Starting the process failed` (Windows process start).
  - On Linux, plain SQLite shows the lock race: 3 concurrent opens of a fresh file, `PRAGMA journal_mode=WAL` gives SQLITE_BUSY (code 5) without the busy handler in ~1-5% of opens. The driver already retries this in `enableWal()`: 0 failures in 400 opens.
  - The Windows failure comes at *prepare* time, so likely from an earlier start-up statement that is not retried.
  - Never reproduced naturally: 0/100 alone and 0/100 under CPU load on a Windows fork run (44952026059). The tests failed only inside the full parallel suite.

### CI-only failures (not test bugs), from the fix #7 scan on 2026-11-22
- **Windows 7.4 "x86 / all extensions / lowest-php" job:**
  - Symptoms: "Cannot instantiate abstract class " (empty name), "cannot extend final class " (empty name), "X must be of type X, X given", single allocations over 1 GB.
  - Cause: PHP 8.2.0 opcache class-table corruption.
  - Fixed in CI by upstream #68270 (merged 2026-11-19 10:02Z: opcache off in the CLI).
  - Treat failures before that date as FLAKY and already fixed, not as REAL or new.
- **32-bit PHP on Linux:** `docker pull i386/php:8.2.0-cli` works (`PHP_INT_SIZE` 4). On 7.4 with PHP 8.2, install PHPUnit with `SYMFONY_PHPUNIT_VERSION=11.5 ./phpunit install` (12 needs 8.3) and set `composer config platform.php 8.2.0` locally before `composer update`.

## Prior contributions
- symfony/symfony#67636, #67637 (user's earlier flaky-test fixes).

## Scan directories
How each directory was first set up, moved here from the scanner's README on 2026-12-25; the options are explained in
`flaky-scan/README.md`, "Pull request runs". Later scans: the `SCAN-*.md` of each directory. For a long window,
`flaky-scan/symfony/collect90.sh` runs the steps of `scan` by hand.

### Push runs (`symfony/`): scan 2026-11-20..27
Push runs of the 3 workflows on 5.4, 6.4, 7.4, 8.1, 8.2, 8.3: 524 runs, 104 failed, 282 failed-job logs (MCP 5000-line tails); plus 11 failed Windows pull_request runs sampled (all UrlSanitizer). Summary: `flaky-scan/symfony/SCAN-2026-11-27.md`. Ledger, signatures, fix tracking and `candidates/` were added with this scan; `fixed_by` was back-filled from the notes.

### Push runs (`symfony/`): seed state (2026-11-21)
The tool was seeded from the MCP scan of push runs between 2026-11-07 and 2026-11-19. That covers 29 failed runs and 39 job logs, and gives 19 backlog entries: 10 flaky, 3 real, 6 unknown.
Open leads:
- `CurlHttpClientTest::testTimeoutOnDestruct` (7.4 Windows) has no issue.
- The AmpSql transport tests on Windows have no issue.
- Three AmpHttpClient tests are not covered by #68183/#68184.

### symfony/symfony pull_request runs (`pr/`, scan 2026-12-02, window 2026-09-03..12-01)
Run with `--dir pr` (`collect --events pull_request`, then `--all-runs` and `--reruns` as separate calls). The push backlog is in `symfony/`; `pr/` takes its decisions (`inherit_decisions_from`), and the board shows a signature found in both as one record. A PR run's `head_branch` is the contributor's branch and can be named `7.4`, `8.2` or `patch-1` in a fork, so `collect` records PR runs as `branch` = `<head owner>:<head branch>` (the PR head label: never matched by `maintained_branches_regex`, one identity per fork branch) and `base` = the PR base branch (looked up with `pulls?head=<label>`, since `pull_requests` is empty for fork runs; cached in `cache/prs/<label>-<sha1(label)[:8]>.json`, the label with every character outside `[\w.-]` as `_`, the hash so that `abc:fix/foo` and `abc:fix_foo` keep one file each; files of the older `<label>.json` form are no longer read, so each label is looked up once more; one lookup per label, `--jobs` at a time). `out_of_scope_branches`, `fix_check` and the `--open-<branches>` files use `base`; push rows carry no `base`, so the other directories are unchanged. `parser`: `pr_commit_identity: "branch"`, `same_commit_rule: "majority"`. Result: `flaky-scan/pr/SCAN-2026-12-02.md`.

In `pr/scan.json`, `parser.real_patterns` classifies the `ListenerIntrospectionInterface" not found` contracts mismatch (5,867 entries on 3 PR branches) as real.

### symfony/ai (`ai/`, scan 2026-12-01, window 2026-11-10..12-01)
Run with `--dir ai`, no parser change. Workflows `ci.yaml` (calls `tests.yaml` since 2026-11-14), `tests.yaml`, `tests-high-volume.yaml`; `pr_commit_identity: "branch"` and `same_commit_rule: "majority"` because 57 of 68 failed runs are pull requests. `collect` needs `--all-runs` and `--reruns` as separate calls (each returns early), and `gh` failed transiently on `…/jobs`: re-run it, it skips fetched runs. Result and verdict: `flaky-scan/ai/SCAN-2026-12-01.md` (2 flaky, 14 unknown, 31 real).
