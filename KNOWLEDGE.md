# Flaky-test knowledge base

What this analysis knows about the flaky tests of the repositories it follows ("This analysis", Stacks), each fixed from a fork under `clfer`. What belongs to one repository is in `targets/<stack>/`; this file holds the settings, where things are, and what serves several stacks.

This repository (`clfer/flaky-kb-clfer`, branch `main`) is public, and apart from the forks so that it can never end up in an upstream PR. It holds this analysis and the method, which it takes from `clfer/flaky-kb` with `git merge` (key **Method** below) and never edits. Until 2026-12-22 both were the one repository `clfer/flaky-kb`, whose history this one keeps; until 2026-11-28 that was the orphan branch `flaky-kb` of `clfer/symfony-fork` (history kept; that branch is now only a pointer here).

**To start a session:** attach `clfer/flaky-kb-clfer` as a source (or `add_repo clfer/flaky-kb-clfer`); it checks out to `<cwd>/flaky-kb-clfer`, next to the fork clone. A session that changes the method also needs `clfer/flaky-kb` (key **Method**). Then read `PROTOCOL.md` (sessions, board, workflow, fixer protocol), `CLOUD.md` or `LOCAL.md` depending on where the session runs, this file, your stack's `targets/<stack>/`, and the status board (`PROTOCOL.md` section 0). Don't read a whole `out/BACKLOG.md` (up to ~100k tokens, paid again on every later turn): read your candidate file, or `grep` the backlog.

## Where things are
The method files name these by key (`KNOWLEDGE.md` key **Test runs**), never by section number or file name.

| Key | What | Where |
|---|---|---|
| **Cloud facts** | What cloud sessions can reach, CI helper, PHP versions | "Cloud facts" below |
| **Windows repro** | Reproducing CI-only and Windows-only flakes on a fork | "Windows repro" below |
| **Conventions** | How a target marks flaky tests, its branch rules | `targets/<stack>/README.md`, else its `CHECKLIST.md` |
| **Test runs** | Test commands, exclusions, known local failures | `targets/<stack>/README.md` and `CHECKLIST.md`; the container: "PHP 8.4 container" below |
| **PR text** | Whether PRs open as drafts, PR footer, body rules | "PR text" below, then the stack's `CHECKLIST.md`, which wins |
| **Patterns** | Signature → cause → fix rows | `targets/<stack>/PATTERNS.md` |
| **Lessons** | What investigations of a target taught | `targets/<stack>/README.md` |
| **Fix log** | One line per finished fix | `targets/<stack>/FIXES.md` |
| **Checklist** | The upstream's PR rules | `targets/<stack>/CHECKLIST.md` |
| **Environment file** | A cloud environment | `targets/<stack>/<env>.sh`; `env/<env>.sh` when it serves no single stack |

A file exists only when it has content: a stack without a `README.md` has nothing beyond its checklist.

**Older notes** (handovers, `repro/`, scan data, environment scripts) cite `KNOWLEDGE.md` by number, and files by their place before 2026-12-18:

| Old | Now |
|---|---|
| Sections 0 and 1 | `PROTOCOL.md` |
| Section 2, section 2b | "Cloud facts" and "PHP 8.4 container", "Windows repro" below |
| Sections 3, 4, 6b, 8 | `targets/<stack>/README.md`; general lessons: `PATTERNS.md` section 2 |
| Section 5 | "PR text" below |
| Section 6 | `targets/<stack>/PATTERNS.md` |
| Section 7 (fix log) | `targets/<stack>/FIXES.md`; the long notes of before 2026-12-18 are in this file's git history |
| `CONTRIBUTING-CHECKLIST.md`, `CONTRIBUTING-CHECKLIST-<name>.md` | `targets/symfony/CHECKLIST.md`, `targets/<stack>/CHECKLIST.md` |
| `env/<env>.sh` | `targets/<stack>/<env>.sh`, except `env/Default.sh` and `env/flaky-kb.sh` |

## This analysis
What `PROTOCOL.md` leaves to the analysis repository.

### Stacks
`<stack>` is the short name used in handover ids, board records and `targets/<stack>/`. Forks live under `clfer`; the `-fork` suffix avoids a same-name checkout clash with the upstream. A stack's cloud environment has its fork's name (`composer` has none).

