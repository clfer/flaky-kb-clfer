# fix-58: AmpHttpClientTest::testTimeoutOnInitialize

- Board record: `fix-58` · entry ids: `Symfony\Component\HttpClient\Tests\AmpHttpClientTest::testTimeoutOnInitialize#4d1d6988` and `…::testTimeoutOnDestruct#854d9dfa` · repository: `symfony/symfony` · base branch: `7.4`
- CI failures (low-deps, 7.4): jobs 157562469648, 157620148349, 157631974064, 158411332220 (Initialize) and 158242829581 (Destruct). The chain ends with `TransportExceptionInterface expected`.

## Intent
Four concurrent requests with a 0.25 s timeout must each time out, and all of them within 1 s: the timeouts must not be counted one after the other when responses are read or destructed in turn (#42896, named in #68514).

## Mechanism
low-deps installs `symfony/http-client-contracts` v3.4.4 (`~3.4.4|^3.5.2`) and runs its tests (`HttpClientTestCase.php:883` and `:916`): 0.25 s timeout against `/timeout-header`, which answers after 0.3 s. A test process that stalls around the timeout reads the answer first, and nothing is thrown. The other messages of the chain come from the destructors of the remaining responses, once the servers are stopped.

The stall is not visible in the CI logs: its origin (runner load) is likely, not proven. The five failures fall on 2026-12-22 and 12-23; nothing found explains why they start then.

Not this cause: job 157629616914 (`testTimeoutIsNotAFatalError`) uses `/timeout-body` (0.5 s), which #68514 does not change.

## Deterministic repro
`inject-stall.patch` sleeps once, `STALL_MS` ms, when the idle time reaches 0.2 s. Three conditions, or the result means nothing:
- **PHP 8.2**, as in CI. On 8.4 the DNS worker of amphp/dns 0.9 dies, every request fails at once with a `TransportException`, and the tests pass without waiting for any timeout.
- Composer with `.github/composer-config.json` as its config: the default `audit.block-insecure` refuses amphp/http-client v4.2.1 and installs v4.4.0.
- PHPUnit installed once (`./phpunit install`) before parallel runs.

In a detached worktree of 7.4: a root `composer.json` that requires only `symfony/phpunit-bridge`, then in `src/Symfony/Component/HttpClient` `composer update --prefer-lowest --prefer-stable`, then:

    git apply <kb>/repro/released-contracts-timeouts/inject-stall.patch
    STALL_MS=300 <root>/phpunit --do-not-fail-on-deprecation --filter 'AmpHttpClientTest::testTimeoutOnDestruct$'

Measured with the lowest dependencies on PHP 8.2, 20 runs per value, failures all with the CI message:

| stall | 0 | 100 ms | 200 | 300 | 500 | 300, with the fix |
|---|---|---|---|---|---|---|
| Destruct | 0 | 3 | 20 | 20 | 20 | 0 (skipped) |
| Initialize | 0 | 1 | 20 | 20 | 20 | 0 (skipped) |

The reviewer, with its own runs, saw Initialize fail 3 times in 11 at 300 ms: the rate depends on where the stall falls.

## Fix and verification
Branch `fix-released-contracts-timeouts` (7.4): the component's `HttpClientTestCase` skips both tests when the test server of the installed contracts has no `/timeout-header-slow` route (user's choice, 2026-12-24; same approach as #67860). No assertion changes. No longer checked: these two tests in the jobs that install a contracts release without the route, until one has #68514.

- Contracts v3.4.4: skipped for Amp, Curl and AsyncDecoratorTrait, so the injected stall no longer fails them.
- Contracts of the checkout: Amp and Curl (both tests) and AsyncDecoratorTrait (destruct) run and pass. With `$multi->lastTimeout ??= $lastActivity` removed, all five fail on the 1.0 s bound.
- HttpClient suite without the IPv6 tests: passes on 7.4 with PHP 8.4. With the lowest dependencies on PHP 8.2, 8 IDN tests fail, also without the fix (the image has no `intl`).

Alternative not kept: a copy of both tests in the component on `/timeout-long` (1 s, present in v3.4.4). Tried by editing the installed contracts, it passes with stalls of 0 to 600 ms and still fails under the same mutation; it duplicates about 60 lines.

Reviewer: GREEN on 97a39d7d445.

## Links
- Pattern row (`targets/symfony/PATTERNS.md`): `The request was not processed and can be safely retried`
- PR: none
