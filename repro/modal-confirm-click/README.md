# pma-05: CreateDropDatabaseTest::testCreateDropDatabase, TrackingTest::testDropTracking (confirm button of a modal)

- Board record: `pma-05` · cause: `selenium-modal-confirm-not-interactable` · entries: `UNATTRIBUTED Selenium (CreateDropDatabase)#40b9188f`, `UNATTRIBUTED Selenium (Tracking)#40b9188f` · repository: `phpmyadmin/phpmyadmin` · base branch: `master`
- CI failures: 2 jobs, 2026-11-18, both on the code of `master` (`tests/end-to-end`), `ElementNotInteractableException: element not interactable`:
  - 134778897155 (push `master`): `#dropDatabaseModalDropButton`, `CreateDropDatabaseTest.php:73`
  - 134814803346 (pull request 20580): `#functionConfirmOkButton`, `TrackingTest.php:156`
- Not this cause: the 6 other failures of the two entries, from runs broken as a whole (read by the triage of 2026-12-24).

## Intent
A database created on the Databases page exists, and dropping it there (checkbox, Drop, confirmation) removes it. Deleting the tracking data of a table, once confirmed, shows the success message and lists the table as untracked. Read from the test bodies.

## Mechanism
Bootstrap's `Modal.show()` sets `display: block` in the callback of its backdrop, which `executeAfterTransition()` calls from a `setTimeout()` of 5 ms plus the length of the CSS transition. The themes `pmahomme`, `original` and `metro` set `$enable-transitions: false`, so there is no fade: the triage's "Bootstrap still fades the modal in" was wrong, only the 5 ms timer is left. Until it runs, the button is in the page but in a `display: none` modal. The tests find it by presence and click at once.

Measured in the page: the modal shows 10 ms after the opening click, and up to 187 ms after it with the browser limited to 0.3 CPU. WebDriver sends the next click about 55 ms after the first returned. A page stalled at that moment is enough.

Fingerprint: "element not interactable" on a button that is in the page is what a `display: none` modal gives, in two tests that share only this step. The stall itself leaves no trace in the job logs, and no failure was seen without injection (0 in 170 openings of the modal, 50 of them with the CPU limited): the root cause stays likely.

## Deterministic repro
The page's own timer made late, 1.5 s instead of 5 ms:

    sed 's/durationPadding = 5;/durationPadding = 1500;/' public/js/vendor/bootstrap/bootstrap.js > /tmp/bootstrap-late.js
    WEB_OPTS="-v /tmp/bootstrap-late.js:$PWD/public/js/vendor/bootstrap/bootstrap.js:ro" <kb>/targets/phpmyadmin/selenium.sh up
    <kb>/targets/phpmyadmin/selenium.sh test pma tests/end-to-end/CreateDropDatabaseTest.php
    <kb>/targets/phpmyadmin/selenium.sh test pma tests/end-to-end/TrackingTest.php testDropTracking

Before the fix 4/4 fail with the CI message at the CI calls; after it 4/4 pass.

## Fix and verification
Branch `fix-modal-confirm-click`: wait for the button with the existing `waitUntilElementIsVisible(…, 30)` instead of its presence, in the two tests and in the 8 other clicks on `#functionConfirmOkButton` (same modal, same race, no failure seen there). No assertion removed or weakened.

Mutations: the server reports the drop without running it, `CreateDropDatabaseTest` fails at line 87; it reports the tracking data as deleted without deleting it, `testDropTracking` fails at line 175. End-to-end suite of `master` with the fix, unmodified page: 21 files, 60 tests, all pass. Independent review: GREEN on fe757f82ff (repro and mutations confirmed, the 9 changed files pass).

`QA_5_2` has the same click without a wait (`test/selenium/CreateDropDatabaseTest.php:76`); no failure seen there, not fixed.