| `<stack>` | Upstream | Base | Fork | Board ids | Scan directories (`flaky-scan/`) |
|---|---|---|---|---|---|
| `symfony` | symfony/symfony, amphp side PRs | lowest of 7.4, 8.1, 8.2 | `symfony-fork` | `fix-NN` | `symfony` (push runs), `pr` (PR runs), `ai` (symfony/ai) |
| `ux` | symfony/ux | `3.x` | `ux-fork` | `ux-NN` | `ux` |
| `maker-bundle` | symfony/maker-bundle | `1.x` | `maker-bundle-fork` | `mb-NN` | `maker-bundle` |
| `laravel` | laravel/framework | `13.x` | `framework-fork` | `lv-NN` | `laravel` |
| `livewire` | livewire/livewire | `4.x` | `livewire-fork` | `lw-NN` | `livewire` |
| `guzzle` | guzzle/guzzle | `8.6` | `guzzle-fork` | `gz-NN` | `guzzle` |
| `phpspreadsheet` | PHPOffice/PhpSpreadsheet | `master` | `PhpSpreadsheet-fork` | `ps-NN` | `phpspreadsheet` |
| `phpmyadmin` | phpmyadmin/phpmyadmin | `QA_5_2` | `phpmyadmin-fork` | `pma-NN` | `phpmyadmin` |
| `codeigniter` | codeigniter4/CodeIgniter4 | `develop` | `CodeIgniter4-fork` | `cig-NN` | `codeigniter4` |
| `composer` (single fixes) | composer/composer | `main` | `composer-fork` | `cmp-NN` | `composer` |
| `google-cloud-php` (single fixes) | googleapis/google-cloud-php | `main` | `google-cloud-php-fork` | `gcp-NN` | `google-cloud-php` |
| `debugbar` (single fixes) | fruitcake/laravel-debugbar | `master` | `laravel-debugbar-fork` | `dbg-NN` | `debugbar` |
| `predis` | predis/predis | `main` | `predis-fork` | `pd-NN` | `predis` |
| `sentry-php` (single fixes) | getsentry/sentry-php | `master` | `sentry-php-fork` | `sen-NN` | `sentry-php` |

- Every record carries `repo`, and `fork_repo` (`clfer/<fork>`) once it has a fix branch: the board has no default for either.
- `pr/` and `ai/` belong to the symfony coordinator (user decision 2026-12-03). The Repos tab's document of symfony/symfony covers `symfony` and `pr` (`pipe --all` merges them, each date is the older one); symfony/ai has its own, with the stack `symfony` (user decision 2026-12-24). `flaky-scan/symfony/cache/` holds the old root cache.
- Scanned without a stack yet: `flaky-scan/psalm/` (vimeo/psalm); since the first checks of 2026-12-19, `phpstan-src` and `aws-sdk-php` (window and limits: `note` in each `scan.json`). Since the first full scan of 2026-12-24, `cakephp` (cakephp/cakephp; the stack is not set up: no fork, no checklist). Since the first full scans of 2026-12-25, `mongodb-odm` (doctrine/mongodb-odm) and `doctrine-extensions` (doctrine-extensions/DoctrineExtensions, no flake found): no fork, no checklist either. `owncloud` is closed (user decision 2026-12-24): its logs expire before they can be read.
- The symfony fork was named `clfer/symfony` until 2026-11-27: "clfer/symfony" in older text means it.
- Each checklist is written and verified by its stack's coordinator (the cmp fixer for composer), every rule with a source.

