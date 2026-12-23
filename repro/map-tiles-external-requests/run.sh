#!/bin/bash
# Map browser suites against the built e2e app, in one private network namespace per run.
# MOUNT=<file>:<path in the app>:ro replaces one built asset (mutation checks).
# Usage: run.sh <worktree> <out dir> <label> <project> <blackholed hosts, comma separated, or -> <bridge> [playwright args...]
W=$1; OUT=$2; L=$3; P=$4; H=$5; B=$6; shift 6
mkdir -p "$OUT/$L"; here=$(cd "$(dirname "$0")" && pwd)
hosts=(); [ "$H" != - ] && for h in ${H//,/ }; do hosts+=(--add-host "$h:127.0.0.1"); done
srv=ux10-srv-$L-$$
docker run -d --rm --name "$srv" "${hosts[@]}" ${MOUNT:+-v "$MOUNT"} --user "$(id -u):$(id -g)" -e PHP_CLI_SERVER_WORKERS=4 -v "$W:$W" -w "$W/apps/e2e" sf-php84 php -S 0.0.0.0:9876 -t public >/dev/null || exit 9
docker run --rm --network "container:$srv" --user "$(id -u):$(id -g)" -e HOME=/tmp -e CI=1 -e BLACKHOLE_LOG=/out/blackhole -e H="$H" -v "$W:$W" -v "$here:/repro:ro" -v "$OUT/$L:/out" -w "$W/src/Map/src/Bridge/$B/assets" mcr.microsoft.com/playwright:v1.66.0-noble bash -c '
c=$(ls -d /ms-playwright/chromium-*/chrome-linux*/chrome | head -1)
export UX_BROWSERS="{\"chrome@lowest\":{\"executablePath\":\"$c\"},\"chrome@latest\":{\"executablePath\":\"$c\"}}"
[ "$H" != - ] && { node /repro/blackhole.mjs & }
for i in $(seq 50); do node -e "fetch(\"http://localhost:9876/\").then(()=>process.exit(0),()=>process.exit(1))" && break; sleep .2; done
"$0"/node_modules/.bin/playwright test --reporter list --output /out/pw "$@"' "$W" --project "$P" --trace off "$@" > "$OUT/$L/log" 2>&1
echo "$L exit $? blackholed connections: $(cat "$OUT/$L/blackhole" 2>/dev/null || echo 0)"
grep -E '✓|✘|^  [0-9]+ (passed|failed)|navigating' "$OUT/$L/log" | cut -c1-160
docker stop -t 1 "$srv" >/dev/null
