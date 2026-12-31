# gcp-02: ComponentNewCommandTest::testNewComponent

- Board record: `gcp-02` · cause `component-new-command-packagist` (8 entries, `ComponentNewCommandTest` and
  `ComponentUpdateDepsCommandTest::testUpdateDeps@5`) · repository: `googleapis/google-cloud-php` · base branch: `main`
- CI failures, job "Unit Tests: Dev Commands", 9 in 5 jobs on 5 branches, 2026-11-06 to 12-28:
  - `cURL error 28: Connection timed out after 60002 milliseconds` for `https://packagist.org/packages/google/gax.json`: job 127962235664
  - `cURL error 7: Failed to connect to packagist.org port 443 after 15534 ms`: jobs 131404451418, 142066481564 (2 tests) and 142548923917
  - ``GET https://raw.githubusercontent.com/…/service.proto` resulted in a `503 Backend.max_conn reached` response``: job 162071682111 (3 tests, and a 4th in their wake)

## Intent
`component:new` builds the right component skeleton (files, `composer.json`, repo metadata, questions asked) from a proto
file or from options, and `component:update:deps --bump` writes the latest released version of the package. Read in the
test bodies and their fixtures. The network answers are inputs, not what is tested.

## Mechanism
Two live hosts, named in the failing logs:
- `packagist.org`: `Composer::getLatestVersion()` (`dev/src/Composer.php:136`) made its own Guzzle client, even when the
  command had been given one. `component:new` calls it for each `composer.json`, `update-deps --bump` for the version. The
  data provider of `testUpdateDeps` called it too: packagist.org down there makes the whole provider invalid.
- `raw.githubusercontent.com`: `ComponentNewCommand::loadProtoContent()` (`dev/src/Command/ComponentNewCommand.php:384`)
  downloads the proto file; the tests gave the command no client.

`testNewComponentWithExistingComponent` needs the folder that `testNewComponent` makes, so it failed after it.

## Deterministic repro
`run.sh` runs the tests in the `sf-php84` image with one host cut, `server503.php` gives the 503. From the analysis checkout:

    F='ComponentNewCommandTest|ComponentUpdateDepsCommandTest'
    repro/dev-tests-live-network/run.sh <worktree> packagist-down --filter "$F"
    repro/dev-tests-live-network/run.sh <worktree> raw-503 --filter "$F"

| mode | main `9f2b650e12` | fix |
|---|---|---|
| `live` | OK, 23 tests | (whole suite, below) |
| `packagist-down` | 10 errors, cURL error 7 | OK, 23 tests |
| `raw-503` | 5 errors, 1 failure, the CI's 503 | OK, 23 tests |
| `no-network` | not run | OK, 23 tests |

The worktree needs more than a sparse `dev/`: `targets/google-cloud-php/README.md`, "Test runs".

## Fix and verification
Branch `fix-dev-tests-live-network`. `Composer::getLatestVersion()` and the `Composer` constructor accept an HTTP client,
`ComponentNewCommand` passes its own on, `ComponentUpdateDepsCommand` accepts one; without it, a new client as before. The
tests pass a client with fixed answers; in `ComponentNewCommandTest` any other URL is an error.

- No assertion removed: 177 before and after. The expected gax version is now a constant that matches the fixed answer; it
  was the result of the method under test, so a wrong `getLatestVersion()` passed. It is
  not a real version (99.1): the first version of the fix used `^1.52.0`, also the live answer of that day, so with the
  network up the tests did not see a return to packagist.org.
- No longer checked: that the real hosts still serve these files in this form, nor that the product pages on
  cloud.google.com, which the tests also requested, still answer.
- `mutate.sh <worktree> <output folder>`: 8 mutations of the product code fail the fixed tests, a client that is ignored with the network up included. One of them,
  "the oldest version instead of the latest", passes on main.
- Known gap, the same on main: a homepage that answers 4xx taken as valid (`>= 400` made `>= 600` in
  `getHomePageFromDocsUrl()`) is not caught.
- Whole unit suite of `dev/`: 342 tests, OK; snippet suite: 27 tests, OK, 4 skipped. PHPStan clean on `dev/src`. PHP 8.4 (CI: 8.2).
- cURL error 28 (a timeout) was not injected. Independent review: see the board record.

## Links
- Pattern row (`targets/google-cloud-php/PATTERNS.md`): `for https://packagist.org/packages/`