### Settings
- **Board:** the private status board is the artifact titled "Flaky-test fixes". This repository is public: no session id, scheduled-task id or board URL in its files or commit messages. The separate artifact "PHPUnit repos to scan" is retired: don't write to it.
- **Handovers** (`LOCAL.md` section 3): a fix has none since 2026-12-25, its board record's `next` says what is left (`PROTOCOL.md` section 0, **Write**). Those of `discovery` stay board documents in `data/flaky/sessions`.
- **Bots to ignore** (board refresh, `board/pr_status.py --ignore-bots`): `carsonbot`, `symfony-bot`, bot accounts without the `[bot]` suffix.
- **Candidates page** (`board/README.md` section 3): <https://clfer.github.io/flaky-kb-clfer/>, public, rebuilt by `.github/workflows/pages.yml` on each push to `main` that changes the scans or the page. It replaced the board's Candidates tab on 2026-12-22, once the user had validated it; the board links to it.
- **Nightly scan** (user decision, 2026-12-25): `.github/workflows/scan.yml`, every night at 02:17 UTC, all state directories but `psalm` and `phpstan-src` (`"nightly": false`: half of all failed runs for few causes), which are scanned on demand.
- **Morning run** (user decision, 2026-12-25): a scheduled task of the desktop app, every day at about 07:30, on Sonnet, runs `/flaky-kb-board-refresh --morning`. It runs only while the app is open; a missed run is caught up once.
- **Examples of PROTOCOL.md rules:** stage `already-fixed`: see the `FIXES.md` files; a 6.4/5.4-only leftover the user chose not to backport stays `rejected` (fix 14). Stage `dropped` was used for fixes 12 and 38 on 2026-12-02; both were reworked since. A root cause stays "likely" with only an injected repro: user decision for #68320, fix #8 and the sql-common issue. Log retention (`410 Gone`): `flaky-scan/maker-bundle/SCAN-2026-11-28.md`, `flaky-scan/pr/SCAN-2026-12-02.md`. Transient-group precedent: symfony #66077 (`targets/symfony/README.md`). Windows-load fallback origin (section 1): fix 12 tagged `AsyncDecoratorTraitTest::testTimeoutOnDestruct` and `testMaxDuration` without trying a fix, and the user dropped it. Test-intent origin (section 1, "Test intent"): symfony/symfony#68677 (2026-12), the first read after a seek expected only the first chunk; the fix shrank the read length to the chunk's size, so the test no longer proved that a seek does not wait for the whole body.
- **Examples of PATTERNS.md rows:** live external service: symfony/ux Map Google `Can render basic map` expected Google's "Oops! Something went wrong." text (9 occurrences, fixed by #3888, 3882834c, which accepts every outcome of the service); Icons `LockIconsCommandTest` idle timeout on `api.iconify.design` (1 occurrence, 3.x dev job).
- **Environments (user decision, 2026-12-04; cloud sessions only, a local process uses none: `PROTOCOL.md` section 0, "Starting sessions"):** analysis-wide work (coordinator, discovery, board, cross-stack) in environment `flaky-kb`, the symfony stack in `symfony-fork`, other stacks in their `<repo>-fork`.
- **Analysis checkout (`<kb>`):** this repository, `clfer/flaky-kb-clfer`, checked out as `flaky-kb-clfer` next to the fork clones (cloud: `<cwd>/flaky-kb-clfer`), so `<kb>` is `../flaky-kb-clfer` from a fork clone or worktree. A clone of the method repository, for method changes only, goes next to it as `flaky-kb`. Environments list it in their repositories (`discovery/README.md` section 5.1).
- **Fork account and defaults:** forks live under `clfer` (`clfer/<repo>-fork`; exception: `clfer/sql-common`, fork of amphp/sql-common). No defaults: every board record sets `repo`, and `fork_repo` once it has a fix branch (without it the board shows the branch with no link).
- **Test runner** (`PROTOCOL.md` section 1 step 5, reviewer agent): PHP through Docker with `php84.sh` and the `sf-php84` image, as "PHP 8.4 container" below does (cloud build in step 1, then `WD=$PWD <kb>/php84.sh …` for `composer install` and the tests), on every branch, not the host PHP. Locally, build the image once from the checkout: `docker build -t sf-php84 -f php84.Dockerfile .` No CA bundle and no proxy build argument: the Dockerfile and `php84.sh` add them only when present (cloud). `php84.sh` mounts the host's standalone Composer phar (`COMPOSER_PHAR`, else the first `composer.phar` or `composer` on the `PATH` that is a phar; a distro wrapper such as Debian's `/usr/bin/composer` is skipped, the image can't run it; no phar on the machine: `docker run --rm --entrypoint cat composer:2 /usr/bin/composer > <dir>/composer.phar`, `chmod +x` it, and export `COMPOSER_PHAR`), the worktree and its main git directory, and runs as the calling user, so files in the worktree stay yours; its pitfalls about the proxy variables and about root in the container (`chmod 0` tests) do not apply locally. Symfony test command: `./phpunit <file> --filter <method>` (`targets/symfony/README.md`, "Test runs").
- **Review worktree** (local reviewer, `.claude/agents/flaky-reviewer.md`): `../review-<slug>` next to the fork clone, i.e. `git -C <fork> worktree add --detach ../review-<slug> <branch>`; no other cleanup than `worktree remove`.
- **Pre-fix gate** (`PROTOCOL.md` section 1, Fixer protocol): none beyond the failure-count gate.
- **Commit trailer** (`PROTOCOL.md` section 1 step 6): fix-branch commits end with `Co-Authored-By: Claude …` only, never `Claude-Session:`; a stack's checklist may forbid even that (it wins).
- **Commit identity** (`PROTOCOL.md` section 1 step 6a): `Clément FERRIER <6459155+clfer@users.noreply.github.com>`. Check before the PR: `git log upstream/<base>..<branch> --format='%an <%ae> | %cn <%ce> | %G?'` (expect `N`; the cloud key shows "Unverified" on GitHub). The forks' environments set the identity (`GIT_AUTHOR_*`, `GIT_COMMITTER_*`). Symfony keeps commit authors on merge.
- **Force-push** (`--force-with-lease`) is allowed on non-PR branches of the forks (`ci-repro-*`, `investigate-*`) when needed (user rule, 2026-11-22). Never on `main`, here or in `clfer/flaky-kb` (since 2026-12-22): rewriting this `main` drops the merges that took the method (`PROTOCOL.md` section 0), and rewriting the method's breaks the merges of every analysis.
- **Approvals:**
  - **Exception, clfer/flaky-kb-clfer and clfer/flaky-kb only (user rule, 2026-11-29; both repositories since the split of 2026-12-22):** standing pre-approval, in every session and also when the task comes from a coordinator or other session, for `add_repo` of each with access "push" and for pushing to its `main` (`git pull --no-rebase origin main` on a rejected push, no force-push: rules above). It lives in the "Trusted repositories" section of `~/.claude/CLAUDE.md`, written by the setup scripts of the Default, maker-bundle-fork and ux-fork environments (Part 1, common to all; reference copy `env/setup-common.sh`). Reason: sessions start from one source URL, so these repositories can't all be attached at start. CLAUDE.md text only informs the auto-mode classifier; if it still denies, the next step is a settings-level rule or hook (untested). Every other repository still follows `CLOUD.md` section 2.
  - **Forks (user rule, 2026-12-23):** a local session may create `clfer/<repo>-fork` with `gh`, without asking, when the user started a fix or a stack setup for that upstream, and only once a reviewed fix is ready to push. Command and checks: `discovery/README.md` section 5.1 step 2. Nothing else is covered: no other name, no deletion, rename or settings change. If `clfer` already has a fork of that repository under another name, or `<repo>-fork` exists with another parent, stop and ask. This text only informs auto mode; if it blocks the command, give the user the link.
