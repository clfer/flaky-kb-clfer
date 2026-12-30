#!/usr/bin/env python3
"""What a fix record of the board may hold (`data/flaky/fixes/<id>`), as code: the fields, the stages, and the checks a write
must pass. `.claude/hooks/guard.py` runs `problems` on every board write; `board/refresh.py` builds its writes from it.

    python3 board/record.py              the fields and the stages, as text
    python3 board/record.py check < ops  the problems of a db_write's `ops` (JSON), one per line; exit code 1 when there are any
"""
import json
import re
import sys
from datetime import datetime, timezone

STAGES = {  # stage -> meaning. flaky_scan.py STAGE_STATES and the board page hold the same names (selftest).
    "investigating": "claimed, no verdict yet; also while the user has an intent question to answer",
    "fix-proposed": "a fix is written, not reviewed",
    "in-review": "with the reviewer, then with the page reviewer, until the page and the PR text are checked",
    "rework": "the reviewer answered CHANGES-NEEDED, or the page reviewer found a fault in the fix; no user action",
    "green": "fixed, reviewed, page and PR text checked: the user opens the PR from `draft_link`",
    "created": "PR open, checks still running",
    "ci-failed": "a check failed: is it related to the fix?",
    "waiting-for-review": "checks green, waiting for maintainers",
    "commented": "a human comment, nothing to do on our side",
    "commented-action": "a comment the user must act on, a plain request for changes included",
    "requested-change": "a formal GitHub review `changes requested`: the user gives the go",
    "merged": "merged, or accepted by an upstream that commits the change itself and closes the PR",
    "already-fixed": "the failures predate a fix made by someone else; no PR of ours. Final",
    "already-open": "someone else's PR (`other_pr_url`) is open for these tests, or their draft was validated; the claim stays",
    "maintainer-hold": "a maintainer converted the PR back to draft",
    "on-hold": "parked on our side: no mechanism yet, or waiting on something else",
    "rejected": "closed without a merge, or a leftover the user chose not to fix. Final",
    "dropped": "the user decided not to open the PR, or their PR (`already-open`) ended; the cause is released. Final",
}
FINAL = ("merged", "already-fixed", "rejected", "dropped")
BEFORE_PR = ("investigating", "fix-proposed", "in-review", "rework", "green")
KINDS = {
    "flaky": "comes and goes, the product code is right: the test, its fixtures or its environment is mended",
    "real-bug": "the product code is wrong, even when a flaky test showed it",
    "broken-build": "fails every time and the product code is right: a dependency, the CI setup, an outdated test",
}
SUMMARY_WORDS = 20
READS = ("owner", "users", "org", "public")  # an artifact's sharing; owner: private
REFRESH = "written by /flaky-kb-board-refresh only"
FIELDS = {
    "num": "the record's number; a second PR of one fix has the same `num`",
    "test": "the test; a branch that stays red: `<workflow> on <branch>: <what fails>`",
    "repo": "target repository, `<owner>/<repo>`", "host": "a GitLab's host; absent on GitHub",
    "base": "target branch", "kind": "what the fix repairs, not how it was found: " + ", ".join(KINDS),
    "stage": "see the stages", "summary": f"one sentence, {SUMMARY_WORDS} words at most: where it stands, who acts next",
    "note": "full description; a fixer updates it with `summary`", "intent": "1-2 sentences: what the test must catch",
    "description": "2-3 sentences for a reader of the board: what failed, why, what the fix does",
    "next": "what is left to do, in the imperative; deleted once done",
    "fork_repo": "fork that holds the fix branch: without it the refresh cannot find the PR", "fix_branch": "one branch name",
    "draft_link": "prefilled compare URL, draft or not; deleted in the write that sets `pr_url`",
    "pr_url": "our PR, once it is real; also goes in flaky-scan/pull-requests.json",
    "issue_link": "prefilled new-issue URL", "issue_url": "the real issue; `issue_link` is deleted in the same write",
    "review_url": "the review page", "review_title": "that page's title", "review_read": "its sharing: owner, users, org or public",
    "other_pr_url": "someone else's PR on the same tests, never in `pr_url`",
    "other_pr_validated": "true: their draft, validated by our fixer", "other_prs_ignored": "numbers of others' PRs ruled unrelated",
    "session": "the fixer's session", "kb_worktree": "absolute path of the fixer's worktree of the analysis",
    "draft": f"true: our open PR is a draft; {REFRESH}", "pushed_at": f"the branch is on the fork, no PR yet; {REFRESH}",
    "pr_checked_at": f"when the PR was last read; {REFRESH}",
    "updated_at": "the clock at the write (`date -u +%Y-%m-%dT%H:%M:%SZ`), never an estimate", "updated_by": "role of the writer",
}
NEW = ("num", "test", "repo", "base", "kind", "stage", "summary", "updated_at", "updated_by")
PATH = re.compile(r"^data/flaky/fixes/([^/]+)$")
ID = re.compile(r"^[a-z]+-\d+(?:-[a-z0-9]+)*$")
TIME = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
DELETE = {"__delete__": True}


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _age(value, clock):
    """Seconds from `value` to `clock`, negative in the future."""
    t = [datetime.strptime(x, "%Y-%m-%dT%H:%M:%SZ") for x in (value, clock)]
    return (t[1] - t[0]).total_seconds()


