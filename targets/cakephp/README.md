# cakephp/cakephp

Ids and scan directory: `KNOWLEDGE.md` "This analysis". Upstream PR rules: `CHECKLIST.md`.

## Test runs
- Image and runner: `cake-php84.Dockerfile`, `cake-php84.sh` (their headers say how). `WD=<checkout> COMPOSER_PHAR=<phar> <kb>/targets/cakephp/cake-php84.sh php /usr/local/bin/composer install`,
  then `… vendor/bin/phpunit --testsuite database --filter …`. The tools: `composer install --working-dir=tools`.
- Default database: SQLite in memory. Others: `DOCKER_OPTS="-e DB_URL=postgres://postgres:postgres@127.0.0.1:55432/postgres"` (host network); CI's servers: `postgis/postgis:18-3.6`, `mysql:8.4`.
  Runs in parallel need one database each: the bootstrap drops and creates the schema.
- `CAKE_TEST_AUTOQUOTE=1`: the variant CI also runs on the `database` suite (`tests/TestCase/Database`, `tests/TestCase/ORM`).
- That suite takes about 1 min 15 s on PostgreSQL in two or three parts, more in one process.
- The clone is `blob:none`: `git log -S` downloads the history file by file. Use the search and the blame of GitHub's API.

## Lessons
- `union($query, true)`: the second argument is `$overwrite`, not "all"; `unionAll()` is the other method.
- Ordering a whole union: `epilog('ORDER BY …')`. `orderBy()` goes inside the first `SELECT`. SQLite and SQL Server put no parentheses around the
  members, so the epilog is a syntax error there when the last member has its own `ORDER BY`. The maintainers prefer an order in the query to a
  sort in PHP (review of cake-01, 2027-01).
- `TRUNCATE` around each test resets the planner's idea of a table's size, `pg_statistic` survives it: a plan can depend on tests that ran before
  (`repro/pgsql-row-order/`). PostgreSQL 18's `pg_clear_relation_stats()` and `pg_clear_attribute_stats()` give a clean start.
