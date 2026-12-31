# Flaky-test knowledge base

What this analysis knows about the flaky tests of the repositories it follows ("This analysis", Stacks), each fixed from a fork under `clfer`. What belongs to one repository is in `targets/<stack>/`; this file holds the settings, where things are, and what serves several stacks.

This repository (`clfer/flaky-kb-clfer`, branch `main`) is public, and apart from the forks so that it can never end up in an upstream PR. It holds this analysis and the method, which it takes from `clfer/flaky-kb` with `git merge` (key **Method** below) and never edits. Until 2026-12-22 both were the one repository `clfer/flaky-kb`, whose history this one keeps; until 2026-11-28 that was the orphan branch `flaky-kb` of `clfer/symfony-fork` (history kept; that branch is now only a pointer here).

**To start a session:** `PROTOCOL.md`, "Who does what", says what each role reads. A session that changes the method: key **Trials** below. Don't read a whole `out/BACKLOG.md` (up to ~100k tokens, paid again on every later turn): read your candidate file, or `grep` the backlog.

## Where things are
The method files name these by key (`KNOWLEDGE.md` key **Test runs**), never by section number or file name.

| Key | What | Where |
|---|---|---|
| **Cloud facts** | What cloud sessions can reach, CI helper, PHP versions; environments (cloud only, unmaintained) | `CLOUD-FACTS.md` |
| **Windows repro** | Reproducing CI-only and Windows-only flakes on a fork | `WINDOWS-REPRO.md` |
| **Conventions** | How a target marks flaky tests, its branch rules | `targets/<stack>/README.md`, else its `CHECKLIST.md` |
| **Test runs** | Test commands, exclusions, known local failures | `targets/<stack>/README.md` and `CHECKLIST.md`; the container: "PHP 8.4 container" below |
| **PR text** | Whether PRs open as drafts, PR footer, body rules | "PR text" below; the stack's `CHECKLIST.md` wins |
| **Patterns** | Signature → cause → fix rows | `targets/<stack>/PATTERNS.md` |
| **Lessons** | What investigations of a target taught | `targets/<stack>/README.md` |
| **Fix log** | One line per finished fix | `targets/<stack>/FIXES.md` |
| **Checklist** | The upstream's PR rules | `targets/<stack>/CHECKLIST.md` |
| **Environment file** | A cloud environment | `targets/<stack>/<env>.sh`; `env/<env>.sh` when it serves no single stack |

A file exists only when it has content: a stack without a `README.md` has nothing beyond its checklist. Older notes cite places that moved: `HISTORY.md`.

## This analysis
What each upstream does its own way with pull requests, for the board refresh: `flaky-scan/pr-rules.json`.

What `PROTOCOL.md` leaves to the analysis repository.

### Stacks
`<stack>` is the short name used in board records, `scan.json` (`stack`) and `targets/<stack>/`. Forks live under `clfer`; the `-fork` suffix avoids a same-name checkout clash with the upstream. A stack's cloud environment has its fork's name (`composer` has none).

| `<stack>` | Upstream | Base | Fork | Board ids | Scan directories (`flaky-scan/`) |
|---|---|---|---|---|---|
| `symfony` | symfony/symfony, amphp side PRs | lowest of 7.4, 8.1, 8.2 | `symfony-fork` | `fix-NN` | `symfony` (push runs), `pr` (PR runs), `ai` (symfony/ai) |
| `ux` | symfony/ux | `3.x` | `ux-fork` | `ux-NN` | `ux` |
| `maker-bundle` | symfony/maker-bundle | `1.x` | `maker-bundle-fork` | `mb-NN` | `maker-bundle` |
| `laravel` | laravel/framework | `13.x` | `framework-fork` | `lv-NN` | `laravel` |
| `livewire` | livewire/livewire | `4.x` | `livewire-fork` | `lw-NN` | `livewire` |
| `guzzle` | guzzle/guzzle | `8.8` | `guzzle-fork` | `gz-NN` | `guzzle` |
| `phpspreadsheet` | PHPOffice/PhpSpreadsheet | `master` | `PhpSpreadsheet-fork` | `ps-NN` | `phpspreadsheet` |
| `phpmyadmin` | phpmyadmin/phpmyadmin | `QA_5_2` | `phpmyadmin-fork` | `pma-NN` | `phpmyadmin` |
| `codeigniter` | codeigniter4/CodeIgniter4 | `develop` | `CodeIgniter4-fork` | `cig-NN` | `codeigniter4` |
| `composer` (single fixes) | composer/composer | `main` | `composer-fork` | `cmp-NN` | `composer` |
| `google-cloud-php` (single fixes) | googleapis/google-cloud-php | `main` | `google-cloud-php-fork` | `gcp-NN` | `google-cloud-php` |
| `debugbar` (single fixes) | fruitcake/laravel-debugbar | `master` | `laravel-debugbar-fork` | `dbg-NN` | `debugbar` |
| `predis` | predis/predis | `main` | `predis-fork` | `pd-NN` | `predis` |
| `sentry-php` (single fixes) | getsentry/sentry-php | `master` | `sentry-php-fork` | `sen-NN` | `sentry-php` |
| `paratest` (single fixes) | paratestphp/paratest | `7.x` | `paratest-fork` | `pt-NN` | `paratest` |
| `infection` | infection/infection | `master` | `infection-fork` | `inf-NN` | `infection` |
| `mongodb-odm` (single fixes) | doctrine/mongodb-odm | `2.18.x` | `mongodb-odm-fork` | `odm-NN` | `mongodb-odm` |

