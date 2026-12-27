# Fixing: the rare cases

Read with `FIXER.md`, when one arises. This file belongs to the method (`METHOD-PATHS`).

## Someone else's pull request
(User rule, 2026-12-25.) It is one the user did not open: the author is neither the fork account (`KNOWLEDGE.md` "This analysis") nor, where forks are shared, the user's own account on that host. A name found by the search proves nothing: first check, in its diff, that it changes this test or the code that makes it fail; an unrelated one goes in the record's `other_prs_ignored`. For a cause, it must cover every member: one that covers some of them only does not stop the fixer, who goes on with the others and names it in the PR text. Then, by its state:
- **Merged** → date the failures against it (step 0). They all predate it on every branch it reached: board `already-fixed`, `other_pr_url`. One comes after it, in a run that contains it: the test is not fixed, go on.
- **Open, not a draft** → board `already-open`, `other_pr_url`, and stop: no investigation. The claim stays.
- **Draft** → it does not stop the fixer. Do steps 0b to 2 without relying on it, then judge the draft as a fix of ours: it explains the mechanism found, the injected repro passes with it, the test still fails once the product behaviour it guards is broken, the suite is green.
  - **It holds** (the draft is validated): no fix of ours. Show the user the exact text of a comment for the draft (what was checked, the repro, the result) and post it only on their yes, asked each time: no standing approval covers it. A session that cannot post gives the text to the user. Whatever they answer: board `already-open`, `other_pr_url`, `other_pr_validated: true`, so that nobody does the work again.
  - **It does not hold, or the mechanism differs**: steps 3 to 6 as usual, with `other_pr_url` on the record. The PR text links the draft and says, in a factual and courteous sentence or two, what ours does differently and why; the review page lists the draft among the candidate fixes.
- **Closed without a merge** → first check that it was not accepted (the stack's checklist says so where the upstream commits the change itself and closes the pull request): accepted, it counts as merged, above. Else read why (a maintainer's refusal binds our fix too), then go on.

## Windows-load fallback
(User rule, 2026-12-17.) The fixer always looks for the explanation and a real fix (steps 0-3, mutation check included). The group `transient-on-windows` replaces that fix only when all three hold:
1. the test fails only on Windows (the candidate's CI history);
2. it fails only under the load of the Windows workflow (the whole suite in parallel on a small runner): it passes alone and fails with contention (`KNOWLEDGE.md` key **Windows repro**, phase A against phase B, or an injected stall that matches that load);
3. the real fix changes the test's behaviour heavily: it makes the process more complex, adds more than a few hundred ms to the test, or the like. This is a judgement: the fixer may make it and says so in the board `note`; otherwise the user makes it on reading the review page and the PR text.

A product bug fix stays the fix unless the user decides otherwise (fix-51, 2026-12-17: a Process fix judged too complex). A test whose cause is unknown is never tagged (`FIXER.md`, row Stop).
- **Branch shape: two commits.** Commit 1 is the real fix, reviewed like any other (its message: mechanism, change, assertions affected). Commit 2 reverts all of commit 1 and adds the group to the affected tests, in the form the target uses (`KNOWLEDGE.md` key **Conventions**): `git revert --no-commit HEAD`, add the group, commit. Its message says what commit 1 costs (time added, extra steps), why that was judged too heavy, and that dropping commit 2 keeps the real fix. `git diff <base>...<branch>` then shows only the group lines, and the branch without commit 2 is the reviewed fix.
- **Verify** (`FIXER.md` step 5): the test alone and its class on both commits; the group check (`--exclude-group transient-on-windows` gives "No tests executed") on commit 2.
- **Board:** the `note` says `fallback: transient-on-windows (commit 2 droppable)` and who decided it.
- **Decided after green:** the user asks for the fallback once the review page is read. The fixer adds commit 2, runs the group check, starts a new reviewer (it checks commit 2: exact revert, only group lines, group honoured), then updates the review page and the PR text, checked again before they are published (`FIXER.md`, "Before the pull request").
- **PR text:** the diagnosis (mechanism, Windows only, only under load, repro figures); the fix tried in commit 1 and what it costs; that it was judged too heavy, so the tests moved to `transient-on-windows` instead (commit 2); that a maintainer who finds commit 1 acceptable can ask to drop commit 2.
- Origin: fix #12 (`KNOWLEDGE.md` "This analysis", "Examples of PROTOCOL.md rules") tagged two tests without a fix tried; the user dropped it.
