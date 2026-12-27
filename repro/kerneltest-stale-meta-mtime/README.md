# fix-56-74: KernelTest::testStaleContainerIsReusedWhenAConcurrentProcessAlreadyRebuiltIt

- Board record: `fix-56-74` (7.4; `fix-56` is the same test on 8.2) · entry id: `Symfony\Component\HttpKernel\Tests\KernelTest::testStaleContainerIsReusedWhenAConcurrentProcessAlreadyRebuiltIt#e50c8f47` · repository: `symfony/symfony` · base branch: `7.4`
- CI failure: [run 51228749932, job 158236582105](https://github.com/symfony/symfony/actions/runs/51228749932/job/158236582105), 7.4 push `2c818bdbda`, 2026-12-23, `Unit Tests (8.4, high-deps)`: `The waiting kernel should not rebuild the container that the concurrent process just rebuilt.`, with `2 => 'waiting'` added to the builds.

## Intent
When another process has already rebuilt a stale debug container, the kernel that was waiting for the lock must reuse that container instead of building it again, whether the rebuilt container is the same as the stale one or a different one. Read in the test and in the commit that added it with the `Kernel.php` change (2deedb52f7, on 7.4 since 2026-12-05).

## Mechanism
- The high-deps job runs the 7.4 tests with the highest versions of the other components: its log shows `symfony/config (8.3.x-dev a7bb3db)`.
- Since 8.2, `ResourceCheckerConfigCache::write()` dates `.meta` back by `time() - $this->buildTime`, and `isFresh()` passes the mtime of `.meta` to the checkers. The 7.4 version does neither, so the other jobs are not exposed.
- When the clock reaches the next second between the write of `.meta` and that `time()` call, the file is dated one second too early. The test then adds 1 s and gets the mtime of the initial build again.
- `SelfCheckingResourceChecker` memoized "stale" for that resource and mtime, so the waiting kernel rebuilds.
- A second crossed earlier in the concurrent build does no harm: the backdating cancels it (`inject-during.patch`).
- Only the "same container" data set can fail: with a different container, the class name differs and `Kernel` does not check freshness again.

The race itself is not visible in the CI log. The job, the dependency version and the message match, so the cause is "likely".

## Deterministic repro
On 7.4, after `composer install` at the root, install the high-deps versions in the component, then apply the injection to the installed `symfony/config`:

    cd src/Symfony/Component/HttpKernel && composer update --ignore-platform-req=php+ --ignore-platform-req='ext-*'
    patch vendor/symfony/config/ResourceCheckerConfigCache.php <kb>/repro/kerneltest-stale-meta-mtime/inject-after.patch
    ../../../../phpunit Tests/KernelTest.php --filter 'testStaleContainerIsReusedWhenAConcurrentProcessAlreadyRebuiltIt@the same container'

The injection counts the writes of the process: run one data set at a time. Results with `symfony/config` 8.3.x-dev 34c5ac6, failures / runs:

| injection | old test | fixed test |
|---|---|---|
| none | 0/10 | 0/10 |
| `inject-after.patch`: a second passes between the write of `.meta` and `time()` | 10/10, the CI message | 0/10 |
| `inject-during.patch`: a second passes before `.meta` is written | 0/10 | 0/10 |
| `inject-after.patch`, data set "a different container" | 0/5 | 0/5 |

## Fix and verification
Branch `fix-kerneltest-stale-meta-mtime`: a backport of symfony/symfony#69271 (8.2), whose author, JoppeDC, is the author of the commit. The mtime of `.meta` is read before the concurrent build and set to that value + 1. 8.1 has the old line and gets the change by the merge up. No assertion is removed, weakened or moved.
- Mutation: `Kernel.php` without `|| $cache->isFresh()` after the lock: the fixed test fails.
- HttpKernel suite with the 7.4 packages: green, 1826 tests. With the high-deps packages of 2026-12-27: one failure, `RegisterControllerArgumentLocatorsPassTest::testTaggedIteratorAndTaggedLocatorAttributes`, the same with the old test; it is in the `legacy` group, which the CI job excludes, and the suite is green without that group.

## Links
- Pattern row (`targets/symfony/PATTERNS.md`): `The waiting kernel should not rebuild the container that the concurrent process just rebuilt.`
- PR: [symfony/symfony#70310](https://github.com/symfony/symfony/pull/70310), merged into 7.4 on 2026-12-27
