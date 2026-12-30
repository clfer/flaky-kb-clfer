# Working from a cloud session (claude.ai/code)

**Unmaintained since 2026-12-25** (user decision): the user works in local sessions, and the rules moved on without this file. A local session never reads it. Before using it again, check it against `PROTOCOL.md` and `FIXER.md`: it still speaks of coordinators and handovers, which are gone.

What applies only to cloud sessions: the GitHub proxy, sub-sessions, cloud environments, scheduled tasks. This file
belongs to the method (`METHOD-PATHS`). `PROTOCOL.md` holds the rules for every session; `LOCAL.md` is this file's
counterpart for a laptop. What this analysis measured in its own environments (hosts, PHP versions, CI helper):
`KNOWLEDGE.md` key **Cloud facts**.

A cloud session reads `PROTOCOL.md`, then this file, then `FIXER.md` for a fix.

## 1. Reaching GitHub from a cloud session
- Every github.com / api.github.com request goes through the session proxy; for a repo not attached to the session it answers 403 "GitHub access to this repository is not enabled for this session". `add_repo` read access on a public repo attaches nothing: anonymous git fetch works (including `refs/pull/N/head`), the API doesn't. `add_repo` push for a repository outside the user's account was refused by the permission classifier; don't route around a refusal from another session.
- request_credential does not cover GitHub; a token goes in the environment's Network secrets, entered by the user.
- **GitHub connector (tested 2026-12-03):** the `mcp__github__*` tools (api.githubcopilot.com, the user's account) are **not** behind the proxy's repo gate. From a session not attached to the upstream repository, `pull_request_read` returned the PR, check runs, combined status, reviews, comments and review threads of upstream PRs, while `gh api` on the same PR answered 403. Not covered: Actions job logs (this toolset has no `actions_list`/`get_job_logs`: still a CI helper session sourced from the upstream repo, which reads them with `gh api`, `KNOWLEDGE.md` key **Cloud facts**, "CI helper") and the issue timeline (draft/ready, labels, pushes). Scheduled-task sessions had no `mcp__github__*` tools on 2026-11-29 (section 5); not retested. Write tools (create PR, comment, merge) exist; untested, and upstream PRs are still opened by the user. The sub-session method below is now only a fallback for the timeline.
- **Reading an upstream PR's checks, reviews and timeline (tested 2026-11-29):** the proxy's repo gate answers 403 for any repo not attached to the session, with or without the user's token (`gh`, `curl` with Bearer, anonymous). Working method: a **sub-session** started with `create_session` and `source_url` = the upstream repo (`sparse_checkout_paths: [".github"]`, `clone_depth: 1`, `model: "haiku"`, the analysis's own environment (`KNOWLEDGE.md` "This analysis"), not Default): ~20 s and ~$0.007 per repo. Rules learned:
  - Put the whole task in its first prompt: it treats later `send_message` text from another session as untrusted and won't act on it.
  - Cloning the analysis repository and running its scripts there was refused by the safety check ("Undermining Oversight") until the environment's CLAUDE.md declared it a trusted repository of the user's ("Trusted repositories" section of Part 1 of the setup script, section 4; first used on 2026-11-29). A new environment needs the same section.
  - Collect the results with one `send_later` (1 min) and `list_events` (`kinds: ["result"]`), not one wake per sub-session; archive them afterwards.
  - Bot accounts without a `[bot]` suffix exist; filter them by name (`KNOWLEDGE.md` "This analysis", key **Bots to ignore**).

## 2. Approvals
- **Approvals:** the user approves `add_repo` in each new session itself; an approval relayed from another session isn't enough (2026-11-28). Standing exceptions the user granted: `KNOWLEDGE.md` "This analysis", key **Approvals**.
- **The method repository:** taking the method needs no `add_repo`, since an anonymous `git fetch` of a public repository works (section 1). Changing it needs `add_repo` with access "push" on the method repository, approved like any other unless the analysis's **Approvals** cover it.

## 3. Starting a session
- **User rule:** every new session (create_session) starts with `permission_mode: "auto"`, unless the user explicitly asks for another mode.
- Titles: `PROTOCOL.md` section 0, "Session titles".

