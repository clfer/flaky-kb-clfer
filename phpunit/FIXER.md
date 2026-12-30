# Fixing one PHPUnit bug

For a session that fixes a bug of PHPUnit itself, from the first check to the pull request the user opens. Read none of the flaky-test guides (`PROTOCOL.md`, the root's `FIXER.md`, `LOCAL.md`, `KNOWLEDGE.md`, `board/README.md`), even where a file below cites them. `<kb>` is the checkout of this repository, `<fork>` the clone of `clfer/phpunit-fork` beside it (remote `upstream`: sebastianbergmann/phpunit).

This file is public: no board address, session id or local secret in it. What a fix taught that serves the next one goes in "Lessons", not in a board note.

## 1. The board
The private artifact titled "PHPUnit fixes" (`list_artifacts`; its address is in the memory notes of the fork clone). One record per pull request, `data/flaky/fixes/pu-NN`, written with the claude-artifacts `db_*` tools.

- **Your record only.** Never list the records, never read or write another one. One looks out of date: say so in one line at most, naming `/phpunit-board-refresh`; don't offer to update it.
- **Read with `as_file: true`,** then print fields without the pull request text: `jq '{version} + (.data | del(.draft_link))' <file>`.
- **Next number:** `db_query` on `data/flaky/fixes` with `orderBy: "-num"`, `limit: 1`, `as_file: true`, then `jq -r .id <file>`: yours is the next one, two digits.
- **Create** with `db_write` `set` and no `ifVersion`. Refused because the id exists: take the next number.
  ```json
  {"num": 5, "test": "<the bug, in a few words>", "repo": "sebastianbergmann/phpunit", "fork_repo": "clfer/phpunit-fork",
   "base": "12.5", "stage": "investigating", "summary": "<where it stands, who acts next; at most 20 words>",
   "intent": "<1-2 sentences: what must hold once fixed>", "updated_at": "<now>", "updated_by": "pu-05 fixer"}
  ```
  `num` is a number, and a record without `stage` is hidden.
- **Update** at each stage: `update` with `ifVersion`, the version just read; refused: read again, redo. Always `stage`, `summary`, `updated_at` (the output of `date -u +%Y-%m-%dT%H:%M:%SZ` just before, never an estimate) and `updated_by`; `note` for facts of this fix only.
  - As soon as the branch exists: `fix_branch`, the name it has on the fork, or the refresh cannot find the pull request.
  - At `green`, one write: section 6.
  - Stopping before the end: `next`, what is left, in the imperative. Whoever takes over deletes it once done.
- **Stages you write:** `investigating`, `fix-proposed` (committed), `in-review` (until the page is checked too), `rework` (a reviewer wants a change), `green` (ready for the user). When they arise: `on-hold` (no cause found, or waiting), `already-fixed` (upstream fixed it), `already-open` (someone else's pull request, in `other_pr_url`). `/phpunit-board-refresh` writes the others.

## 2. Before the fix
- **Duplicates,** before investigating and again before the pull request: issues and pull requests (`gh api -X GET search/issues`, once with `is:issue`, once with `is:pull-request`), the ChangeLogs, `git log -S` on the branches. Someone else's open pull request: tell the user, stop.
- **Base:** the oldest supported branch that has the bug (12.5 until 5 February 2027, then 13.5). Check 12.5, 13.5 and main.
- **Worktree:** `git -C <fork> worktree add --no-track -b fix-<slug> .claude/worktrees/<slug> upstream/<base>`, then `./tools/composer install`. Touch no other worktree or branch.
- **PHP:** 12.5 runs on the host's 8.3. 13.5 needs 8.4 and main 8.5: Docker, `php:8.4-cli` and `php:8.5-cli`, as the calling user, one container at a time; they lack `pcntl`, so tests that need it are skipped.
- **An existing test would have to check something else, or less:** ask the user first.

## 3. Upstream's rules
`.github/CONTRIBUTING.md` on `upstream/main` is the one that counts; the copies on 12.5 and older still hold a ban on AI, replaced in 2026. The rules below come from blob `8b54fc0aec787f459d4609ac4e93ee08ce6dabe0`: when `git -C <fork> rev-parse upstream/main:.github/CONTRIBUTING.md` gives the same, don't read it again; else read it and update this section.
- AI assistance is allowed, and the pull request says how it was used; a pull request that breaks the rules is closed without review.
- A human opens the pull request, answers every comment, and can explain the change. So post nothing, and draft answers for the user only.
- No attribution to a tool or a model in a commit: no `Co-Authored-By`, no other trailer, not as author or committer.
- Tests with the change; `./tools/php-cs-fixer check` and `./tools/phpstan` pass; as few breaks of compatibility as possible.

## 4. The fix
- **One commit:** fix and regression test. Identity: Clément FERRIER, `6459155+clfer@users.noreply.github.com`, unsigned; no `Claude-Session:` line. No `owner/repo#123`, link to an upstream page or `@name` in the message.
- **ChangeLog:** never modified, in PHPUnit or its libraries: the maintainers do it (contribution guide, 2026-12-28).
- **Test fixtures:** don't modify an existing one, other tests may use it: create a new one (same guide).
- **Test:** shown failing before the fix and passing after it. When one expected output changes, look for the others (`git grep` in `tests/end-to-end`).
- **Evidence folder,** outside every worktree: the whole output of each repro, mutation and suite run, its command and the commit on the first line. Keep it until the pull request is open. A figure without its output is run again, or the text says it was not checked again.
- **Full suite and PHPStan:** the fork's CI runs them, Linux and Windows, on each push (section 6). Locally, run the tests the change can reach.

### Merging up
**One pull request only.** Sebastian Bergmann merges each branch into the next (12.5, 13.5, main) and resolves the conflicts himself. A second one only if a maintainer asks.

Try the merge into 13.5, then that result into main. No conflict and nothing to adapt: nothing to do. Otherwise:
1. Show the resolution as real merge commits, in his order: branch `<fix branch>-13.5`, and `<fix branch>-main` only when main needs more too. They get an independent review as well.
2. Look for what must change although git reports no conflict: renamed variables, constructor arguments, unused imports.
3. In the pull request text, this section, in the format of the merged pull request 7300 (user, 2026-12-27). Leave out its last part, and "and potential pitfalls", when git reports every conflict:
   ```
   **Merging upward:**
   The agent identified that merging upward would encounter conflicts and potential pitfalls.
   If you want to check and retrieve how it resolved them, here are the commits it came up with:
   - [`13.5`](<commit on the fork>) upward merge commit
   - [`main`](<commit on the fork>) upward merge commit (from `13.5`)

   Some changes are needed even where git reports no conflict:
   - `13.5`
     - <what must change, and what happens otherwise>
   ```
   The page links the same commits. Beyond that, only pitfalls he could miss.

The links hold commit hashes: when the fix or the branch changes, redo the merges and replace the hashes in both texts.

## 5. Independent review
Commit first, record `in-review`. A new subagent (`Agent`, `general-purpose`, `model: opus`) that gets facts and checks, never your reasoning, doubts or what an earlier reviewer said:
> You are the independent reviewer of one PHPUnit bug fix, before it is proposed upstream. You did not write it: try to find what is wrong with it. Clone `<fork>` (don't fetch, push, commit or stash), commit `<sha>` on `<branch>`, base `upstream/<base>`. Stated intent: "<intent>". Reported symptom: <symptom>.
> Work only in your own detached worktree under `<scratch folder>`, and remove it before you reply. No heavy run: one process at a time, with `timeout`, neither the full suite nor PHPStan. Post nothing.
> Check: (1) the new test fails on the base and passes on the fix, for the stated reason; (2) the cause is the real one; (3) mutations: break the fix in several ways, a test must fail each time; (4) the related tests, and other callers of the changed code; (5) every changed expectation is right and none is looser without a reason; (6) the diff holds nothing unrelated; (7) the ChangeLog is untouched, and commit message and code follow `git show upstream/main:.github/CONTRIBUTING.md` (the copy on 12.5 is outdated); (8) no issue, pull request or commit upstream already covers it; (9) what happens on 13.5 and main.
> Answer GREEN, CHANGES-NEEDED or INCOMPLETE on the first line, then the findings with their evidence, then what you did not check.

- `CHANGES-NEEDED`: record `rework`, fix, then a **new** reviewer.
- `INCOMPLETE`: clear what blocked it, then resume the same one (`SendMessage`).
- Any change of the commit after `GREEN` needs a new `GREEN`. A rebase that leaves the patch identical (`git range-diff`) needs only its tests again.

## 6. After GREEN
In this order; the record stays `in-review` until step 6.
1. **Rebase** on the latest `upstream/<base>`: an old base breaks upstream's CI. Duplicates again (section 2).
2. **Push** the branch to `clfer/phpunit-fork`, without asking, and wait for its CI. `--force-with-lease`, only while no pull request is open; with one open, ask. Never to `upstream`, never the fork's 12.5, 13.5 or main.
3. **Drafts, nothing published:** the page and the pull request text, as files beside the evidence.
   - **Page:** now read `<kb>/REVIEW-ARTIFACT.md`, for the content, length (800 English words), form and controls. Easy to read comes first: whole sentences, every step explained; too long, take out a whole fact. What differs here: title `pu-NN <short bug>`; "the test and its flakiness" is the bug; section 4 shows the bug happening (a small repro, real cases if any) in place of the CI failures; the fixed parts come from `python3 <kb>/board/page_check.py build <draft> --repo clfer/phpunit-fork`, then `page_check.py check <page>`; no repro notes in Sources; the intent is the record's.
   - **Pull request text:** short (user, 2026-12-27, after symfony's guidelines): a few plain sentences on what changes and why, a small example when it helps, no headings, no list of the checks that were run. A change of behaviour that the maintainer must know about stays in the text; CI results, side details and what was not tested are on the page only. Then "Merging up" (section 4) when it applies. The template `FIX.md` holds only comments, so nothing to fill in. It ends with this footer (two spaces after the first line), `XXX` until the page has an address:
     ```
     🤖 Generated with Claude Code: <what it did, e.g. it found the bug, reproduced it, and wrote the fix, the test and the first version of this text>.  
     Full analysis [artifact](https://claude.ai/artifact/XXX)

     🙋 Reviewed before opening the PR.
     ```
4. **Page check:** a subagent, `subagent_type: "flaky-page-reviewer"`, no `model`, with this prompt and nothing more: not your doubts, what was cut, or the review's verdict. Unknown type: `general-purpose`, `model: opus`, told to follow `<kb>/.claude/agents/flaky-page-reviewer.md` and that it is read-only.
   > Check the drafts of one bug fix before they are published. Page `<file>`, pull request text `<file>`, repository `sebastianbergmann/phpunit`, fork clone `<fork>`, branch `<branch>`, base `upstream/<base>`, candidate `absent`, checklist `<kb>/phpunit/FIXER.md` (sections 3, 4 "Merging up" and 6), evidence folder `<folder>`, the fixer's notes (claims) `<file>` and `none`. Stated test intent: "<intent>".

   Every path absolute. Then, by finding:
   - `[fix]`: the fix itself is at fault. Record `rework`, back to section 5. Only the commit message: correct it, the page reviewer checks it again.
   - `error`, `misleading`: correct, then resume the same page reviewer with the new files and a `diff -u` of each.
   - `minor`: correct what is right, no second check.
   - Still disputed after that: an `error` is taken out or marked "not checked", a `misleading` stays as you wrote it. Tell the user either way.

   Any later change of the words is checked again, for the changed passages.
5. **Publish** the page: a private artifact, icon `beaker`. Look at it at 390 px width.
6. **Record,** one write: `stage: green`, `summary`, `description` (2-3 sentences: what went wrong, why, what the fix does), `review_url`, `review_title`, `review_read: "owner"`, `draft_link`. Build it as a file, so that the encoded text stays out of your context, and send it with `db_write_files`, `op: "update"` (never `set`, which replaces the record), `ifVersion`:
   ```bash
   jq -Rs --arg t "<PR title>" --arg b "<base>...clfer:phpunit-fork:<fix branch>" '{stage: "green", draft_link: ("https://github.com/sebastianbergmann/phpunit/compare/" + $b + "?quick_pull=1&title=" + ($t|@uri) + "&body=" + (.|@uri))}' pr-body.md > green.json
   ```
   and add the other fields to that file. The board shows the link as "create PR".
7. **Reply to the user,** a few lines: what was wrong, the page's link, what is not checked, and what is theirs to do: read the diff and the page (the footer's last line is their statement), share the page publicly, then open the pull request from the board. Open or post nothing yourself.

Afterwards `/phpunit-board-refresh` follows the pull request. A maintainer's comment: the user decides; a change of the fix goes through sections 5 and 6 again. A closed pull request may still have been merged by hand.

## Lessons
- 12.5 moves every day: a `green` fix that waits can soon conflict. Tell the user to open it soon, or to ask for a rebase first.
- `stream_select()` does not work on pipes on Windows before PHP 8.5; for the output of a child process, use a temporary file.
- A new end-to-end test may show the right text while events are missing: check the events too (`tests/end-to-end/event`).
- A clean merge into main can still be wrong: one kept the old name of a renamed variable.
