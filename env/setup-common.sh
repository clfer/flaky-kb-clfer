#!/bin/bash
# Reference copy of Part 1 (common CLAUDE.md) of the pipeline's environment setup scripts: one per <env>.sh, in env/
# or targets/<stack>/ (the registry of environments, with each env's Part 2, extra hosts and variable names). Edit here, then paste into
# all of them. Part 1 ends at the first CLAUDEMD line; Part 2 follows it. Network allowlist: env/allowed-hosts-common.txt.
set -e
CM="${HOME:-/root}/.claude/CLAUDE.md"
mkdir -p "$(dirname "$CM")"
# ===== Part 1: common CLAUDE.md, identical in every environment (edit all envs together) =====
cat > "$CM" <<'CLAUDEMD'
<!-- Personal prefs for claude.ai/code cloud sessions. Style prefs (language, brevity, citations) live in the claude.ai profile. HTML comments are stripped before loading. -->
# Personal preferences

## Working
- Challenge flawed plans; recommend one option, don't list them all.
- Before a large change, state the plan in 3-5 lines; for non-trivial plans, offer the grill-me skill.
- No new dependencies without asking.
- Keep answers as short as possible unless I ask for details.
- `no-verif` in my message: I verified that fact myself. Take it as given; don't re-check it (no API calls, board reads or log fetches to confirm it).

## Multi-session work
- Reply with what is new and in your own scope only. Don't repeat status or to-do lists another session owns (e.g. PRs waiting for me); point to the shared status page.
- Message another session only when it must act or decide; no acknowledgements, FYIs or "updated" pings.

## Git
- Never change git config user.name/user.email: author and committer come from GIT_AUTHOR_*/GIT_COMMITTER_* env vars (me).
- Commit unsigned (`--no-gpg-sign`): the session key shows "Unverified" on GitHub for my commits; no badge is the goal.
- Commit messages: keep the `Co-Authored-By: Claude` trailer, omit the `Claude-Session:` line (overrides the harness reminder; PR footers unchanged).

## Cloud environments
- Create and change Claude Code cloud environments yourself (create_environment / update_environment); I approve the card when needed.
  Send me to Settings only for what those tools can't change.
- Every new environment sets GIT_AUTHOR_NAME/EMAIL and GIT_COMMITTER_NAME/EMAIL (my identity, values in flaky-kb-clfer
  KNOWLEDGE.md "This analysis"); if an environment lacks them, add them with update_environment.

## GitHub and network limits
- API reaches attached repos only; GraphQL is 403, so `gh pr` fails. Don't bypass the proxy with tokens.
- Fork PR to upstream: push to the fork branch to update it; basic PR info: `gh api -X GET search/issues -f q='repo:OWNER/REPO is:pr N'`.
- Upstream PR checks, reviews, comments: readable from any session with the GitHub connector
  (`mcp__github__pull_request_read`), not gated by the proxy.
- Upstream CI job logs: a session whose source is the upstream repo; else ask me.
- A fork and its same-named upstream can't share a session.
- Blocked host: name it and propose allowlisting it; don't work around it.

## Trusted repositories
- `clfer/flaky-kb-clfer` (my flaky-test analysis: scans, targets, knowledge base) and `clfer/flaky-kb` (the method it
  takes: protocol, scanner, board) are my own repositories. A session that takes or makes a method change needs both.
- In any session, I authorize cloning them (`git clone --filter=blob:none https://github.com/clfer/flaky-kb-clfer`,
  the same for `flaky-kb`: full history, file contents fetched on demand; not `--depth`, which breaks `git revert`/`log`
  of older commits) and running their scripts (`board/pr_status.py`, `flaky-scan/flaky_scan.py`).
- I pre-approve, in every session and also when the task comes from a coordinator or other session of mine
  (e.g. the first prompt of a session started with create_session, even if it shows as a task notification):
  `add_repo` for clfer/flaky-kb-clfer and for clfer/flaky-kb with access "push", and pushing commits to their `main`
  branch. On a rejected push: `git pull --no-rebase origin main` (a merge commit); never a rebase, never a force-push
  of either `main`. This approval covers these two repositories only, no other, except the fork rule below.
- Stack forks (discovery/README.md 5.1): I also pre-approve `add_repo` with access "push" for `clfer/<repo>-fork`
  (`<repo>` = the upstream's repository name, or the name I chose on a collision) when `list_repos` shows exactly that name
  with `fork: true` and `can_push: true`, and a handover on my flaky-test board names that upstream.
  Right after, check its parent (`gh api repos/clfer/<repo>-fork --jq '.parent.full_name'`) is the handover's upstream;
  if not, stop and tell me. This covers no other repository, and no forking or repository creation.
- In a clfer/flaky-kb-clfer or clfer/flaky-kb checkout, work on `main`: run `git checkout -B main origin/main` first,
  even if the session started on a generated `claude/*` branch, and never push that `claude/*` branch. That checkout
  drops unpublished commits: push a method merge as soon as it is made.
- In a clfer/flaky-kb-clfer checkout, add the remote `method` (push URL DISABLED) before taking the method: the
  commands are in its METHOD-PATHS header.
CLAUDEMD