- **Method** (`METHOD-PATHS` header): `https://github.com/clfer/flaky-kb`, remote `method`. In each clone of this repository, scratch ones included, once: `git remote add method https://github.com/clfer/flaky-kb && git remote set-url --push method DISABLED`, and the commit identity above in its config (locally) or the environment (cloud). Take it with `git fetch method && git merge method/main`, then `python3 flaky-scan/flaky_scan.py selftest`, then `git push origin main` at once. This analysis joined on 2026-12-22 with `git merge --no-ff -s ours edb6edeae834d2e4ddd1971fdf30a4b94ae83b73`, the method's first commit, which deleted every analysis file there.
- **Trials** (user decision, 2026-12-25; `METHOD-PATHS` header): allowed here. Method changes are tried in this repository first, in `[T] <piece>: …` commits, then ported to `clfer/flaky-kb`, one session per piece, on the user's yes. Ready to port once a piece has run without a correction (a correction restarts its count): `morning` 5 runs, `nightly` 5 nights, `next` 2 rounds, `scan` 2 runs, `protocol` 3 fixes from claim to green, `base` with the first other piece.
- **Method split (user decision, done 2026-12-22):** the method files are edited in `clfer/flaky-kb` and reach this repository by the merge above, but for the trials above; this repository's other commits touch only analysis files, and nothing here is rebased (`PROTOCOL.md` section 0). Next steps, each in a session of its own:
  1. **Phase 2, shared topics in the method:** `topics/<name>/PATTERNS.md`, read by `flaky_scan.py` beside the other pattern tables. Topics: browser (an assertion after waiting for something else, a fixed pause against a short loader, a click before the page is ready); windows (slow process start against a timeout, timers that fire early, temp-name clashes, a test server not listening yet); phpunit (a guide to reading its logs: the PHPUnit lessons of `PATTERNS.md` section 2, message changes, parser and `scan.json` settings; linked from each PHPUnit brief). Extract the general mechanism and keep the target's row; move a root row that fits a topic. A new topic needs a mechanism seen in 2 projects and 3 rows that name no project; phpunit is the exception. Extend `pattern_rows`, `pattern_label` and their selftest; add `topics/` to `METHOD-PATHS` and the reading lists. Compare candidate briefs before and after. No separate repository until someone wants this knowledge without the method.
  2. **Phase 3, GitHub Pages for this repository:** done 2026-12-22 (key **Candidates page**; `board/PAGES-PLAN.md`).
