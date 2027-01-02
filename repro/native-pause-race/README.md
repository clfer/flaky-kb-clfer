# fix-71: NativeHttpClient sleeps its whole timeout when a pause ends just before it waits

- Board record: `fix-71` · repository: `symfony/symfony` · base branch: `7.4` · fix branch: `fix-native-pause-race`
- CI failures: none known. A product bug found while fixing fix-70 (`repro/httpclient-pause-before-send`, "A product race, apart from this fix"): there is no scan entry and no cause to claim. It does not explain fix-70's CI failures.

## Intent
A paused request that is not sent yet goes out when its pause ends, even when the pause ends between the client's check and its wait. Waiting requests must not make the client spin.

## Mechanism
`TransportResponseTrait::stream()` calls `NativeResponse::perform()`, then `select()`. Each reads the clock. `perform()` sees the pause running and leaves an empty handle; the pause ends; `select()` sees it over, finds no stream to wait for, and sleeps its whole timeout, 1 s at most.

Seen once on Windows (fix-70), where a sleep can end a clock tick early. Any short pause hits it too, on Linux as well: see below.

## Repro
`natural.php`, natural, nothing injected: pauses of 1 to 60 µs against a local server. Arguments: the worktree, the number of requests; it needs `php -S 127.0.0.1:8099 <a script that answers>`.

- 7.4 before the fix: 261 of 3000 requests more than 0.5 s late (the first twelve, the only ones printed: 1.001 s). After it: 0 of 3000.

## Fix and verification
`perform()` leaves an expiry only on a pending request that is still paused. So an expiry that `select()` finds over has just ended, and it does not sleep. An expired pause could not simply mean "do not wait": a request waiting for a host slot, or left out of the current `stream()`, keeps one, and the client would spin.

- `testPauseEndingRightBeforeWaitingForActivity` (mocked clock, calls the two private methods, since no user code runs between them): before the fix `1.0 matches expected 0.0`.
- `testPendingRequestWhosePauseEndedDoesNotCauseBusyWaiting` passes before and after the fix; it guards the two cases above. Mutations: expiry kept for a request waiting for a slot, 1674 progress calls instead of less than 100; expiry not cleared for a request left out of `stream()`, 1696.
- HttpClient component on 7.4, PHP 8.4, without the groups network, tty and benchmark; in the four client classes, the IPv6 and Unix socket tests were left out too. All pass.
- Merge-up: 8.1 takes it without a conflict. On 8.2 and 8.3, `merge-up-8.2.patch` is the resolved fix. With it, both native classes pass except `testMaxConnectDuration`, which needs a route to an unreachable address that the isolated container lacks; it fails on 8.3 without the fix too.
- Reviewed GREEN on f6375a56bc9.
- Not checked: the fix on Windows.
