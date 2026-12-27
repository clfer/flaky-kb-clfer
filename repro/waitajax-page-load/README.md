# pma-04: ServerSettingsTest::testHideLogo, testHideDatabase, ExportTest::testDbExport, testTableExport (waitAjax)

- Board record: `pma-04` · cause: `selenium-waitajax-script-timeout` · entries: `UNATTRIBUTED Selenium (ServerSettings)#40b9188f`, `UNATTRIBUTED Selenium (Export)#40b9188f` · repository: `phpmyadmin/phpmyadmin` · base branch: `master`
- CI failures: 11 jobs, 2026-10-04 to 12-07, all on the code of `master` (`tests/end-to-end`):
  - 9 `ScriptTimeoutException: script timeout` in `waitAjax()`: 6 in `ServerSettingsTest::saveConfig()` (111454283359, 113586145606, 123579296485, 123581771471, 126077290092, 134944862951), 3 in `ExportTest::doExport()` (117703605568, 140456776099, 146370356249).
  - 2 `UnknownErrorException … Node with given id does not belong to the document` in `waitUntilElementIsStale()`, second save of a `ServerSettingsTest` test (121756122514, 146163404561).
- Not this cause: the other jobs of the two entries failed before any test, or with the whole suite. Two Export jobs of `QA_5_2` (123164024100, 137908808621) waited 30 s for `#textSQLDUMP` at `ExportTest.php:176`; cause unknown.

## Intent
A setting saved with Apply is confirmed and takes effect in the page that follows; the custom export of a server, database or table shows a text with the expected rows and statements. The two helpers only synchronise. Read from the test bodies.

## Mechanism
Apply and Export submit a form of class `disableAjax`, so the browser loads a new page. ChromeDriver checks that no navigation is pending, then prepares the async script; when the page is replaced in between, it answers "script timeout" at once. Its log shows it: `Done waiting for pending navigations. Status: ok`, `Page.frameStartedNavigating`, `Runtime.executionContextsCleared`, then the error 70 ms after the command. In CI too the failing sessions last a few seconds, not 30. A page replaced later, while the script polls, does no harm: the driver runs the script again in the new page (30/30), so the triage's "the polling script dies with the old document" was wrong.

The same race in `isEnabled()`, which `stalenessOf()` calls, gives the "Node with given id" error instead of a stale element.

## Repro
`driver-race.php` replaces a plain page once, 0 to 30 ms after a script (chromedriver 156 started by hand in the browser container, `chromedriver --port=9515`):

| Call made while the page is replaced | Page changes | CI error |
|---|---|---|
| async script that calls back at once | 342 | 41 |
| sync script | 586 | 0 |
| `isEnabled()` | 202 | 23 |

Run again on 2026-12-27 with `race.php` (one mode per run, 50 s, page `page.php`, Selenium's own driver): async script 15 of 224, sync script 0 of 226; in the sequence of `saveConfig()`, the old staleness check 10 of 156, the old message removed before the click 0 of 142. The output of the 41 of 342 run is not kept.

    docker run -d --name pma-page --network container:pma-sel -v <kb>/repro/waitajax-page-load:/b:ro pma-php84 php -S 0.0.0.0:8100 -t /b
    docker run --rm --network container:pma-sel -v $PWD/vendor:/v/vendor:ro -v <kb>/repro/waitajax-page-load:/b:ro pma-php84 php /b/race.php async   # sync, oldcheck, newcheck

The second fix avoids `isEnabled()`: it removes the old message, clicks, then looks for a message. On another small page (independent review), the old check failed 15 times in 147 page changes, this sequence 0 in 125.

In the tests, one replacement hits rarely, so the page is replaced 20 times, 150 ms apart, before the real one:

    cat public/js/main.js <kb>/repro/waitajax-page-load/replace-many.js > /tmp/main.js
    WEB_OPTS="-v /tmp/main.js:$PWD/public/js/main.js:ro -v <kb>/repro/waitajax-page-load/chain.html:$PWD/public/setup/index.php:ro" <kb>/targets/phpmyadmin/selenium.sh up
    <kb>/targets/phpmyadmin/selenium.sh test pma tests/end-to-end/ServerSettingsTest.php testHide
    <kb>/targets/phpmyadmin/selenium.sh test pma tests/end-to-end/ExportTest.php 'testDbExport.*#0'

Before the fix 3/3 fail, with the CI message and calls; after it 3/3 pass (both versions of the fix). This repeats the race, it does not show how often one replacement hits. With 60 replacements 10 ms apart the sync script fails too ("timeout"), once the driver's own retries are used up: a real page change replaces the page once.

On the real settings page with the form sent 4 to 25 ms late, one page change gave both CI errors, rarely: 1 script timeout in 27 first saves; the Node error in 0 of 37, then 1 of 72 later saves. Another try, in the independent review: 0 of 28.

## Fix and verification
Branch `fix-waitajax-page-load`, commit 9834f24d06:
- `waitAjax()` polls `AJAX.active` with sync scripts, for up to 30 s as before.
- `ServerSettingsTest::saveConfig()` removes the old `.alert-success` from the page before the click on Apply, then waits for one, up to 30 s instead of 5: it can only come from the new page. It no longer calls `waitAjax()` nor `waitUntilElementIsStale()`, which had no other caller and is removed.

No assertion removed or weakened. Mutations: preferences not saved, both `testHide…` tests fail on the hidden element; second save never submitted, both time out at it; empty export, the 3 `testTableExport` cases fail. On the real settings page with the late form, 0 of 30 first saves and 0 of 36 later ones fail: too few to prove the fix, but the calls that failed are gone. End-to-end suite of `master` with the fix, unmodified page: 21 files, 61 tests, all pass. Independent review: GREEN on 9834f24d06 (`replace-many.js` 3/3 fail before and 0/3 after, mutations confirmed, suite 61/61). Repro (3/3 fail before, 0/3 after) and the three mutations run again on this commit on 2026-12-27, same results.

On 2026-12-27, at a maintainer's request on the pull request, the removal of the old message moved to `TestBase::removeElements()`: commit 6411e5ab6f replaces 9834f24d06. Independent review GREEN on it (`replace-many.js` 3/3 fail on the base and 3/3 pass with it, suite 61/61, phpcs and PHPStan clean). The figures above were measured on 9834f24d06 and earlier.

**First version, dropped (12dc0c5a04, 2026-12-26):** it kept `waitUntilElementIsStale()` and took the "Node with given id" error as stale, recognised by its message. The wording of a driver's message is no contract and can change without notice (user decision): change the sequence so that the failing call is not made, rather than interpret its error.