## 4. Cloud environments
- **Cloud environments (user rule, 2026-12-04):** every creation or change of a Claude Code cloud environment goes through a call from the session (`create_environment`, `update_environment`); the user approves the card when needed. Send the user to Settings only for what those tools can't change. Every new environment sets `GIT_AUTHOR_NAME`, `GIT_AUTHOR_EMAIL`, `GIT_COMMITTER_NAME`, `GIT_COMMITTER_EMAIL` (values: the commit identity in `KNOWLEDGE.md` "This analysis"); an environment found without them gets them in an `update_environment` call. Also in Part 1 of the analysis's setup script (next point).
- **Common setup files of the analysis.** Every environment of an analysis runs one setup script in two parts: Part 1, common to all its environments (the environments' CLAUDE.md: trusted repositories, standing approvals, identity), and Part 2, the environment's own. The analysis repository keeps Part 1 in `env/setup-common.sh` and the hosts every environment allows in `env/allowed-hosts-common.txt`. Both are analysis files, not method files (`METHOD-PATHS` header): their text names the analysis's own repositories.
- **Lazy sync of Part 1 (user rule, 2026-12-04):** `update_environment` edits only the environment the session runs in. So at start, a session compares its environment's setup-script Part 1 (`get_environment`) with the analysis's `env/setup-common.sh` Part 1; if they differ, or the git identity variables are missing, it sends one `update_environment` card for its own environment (Part 1 replaced, Part 2 kept, missing variables added). It also compares the environment's allowed hosts with the analysis's `env/allowed-hosts-common.txt` and adds the missing exact hosts in that same single card (never removes per-env extras); a missing wildcard (`*.blob.core.windows.net`): tell the user to add it in Settings, as the tools refuse wildcards. No session moves to another environment only to sync it.
- **No pipeline session on Default (user decision, 2026-12-04):** start analysis-wide work (coordinator, discovery, board, cross-stack) in the analysis's own environment and each stack in its `<repo>-fork` environment (names: `KNOWLEDGE.md` "This analysis"); `create_session` passes that `environment_id` (`list_environments`), never the Default one.
- **Per-environment file (user decision, 2026-12-04):** the stack's `<env>.sh` (`KNOWLEDGE.md` key **Environment file**) is the registry of environments and holds, for its environment, the extra hosts (`# hosts` line, beyond `env/allowed-hosts-common.txt`, each with a reason; wildcards are Settings-only), the variable names (`# vars`, never values) and Part 2 verbatim (everything after the first `CLAUDEMD` line of the setup script). The repository is the intended state, the environment is what runs: change the file first, then one `update_environment` card. At start, after the Part 1 check, a session in `<env>`:
  1. No such file, or its Part 2 "not versioned yet": copy Part 2 from `get_environment` into it. **Public repository:** before committing, grep it for `token`, `auth`, `http-basic`, `bearer`, `password`, `secret`, `ghp_`, `github_pat_` (case-insensitive); any match: stop and ask the user. Two sessions racing: the first push wins; the other pulls (`git pull --no-rebase origin main`, never a rebase: `PROTOCOL.md` section 0; the pull makes a merge commit, so the environment's `GIT_AUTHOR_*` and `GIT_COMMITTER_*` variables of point **Cloud environments** above must hold the commit identity) and drops an identical copy.
  2. The environment has a host the file lacks: add it to `# hosts` with "reason unknown, found in env <date>" and ask the user once. The file lists a host the environment lacks: ask the user (they may have removed it in Settings); never re-add it on your own.
  3. Part 2 differs from the file with no commit explaining it: ask the user which one wins.
  4. Variable names differ: update `# vars`; values are never compared (`get_environment` returns names only).
  Host lists of other environments are readable with `get_environment(environment_id)`; their Part 2 is not.

## 5. Scheduled check-ins
Test on 2026-11-29 (one-shot task, `create_new_session_on_fire`, a fork environment): the fresh session had **no repos checked out** (the environment's saved repositories aren't cloned), **no `mcp__github__*` tools** (`create_trigger` refuses `connectors` for this organization) and no `create_trigger`; it had the board (Artifact, ArtifactData), `Agent` and `SendMessage`. Cost of the cold check: $0.29, ~60k context. So:

- read-only checks (board, PR state through `gh api -X GET search/issues`) → a fresh session per fire, with a standalone brief;
- board PR stages → `/flaky-kb-board-refresh` on demand (`PROTOCOL.md` section 0, Live status board), not a scheduled task;
- anything that needs a checkout, a push or the GitHub MCP tools → fire into the owning session, and only within 55 min of its last turn; otherwise wait for the user or the next event.

## 6. Handover: retarget scheduled tasks (user rule, 2026-11-23)
- **First choice (2026-11-29):** avoid scheduled tasks that fire into a session (`PROTOCOL.md` section 0, Session lifecycle). At an idle handover (its rule 2) there is no successor yet: list each task (id, name, cron, full prompt) in the handover document and disable it; the successor recreates what it still needs. The mechanics below apply when a successor already exists.
- **Expected:** when a session hands over, moving its scheduled tasks to the successor is part of the handover. It needs no separate approval.
- **Mechanics:** `update_trigger` can't change `persistent_session_id`, so recreate each task: `get_trigger` → `create_trigger` (same name, cron, prompt; `persistent_session_id` = successor) → check the new task exists → `delete_trigger` the old one. Losing the old run history is accepted. Fix stale session IDs in the prompt while you're at it.
- **Order:** start the successor (its brief lists the tasks it inherits) → retarget → tell the coordinator the new session ID → archive the old session.
- **Who retargets — weigh it each time:**
  - *Predecessor (default):* already knows the task IDs, prompts and reasons; each call is expensive on a large context, but there are few calls.
  - *Successor:* cheap calls, but it must rediscover the tasks (`list_triggers`) from a brief and starts with less context, so it may garble or miss a prompt.
  - *Dedicated agent whose only job is the retarget:* small, clean context, but one more session to brief. Worth it when the predecessor is past the 300k handover threshold and has many tasks.
- **If blocked** (e.g. the safety check denies `create_trigger`): message the successor with each task's ID, name, cron and full prompt, so it can recreate it or ask the user. Never archive while a task still points at the old session without the successor knowing.

## 7. Reviewer subagent
In a cloud session, step 5 of the Fixer protocol (`FIXER.md`) spawns a reviewer **subagent** (`Agent`, background) with this brief instead of the agent file. (User rule, 2026-11-29; checklist field added 2026-11-29.) The subagent runs in the fixer's container (branch and dependencies already there) with a fresh context, which keeps it independent. Pass this text unchanged, filling only the eight fields; never add the fixer's reasoning. `<kb>` is the analysis checkout as seen from the fix worktree (`KNOWLEDGE.md` "This analysis"). `<candidate file>` is a path under `flaky-scan/<dir>/out/candidates/` (generated, not committed; the reviewer runs in the fixer's container, where it exists). `<checklist>` is the stack's PR checklist (`KNOWLEDGE.md` key **Checklist**). `<intent>` is the board record's `intent` (step 0b), copied as is. Without it, a reviewer once asked for a commit trailer that the stack's checklist forbids:
> Independent review of a flaky-test fix. Repo `<repo>`, base `<base>`, branch `<branch>`, candidate `<candidate file>`, board `<id>`, checklist `<checklist>`, KB checkout `<kb>`. Stated test intent: "<intent>". Read `<kb>/PROTOCOL.md` section 1, `<kb>/PATTERNS.md`, `<kb>/KNOWLEDGE.md` "This analysis" and the places its table "Where things are" gives for the keys Conventions, Patterns and Lessons, `<kb>/<checklist>` and the candidate file, then the diff `git diff <base>...<branch>`. Check: the stated intent matches what the test was written for, and the fix keeps it (a mutation of the guarded behaviour still fails the fixed test; every removed or weakened assertion is listed in the commit message or the board note); the mechanism explains the CI failure; the injected repro fails before and passes after; the component suite is green; when the last commit adds `transient-on-windows` (Windows-load fallback, `FIXER.md`), run the mutation and repro checks on the commit before it, and check that the last commit reverts it exactly (`git diff <base>...<branch>` shows only group lines), that excluding the group runs no test, and that the fallback's conditions hold; the base branch and commit rules (`FIXER.md`, steps 3, 6, 6a) are met; where the checklist differs from that section (target branch, commit trailers), the checklist wins. Send long command output to a file and read its tail. Reply in at most 5 lines: `GREEN` or `CHANGES-NEEDED`, then each blocking finding as `file:line: problem`. Nothing else. Base branch: `FIXER.md` step 3, then `KNOWLEDGE.md` key Conventions.

## 8. Discovery in the cloud
Moved here from `discovery/README.md` on 2026-12-25, as it was: "section 3", "section 5" and the like below are that file's of that day (handovers included).

### The 90-day check
One session per repo: `create_session` with `source_url` = the upstream repo, `sparse_checkout_paths: [".github"]`,
`clone_depth: 1`, `model: "sonnet"`, `effort: "medium"` (PROTOCOL.md section 0, Token cost rule 6), `permission_mode: "auto"`, tag `flaky-check`. Collect with one `send_later`
(~8 min) and `list_events` (`kinds: ["result"]`), then archive. Brief (fill `<repo>` and the window):

> Read-only feasibility check: does `<repo>` have flaky tests in its GitHub Actions CI? Do not push, comment, fork or change anything. Use the GitHub MCP tools or `gh api` on this repo only.
> Window: `<since>` to `<until>` (90 days).
> 1. List the workflows (.github/workflows) and the maintained branches (those with push runs in the window).
> 2. Count completed and failed runs, split by event (push, pull_request, schedule) and by workflow. Use per-workflow listings (`actions/workflows/{id}/runs`) so the 1000-result cap of the repo-wide listing doesn't truncate counts, without `status=` (it leaves some finished runs out): read each run's own `status` and `conclusion`.
> 3. Re-run check: find runs with run_attempt > 1 in the window (any event), and those whose attempt 1 failed and a later attempt succeeded. These are the strongest flaky signal: for up to 10 of them, take the failed job of attempt 1.
> 4. Also take up to 10 failed PUSH or SCHEDULE runs spread over the window.
> 5. For each job from steps 3-4, read only the END of its log (last ~150 lines, never the whole log) and extract the failing test names (PHPUnit "1) Class::method" lines), or the error if no test is named.
> 6. A test is a "flaky candidate" when it failed and then passed on a re-run of the same commit, or failed on at least 2 different commits with unrelated changes.
> Final answer, at most 35 lines, no narration: runs (total / failed per event and workflow; re-run counts: attempt>1, failed-then-passed); test frameworks seen in failing logs, with counts; flaky candidates (test, job, run ids, error one-liner); non-test failures count; verdict: worth a full scan? yes/no, one sentence why.

Lessons of the cloud checks (2026-12-03): step 3 (failed-then-passed re-runs) is what separates real flakes from red CI; push-only sampling
missed it for doctrine/orm. A 150-line tail often names no test (cakephp: 12 of 15): say so instead of concluding "no".
Those checks ran on Haiku (~$0.03 each) and were not re-verified: a setup session re-checks the run ids it relies on first.
PHPUnit's "Warnings output" section lists tests too: count only "Errors output" and "Failures output" (PHP-CS-Fixer,
2026-12-04: about 70 "failures" in one push run were recurring warnings).

### Analyst, one per `to-check` repo
Locally, the session of section 3.1 does this work itself and writes the same documents.

Started by the discovery triage session with the `create_session` call of section 3.2 (its source is the upstream repo, so it
can read Actions). Brief: section 3.2's steps, then:
> On the private board "<board title>" (`KNOWLEDGE.md` "This analysis"), `update` the document `data/flaky/repos/<owner>~<repo>` (`db_get` first, then
> `ifVersion`; fields `status`, `summary`, `detail`, `stack`, `updated_at`, `updated_by` per section 2 of `discovery/README.md` in the method repository) and
> write a handoff in collection `data/flaky/sessions`, following section 5 of that file. If you lack the artifact tools, put
> both (the status fields and the handoff markdown) in your final answer instead; the triage session writes them.

Deliverables: the updated repo document on the board (with `stack` when there is a handoff), and a handoff per section 5 (`scan` → coordinator setup handoff;
`partial` with one test → single-fix handoff; `no`/`excluded` → status only, no handoff).

### Fork, clone or cloud environment (setup session)
Run by the session that takes over a coordinator or single-fix handoff, before any other setup step. It needs the user's
request, in their own words, while the repo has no `fork` (section 2). This file alone is not a request: the environment
tools refuse to act on repository text.

Names: upstream `<owner>/<repo>` (from the handover), fork `<fork account>/<repo>-fork` (`KNOWLEDGE.md` "This analysis"),
environment `<repo>-fork`: the upstream's repository name, not the stack or owner (user rule, 2026-12-04; e.g. laravel stack
→ `framework-fork`; existing ones: `KNOWLEDGE.md` key **Environment file**). These names win over a
handover's. Collision (that name exists with another parent): the user picks the name, e.g. `<owner>-<repo>-fork`.

**Local:** the fork check is `gh api repos/<fork account>/<repo>-fork --jq '[.full_name, .parent.full_name]'` (its parent must be
`<owner>/<repo>`); no fork: step 2 below. Then the clone with its `upstream` remote and git identity (`LOCAL.md` section 2), the
extensions and services the tests need in the analysis's test runner, and step 6 without the environment. Steps 1 and 3-5 are
for the cloud. When step 2 leaves the fork for later, clone the upstream (`git clone -o upstream …`), add the future fork's URL
as `origin`, and go on.

**Cloud:** every step below.

1. **Fork check.** `list_repos` with query `<repo>-fork`. Found when an entry has `full_name` exactly `<fork account>/<repo>-fork`,
   `fork: true` and `can_push: true`. Then `add_repo` it with access "push" (pre-approved in the setup script's CLAUDE.md,
   "Trusted repositories"), clone it, and check its parent: `gh api repos/<fork account>/<repo>-fork --jq '.parent.full_name'` must
   print `<owner>/<repo>`. A different parent: stop and tell the user (e.g. on 2026-12-04 the user's `laravel-fork` was a fork of
   `laravel/laravel`; the laravel stack uses `framework-fork`). Names compare case-insensitively.
2. **No fork.** Never create one from a session, except a local one when `KNOWLEDGE.md` "This analysis", key **Approvals**,
   allows it, within the limits written there:
   - **When:** only once a reviewed fix is ready to push. Until then, work in a clone of the upstream; a rejected or
     already-fixed case then leaves no empty fork.
   - **Before:** `<fork account>/<repo>-fork` does not exist, and the account has no fork of `<owner>/<repo>` under another
     name: `gh repo list <fork account> --fork --limit 1000 --json nameWithOwner,parent --jq '.[] | select((.parent.owner.login
     + "/" + .parent.name | ascii_downcase) == ("<owner>/<repo>" | ascii_downcase)) | .nameWithOwner'` prints nothing.
     Otherwise stop and ask the user.
   - **Create:** `gh repo fork <owner>/<repo> --fork-name <repo>-fork --default-branch-only --clone=false`, then the parent
     check of step 1. Tell the user, and record it (step 6).
   - A refused command: don't retry or work around it, give the link below.

   In every other case, give the link and stop. Reply, values filled in:
   > Fork needed: open https://github.com/<owner>/<repo>/fork, Owner `<fork account>`, Repository name `<repo>-fork`, keep "Copy the
   > `<default branch>` branch only" checked, then "Create fork". Tell me when it's done.

   An account holds one fork per repository network: if GitHub says `<fork account>` already has one, name it to the user (rename it
   to `<repo>-fork` in its Settings, or delete it). The link carries no query parameters: pre-filling the fork form from the
   URL is untested.
3. **Environment exists?** `list_environments`. If `<repo>-fork` is there: `get_environment` on it; if it is in
   `saved_for_session_repositories` and `switchable_by_you`, `switch_environment` (network only); else tell the user to start
   the next session in it. Done.
4. **Setup script.** Part 1 = the analysis's `env/setup-common.sh` unchanged (keeps the analysis repository trusted, CLOUD.md section 1);
   Part 2 = the stack's needs from the handover (PHP extensions, services), each guarded so a missing repository doesn't fail
   the script. Run the whole script here from the directory that holds the checkouts and see each step work: the tool takes
   only commands the session ran itself. At most 100 lines of at most 200 bytes.
5. **Create it.** `get_environment` (this session), then one sentence to the user (what, why), then `create_environment`:
   name `<repo>-fork`, scope `personal`, repositories `["<fork account>/<repo>-fork", "<analysis repository>"]` (`KNOWLEDGE.md` "This analysis"), `allowed_hosts` = the exact hosts
   of the analysis's `env/allowed-hosts-common.txt` plus what the stack's manifests show it needs (at most 20 per call: with more than 3
   extras, create with the first 3, then add the rest with `update_environment`), `allow_package_managers` and `allow_mcp_servers` true, the setup
   script, `set_environment_variables` with the user's git identity (`GIT_AUTHOR_NAME`, `GIT_AUTHOR_EMAIL`,
   `GIT_COMMITTER_NAME`, `GIT_COMMITTER_EMAIL`; values: the commit identity of `KNOWLEDGE.md` "This analysis", user rule 2026-12-04), `switch_session` `network_only` (with `leave_statement` if `get_environment` returned one). The user approves the
   card; it can't be pre-approved. Declined: don't ask again; write it in the handover's open questions. Approved: ask the
   user to add the wildcard hosts of that file (`*.blob.core.windows.net`) in Settings; the tools refuse wildcards.