- **Cloud environments not repointed after the split (2026-12-22; the user may not use cloud sessions again):** `flaky-kb`, `symfony-fork`, `framework-fork`, `livewire-fork`, `laravel-debugbar-fork`, `PhpSpreadsheet-fork`, `guzzle-fork`, `maker-bundle-fork`, `ux-fork`, `amp-sqlite3-fork` and `Default` still run the Part 1 of before the split: it names `clfer/flaky-kb` as the only trusted repository and says `git pull --rebase`, both now wrong. The first cloud session in one of them, before any other step:
  1. Works in a checkout of `clfer/flaky-kb-clfer`. A session started on `clfer/flaky-kb` finds no `KNOWLEDGE.md` there: it stops and asks the user to start it on this repository (`CLAUDE.md`).
  2. Never rebases, whatever the old Part 1 says: `git pull --no-rebase origin main` (`PROTOCOL.md` section 0). `add_repo` for this repository may need the user's card until Part 1 is synced.
  3. Syncs its environment by the lazy sync of `CLOUD.md` section 4: one `update_environment` card, Part 1 replaced by that of `env/setup-common.sh`, Part 2 and the identity variables kept.
  4. Removes that environment's name from this list, in an analysis commit; the entry goes once the list is empty.

## Cloud facts
Measured in this analysis's cloud sessions; the rules are in `CLOUD.md`.
- **Reading upstream CI from a cloud session:** use a session whose source is the upstream repository (`source_url=https://github.com/symfony/symfony`): it reads Actions with `gh api` ("CI helper" below) and can't push. `add_repo symfony/symfony` (read) from a fork session was refused by the auto-mode permission classifier (fixes #10 and #11, 2026-11-27).
- **CI helper: read Actions with `gh api`, don't probe (2026-12-04).** In a session sourced from (or attached to) the repo, `gh api` returns its workflow runs, jobs and **full** job logs, while the GitHub MCP Actions tools (`actions_list`, `get_job_logs`) are absent from the session (ai and laravel scans, 2026-12-01..04). Go straight to path A of `flaky-scan/README.md` (`collect`); don't search for the MCP tools or test `gh` first. Path B (MCP, 5000-line tail) is only for a session that has those tools and no `gh` access to the repo.
- **Logs:**
  - **Tail cap:** MCP `get_job_logs` returns at most the last 5000 lines.
  - **Full logs:** downloaded from `productionresultssa<N>.blob.core.windows.net`. The environment must allow `*.blob.core.windows.net` (done 2026-11-21).