- Every record carries `repo`, and `fork_repo` (`clfer/<fork>`) once it has a fix branch: the board has no default for either.
- `pr/` and `ai/` belong to the symfony stack (user decision 2026-12-03). The Repos tab's document of symfony/symfony covers `symfony` and `pr` (`pipe --all` merges them, each date is the older one); symfony/ai has its own, with the stack `symfony` (user decision 2026-12-24). `flaky-scan/symfony/cache/` holds the old root cache.
- Scanned without a stack yet: since the first checks of 2026-12-19, `phpstan-src` and `aws-sdk-php` (window and limits: `note` in each `scan.json`). Since the first full scan of 2026-12-24, `cakephp` (cakephp/cakephp; the stack is not set up: no fork, no checklist). Since the first full scan of 2026-12-25, `doctrine-extensions` (doctrine-extensions/DoctrineExtensions, no flake found): no fork, no checklist either. `owncloud` is closed (user decision 2026-12-24): its logs expire before they can be read. `psalm` (vimeo/psalm) is dropped (user decision 2026-12-27): the scan was sound, but it held 24% of all entries, 4,421 of its 5,668 seen on one branch only, and upstream fixed its flaky tests itself, 14 pull requests, 8 of them within a day of the first failure; nothing left was worth a fix. Its scan data, triage notes and the storage study of `failures.jsonl` (`flaky-scan/psalm/STORAGE.md`) are in git history up to `8d0cbd72`.
- The symfony fork was named `clfer/symfony` until 2026-11-27: "clfer/symfony" in older text means it.
- Each checklist is written and verified by the first fixer of its stack, every rule with a source.

