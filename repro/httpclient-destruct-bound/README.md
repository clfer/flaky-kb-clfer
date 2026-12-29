# fix-67: HttpClientTestCase::testDestruct

- Board record: `fix-67` · cause: `httpclient-destruct-4s-bound` · repository: `symfony/symfony` · base branch: `7.4`
- Entries: `Symfony\Component\HttpClient\Tests\AmpHttpClientTest::testDestruct#2a89d83a`, `Symfony\Component\HttpClient\Tests\AsyncDecoratorTraitTest::testDestruct#2a89d83a`
- CI failures, Windows `x86 / minimal-exts / lowest-php` only, `Failed asserting that N is less than 4.` (N = 4.06-13.71): 72 jobs from 2026-09-10 to 2026-12-27, 66 on Amp and 6 on AsyncDecorator. Last ones: [161277805304](https://github.com/symfony/symfony/actions/runs/52156029034/job/161277805304) (7.4, 4.38 s), [160800423116](https://github.com/symfony/symfony/actions/runs/52007071645/job/160800423116) (8.3, 4.47 s).

## Intent
The test drops a response without reading it (d2d63a2, 2019). The destructor must wait for the headers, so that errors are thrown (more than 1 s: `/timeout-long` sleeps 1 s first), but not for the rest of the body, which never ends.

## Mechanism (measured on Windows runners, nothing injected)
The measured window holds the connection, the server's `sleep(1)` and the return of the destructor. The HttpClient suite runs as a background job next to the full `src\Symfony` run, which saturates the runner, so 3 s of margin is not enough. The bound was 3 s, then 4 s since 2019 ("Increase limits for flakey appveyor tests", 8a04886).

Fork runs, upstream job copied, each phase logged by the test and by the server, load sampled every second: [52354879764](https://github.com/clfer/symfony-fork/actions/runs/52354879764) (7.4, PHP 8.2.0, branch `ci-repro-fix67`) and [52354885379](https://github.com/clfer/symfony-fork/actions/runs/52354885379) (8.2, PHP 8.4.1, `ci-repro-fix67-82`). Mode `ci` = the upstream step as is (4 jobs each), `loop` = `testGetRequest` and `testDestruct` of the three classes looped beside the full run (4 jobs each). 666 samples:

| class | samples | over 4 s | max |
|---|---|---|---|
| `AmpHttpClientTest` | 222 | 2 | 15.13 s |
| `AsyncDecoratorTraitTest` | 222 | 0 | 1.51 s |
| `NativeHttpClientTest` | 222 | 0 | 2.03 s |

- Both windows over 4 s failed with the CI message. 15.13 s (7.4): 14.11 s to open the connection. 5.43 s (8.2): 4.42 s between the server's first byte and the return of the destructor. In the 15.13 s run the CPU stayed at 100% (queue 30-56); in the 5.43 s run the client had received the start of the body at 1.02 s, 2 ms after the server had it ready, and the load sampler logged nothing for 5.2 s, then 88% (queue 32).
- The server's `sleep(1)` never ended more than 0.1 s late: the server's handling is not where the time goes. In the 5.43 s window the client had the headers and the start of the body at 1.02 s; not separated: a stall of the test process alone, or of the whole runner.
- `microtime()` and `hrtime()` agree within 50 ms in every sample: no clock jump.
- The `ci` mode samples stayed under 1.2 s. AsyncDecorator's CI failure was not seen on the fork.

## Deterministic repro
`stall-server.patch` (first byte 3.2 s late) or `stall-client.patch` (3.2 s in the destructor; for AsyncDecorator put the same `usleep()` in `AsyncResponse::__destruct()`):

    git apply <kb>/repro/httpclient-destruct-bound/stall-server.patch
    ./phpunit src/Symfony/Component/HttpClient/Tests/AmpHttpClientTest.php --filter '/::testDestruct$/'

Expected: before the fix, fails with the CI message on Amp, AsyncDecorator, Native and Curl; after it, passes. A 2.8 s stall passes before the fix. With the fix, a server stall of 13 s passes.

## Fix and verification
Branch `fix-httpclient-destruct-bound`, test-only: the bound goes from 4 s to 30 s, as symfony/symfony#69800 did for `testPauseReplace()`.
- **No longer checked:** a destructor that returns between 4 and 30 s.
- Mutation `mutation-no-wait.patch` (the destructor doesn't wait for the headers): the fixed test fails (0.01-0.03 s, "is greater than 1").
- Mutation `mutation-wait-for-body.patch` (the destructor waits for the whole body): it never returns, with the old bound as with the new one (stopped after 45 s), because the body never ends. So for this bug the test hangs rather than fails, before and after the fix. With the body cut after 35 s, the fixed test fails (35.1-35.9 s, "is less than 30").
- AsyncDecorator needs both mutations in `AsyncResponse::__destruct()` (no wait: also in `doDestruct()`, since the inner response waits too).
- HttpClient suite on 7.4 (PHP 8.4, `amphp/http-client` 5): 1794 tests OK, IPv6 tests and groups `network`, `tty`, `benchmark` left out; Contracts suite 108 OK. The fix was not run on Windows.
- The patch applies unchanged to 8.1, 8.2 and 8.3.

## Links
- Pattern row (KNOWLEDGE.md key Patterns): `Failed asserting that N is less than 4.`
- PR: [symfony/symfony#70976](https://github.com/symfony/symfony/pull/70976), merged 2026-12-29
