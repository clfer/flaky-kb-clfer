# pma-02: StructureTest::testChangeColumn

- Board record: `pma-02` · entry id: `UNATTRIBUTED Selenium (Table/Structure)#40b9188f` · repository: `phpmyadmin/phpmyadmin` · base branch: `QA_5_2`
- CI failures: 9 job logs, 2026-10-03 to 12-22, all at `StructureTest.php:82`, the click on the "Structure" menu link right after "Save". 7 are `StaleElementReferenceException: stale element reference: stale element not found` (e.g. job 117429091067), 2 `NoSuchElementException` on `partial link text "Structure"` (jobs 122555778341, 157575802847).

## Intent
A column can be changed (here renamed) through the Change form of the table structure page, and the structure page opened afterwards from the menu shows the new name. Read from the test body.

## Mechanism
The "Change" page does not load `js/src/table/structure.js`, so nothing handles its form with Ajax: "Save" is a plain POST to `/table/structure/save` that loads a new document. The menu link has the class `disableAjax`, so it loads a new document too, and `waitAjax()` waits for neither. If WebDriver's `click()` on "Save" returns before the navigation starts, "Structure" is found in the old document and is gone when it is clicked (stale), or it is searched in the new one before its menu is parsed (no such element, not reproduced).

The cause stays likely: without injection, `click()` always waited for the new page here (Chromium 156; 0/8 early returns with the browser limited to one CPU, and none with a server delay of 150 ms to 3 s). Ruled out: a script replacing the link in the new page (watched for 2 s, it stays attached).

## Deterministic repro
`late-submit.patch` starts the navigation of "Save" 300 ms after the click; `slow-click.patch` holds each WebDriver click for 1.5 s, between the search of the element and the click. From the worktree, after `selenium.sh install` (both files are git-ignored, so copy them first and copy them back afterwards):

    patch -p1 < <kb>/repro/change-column-stale/late-submit.patch
    patch -p1 < <kb>/repro/change-column-stale/slow-click.patch
    <kb>/targets/phpmyadmin/selenium.sh up
    <kb>/targets/phpmyadmin/selenium.sh test pma test/selenium/Table/StructureTest.php testChangeColumn

Before the fix: 2/2 fail at `:82` with the CI message. After it: 2/2 pass.

## Fix and verification
After "Save", wait for `#tablestructure`, which the Change page does not have; after the click on "Structure", wait until that table is stale, then for the new one. No assertion removed or weakened. Mutation (`SaveController` reports success without running its `ALTER TABLE`): the fixed test fails, `val3` expected and `val` found. Class 3/3 on the unmodified page.
