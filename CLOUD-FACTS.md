# Cloud facts

What this analysis measured and set up for its cloud sessions, moved here from `KNOWLEDGE.md` on 2026-12-25. Unmaintained since then, like `CLOUD.md`: the user works in local sessions, which never read this file.

## Environments and approvals
- **Environments (user decision, 2026-12-04; cloud sessions only, a local process uses none: `PROTOCOL.md` section 0, "Starting sessions"):** analysis-wide work (coordinator, discovery, board, cross-stack) in environment `flaky-kb`, the symfony stack in `symfony-fork`, other stacks in their `<repo>-fork`.
- **Cloud environments not repointed after the split (2026-12-22; the user may not use cloud sessions again):** `flaky-kb`, `symfony-fork`, `framework-fork`, `livewire-fork`, `laravel-debugbar-fork`, `PhpSpreadsheet-fork`, `guzzle-fork`, `maker-bundle-fork`, `ux-fork`, `amp-sqlite3-fork` and `Default` still run the Part 1 of before the split: it names `clfer/flaky-kb` as the only trusted repository and says `git pull --rebase`, both now wrong. The first cloud session in one of them, before any other step:
  1. Works in a checkout of `clfer/flaky-kb-clfer`. A session started on `clfer/flaky-kb` finds no `KNOWLEDGE.md` there: it stops and asks the user to start it on this repository (`CLAUDE.md`).
  2. Never rebases, whatever the old Part 1 says: `git pull --no-rebase origin main` (`PROTOCOL.md` section 0). `add_repo` for this repository may need the user's card until Part 1 is synced.
  3. Syncs its environment by the lazy sync of `CLOUD.md` section 4: one `update_environment` card, Part 1 replaced by that of `env/setup-common.sh`, Part 2 and the identity variables kept.
  4. Removes that environment's name from this list, in an analysis commit; the entry goes once the list is empty.
- **Approvals** (`CLOUD.md` section 2):
  - **Exception, clfer/flaky-kb-clfer and clfer/flaky-kb only (user rule, 2026-11-29; both repositories since the split of 2026-12-22):** standing pre-approval, in every session and also when the task comes from a coordinator or other session, for `add_repo` of each with access "push" and for pushing to its `main` (`git pull --no-rebase origin main` on a rejected push, no force-push: rules above). It lives in the "Trusted repositories" section of `~/.claude/CLAUDE.md`, written by the setup scripts of the Default, maker-bundle-fork and ux-fork environments (Part 1, common to all; reference copy `env/setup-common.sh`). Reason: sessions start from one source URL, so these repositories can't all be attached at start. CLAUDE.md text only informs the auto-mode classifier; if it still denies, the next step is a settings-level rule or hook (untested). Every other repository still follows `CLOUD.md` section 2.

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