### Settings
- **Board:** the private status board is the artifact titled "Flaky-test fixes". This repository is public: no session id, scheduled-task id or board URL in its files or commit messages. The separate artifact "PHPUnit repos to scan" is retired: don't write to it.
- **Bots to ignore** (board refresh, `board/pr_status.py --ignore-bots`): `carsonbot`, `symfony-bot`, bot accounts without the `[bot]` suffix.
- **Candidates page** (`board/README.md` section 3): <https://clfer.github.io/flaky-kb-clfer/>, public, rebuilt by `.github/workflows/pages.yml` on each push to `main` that changes the scans or the page. It replaced the board's Candidates tab on 2026-12-22, once the user had validated it; the board links to it.
- **Real bug signature cards:** all read once, on 2026-12-29: what they hold, the only fix found, where they mislead: `flaky-scan/REAL-BUGS-2026-12-29.md`.
- **Nightly scan** (user decision, 2026-12-25): `.github/workflows/scan.yml`, every night at 02:17 UTC, all state directories, `phpstan-src` included since 2026-12-30 (user decision).
- **Morning run** (user decision, 2026-12-25): a scheduled task of the desktop app, every day at about 07:30, on Sonnet, runs `/flaky-kb-board-refresh --morning`. It runs only while the app is open; a missed run is caught up once.
- **Examples of PROTOCOL.md rules:** stage `already-fixed`: see the `FIXES.md` files; a 6.4/5.4-only leftover the user chose not to backport stays `rejected` (fix 14). Stage `dropped` was used for fixes 12 and 38 on 2026-12-02; both were reworked since. A root cause stays "likely" with only an injected repro: user decision for #68320, fix #8 and the sql-common issue. Log retention (`410 Gone`): `flaky-scan/maker-bundle/SCAN-2026-11-28.md`, `flaky-scan/pr/SCAN-2026-12-02.md`. Transient-group precedent: symfony #66077 (`targets/symfony/README.md`). Windows-load fallback origin (section 1): fix 12 tagged `AsyncDecoratorTraitTest::testTimeoutOnDestruct` and `testMaxDuration` without trying a fix, and the user dropped it. Test-intent origin (section 1, "Test intent"): symfony/symfony#68677 (2026-12), the first read after a seek expected only the first chunk; the fix shrank the read length to the chunk's size, so the test no longer proved that a seek does not wait for the whole body.
- **Examples of PATTERNS.md rows:** live external service: symfony/ux Map Google `Can render basic map` expected Google's "Oops! Something went wrong." text (9 occurrences, fixed by #3888, 3882834c, which accepts every outcome of the service); Icons `LockIconsCommandTest` idle timeout on `api.iconify.design` (1 occurrence, 3.x dev job).
- **Analysis checkout (`<kb>`):** this repository, `clfer/flaky-kb-clfer`, checked out as `flaky-kb-clfer` next to the fork clones (cloud: `<cwd>/flaky-kb-clfer`), so `<kb>` is `../flaky-kb-clfer` from a fork clone or worktree. A clone of the method repository, for method changes only, goes next to it as `flaky-kb`. Environments list it in their repositories (`discovery/README.md` section 5.1).
- **Fork account and defaults:** forks live under `clfer` (`clfer/<repo>-fork`; exception: `clfer/sql-common`, fork of amphp/sql-common). No defaults: every board record sets `repo`, and `fork_repo` once it has a fix branch (without it the board shows the branch with no link).
- **Test runner** (`FIXER.md` step 5, reviewer agent): PHP through Docker with `php84.sh` and the `sf-php84` image, as "PHP 8.4 container" below does (cloud build in step 1, then `WD=$PWD <kb>/php84.sh …` for `composer install` and the tests), on every branch, not the host PHP. Locally, build the image once from the checkout: `docker build -t sf-php84 -f php84.Dockerfile .` No CA bundle and no proxy build argument: the Dockerfile and `php84.sh` add them only when present (cloud). `php84.sh` mounts the host's standalone Composer phar (`COMPOSER_PHAR`, else the first `composer.phar` or `composer` on the `PATH` that is a phar; a distro wrapper such as Debian's `/usr/bin/composer` is skipped, the image can't run it; no phar on the machine: `docker run --rm --entrypoint cat composer:2 /usr/bin/composer > <dir>/composer.phar`, `chmod +x` it, and export `COMPOSER_PHAR`), the worktree and its main git directory, and runs as the calling user, so files in the worktree stay yours; its pitfalls about the proxy variables and about root in the container (`chmod 0` tests) do not apply locally. Symfony test command: `./phpunit <file> --filter <method>` (`targets/symfony/README.md`, "Test runs").
- **Review worktree** (local reviewer, `.claude/agents/flaky-reviewer.md`): `../review-<slug>` next to the fork clone, i.e. `git -C <fork> worktree add --detach ../review-<slug> <branch>`; no other cleanup than `worktree remove`.
- **Pre-fix gate** (`FIXER.md`, Fixer protocol): none beyond the failure-count gate.
- **Commit trailer** (`FIXER.md` step 6): fix-branch commits end with `Co-Authored-By: Claude …` only, never `Claude-Session:`; a stack's checklist may forbid even that (it wins).
- **Commit identity** (`FIXER.md` step 6a): `Clément FERRIER <6459155+clfer@users.noreply.github.com>`. Checked by `flaky-scan/commits.py fix-branch` (`FIXER.md` step 6a). The forks' environments set the identity (`GIT_AUTHOR_*`, `GIT_COMMITTER_*`). Symfony keeps commit authors on merge.
- **Force-push** (always `--force-with-lease`; user rule, 2026-12-27) is allowed without asking on a fork branch with no open pull request, a fix branch only after its `GREEN` review. With an open pull request: only with the user's yes. Never on a fork's default branch or another branch copied from upstream. Never on `main`, here or in `clfer/flaky-kb` (since 2026-12-22): rewriting this `main` drops the merges that took the method (`PROTOCOL.md` section 0), and rewriting the method's breaks the merges of every analysis.
- **Approvals:**
  - **Forks (user rule, 2026-12-23):** a local session may create `clfer/<repo>-fork` with `gh`, without asking, when the user started a fix or a stack setup for that upstream, and only once a reviewed fix is ready to push. Command and checks: `discovery/README.md` section 5.1 step 2. Nothing else is covered: no other name, no deletion, rename or settings change. If `clfer` already has a fork of that repository under another name, or `<repo>-fork` exists with another parent, stop and ask. This text only informs auto mode; if it blocks the command, give the user the link.
