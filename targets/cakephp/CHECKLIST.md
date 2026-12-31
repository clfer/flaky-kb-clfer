# cakephp PR checklist (for flaky-test fixes)

Last verified: 2026-12-31 (cake-01 fixer). **Re-verify before each PR.**

| Rule | Source |
|---|---|
| Bug and test fixes target the default branch, `5.x`. 4.x takes its own pull requests, titled `4.x - …`; it does not receive fixes made on 5.x. | `.github/CONTRIBUTING.md`, "Which branch to base the work"; `AGENTS.md`; #20094, #20096 |
| **No AI tool as commit author or co-author, no session trailer:** the check "No AI tool attribution" fails the pull request. This replaces the key **Commit trailer**: check the branch with `commits.py fix-branch … --no-trailer`. | `AGENTS.md`, "Commits and PRs"; `.github/workflows/commit-messages.yml` |
| The rule names commits only: nothing found against the analysis's footer in the body of a pull request. | same |
| One logical change per commit; the message says what and why. Rebase onto the target before opening. `git diff --check` clean. | `AGENTS.md` |
| PR text for human readers: the problem and why it matters, a few sentences; no file list, no walkthrough, no checklist. | `AGENTS.md`, "Commits and PRs"; `.github/PULL_REQUEST_TEMPLATE.md` (a comment only) |
| Name the database drivers tested in the PR. | `AGENTS.md`, "Running checks" |
| Do not weaken an existing assertion to make a change pass. No unrelated cleanup. | `AGENTS.md`, "Writing tests", "Scope and simplicity" |
| Checks: `composer cs-check`, `composer stan-tests` for tests, `composer rector-check` (tools: `composer tools-setup`). | `AGENTS.md`; `.github/workflows/ci.yml` |
| Drafts: no rule found; most open pull requests are not drafts. | `.github/CONTRIBUTING.md`; list of 2026-12-31 |
| Titles are plain sentences: "Fix order-dependent ORM table tests". | #19959, #19949, #19658 |