- **Signed URLs:** the scan session's safety check refused to fetch the signed log URLs ("Undermining Oversight", twice, 2026-11-21). Running `resolve` with `--log-urls` needs the user's explicit approval in that session. The URLs expire about 5 minutes after `get_job_logs return_content=false` issues them.
- **`gh` access:** in the fork session, `gh api` works for `search/*` only; the Actions API returns 403 for upstream.
- **PHP version:** the container has PHP 8.3. Branches 8.x need PHP ≥ 8.4.1 (`composer install` fails there); 6.4 and 7.4 work.
- **Blocked hosts: ask, don't work around.** When the network proxy refuses a host (403 `agent proxy: no rule…`), stop and ask the user to allow that exact host. Don't try alternative routes. User rule, 2026-11-21. Hosts every environment allows: `env/allowed-hosts-common.txt`.
- **Docker:** the daemon isn't running at start. Start it with `dockerd &`. Pulling images from Docker Hub works (tested with `redis:6.2.8`).
- **`gh` with the user's token (tested 2026-11-22):** the user saved a GitHub token as a Network secret for `api.github.com`. Run `gh` with a dummy `GH_TOKEN=ghp_0000…`; the proxy injects the real token.
  - Works: `gh api user` → `clfer`. It can't tell whether the token or the proxy's own GitHub credential answered.
  - Blocked: the proxy's per-session repo gate runs before the token. `gh api repos/symfony/symfony/pulls/68320` and `repos/amphp/sql-common/pulls/10` both return HTTP 403 "GitHub access to this repository is not enabled for this session. Use add_repo to request access…". The token does NOT bypass it, so only repos attached with `add_repo` can be reached.
  - `gh pr checks` (GraphQL) is always 403: "GitHub GraphQL is not available from Claude Code sessions; use the REST API". Use `gh api repos/{o}/{r}/commits/{sha}/check-runs` instead.
  - **REST retest (2026-11-22):** `repos/{o}/{r}/commits/{sha}/check-runs`, `/status`, `/issues/{n}` on amphp/sql-common and symfony/symfony → same 403 repo gate. **Working method for reads:** `gh api -X GET search/issues -f q='repo:symfony/symfony is:pr 68320'` returns title, state, author and full `body` of PRs/issues in any public repo. Head SHA: `git ls-remote https://github.com/<o>/<r> refs/pull/<n>/head`. CI checks and writes on non-attached repos: no working method.
  - `docs.github.com` is now allowed.

## PHP 8.4 container
For the branches that need PHP ≥ 8.4.1 (symfony 8.x), and for every local test run:
1. Build the image: `docker build --network host --build-arg HTTPS_PROXY="$HTTPS_PROXY" -t sf-php84 -f php84.Dockerfile .` (copy `/root/.ccr/ca-bundle.crt` to `ccr.crt` next to it first).
2. Create the worktree: `git worktree add ../sf82 upstream/8.2`, then `cd ../sf82`.
3. Install dependencies: `WD=$PWD ../flaky-kb-clfer/php84.sh php /usr/local/bin/composer install --ignore-platform-req='ext-*'`.
4. Run tests: `WD=$PWD ../flaky-kb-clfer/php84.sh php phpunit src/...`.

Pitfalls:
- Mount the main `.git`, because a worktree's `.git` is a pointer file. Without it, the path repos resolve as `dev-main` and Composer fails.
- Set `COMPOSER_ROOT_VERSION=8.2.x-dev`.
- Don't run `composer install` on the host with `--ignore-platform-reqs`: it leaves a `composer.lock` and `.phpunit` that break the container.
- Simulate a slow runner with `DOCKER_OPTS="--cpus=0.5"`.
- PHPUnit 13 `--repeat` does not repeat; loop in the shell instead.
- **Docker Hub 429:** `docker build` can fail with `429 Too Many Requests` on `php:8.4-cli` (rate limit, not a proxy block). Retry with backoff (30 s, 60 s, ...); it succeeded on the 3rd try (2026-11-21).
- The first `./phpunit` call installs PHPUnit into `.phpunit/` and takes ~15 min: GitHub dist downloads time out ("Could not authenticate against github.com") and Composer falls back to git clones. Later calls are instant.
- **HttpClient tests in Docker:** `php84.sh` passes the proxy variables, and an empty `HTTP_PROXY`/`http_proxy` makes every HttpClient test error with `Invalid HTTP proxy: host is missing`. Run tests as `php84.sh env -u HTTP_PROXY -u http_proxy -u HTTPS_PROXY -u https_proxy -u NO_PROXY php phpunit …` (keep them for `composer`).
- Pre-existing local failure on 8.2 in Docker: `XmlUtilsTest::testLoadFile` ("is not readable" expected), because the container runs as root and `chmod 0` doesn't stop root. Ignore it.

