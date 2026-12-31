#!/bin/bash
# run.sh <SwUnion|SwEnv|SwChain|SwFormat|SwLoad> <testSweep|testStates>
# WD: the CakePHP checkout. PG: postgres://user:password@host:port/<empty database>, a PostgreSQL 18 with autovacuum off
# (pg_clear_relation_stats). testSweep: ANALYZE or VACUUM of each subset of the test's tables after 0, 1 or 2 of its queries;
# testStates: each table never analyzed (-), analyzed while empty (e) or once filled (f).
here=$(cd "$(dirname "$0")" && pwd); kb=$(cd "$here/../../.." && pwd)
export DOCKER_OPTS="-v $here:$here:ro -e DB_URL=$PG -e INJ_AFTER=1000000 -e INJ_POINTS=${INJ_POINTS:-0,1,2} -e INJ_SQLS=${INJ_SQLS:-ANALYZE|VACUUM} -e INJ_CLEAR=${INJ_CLEAR:-1}"
exec "$kb/targets/cakephp/cake-php84.sh" vendor/bin/phpunit --bootstrap "$here/bootstrap.php" --filter "$2" "$here/$1Test.php"