6. **Record** the fork name and, in the cloud, the environment name in the stack's section of the board's `current` (board records: `fork_repo`), and
   `fork` in `data/flaky/repos/<owner>~<repo>` (section 2), with its `summary` and `detail` when they said the stack was not set up, and
   `status: tracked` once the coordinator section exists; in the cloud, add the environment to the list
   as `<repo>-fork.sh` (place: `KNOWLEDGE.md` key **Environment file**; format: CLOUD.md section 4, "Per-environment file": extra hosts with reasons, variable
   names, Part 2 verbatim after the secret check); the stack's checklist points to it.

## 9. Board refresh from the cloud
For `/flaky-kb-board-refresh`, whose skill describes the local path. Build the fields below in `board/pr_status.py`'s output file, then go on with `board/refresh.py`.

`gh api` gets CI checks, reviews, comments and timeline events only for repositories **attached to this session**; for any other repo the proxy answers 403 (`KNOWLEDGE.md` key **Cloud facts**). Never call `add_repo` for this skill.
The **GitHub connector** (`mcp__github__*` tools) is not behind that gate: it reads any public repo's PRs (tested 2026-12-03 on a public upstream repository). Load its tools with ToolSearch (`select:mcp__github__pull_request_read`).
- Upstream repo attached to this session: the script's full mode covers everything.
- Otherwise (the usual case): run the script first (fallback mode: state, draft, head, `activity_since`). Then, **only** for records whose line has `state` `open` and (`checks: "unknown"` or `activity_since: true`), read the PR with `mcp__github__pull_request_read` (`owner`, `repo`, `pullNumber`) and build the missing fields yourself:
  - `checks`: method `get_check_runs` with `perPage: 100` (read the next `page` until `total_count` runs are read) plus `get_status` (ignore it when `total_count` is 0). A run not `completed` is pending; conclusion `failure`, `timed_out`, `cancelled`, `action_required`, `startup_failure` or `stale` is a failure; a status `pending` is pending, other non-`success` states are failures. None at all → `none`.
  - `new`: methods `get_reviews`, `get_comments` and `get_review_comments` (`perPage: 100`; while a page comes back full, read the next one, with `page`, or for `get_review_comments` with `after`, the previous page's `endCursor`: new items can be on any page), keeping only items dated after `since` (`submitted_at` / `created_at`). Drop bots: logins ending in `[bot]` and those of `KNOWLEDGE.md` "This analysis", key **Bots to ignore**. Mark the PR author's own as `author: true`.
  - The connector has **no timeline** (draft/ready, labels, review requests, pushes). Whether our PRs open as drafts: `KNOWLEDGE.md` key **PR text**. When they never do, `draft: true` on an open PR means a maintainer drafted it, unless an `author: true` entry in `new` says the user did it; when they do, a draft is the author's unless a non-author `convert_to_draft` shows otherwise.
  - The connector is read-only for this skill: never call its write tools (create, comment, review, merge, update).
- If a connector call fails, keep the fallback line and list the id under `checks unknown` / `activity unread`.
