# Finished fixes: phpmyadmin/phpmyadmin

One line per fix in a final state (merged, closed, rejected, dropped, already fixed), newest id first. Open fixes are on the board only. Cause and usual fix: `PATTERNS.md`; repro notes: `repro/<slug>/` at the repository's root.

| Id | Test | Branch | Outcome | Notes |
|---|---|---|---|---|
| pma-08 | None: documentation, `CONTRIBUTING.md` | QA_5_2 | merged 2026-12-27, [phpmyadmin/phpmyadmin#20746](https://github.com/phpmyadmin/phpmyadmin/pull/20746) | Says that translations are changed on Weblate, never by a pull request, after the maintainer closed the two `km.po` pull requests (pma-07, pma-07-master). |
| pma-03 | Selenium `SqlQueryTest` (inline edit) | QA_5_2 | merged 2026-12-24, [phpmyadmin/phpmyadmin#20732](https://github.com/phpmyadmin/phpmyadmin/pull/20732) | Inline edit link clicked during the query box's `slideToggle`, as pma-01; wait for the end of the slide before the click. `repro/sqlquery-inline-edit` |
| pma-02 | Selenium `Table\StructureTest::testChangeColumn` | QA_5_2 | merged 2026-12-24, [phpmyadmin/phpmyadmin#20731](https://github.com/phpmyadmin/phpmyadmin/pull/20731) | Structure menu link clicked right after Save, which loads a new page: likely found in the old page and gone when clicked (seen with injection only). Wait for each new page before using it. `repro/change-column-stale` |
| pma-01 | Selenium `Database\ProceduresTest` (Add, Edit, Drop procedure), clicks in `getSqlMode()` | QA_5_2 | merged 2026-12-23, [phpmyadmin/phpmyadmin#20727](https://github.com/phpmyadmin/phpmyadmin/pull/20727) | Click during the query box's `slideToggle`; wait for `#sqlqueryform :animated` to end. Merged with [phpmyadmin/phpmyadmin#20729](https://github.com/phpmyadmin/phpmyadmin/pull/20729) (`create-release.sh` without brick/math's `CHANGELOG.md`). `repro/procedures-extra-options` |
