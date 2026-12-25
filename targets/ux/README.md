# symfony/ux

Upstream PR rules: `CHECKLIST.md`. Finished fixes: `FIXES.md`. Patterns: `PATTERNS.md`.

## Scan directory
First set up `ux/`, scan 2026-11-28, window 2026-08-30..11-28; moved here from the scanner's README on 2026-12-25.

Run with `--dir ux`. Its `parser.infra` adds Docker Hub, npm, pnpm-runtime and composer (Windows lock, bad zip) rules; Playwright headers ending in a `────` rule are trimmed. Besides `repo`, its `scan.json` `parser` block uses the classification options:
- `pr_commit_identity: "branch"`: pull-request pushes of one branch count as one commit, and a failure seen on one PR branch only stays `unknown` ("likely caused by the PR").
- `same_commit_rule: "majority"`: "≥ 3 jobs of one commit → real" only when that holds for most failing commits (the Mercure browser test hit 3 jobs of 1 commit out of 36).
- `single_job_real_commits` + `single_job_real_jobs` (`lowest|dev`): a test failing in one dependency job on ≥ N commits is a dependency break (real). Not for any job: a sharded Playwright suite runs each test in one job only.
