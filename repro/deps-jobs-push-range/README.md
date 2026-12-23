# fix-53: RememberMeTest::testRememberMeUsesTheProviderThatAuthenticatedTheUser, CacheAttributeListenerTest::testAnonymousUserWithEtag, testAnonymousUserWithoutEtag, RedirectControllerTest::testParamsSelectingALocalizedRoute

- Board record: `fix-53` · cause: `deps-job-sibling-split-lag` · repository: `symfony/symfony` · base branch: `7.4`
- CI failures (push of 2026-12-16 05:46Z): 7.4 [49729116057](https://github.com/symfony/symfony/actions/runs/49729116057), 8.1 [49729116702](https://github.com/symfony/symfony/actions/runs/49729116702), 8.2 [49729116990](https://github.com/symfony/symfony/actions/runs/49729116990), 8.3 [49729117361](https://github.com/symfony/symfony/actions/runs/49729117361)

## Intent
A low-deps or high-deps job tests each component against the lowest or highest versions of its dependencies that its
`composer.json` allows; a component patched by the tested commits comes from the checkout. It must keep failing when a
constraint was not bumped although the code needs a newer sibling.

## Mechanism
`.github/workflows/unit-tests.yml` calls `build-packages.php HEAD^`, which packages only the components changed by the
last (merge) commit. The push of 12-16 brought the security merges of 12-15 at once (14 first-parent commits on 7.4), the
last one touching only Serializer: 7.4 packaged `serializer` alone, 8.1 and 8.2 nothing. SecurityBundle required
`security-core ^7.4.27|~8.1.15|^8.2.2`, not released, so Composer took `7.4.x-dev` from the split, still at 17aab06
(12-07). Fingerprint in the logs: a locally built package is locked without a reference (`7.4.x-dev`), a split one with it
(`7.4.x-dev 17aab06`).

What the 31 failures of the cause come from:

| Failures | Jobs | Lagging sibling | Covered |
|---|---|---|---|
| 11 | low-deps 7.4, 8.1, 8.2 of 12-16 05:46Z | same branch, patched by an earlier merge of the push | yes (7 replayed, the 4 of 8.1 deduced from the locked versions) |
| 2 | high-deps 8.1 of 12-16, CacheAttributeListenerTest | same branch (`http-kernel 8.1.x-dev bf8ca0c`) | likely, not replayed |
| 17 | 7.4 and 8.1 high-deps, 8.1 low-deps (`routing 7.4.x-dev`), 8.2 high-deps, 8.3 low-deps, PropertyInfo 11-06, AccessTokenTest 12-16 07:49Z | another branch's split | no |
| 1 | 8.2 low-deps 10-12 (SchedulerTest) | same branch, patched by the push just before (3 min) | no: plain split lag |

The rest needs the packages of other branches or of earlier pushes: waiting for the split, or packaging every branch's
head, is not proportionate to one-off failures that later pushes clear.

## Deterministic repro
`repro.sh` replays the low-deps block of a bundle with the split pinned to the commits CI installed and every release
after the push dropped (without that, Composer picks v7.4.27 and v8.2.2, and the test passes for the wrong reason).

    WORK=<empty dir> COMPOSER_PHAR=<executable phar> <kb>/repro/deps-jobs-push-range/repro.sh <checkout> 7.4 SecurityBundle

Also `7.4 FrameworkBundle`, `8.2 SecurityBundle`, `8.2 FrameworkBundle`. `<checkout>` gives the `.github/` to test: the base
branch fails with the CI messages, the fix branch passes and locks `7.4.x-dev` / `8.2.x-dev` without a reference.

## Fix and verification
`unit-tests.yml` compares with `github.event.before` on a push, else (pull request, new branch, base not fetchable)
`HEAD^` as before; `build-packages.php` takes the commit as is, since a depth-2 clone can't compute a merge base with it.
- Replays: 4/4 fail before, 4/4 pass after. 7.4 packages 26 components instead of 1, 8.2 29 instead of 0.
- Fallback: an all-zero base and no base package the same as `HEAD^`.
- Mutation (`repro.sh … 7.4 SecurityBundle forget-bump`): with the security constraints back to `^6.4|^7.0|^8.0`,
  low-deps installs v6.4.0 and the tests fail, although 7.4.x-dev is packaged.
- No test or assertion changed. Not run: the workflow on GitHub Actions.
- Independent review: GREEN on 79cb8dee10d (7.4 SecurityBundle replay, mutation and suite run again; 8.2 and FrameworkBundle not).
