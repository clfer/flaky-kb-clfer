# Finished fixes: phpmyadmin/phpmyadmin

One line per fix in a final state (merged, closed, rejected, dropped, already fixed), newest id first. Open fixes are on the board only. Cause and usual fix: `PATTERNS.md`; repro notes: `repro/<slug>/` at the repository's root.

| Id | Test | Branch | Outcome | Notes |
|---|---|---|---|---|
| pma-01 | Selenium `Database\ProceduresTest` (Add, Edit, Drop procedure), clicks in `getSqlMode()` | QA_5_2 | merged 2026-12-23, [phpmyadmin/phpmyadmin#20727](https://github.com/phpmyadmin/phpmyadmin/pull/20727) | Click during the query box's `slideToggle`; wait for `#sqlqueryform :animated` to end. Merged with [phpmyadmin/phpmyadmin#20729](https://github.com/phpmyadmin/phpmyadmin/pull/20729) (`create-release.sh` without brick/math's `CHANGELOG.md`). `repro/procedures-extra-options` |
