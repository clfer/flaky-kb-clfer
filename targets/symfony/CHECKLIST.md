# Symfony PR checklist (for flaky-test fixes)

Each rule links to its source. **Re-verify before each PR**, and edit this file only when something changed (update the date).
Last verified: 2026-12-31 (fix-69: `pr-authoring`, `pr-review-merge-prep` and the PR template read again, no rule changed); before that 2026-12-27 (fix-56-74, after the contribution guide changed on 2026-12-26: symfony/symfony commit 7626078cfa). `CONTRIBUTING.md` now asks coding agents to follow the skills `pr-authoring` and `pr-review-merge-prep` (with `pr-review`) of `.agents/skills/`: **read them at the head of the base branch before each fix.** Called "the skills" below.

Cloud environment: `symfony-fork`; its Part 2, extra hosts and variable names are in `targets/symfony/symfony-fork.sh` (`CLOUD.md` section 4).

| Rule | Source |
|---|---|
| Body = upstream template table (Branch, Bug fix?, New feature?, Deprecations?, Issues `Fix #…` or `-`, License MIT), and replace the HTML comment with the explanation. | `.github/PULL_REQUEST_TEMPLATE.md` on the base branch |
| Target the lowest branch in the PR template (since 2026-11-27: 7.4, 8.1, 8.2), **test-only fixes included** (6.4 security-only after v6.4.51; upstream 0c59c9423e "Bye bye 6.4"). **6.4 out of scope, confirmed upstream (nicolas-grekas on #68674, 2026-12-04: "No need for a 6.4 backport: 6.4 only gets security fixes now")**: do not offer a 6.4 backport in the PR body (no "I can send a backport to 6.4" line); and an existing offer line can be dropped. 5.4 likewise. #68494 (asked the question, 2026-11-28) was merged into 7.4 without retarget. **User rule (2026-11-28): no PR for a branch that is not in the PR template**; a fix that only applies to 6.4/5.4 is rejected. | template on 7.4; #68494; user 2026-11-28 |
| Commit and PR title: `[Component] Capitalized imperative sentence`, no trailing period. | same page, "Make your Change" |
| Change only the files the fix needs. | same page |
| No CHANGELOG/UPGRADE entry for test-only changes (only features, behaviour changes, BC breaks, deprecations). | https://symfony.com/doc/current/contributing/code/conventions.html#writing-a-changelog-entry |
| **No draft PRs on symfony/symfony.** The bot answers a draft with: "we don't allow \"Draft\" pull requests. Could you please click the \"ready for review\" button or close this PR and open a new one when you are done?" So open a PR only once it is ready, as a normal PR. No need to squash (squashed on merge). | bot comment on #68316, reported by the user 2026-11-22; code.html "Reworking your Pull Request" |
| Test-only "skip/transient" tagging: precedent #66077 used "Bug fix? no". | https://github.com/symfony/symfony/pull/66077 |
| Windows-load fallback (`FIXER.md`): two commits, the real fix then its revert plus `#[Group('transient-on-windows')]`. Symfony squashes on merge (row "No draft PRs"), so the body asks the maintainer to say before merging if commit 1 is acceptable; the user then force-pushes the branch without commit 2 and updates the title and body. | user rule 2026-12-17 |
| **No credit to AI tools, anywhere**: no `Co-Authored-By: Claude` trailer, no PR footer ("Full analysis" link included), nothing in comments. This replaces the user rules on both (`KNOWLEDGE.md` keys **Commit trailer** and **PR text**). **A human co-author stays allowed**: the skills say "no `Co-Authored-By` trailers" without an exception, but it is in the rules for coding agents, and their author, nicolas-grekas, still credits people that way (8 of his own commits between the rule, 2026-07-23, and 2026-12-22, e.g. 28a42c1dea). Our reading, not confirmed by a maintainer. | the skills, "House rules" (in the review skill since 2026-07-23, `CONTRIBUTING.md` points to it since 2026-12-26); commits of 8.3 since 2026-06-01, read 2026-12-27 |
| Body, after the table: one to three plain sentences on what changes and why. No heading, no list of the checks we ran, no em-dash. Link related pull requests instead of restating them. Name the author of a change we carry over. | `pr-authoring`, "Before opening it" |
| Someone else's change (backport): they stay the author of the commit. | `pr-review`, "Preserve the contributor's authorship"; user 2026-12-27 |
| A change that only touches tests is `Bug fix? no`, even for a flaky test. | `pr-review-merge-prep`, "Reviewing" |
| Prose is not wrapped at a column: commit messages, PR body, comments. No pull request number in code or tests; a comment in a test only explains a fixture that looks wrong on purpose. | `pr-review-merge-prep`, "House rules" |
| An open pull request of ours on the same branch and topic: add a commit to it, don't open another. | `pr-authoring`, "While working" |
| A higher branch needs a different shape: end the body with `Merge-up to <branch>:` and the resolution. Try the merge first. | `pr-authoring`, "Before opening it" |

Docs moved in 2026: `contributing/code/pull_requests.html`, `patches.html` and `tests.html` redirect to `contributing/code.html`.

## User rules
Shared by every stack, but for the trailer and the PR footer, which the upstream forbids (above): author, unsigned commits, the user opens the PR from the board's `draft_link`. See `FIXER.md` steps 6 to 7, with the values in `KNOWLEDGE.md` "This analysis" and "PR text". For this stack:
- Compare link: `https://github.com/symfony/symfony/compare/<base>...clfer:symfony-fork:<branch>?expand=1&title=…&body=…`. Open it with "Create pull request", not as a draft.
- Symfony's rework flow accepts a force-push on a PR branch; when we may do it: `KNOWLEDGE.md` key **Force-push**. No amphp contribution guide exists.
- A session sourced from symfony/symfony reaches `create_pull_request`, but GitHub answers **403 "Resource not accessible by integration"**: the Claude GitHub App isn't installed there (2026-11-21). Don't retry.
