#!/bin/bash
# Mutation check. Usage: mutate.sh <worktree> <output folder>. Each mutated source file is mounted over the original,
# the worktree is not changed. No network, but for client-ignored-network-up: the tests must catch a return to the live
# hosts when these answer too. homepage-status-ignored passes, on main as well (known gap, README.md).
wt=$(readlink -f "$1") out=$(readlink -f "$2")
filter='ComponentNewCommandTest|ComponentUpdateDepsCommandTest'
mutate() { # name, file, text, replacement, network (none)
  local dir; dir=$(mktemp -d); local git_dir; git_dir=$(git -C "$wt" rev-parse --path-format=absolute --git-common-dir)
  python3 - "$wt/$2" "$dir/m.php" "$3" "$4" <<'P' || { echo "$1: text not found"; return 1; }
import sys
s = open(sys.argv[1]).read(); assert s.count(sys.argv[3]) == 1
open(sys.argv[2], 'w').write(s.replace(sys.argv[3], sys.argv[4]))
P
  chmod -R a+rX "$dir"
  { echo "# $(git -C "$wt" rev-parse --short=10 HEAD) | mutation $1 in $2: '$3' -> '$4' | network ${5:-none} | phpunit --filter $filter"
    docker run --rm --network "${5:-none}" -v "$wt:$wt" -v "$dir/m.php:$wt/$2:ro" -v "$git_dir:$git_dir:ro" -w "$wt" \
      --user "$(id -u):$(id -g)" -e HOME=/tmp sf-php84 php dev/vendor/bin/phpunit -c dev/phpunit.xml.dist --colors=never --filter "$filter"
  } > "$out/mutation-$1.txt" 2>&1
  echo "== $1: $(grep -hE '^OK|^Tests:' "$out/mutation-$1.txt")"; grep -E '^[0-9]+\) ' "$out/mutation-$1.txt" | sed 's/.*Command\\//' | sort -u
  rm -r "$dir"
}
C=dev/src/Composer.php N=dev/src/Command/ComponentNewCommand.php U=dev/src/Command/ComponentUpdateDepsCommand.php
mutate dev-version-kept $C "=== 'dev'" "=== 'never'" &
mutate oldest-version $C $'$minor);\n\n            break;' '$minor);' &
mutate client-ignored $C '$httpClient ?: new Client()' 'new Client()' &
mutate client-ignored-network-up $C '$httpClient ?: new Client()' 'new Client()' bridge &
wait
mutate wrong-proto-url $N '/googleapis/master/' '/googleapis/main/' &
mutate service-config-ignored $N "['publishing']['documentation_uri']" "['publishing']['other']" &
mutate overwrite-not-asked $N '$input->isInteractive() && is_dir(' 'false && is_dir(' &
wait
mutate bump-keeps-version $U '$composerJson[$require][$package] = $version;' '$composerJson[$require][$package] ??= $version;' &
mutate wrong-short-name $N "'api_shortname' => \$new->shortName" "'api_shortname' => \$new->displayName" &
mutate bump-other-package $U 'getLatestVersion($package,' "getLatestVersion('google/cloud-core'," &
mutate homepage-status-ignored $N '>= 400' '>= 600' &
wait
