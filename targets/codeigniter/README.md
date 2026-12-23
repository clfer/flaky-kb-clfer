# codeigniter4/CodeIgniter4

Ids and scan directory: `KNOWLEDGE.md` "This analysis". Upstream PR rules: `CHECKLIST.md`.

## Test runs
- Image and wrapper: `ci4-php84.Dockerfile`, `ci4-php84.sh` (PHP 8.4 with intl; the default database is SQLite in memory). From the worktree: `<kb>/targets/codeigniter/ci4-php84.sh php vendor/bin/phpunit --no-coverage <file>`; first `COMPOSER_PHAR=<phar> … composer install`.
- One component in random order: add `--order-by=random tests/system/<Component>`. The real parallel run of the random-order workflow: `bash .github/scripts/run-random-tests.sh --max-jobs 2` (Cache and others need Redis and more, not in the image).
- Static checks of one file: `vendor/bin/phpstan analyse <file>`, `vendor/bin/rector process --dry-run <file>`, and, after `composer install --working-dir=utils`, `utils/vendor/bin/php-cs-fixer check --config=.php-cs-fixer.tests.php --path-mode=intersection <file>`.
- The clone needs the tags: `AutoReview` tests call `git describe` and skip without them.

## Lessons
- The random-order workflow runs the components in parallel in one checkout: a test that changes a tracked file is seen by every other component. The victim changes at each failure, so look for the writer, not at the victim.
- A `ParseError` in a file that is valid in the commit: compare the reported line with the ends of the file's prefixes of 4096-byte multiples at the failing SHA. In 12 of 12 jobs it fell on one of them, which shows a file read while it was being written (cig-01).
