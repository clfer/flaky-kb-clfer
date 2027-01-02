# cake-01: SelectQueryTest::testUnion and four ORM tests

- Board record: `cake-01` · cause `pgsql-rows-without-order-by` · repository: `cakephp/cakephp` · base branch: `5.x`
- Tests: `testUnion`, `testFindSingleLocaleAssociatedEnv`, `testAssociationChainOrder`, `testFormatResultsBelongsToMany`, `testLoadIntoMany`
- CI failures: 7 jobs, all pgsql: 115096856692, 119104249174 (Env), 156949909061 (Format), 156949909181, 161866572803 (LoadIntoMany),
  160445808092 (Union, the only one on 4.x, PostgreSQL 9.4), 162586572387 (Chain)

## Intent
`union()` with `$overwrite` gives the same rows as the first union; single-locale translations reach contained comments; the order of
contained associations does not change the result (cakephp issue 4454); the junction's `beforeFind` formatter reaches `_joinData`;
`loadInto()` on many entities loads the same associations as `contain()`. None is about the order of rows. Read in the test bodies and docblocks.

## Mechanism
The queries have no `ORDER BY`. PostgreSQL picks a plan from the table statistics, and a hash join or a hash aggregate gives rows in the order of
its hash table, so another plan (or another number of buckets) is another order. `TruncateStrategy` empties and refills the tables around each
test: `TRUNCATE` forgets their size, and the planner then assumes ten pages. Once autovacuum has analyzed one of them, before the test or between
two of its queries, the estimates change for that table only. With no table analyzed all tests pass; most failures take a mix. The whole
`database` suite passed with every fixture table analyzed (ANALYZE), but `testFindSingleLocaleAssociatedEnv` fails with all three of its tables vacuumed.
- `testUnion`: both compared queries are the same distinct UNION (the second argument of `union()` is `$overwrite`, not "all").
- `testAssociationChainOrder`: article 3 has no row in `articles_tags`; when it comes first, `$resultA->articles_tag->author` is NULL.
- Not shown by the logs: that autovacuum ran at that moment. It is the likely trigger, the only process that analyzes tables here.

## Deterministic repro
`inject/run.sh` (its header says how) runs a test for many table states, ANALYZE or VACUUM sent from a second connection. Database:

    docker run -d --rm --name pg --tmpfs /var/lib/postgresql -e POSTGRES_PASSWORD=postgres -p 127.0.0.1:55432:5432 postgis/postgis:18-3.6 -c autovacuum=off
    WD=<checkout> PG=postgres://postgres:postgres@127.0.0.1:55432/postgres repro/pgsql-row-order/inject/run.sh SwEnv testSweep

| test | shortest trigger | failed before | after |
|---|---|---|---|
| `testUnion` | `articles` or `comments` analyzed after its first query | 24 of 48 | 0 of 48 |
| `testFindSingleLocaleAssociatedEnv` | `comments` analyzed | 15 of 48, 20 of 54 | 0 |
| `testFormatResultsBelongsToMany` | `articles_tags` analyzed | 9 of 48, 8 of 54 | 0 |
| `testLoadIntoMany` | `articles` or `site_articles` analyzed (CI's two failures); `articles_tags` alone swaps the tags | 130 of 243 | 0 of 243 |
| `testAssociationChainOrder` | `articles` and `articles_tags` analyzed full, `authors` analyzed while empty | 2 of 54 (the same state, ANALYZE and VACUUM) | 0 of 54 |

48: `testSweep`, 54 and 243: `testStates` (243: `INJ_SQLS=ANALYZE`). `testAssociationChainOrder` passed all of `testSweep` before the fix.

## Fix and verification
Branch `fix-pgsql-row-order`, tests only, last commit `d2a5ab8aea`: `orderBy()` on the queries, `setSort()` on the associations where the tests set them
up, so that the arguments of `contain()` and `loadInto()` stay as they were. `testAssociationChainOrder` also orders by `ArticlesTags.tag_id`: article 1 has
two tags, so two rows tie on `Articles.id`. `testUnion` has one `epilog('ORDER BY id, comment')`, kept by its three queries, since `orderBy()` on a query
with a union goes inside its first `(SELECT …)`; its query on `authors` lost its `orderBy()` (one row; two `ORDER BY` there are a syntax error on SQLite).
The first version sorted in PHP; the maintainers asked for the order in the query.
- **Assertions:** none removed. `testUnion` no longer checks that both results come in the same order when none is asked for, nor a union part with its own
  `ORDER BY` (`testUnionAll` still has one).
- **Mutations,** each fails its fixed test: union overwrite ignored, select overwrite ignored, a union with another column (same row count, caught by
  the changed comparison), locale ignored for the contained comments, `EagerLoader::_fixStrategies()` off, association formatters off,
  `loadInto()` keeping one row.
- **Suites:** PostgreSQL 18 `database` suite (3444 tests), SQLite the same, MySQL 8.4 and PostgreSQL with autoquoting on the changed classes. phpcs, `stan-tests` and Rector clean on the changed files. SQL Server and MariaDB: not run.

## Not fixed here
- 4.x has the same five tests; `testUnion` failed there. The fix targets 5.x, and 4.x does not receive it.
- `testHydrateBelongsToMany` has the same query as `testFormatResultsBelongsToMany`; no failure of it is known.

## Links
- Pattern row: `targets/cakephp/PATTERNS.md`
