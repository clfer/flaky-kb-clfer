# pma-03: SqlQueryTest::testServerSqlQuery, testDatabaseSqlQuery, testTableSqlQuery

- Board record: `pma-03` · entry id: `UNATTRIBUTED Selenium (SqlQuery)#40b9188f` · repository: `phpmyadmin/phpmyadmin` · base branch: `QA_5_2`
- CI failures: 3 jobs, all on the code of `QA_5_2`: 111240685675 (2026-10-03, table) and 151964055860 (2026-12-14, database), `ElementClickInterceptedException` on `a.inline_edit_sql` at `SqlQueryTest.php:106`; 111234995241 (2026-10-03, database), `Cannot read properties of undefined (reading 'setValue')` at `:108`.
- The entry mixes other failures (every job log read, 2026-12-24): a regression of `master`, 2026-11-16 to 22 (`:151`, "Go" of the inline editor failed, so the old result was still shown; fixed by phpmyadmin/phpmyadmin#20644); jobs that failed before any test; one login timeout in `setUp()` (134905071137).

## Intent
A query typed on the server, database and table SQL pages runs and shows its result; from that result, the inline edit link opens an editor where another query can be typed and run, and its result is shown. Read from the test body.

## Mechanism
That of pma-01 (`repro/procedures-extra-options/`): on success, `js/src/sql.js` inserts the results and in the same task starts `slideToggle('fast')` on the query box above them. `assertInlineEdit()` clicks the link while it moves up. The click hits another element (`:106`) or is lost. The click handler (`js/src/functions.js`) creates the inline CodeMirror synchronously, so a lost click is what leaves `$('.cm-s-default')[1]` undefined (`:108`): waiting for the editor after the click would not help.

## Deterministic repro
From the worktree, two versions of the page: the real slide repeated 11 times, and the slide stretched to 1.5 s.

    sed "s/\$link.siblings().slideToggle('fast');/for (var i = 0; i < 11; i++) { \$link.siblings().slideToggle('fast'); }/" js/dist/sql.js > /tmp/sql-rep11.js
    sed "s/slideToggle('fast')/slideToggle(1500)/" js/dist/sql.js > /tmp/sql-slow.js
    WEB_OPTS="-v /tmp/sql-rep11.js:$PWD/js/dist/sql.js:ro" <kb>/targets/phpmyadmin/selenium.sh up
    <kb>/targets/phpmyadmin/selenium.sh test pma test/selenium/SqlQueryTest.php

Before the fix: repeated slide 3/3 then 2/3 tests fail, 4 with the message of `:106`, 1 on the click on "Go" (`:114`); stretched slide 2/3 fail, one with each CI message. After it: 3/3 pass on both. Unmodified page: 3/3 before, 2 x 3/3 after.

## Fix and verification
Wait for the end of the animation before the click. No assertion removed or weakened. Mutations of `js/dist/functions.js`: the link opens no editor, 3/3 fixed tests fail; "Go" of the inline editor submits nothing, the database and table tests fail. The server test passes the second one, before the fix as after it: the first cell of its first result is already `1`, the value expected from the inline query.

Independent review GREEN on 51e867ab8c (2026-12-24): repro and mutations confirmed, whole Selenium suite 55/55.
