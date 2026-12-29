# Fixer start prompt for a cause card

`flaky_scan.py candidates` fills the template below the first line for every card of `groups.json` that has a cause,
no board record and is not a CI environment card (`prompt` field), and the Candidates site shows it with the
card. Placeholders: `{slug}`, `{title}`, `{mechanism}`, `{confidence}` (after a comma, how
its author knows the mechanism; empty when they did not say), `{fix_idea}`, `{evidence}`, `{members}`, `{entries}`,
`{failures}`, `{ticket}` (the cause's `ticket`, `none` when empty), `{repo}`, `{dir}` (the state directory, from the
repository root), `{type_note}` (on a state-leak card, a space and the sentence below the second line; empty on a
flaky card), `{pick}` (the text below the third line, or, once `/flaky-next` has claimed the cause for the record `{board}`, the one
below the fourth: `flaky_scan.py next --prompt <dir>/<cause> --board <id>`). The card of a branch that stays red has a template
of its own, below the fifth line, with `{lead}`, `{workflow}`, `{branch}`, `{since}`, `{green}`, `{last_run}`, `{runs}` and `{brief}` besides. Edit the templates here, then run `all`.

---
Act as the fixer of the flaky-test cause `{slug}` of {repo}, in this analysis repository. Read `PROTOCOL.md` and `FIXER.md` first, then follow its Workflow and Fixer protocol.{type_note}

Cause: {title}
Mechanism (from the triage, to confirm{confidence}): {mechanism}
Fix idea (from the triage, not checked): {fix_idea}
Evidence:
{evidence}

Members ({entries} entries, {failures} failures; ids for `annotate`):
{members}

Gate (FIXER.md, Fixer protocol): 2 failures or more summed over the cause group ({failures} here), plus the pre-fix gate of KNOWLEDGE.md "This analysis" if it sets one (ticket recorded on this cause: {ticket}); when that gate is not met, stop after the triage and say so.
{pick} Before any investigation, search for someone else's pull request on these tests (FIXER.md step 2, FIXER-CASES.md): an open one that is not a draft stops the work. One fix covers every member; record each member with `annotate` at step 4.
---
This cause is a state leak, and the failing tests only reveal it: fix it at its source (reset the state, or scope it to the test that sets it), list every test the leaked state can reach, and restore any assertion that was weakened to live with it.
---
Pick (FIXER.md step 1): create the next board record with your stack's id prefix (KNOWLEDGE.md "This analysis"), rename this session `<id> worker - <short description>` (PROTOCOL.md section 0, "Session titles"), then run `python3 flaky-scan/flaky_scan.py --dir {dir} claim {slug} --board <id>`, which commits and pushes the claim; if it answers "already taken", stop and say so.
---
Pick (FIXER.md step 1), already done by `/flaky-next`: the board record `{board}` exists and the cause is claimed for it. Do not create a record nor claim. Rename this session `{board} worker - <short description>` (PROTOCOL.md section 0, "Session titles"), then update the record: `session`, `kb_worktree` (this worktree's absolute path), and `next` deleted.
---
Act as the fixer of a branch that stays red in {repo}, cause `{slug}`, in this analysis repository. It is no flaky test: it fails every time. Read `PROTOCOL.md` and `FIXER.md` first, then follow `FIXER.md`, "Fails every time", which says what differs from its Workflow and Fixer protocol.

Cause: {title}
Mechanism (from the triage, to confirm{confidence}): {mechanism}
Fix idea (from the triage, not checked): {fix_idea}
Evidence:
{evidence}

Red branch: `{branch}`, workflow `{workflow}`, red since {since} ({runs} runs, last run {last_run}); last green run: {green}. The fix goes to this branch.
Lead `{lead}`; its brief, the candidate file of the reviewers: `{brief}` (`python3 flaky-scan/flaky_scan.py --dir {dir} all` writes it).
Entries that fail ({entries}), for reading only, never for `annotate`:
{members}

{pick} Before any investigation, check that the branch is still red and that nobody is on it: its last runs, the open and merged pull requests that touch the workflow file, `composer.json` or the failing code, the issues, the last commits. Green again, or someone is on it: stop, and say so on the record. Ticket recorded on this cause, for the pre-fix gate of KNOWLEDGE.md "This analysis" if it sets one: {ticket}.
