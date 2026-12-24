# Flaky-test patterns: phpmyadmin/phpmyadmin

Seen in this target. Patterns that hold for any target: `PATTERNS.md` at the repository's root (its section 1 gives the
format of a row). `flaky_scan.py candidates` matches the rows of both.

## 1. Classification patterns

| Signature | Cause | Usual fix |
|---|---|---|
| `ElementClickInterceptedException` or `ElementNotInteractableException` right after a query was run on the SQL page (`Database\ProceduresTest::getSqlMode()`, 33 failures in 24 jobs, 2026-09..12; `SqlQueryTest::assertInlineEdit()`, 3 jobs, 2026-10..12, one of them with `Cannot read properties of undefined (reading 'setValue')`: the lost click opened no editor) | the results appear while `js/src/sql.js` still collapses the query box above them (`slideToggle('fast')`): everything below moves up by about 580 px in 200 ms, so a click hits another element or is lost | wait until `jQuery("#sqlqueryform :animated").length === 0` before the click, then for the state the click opens; not `waitAjax()` nor a sleep after the click (`repro/procedures-extra-options/`, `repro/sqlquery-inline-edit/`) |
| `StaleElementReferenceException`, or `NoSuchElementException` on a menu link, right after a form was saved (`Table\StructureTest::testChangeColumn`, 9 jobs, 2026-10..12) | likely: the form is a plain POST that loads a new page, and WebDriver's `click()` returned before the navigation started, so the next element is found in the old page | wait for an element that only the new page has before using it; when both pages have it, wait for the old one with `stalenessOf()`; not `waitAjax()` (`repro/change-column-stale/`) |
| `script timeout` in `waitAjax()`, or `Node with given id does not belong to the document` in `waitUntilElementIsStale()`, right after a click that loads a new page (`ServerSettingsTest`, `ExportTest` on `master`, 11 jobs, 2026-10..12) | the page is replaced while ChromeDriver starts an async script (it answers "script timeout" at once, not after 30 s) or checks an element | poll with sync scripts from PHP instead of `executeAsyncScript()`; take the "Node with given id" error as stale (`repro/waitajax-page-load/`) |