def problems(op, clock=None):
    """What is wrong with one `set` or `update` op on a fix record; [] for any other op."""
    m, d, clock = PATH.match(str(op.get("path") or "")), op.get("data"), clock or now()
    if not m or op.get("op") not in ("set", "update", "merge") or not isinstance(d, dict):
        return []
    out, given = [], {k: v for k, v in d.items() if v != DELETE}
    if not ID.match(m[1]):
        out.append(f"`{m[1]}` is no board id (fix-12, ux-03, fix-02-sqlcommon)")
    if op["op"] == "set" and "ifVersion" not in op:
        out += [f"a new record needs `{k}`" for k in NEW if not given.get(k)]
    if "stage" in d and given.get("stage") not in STAGES:
        out.append(f"`stage` {d['stage']!r}: one of {', '.join(STAGES)}")
    if "kind" in given and given["kind"] not in KINDS:
        out.append(f"`kind` {given['kind']!r}: one of {', '.join(KINDS)}")
    words = len(str(given.get("summary") or "").split())
    if words > SUMMARY_WORDS:
        out.append(f"`summary` has {words} words, {SUMMARY_WORDS} at most: the rest goes in `note` or `next`")
    for k in ("updated_at", "pushed_at", "pr_checked_at"):
        if k not in given:
            continue
        if not TIME.match(str(given[k])):
            out.append(f"`{k}` {given[k]!r}: the form is {clock}")
            continue
        age = _age(given[k], clock)
        if age < -60 or k == "updated_at" and age > 600:
            out.append(f"`{k}` {given[k]} is not the clock's time: it is {clock} now")
    if given.get("pr_url") and d.get("draft_link") != DELETE:
        out.append('`pr_url` is set: delete `draft_link` in the same write ({"__delete__": true})')
    if given.get("issue_url") and d.get("issue_link", DELETE) != DELETE:
        out.append("`issue_url` is set: delete `issue_link` in the same write")
    if given.get("review_url") and not (given.get("review_title") and given.get("review_read")):
        out.append("`review_url` goes with `review_title` and `review_read` (`owner` for a new page)")
    if given.get("review_read", "owner") not in READS:
        out.append(f"`review_read` {given['review_read']!r}: one of {', '.join(READS)} (owner: private)")
    if " " in str(given.get("fix_branch") or ""):
        out.append("`fix_branch` is one branch name")
    return [f"{m[1]}: {x}" for x in out]


def describe():
    width = max(map(len, FIELDS))
    return "\n".join(["Fields:", *(f"  {k:<{width}}  {v}" for k, v in FIELDS.items()),
                      f"A new record needs: {', '.join(NEW)}.", "Kinds:", *(f"  {k}: {v}" for k, v in KINDS.items()),
                      "Stages, in order:", *(f"  {k}: {v}" for k, v in STAGES.items())])


if __name__ == "__main__":
    if sys.argv[1:] == []:
        print(describe())
    elif sys.argv[1:] == ["check"]:
        found = [p for op in json.load(sys.stdin) for p in problems(op)]
        print("\n".join(found) or "ok")
        sys.exit(bool(found))
    else:
        sys.exit(__doc__)