## Windows repro
Reproducing Windows-only flakes on a fork's GitHub Actions.
- The fork `clfer/symfony-fork` is public, so Windows runners are free. Actions is enabled.
- Branch `ci-windows-repro` (based on 8.2) has `.github/workflows/windows-repro.yml`. It copies the upstream `x86 / minimal-exts / lowest-php` setup (windows-2022, PHP 8.4.1 x86, minimal extensions) and loops `php phpunit $TEST_PATH --filter $FILTER` in two phases:
  - Phase A runs the tests alone.
  - Phase B runs them with every core busy.
  - Each failure is printed in a `::group::`, and each phase ends with a `PHASE A RESULT` or `PHASE B RESULT` line.
- **Reuse:** `workflow_dispatch` takes inputs `filter`, `path` and `iterations`. To trigger a run, either have the user dispatch it, or push a commit that changes the defaults.
- **Reading results:** use `mcp__github__actions_list list_workflow_runs resource_id=windows-repro.yml` and `get_job_logs`, both on clfer/symfony-fork.
- Upstream push workflows only run on branches named `*.*`, so repro and fix branches don't trigger the full Symfony CI.
- A Windows VM or Windows containers are impossible here (no /dev/kvm, Linux kernel).
- **Own copy per fix:** branch `ci-repro-<slug>` from `origin/ci-windows-repro`. Add your branch name to `on.push.branches`, or a push won't trigger the run. Push the fix on top as a second commit for the "after" run; both runs go in parallel.
- **Timing:** install ~1 min, Phase A ~5 min for 200 iterations of a 1 s test, Phase B ~25 min (CPU contention slows phpunit start-up a lot). `get_job_logs` returns 404 until the job has finished. The log is one long line: grep the saved file for `PHASE . RESULT`.
- **Before/after an upstream fix in one run:** add a matrix `variant: [current, pre-fix]` and a step `if: matrix.variant == 'pre-fix'` that runs `git apply -R .github/repro/<fix>.patch` (the patch is `git diff <upmerge>^1 <upmerge> -- <files>` on the repro base). The fix's own regression tests failing in every pre-fix iteration proves the revert took effect (fix #4, run 44956288177).
- **Prove the tests ran:** a filter that matches nothing exits 0. Print the `Tests:`/`OK (` line on success too (strip ANSI first: lines start with escape codes, so `^OK` misses).
- **A 0/N result does not clear a race**: the upstream job runs the whole `src\Symfony` suite in parallel, so its timing differs. Back a fix with a deterministic simulation of the mechanism.

## PR text
- **No draft PRs (user rule, 2026-11-29):** from the links we prepare, either the PR is ready or the user doesn't open it (`PROTOCOL.md` section 0, PR stages); symfony/symfony doesn't accept draft PRs.
- **Upstream rules:** the stack's `CHECKLIST.md` (rules with sources and a last-verified date; re-check each one before every PR). Body files and compare URLs are produced by the PR session.
- **PR footer (user rule, 2026-12-16):** every PR body in a prefilled link (`draft_link`) ends with this block, after a blank line, with `XXX` from the board record's `review_url`. It replaces any other "Generated with" line. Keep the two spaces at the end of the first line (line break).

  ```
  🤖 Generated with Claude Code.  
  Full analysis [artifact](https://claude.ai/artifact/XXX)

  🙋 Reviewed before opening the PR.
  ```

  - The review page is private when published: the reader of the PR can open it only once the user has shared it publicly. Say so with the link while `review_read` is not `public`.
  - The last line is the user's statement: it holds because the user reads the PR and its page before opening it.
  - Two records that share a page (fix-46 and fix-46-82) link the same page. No `review_url`: leave out the "Full analysis" line.
  - Exceptions, where the stack's checklist wins: **laravel** (the link has no body, the user writes it) and **symfony/ux** (no credit to AI tools in a PR body): no footer.
  - PRs already open are not edited.
