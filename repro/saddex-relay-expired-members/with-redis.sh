#!/bin/bash
# with-redis.sh <name> <hz> <active-expire 0|1> <cmd...>: runs the command from the predis worktree, in PHP 8.0 with Relay (relay80.Dockerfile),
# next to its own Redis. USE_RELAY= (empty) runs without Relay.
n=pd03-$1; hz=$2; ae=$3; shift 3
docker run -d --rm --name $n -e TLS_ENABLED=no -e REDIS_CLUSTER=no -e PORT=6379 -e REDIS_PASSWORD=foobar redislabs/client-libs-test:8.12.0 --enable-debug-command yes --enable-module-command yes --save "" --requirepass foobar --hz $hz >/dev/null
cli() { docker exec $n redis-cli -a foobar --no-auth-warning "$@"; }
for i in $(seq 50); do [ "$(cli ping 2>/dev/null)" = PONG ] && break; sleep .2; done
[ $ae = 0 ] && cli debug set-active-expire 0 >/dev/null
WD=${WD:-$PWD}
docker run --rm --network container:$n --user $(id -u):$(id -g) -e HOME=/tmp -e USE_RELAY=${USE_RELAY-true} -v $WD:$WD -w $WD predis-relay80 "$@"
rc=$?; docker stop -t1 $n >/dev/null; exit $rc