- **Method** (`METHOD-PATHS` header): `https://github.com/clfer/flaky-kb`, remote `method`. In each clone of this repository, scratch ones included, once: `python3 flaky-scan/commits.py install` (a session does it when it starts). Take it with `git fetch method && git merge method/main`, then `python3 flaky-scan/flaky_scan.py selftest`, then `git push origin main` at once. This analysis joined on 2026-12-22 with `git merge --no-ff -s ours edb6edeae834d2e4ddd1971fdf30a4b94ae83b73`, the method's first commit, which deleted every analysis file there.
- **Environments:** `CLOUD-FACTS.md` (cloud only).
- **Trials** (user decision, 2026-12-25; `METHOD-PATHS` header): allowed here. Method changes are tried in this repository first, in `[T] <piece>: …` commits, then ported to `clfer/flaky-kb`, one session per piece, on the user's yes. Ready to port once a piece has run without a correction (a correction restarts its count): `morning` 5 runs, `nightly` 5 nights, `next` 2 rounds, `scan` 2 runs, `protocol` 3 fixes from claim to green, `review` 3 fixes that went through both reviewers as written (pma-04 and pd-04, taken up on the way, don't count) and only right after `protocol`, in the same clone and before this repository takes the method again: both changed the same passages of `FIXER.md`, and the merge would keep `protocol`'s, `hold` 5 morning runs with a repository on hold, `site` 5 morning runs (each rebuilds the site), `cleared` right after `site`, `base` with the first other piece, except its force-push commit (`0056051e`): right after `protocol`, like `review`, since it changes a line of `FIXER.md`, `mass` (plan and progress: `flaky-scan/MASS-FAILURES-PLAN.md`) once its steps are done and 2 scans have run without a correction, `maintained` (user, 2026-12-27) right after `review`, since it changes `FIXER.md` and the reviewer's file, `kind` (user, 2026-12-29) 5 morning runs, after `protocol`, whose files it edits, `branch` (user, 2026-12-29) 3 fixes from claim to green, after `protocol`, `review`, `maintained` and `mass`, whose files it edits, and only if the user keeps it: they were unsure about mending other people's branches, so after 5 causes with a `lead`, or on 2027-03-31, give them a short account (offered, ticked, merged, refused) and ask. The pieces of the retrofit (2026-12-30, `flaky-scan/symfony/HANDOFF-2026-12-29.md`; conditions suggested by the session, not yet confirmed by the user): `held` 2 scans with a clone, `silent` 2 triages, `onfile` 2 analyses, `upstream` 2 triages with a clone, `bound` 2 scans, `python` (the minimum is 3.12) with the first other piece. Two more of 2026-12-30, conditions suggested by their session, not yet confirmed by the user either: `counted` 5 morning runs, after `site` and `mass`, whose files it edits (it takes back the list of real bugs that `mass` grouped by message); `step` 2 triages, after `mass`. `rules` (2026-12-30: rules as code; condition suggested by its session, not yet confirmed by the user): 5 morning runs and 2 fixes from claim to green, after `morning`, `protocol`, `review` and `site`, whose files it edits. `dates` (user, 2026-12-31: Triage and Analysis say when a repository was last checked with nothing left open; condition suggested by its session, not yet confirmed by the user): 5 morning runs, after `rules`, whose files it edits.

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

## PR text
- **The upstream's contribution guidelines win (user rule, 2026-12-26)** over every user rule on what goes upstream: draft or not, branch name, commit and PR text, trailer, footer. The stack's `CHECKLIST.md` states the guideline with its source, and names the user rule it replaces. Never note a guideline there as set aside for a user rule.
- **Draft or not:** as the checklist says; where the upstream has no rule, not a draft (user rule, 2026-11-29): either the PR is ready or the user doesn't open it. symfony/symfony and laravel refuse drafts; getsentry/sentry-php asks for one first.
  - **Our own draft** (stacks whose checklist asks for one): stage `created`, summary "Draft open, CI running." until the checks have passed, then "Draft, checks green: the user marks it ready for review." Once it is ready, the usual stages. The record's `summary` says "open it as a draft" while the PR is not open. A draft made by a maintainer stays `maintainer-hold`.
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
  - Exceptions, where the stack's checklist wins: **laravel** (the link has no body, the user writes it), **symfony/ux** (no credit to AI tools in a PR body), **symfony/symfony** (no credit to AI tools anywhere, since 2026-12-26) and **infection** (the same, its CI refuses it): no footer.
  - PRs already open are not edited to add or change this footer.

## PHPUnit bug fixes
Fixes of PHPUnit itself (records `pu-NN`, fork `clfer/phpunit-fork`) are not flaky-test fixes: they have their own private board, "PHPUnit fixes", their own guide, `phpunit/FIXER.md`, and their own refresh, `/phpunit-board-refresh`. None of the scans, the site or `/flaky-kb-board-refresh` covers them.

They use four method files: `board/pr_status.py`, `board/page_words.py` (through `REVIEW-ARTIFACT.md`), `REVIEW-ARTIFACT.md` and `.claude/agents/flaky-page-reviewer.md`. The guide also repeats, on purpose, what a PHPUnit fixer needs of `FIXER.md` ("Before the pull request", "Page reviewer"), `board/README.md` section 4 and the stages of `board/index.html`, so that it reads one file. A method change that moves one of these files, or changes one of these passages, is checked against `phpunit/FIXER.md`.
