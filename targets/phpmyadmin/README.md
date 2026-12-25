# phpmyadmin/phpmyadmin

Ids and scan directory: `KNOWLEDGE.md` "This analysis". Upstream PR rules: `CHECKLIST.md`.

## Test runs
- **Selenium tests:** `<kb>/targets/phpmyadmin/selenium.sh` from the worktree: `install`, `up`, `test pma test/selenium/Database/ProceduresTest.php`, `down` (usage in its header). `test/selenium` on `QA_5_2`, `tests/end-to-end` on `master`; the script finds which one the worktree has. About 35 s per test; two stacks can run side by side.
- Unit tests: `vendor/bin/phpunit --no-logging --no-coverage <file>` in the `pma-php84` image (whole suite `--testsuite unit`: under 1 minute). `QA_5_2` also runs on PHP 7.2, on Linux and on Windows: `php:7.2-cli` needs `mysqli`, and a `vendor/` installed with `platform.php` 7.2.34 in a copy of the worktree.
- Static checks of a changed file, in the `pma-php84` image: `vendor/bin/phpcs <file>` and `vendor/bin/phpstan analyse <file>`. On one file alone PHPStan always reports the two PHPUnit attribute classes as missing.

## Lessons
- The Selenium jobs print testdox, which the scanner does not read: take the exception and the `...Test.php` line numbers from each job log. The line, not the test name, gives the cause: failures of three tests were all in one `setUp()` helper (pma-01).
- `waitAjax()` reads `AJAX.active`, which only the page loader sets: it does not wait for the `$.post` of a query, nor for an animation.
- Links with the class `disableAjax` (the tabs of the menu) and forms whose page does not load the script that handles them load a whole new page. The web server's log (`docker logs <name>-web`) shows it: no `ajax_request` in the URL (pma-02).
- A killed `selenium.sh test` leaves its container and its browser session behind, and the next test waits for the session: remove the container, then `down` and `up`.
- An `UNATTRIBUTED Selenium (...)` entry groups every failure of that job name, whatever its cause: count the jobs by exception and line before trusting its total (pma-03: 3 jobs of the cause among an entry's 23 failures; most others were a regression of `master`).
- Check the path in the stack before choosing the base: `tests/end-to-end` is the code of `master`, `test/selenium` that of `QA_5_2`, whatever the branch of the job (pma-04).
- A "timeout" error is not always a wait that ran out: compare it with the length of the browser session in the job log (pma-04: "script timeout" in sessions of a few seconds).
- The default theme has CSS transitions off (`$enable-transitions: false`): look for Bootstrap's timers, not for a fade or a slide; jQuery animations (`slideToggle`) do run (pma-05). An injected CSS transition gives the CI message too, but the real page has none.
