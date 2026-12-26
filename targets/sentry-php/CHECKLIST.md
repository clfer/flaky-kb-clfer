# getsentry/sentry-php PR checklist

Each rule links to its source. **Re-verify before each PR**, and edit this file only when something changed (update the date).
Last verified: 2026-12-25 (sen-01 and sen-02 fixers), against upstream `master` at 1f0fb7b.

## Upstream rules
| Rule | Source |
|---|---|
| **Target branch:** `master`. Fixes are not backported to 4.x unless they are security relevant; a backport can be asked for. | `CONTRIBUTING.md`, "Versioning Policy" |
| **PR template:** "Description", "Issues", "Reminders"; no filler. An issue is not required: outside pull requests without one were merged in 2026-12, and the Validate PR workflow was removed. The developer docs still ask for a link. | `.github/pull_request_template.md`; #2479, #2474; #2413; [code submission](https://develop.sentry.dev/sdk/getting-started/standards/code-submission/) |
| **Title and commit:** conventional commits, `fix(tracing): Keep …`; `test:` for a test-only change. Capitalized imperative subject, no final period, 70 characters at most; lines of 100 at most. Maintainers squash-merge and append ` (#N)`. | the template; `git log upstream/master`; [commit messages](https://develop.sentry.dev/engineering-practices/commit-messages/) |
| **AI attribution:** the commit footer `Co-Authored-By: Claude <noreply@anthropic.com>`, exactly (no model name), and no other AI marker in the commit. `AGENTS.md` and `CONTRIBUTING.md` say nothing; #2479, merged, says it was prepared with an AI tool. | code submission, "AI attribution"; #2479 |
| **Open the PR as a draft** ("Create draft pull request" in the menu of the green button), then mark it ready for review once CI passes and the description is complete. Replaces the user's no-draft default. | code submission, "Pull requests" |
| **Branch name:** `<type>/<short-description>` in kebab-case, e.g. `test/excimer-first-sample`. Replaces `fix-<slug>`; a branch whose PR is open keeps its name. | code submission, "Branch naming" |
| The PR footer (`KNOWLEDGE.md` "PR text") stays: the rule on AI markers is about commits, and squash-merged commits do not take the PR body. | code submission, "AI attribution"; `af1f889` (#2479), `188479e` (#2424) |
| Tests with every behaviour change, under `tests/`. PHP 7.2 syntax, tests included; PHPUnit 8.5 or 9.6. | `AGENTS.md`, `composer.json` |
| `CHANGELOG.md` and `README.md` are not edited in a pull request. | `AGENTS.md`, "Docs And Release Notes" |
| `composer check`: php-cs-fixer, PHPStan, Mago, tests. A pull request that removes a Mago issue also lowers its count in `analysis-baseline.toml` (`mago --config=mago.toml analyze --generate-baseline`). | `composer.json`; `git log upstream/master -- analysis-baseline.toml` |

## Running tests locally
| Fact | Source |
|---|---|
| Install: `COMPOSER_ROOT_VERSION=dev-master WD=$PWD <kb>/php84.sh php /usr/local/bin/composer install --ignore-platform-req='ext-*'` (needs a Composer phar, `KNOWLEDGE.md` key **Test runner**). | sen-01, sen-02 |
| Suite: `WD=$PWD <kb>/php84.sh php vendor/bin/phpunit --testsuite unit`, about 10 s, 71 tests skipped (no Excimer, FrankenPHP or RoadRunner in the image). | sen-02 |
| The profiler tests need the `excimer` extension: build `repro/excimer-first-sample/Dockerfile` and run through a copy of `php84.sh` that names that image (26 tests skipped then). | sen-01 |
| PHPStan and Mago in the image **without** Excimer: with the real extension PHPStan reports 2 false errors in `src/Profiling` (it no longer reads `stubs/`). | sen-01 |
| A `.phpt` test runs alone by its path. One data set: `--filter 'Class::method with data set #1'`. PHPUnit 9.6: `--repeat N` works here. | sen-02, sen-01 |
| php-cs-fixer on some files needs `--config=.php-cs-fixer.dist.php --path-mode=intersection --`. | sen-02 |

## User rules
Shared by every stack: `FIXER.md` steps 6 to 7, `KNOWLEDGE.md` "This analysis" and "PR text". For this stack:
- Compare link: `https://github.com/getsentry/sentry-php/compare/master...clfer:sentry-php-fork:<branch>?expand=1&title=…&body=…`.
