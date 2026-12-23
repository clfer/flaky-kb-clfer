# cig-01: CreateNewChangelogTest::testCreateNewChangelog (culprit; 12 victim tests)

- Board record: `cig-01` · cause: `random-order-codeigniter-php-rewritten` (`flaky-scan/codeigniter4/causes.json`) · repository: `codeigniter4/CodeIgniter4` · base branch: `develop`
- CI failures: 12 jobs of `test-random-execution.yml`, 2026-09-27..12-17, one victim each: `ParseError: Unterminated comment starting line 568`, `Unclosed '{' on line 461`, `Unclosed '('` … in `system/CodeIgniter.php`, loaded by `system/Test/Mock/MockCodeIgniter.php:18` from `CIUnitTestCase::setUp()`. E.g. run 50031674718 job 154230779209, run 38359669342 job 115170620069 (push develop).

## Intent
`admin/create-new-changelog.php`, run with a current and a new version (patch, minor, major), sets `CI_VERSION`, creates the changelog and upgrade pages from their templates and links them in both indexes and the nav. Read in the test body and #9951, #10716. The checkout it ran in is only a fixture.

## Mechanism
- `.github/scripts/run-random-tests.sh` runs the components in parallel (4 jobs on CI) in one checkout; `AutoReview` is one of them.
- `CreateNewChangelogTest` runs the script in that checkout. `replace_file_content()` does `file_put_contents('./system/CodeIgniter.php')`: truncate, then write. `git restore` then deletes the file and writes it again. Three data sets: up to six changes per run of the component.
- Another process that includes the file at that moment compiles a truncated class: `ParseError`. If the file is missing: "Failed to open stream", which the runner already retries as a "transient autoload race".
- **Fingerprint, 12 of 12 jobs:** the reported line is the end of a prefix of 4096 x k bytes of the file at the failing SHA (k = 4, 6, 7 or 8; for an unterminated comment, the comment the prefix cuts). The writer fills the file page by page. `AutoReview` was in every run.

## Deterministic repro
`repro.sh <pages>` holds the script for 3 s with only the first pages written, and runs `AutoloaderTest::testLoadHelpers` meanwhile. It restores the script at the end.

    cd <checkout>; DOCKER_OPTS="-v <kb>/repro/changelog-test-copy:/r:ro" <kb>/targets/codeigniter/ci4-php84.sh bash /r/repro.sh 4

Expected: before the fix, `ParseError: Unterminated comment starting line 562`, 3/3 with 4, 6 and 7 pages (6 gives "unexpected identifier"); after it, the victim passes, 3/3.

## Fix and verification
Branch `fix-changelog-test-copy` (a99c88b8e7, reviewed GREEN): the test copies the script, its templates, `system/CodeIgniter.php` and `docs/` to a temporary directory and runs the script there (it works from its own parent directory). Test only.
- Assertions: all kept, on the copy; one added, the file of the checkout is unchanged. Removed: the skip on uncommitted changes, which protected files the test no longer touches.
- Mutations of the script, 6/6 caught in the three data sets: version not bumped, changelog index, upgrading index, nav not updated, upgrade guide not created, script writing in the checkout.
- Real runner, 2 jobs, about 95 s: `system/CodeIgniter.php` changed 6 times before the fix, 0 after. `Cache`, `Config` and `Files` fail in the container before and after alike.
- `AutoReview` in random order: 3 runs, the file rewritten before, untouched after. PHPStan, Rector and PHP CS Fixer clean on the file.

## Links
- Pattern row: `targets/codeigniter/PATTERNS.md`
- PR: not opened yet
