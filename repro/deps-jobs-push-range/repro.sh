#!/bin/bash
# repro.sh <checkout of symfony with the .github/ to test> <7.4|8.2> <SecurityBundle|FrameworkBundle> [forget-bump]
# Replays the low-deps block of one bundle for the pushes of 2026-12-16 05:46Z, with the split and Packagist as they were:
# the lagging packages are pinned to the commits CI installed, and everything released later is dropped.
# Needs: docker image sf-php84, COMPOSER_PHAR (executable composer phar), gh, python3, WORK (an empty scratch directory).
set -e
SRC=$(realpath "$1"); V=$2; B=$3; KB=$(cd "$(dirname "$0")/../.." && pwd); : "${WORK:?}" "${COMPOSER_PHAR:?}"
case $V in
  7.4) HEAD_SHA=08de4ea9e2ed38e3c3f197dcf043291f144025b1; BEFORE=5b647dd3e5d7a52042ad1f9f56ab929692580203
       LAG="security-core=17aab06 security-http=7a087b6 routing=32275b9"; FILTER=RedirectControllerTest;;
  8.2) HEAD_SHA=74988c87253eb64a29f2141898059655e146e417; BEFORE=c7852aa81a3b48e90bab3527d9ba64ed59d45426
       LAG="security-core=d12a584 security-http=5f54e90 http-kernel=a45b8eb"; FILTER=CacheAttributeListenerTest;;
esac
[ $B = SecurityBundle ] && FILTER=RememberMeTest
W=$(realpath "$WORK")/$V-$B-$(git -C "$SRC" rev-parse --short HEAD)${4:+-$4}; C=src/Symfony/Bundle/$B
mkdir "$W" "$W.lag" "$W.home"; cd "$W"
export WD=$W COMPOSER_ROOT_VERSION=$V.x-dev DOCKER_OPTS="-v $W.home:/tmp/composer -v $W.lag:$W.lag:ro -e SYMFONY_DEPRECATIONS_HELPER=weak"
exec 3>&1 >"$W.log" 2>&1
trap 'r=$?; [ $r = 0 ] || { echo "exit $r, log $W.log" >&3; }' EXIT
echo "1/4 checkout" >&3
git init -q; git config user.name Symfony; git config user.email ''
git fetch -q --depth=2 https://github.com/symfony/symfony $HEAD_SHA; git checkout -q FETCH_HEAD
cp "$SRC/.github/build-packages.php" .github/; cp .github/composer-config.json "$W.home/config.json"

echo "2/4 build-packages, as the workflow of $SRC does" >&3
python3 - "$SRC/.github/workflows/unit-tests.yml" "$W.step" <<'P'
import sys, yaml
s = [x for x in yaml.safe_load(open(sys.argv[1]))['jobs']['tests']['steps'] if x.get('name') == 'Configure environment'][0]['run']
a = s.find('# A push can bring'); a = a if a >= 0 else s.index('# Create local composer packages')
open(sys.argv[2], 'w').write(s[a:s.index('# For the highest branch')].replace('${{ matrix.mode }}', 'low-deps'))
P
php() { "$KB/php84.sh" sh -c 'git config --global user.name Symfony; git config --global user.email s@s; exec php -d memory_limit=-1 "$@"' -- "$@"; }
GITHUB_ENV=/dev/null; SYMFONY_VERSION=$V; GIT_REMOTE=https://github.com/symfony/symfony; PUSH_BASE=$BEFORE
. "$W.step"
mv composer.json.phpunit composer.json

echo "3/4 pin the split and Packagist to the push" >&3
python3 - "$W" "$C" "$V" "$LAG" "$4" <<'P'
import json, re, subprocess, sys
w, c, v, lag, bump = sys.argv[1:]
gh = lambda *a: subprocess.check_output(['gh', 'api', *a], text=True)
d = json.load(open(w + '/packages.json'))
for vers in d['packages'].values() if d['packages'] else []:
    for k in [k for k, x in vers.items() if x.get('dist', {}).get('type') != 'tar' and x.get('time', '') >= '2026-12-15T18:00']:
        del vers[k]
json.dump(d, open(w + '/packages.json', 'w'))
pk = {}
for i in lag.split():
    n, sha = i.split('=')
    sha = gh(f'repos/symfony/{n}/commits/{sha}', '--jq', '.sha').strip()
    j = json.loads(gh(f'repos/symfony/{n}/contents/composer.json?ref={sha}', '-H', 'Accept: application/vnd.github.raw'))
    j.update(version=v + '.x-dev', dist={'type': 'zip', 'url': f'https://codeload.github.com/symfony/{n}/legacy.zip/{sha}', 'reference': sha},
             source={'type': 'git', 'url': f'https://github.com/symfony/{n}.git', 'reference': sha})
    pk['symfony/' + n] = {j['version']: j}
json.dump({'packages': pk}, open(w + '.lag/packages.json', 'w'))
p = f'{w}/{c}/composer.json'; j = json.load(open(p))
j.setdefault('repositories', []).extend([{'type': 'composer', 'url': f'file://{w}.lag/'}, {'type': 'path', 'url': w + '/.github/composer-lowest'}])
if bump:
    for r in ('require', 'require-dev'):
        for n in j.get(r, {}):
            if re.match('symfony/security-(core|http)$', n): j[r][n] = '^6.4|^7.0|^8.0'
json.dump(j, open(p, 'w'), indent=4)
P
echo "4/4 composer update --prefer-lowest, then $FILTER" >&3
r=0; "$KB/php84.sh" bash -c "composer update --no-progress && ./phpunit install && cd $C && composer require -q --no-update symfony/composer-lowest && composer update --no-progress --ignore-platform-req=ext-ldap --prefer-lowest --prefer-stable && php -d memory_limit=-1 $W/phpunit --do-not-fail-on-deprecation --filter $FILTER" || r=$?
grep -oE 'Locking symfony/(security-core|security-http|http-kernel|routing) \([^)]*\)' "$W.log" >&3 || true
sed 's/\x1b\[[0-9;]*m//g' "$W.log" | grep -E '^(OK|Tests:|[0-9]+\) Symfony)' | cut -c1-160 >&3 || true
echo "phpunit exit $r, log $W.log" >&3
