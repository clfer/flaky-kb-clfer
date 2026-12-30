#!/usr/bin/env python3
"""The board refresh, but for what needs judgement: which pull requests to read, the stage each record gets, the writes.
Reads files, prints JSON, writes nothing anywhere. Used by the skill /flaky-kb-board-refresh.

    refresh.py inputs RECORDS [--hold REPO ...] [--knowledge KNOWLEDGE.md]
        the array board/pr_status.py takes on stdin
    refresh.py decide RECORDS STATUS --checked TIME [--verdicts FILE] [--hold REPO ...]
        {"calls": [[op, ...]], "judge": [...], "lists": {...}, "changed": [...], "unchanged": n}
    refresh.py repos REPOS RECORDS PIPE
        {"calls": [[op, ...]], "pending updated": [...], "dates moved": [...], "no repo document": [...], "stale repos": [...]}

RECORDS, REPOS: the saved answer of a db_query (one {"id", "version", "data"} per line). STATUS: pr_status.py's output. PIPE:
the output of `flaky_scan.py --quiet pipe --all`. TIME: the clock just before pr_status.py ran, never the time of the write:
activity posted in between would never be judged.

`calls`: give each to one db_write, as it is. `judge`: what a person's words decide, each with its `choices`; nothing is written for
that record until VERDICTS, {id: choice or {"stage": choice, "summary": "..."}}, answers it.

What an upstream does its own way is in the analysis's flaky-scan/pr-rules.json, {"<owner>/<repo>": rules}, each with its reason in
the stack's checklist:
    "waiting_checks": [name, ...]   checks that stay red until a maintainer acts: no failure
    "our_drafts": true              our pull requests open as drafts
    "by_issue": true                the upstream commits what it accepts itself, then closes the pull request: `closed` does not say
                                    whether it was accepted, the issue does
"""
import argparse
import json
import os
import re
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from record import BEFORE_PR, DELETE, FINAL, SUMMARY_WORDS, now  # noqa: E402

WHO = "flaky-kb-board-refresh"
STICKY = ("commented-action", "requested-change")  # wait for the user: win over the checks
WATCHED = (*(s for s in BEFORE_PR), "on-hold")  # where someone else's pull request may settle the record
SUMMARY = {
    "merged": "Merged.", "rejected": "Closed without a merge.", "created": "PR open, checks running.",
    "ci-failed": "PR open, {failure} of {total} checks failed: related to the fix or not?",
    "waiting-for-review": "PR open, checks green; a maintainer reviews.",
    "maintainer-hold": "PR converted to draft by a maintainer.", "requested-change": "A maintainer requested changes: the user decides.",
    "commented-action": "A comment needs an answer or a change: the user decides.", "commented": "Commented, nothing to do on our side.",
    "already-fixed": "Someone else's pull request was merged.",
}
OPS_PER_CALL = 50
RULES = {"waiting_checks": list, "our_drafts": bool, "by_issue": bool}


def load_rules(path):
    """pr-rules.json, {} without the file; stops on a rule it does not know."""
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        rules = json.load(f)
    bad = [f"{repo}: {k}" for repo, r in rules.items() for k, v in r.items() if not isinstance(v, RULES.get(k, ()))]
    if bad:
        sys.exit(f"{path}: not a rule, or not its type: {', '.join(bad)}")
    return rules


def docs(path):
    """The documents of a saved query, {id: {**data, "_version"}}; lines that hold none are skipped."""
    out = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            try:
                x = json.loads(line)
            except ValueError:
                continue
            if isinstance(x, dict) and isinstance(x.get("data"), dict) and x.get("id"):
                out[x["id"]] = {**x["data"], "_version": x.get("version")}
    return out


def forks(path):
    """{upstream: fork} of the table of KNOWLEDGE.md that has the columns Upstream and Fork."""
    out, head = {}, None
    with open(path, encoding="utf-8") as f:
        text = f.read()
    m = re.search(r"forks live under `([\w-]+)`", text, re.I)
    for line in text.splitlines():
        cells = [c.strip().strip("`") for c in line.strip().strip("|").split("|")] if line.startswith("|") else None
        if not cells:
            head = None
        elif head is None:
            head = cells if {"Upstream", "Fork"} <= set(cells) else []
        elif head and len(cells) == len(head) and "/" in (up := cells[head.index("Upstream")].split(",")[0].split(" ")[0]):
            fork = cells[head.index("Fork")]
            out[up] = fork if "/" in fork or not m else f"{m[1]}/{fork}"
    return out


def inputs(records, held=(), fork_of=None):
    out = []
    for i, r in sorted(records.items()):
        if r.get("stage") in FINAL or r.get("repo") in held:
            continue
        x = {"id": i, "repo": r.get("repo") or "", "host": r.get("host"), "since": r.get("pr_checked_at") or ""}
        if r.get("stage") == "already-open":
            x["pr_url"] = r.get("other_pr_url")
        else:
            x.update(pr_url=r.get("pr_url"), fix_branch=r.get("fix_branch"),
                     fork_repo=r.get("fork_repo") or (fork_of or {}).get(r.get("repo")))
            if r.get("stage") in WATCHED and r.get("other_pr_url"):
                out.append({"id": f"{i} theirs", "repo": x["repo"], **({"host": x["host"]} if x["host"] else {}),
                            "pr_url": r["other_pr_url"], "since": ""})
        out.append({k: v for k, v in x.items() if v or k == "since"})
    return out


def _stage_by_checks(rec, line):
    c, stage = line.get("checks"), rec["stage"]
    if not isinstance(c, dict):  # unknown, none
        return "created" if stage in BEFORE_PR else stage
    if c["failure"]:
        return "ci-failed"
    if c["pending"]:
        return "created"
    return stage if stage == "commented" else "waiting-for-review"


def _their_pr(rec, line, checked):
    """An `already-open` record: only the state of someone else's pull request counts."""
    st = line["state"]
    if st == "merged":
        return {"stage": "already-fixed"}, None, []
    if st == "closed" or st == "open" and line.get("draft") and not rec.get("other_pr_validated"):
        why = "was closed" if st == "closed" else "went back to draft"
        return {"stage": "dropped", "summary": f"Their pull request {why}: a candidate again."}, None, []
    if st == "open":
        day = (line.get("updated") or "")[:10]
        old = day and (datetime.fromisoformat(checked[:10]) - datetime.fromisoformat(day)).days > 90
        return {}, None, [("to decide", f"theirs, no activity since {day}")] if old else []
    return {}, None, [("to decide", "no `other_pr_url` on the record")] if st == "none" else [("checks unknown", "")]


def decide(rec, line, checked, verdict=None, rules=None):
    """(fields to write, what to judge or None, [(list, reason)]) for one record and its line of pr_status.py."""
    st, stage, new = line["state"], rec["stage"], line.get("new")
    rules = rules or {}
    waits = [x for x in line.get("failed") or [] if x in rules.get("waiting_checks", ())]
    if waits:  # red until a maintainer acts: no failure
        c = line["checks"]
        line = {**line, "checks": {**c, "failure": c["failure"] - len(waits), "success": c["success"] + len(waits)}}
    verdict = {"stage": verdict} if isinstance(verdict, str) else verdict or {}
    if stage == "already-open" and not (rules.get("by_issue") and st in ("closed", "open") and not verdict):
        return _their_pr(rec, {**line, "state": "merged"} if verdict.get("stage") == "merged" else line, checked)
    if st == "unknown":
        return {}, None, [("checks unknown", line.get("error", ""))]
    w, lists = {}, []
    if line.get("new_pr_url"):
        w.update(pr_url=line["new_pr_url"], draft_link=DELETE)
    if st == "none":
        if line.get("pushed") is True and not rec.get("pushed_at"):
            w["pushed_at"] = now()
        return w, None, [("checks unknown", line.get("error", ""))] if line.get("pushed") == "unknown" else []
    is_draft = st == "open" and bool(line.get("draft"))
    if is_draft != bool(rec.get("draft")) and stage != "already-open":
        w["draft"] = is_draft
    if rules.get("by_issue") and (st == "closed" or st == "open" and (rec.get("issue_url") or stage == "already-open")):
        if verdict.get("stage") in ("merged", "rejected", "dropped", "already-fixed"):
            return {**w, "stage": verdict["stage"], "summary": verdict.get("summary") or SUMMARY.get(verdict["stage"], "Dropped.")}, None, []
        if verdict.get("stage") != "open":
            return w, {"why": "the upstream commits what it accepts: read the issue", "issue": rec.get("issue_url") or "",
                       "choices": ["merged", "rejected", "dropped", "already-fixed", *(["open"] if st == "open" else [])]}, []
        verdict = {}
        if stage == "already-open":
            return _their_pr(rec, line, checked)
    if st in ("merged", "closed"):
        to = "merged" if st == "merged" else "rejected"
        return {**w, **({"stage": to, "summary": SUMMARY[to]} if stage != to else {})}, None, []

    if new == "unknown":
        lists += [("activity unread", "")] if line.get("activity_since") and line.get("comments") != 0 else []
        if lists and line.get("source") != "gitlab":
            return {}, None, lists
        new = []
    by_us, others = [x for x in new if x.get("author")], [x for x in new if not x.get("author")]
    turned = [x for x in new if x.get("event") in ("convert_to_draft", "ready_for_review")]
    held = stage == "maintainer-hold"
    for x in turned:
        held = x["event"] == "convert_to_draft" and not x.get("author")
    if is_draft and held:
        return {**w, **({"stage": "maintainer-hold", "summary": SUMMARY["maintainer-hold"]} if stage != "maintainer-hold" else {})}, None, lists
    if is_draft:
        if not rules.get("our_drafts"):
            return w, None, [*lists, ("author draft", "")]
        c = line.get("checks")
        green = isinstance(c, dict) and not c["failure"] and not c["pending"]
        said = "Draft, checks green: the user marks it ready for review." if green else "Draft open, CI running."
        to = "ci-failed" if isinstance(c, dict) and c["failure"] else "created"
        if to == "ci-failed":
            said = SUMMARY[to].format(total=sum(c.values()), **c)
        return {**w, **({"stage": to, "summary": said} if (to, said) != (stage, rec.get("summary")) else {})}, None, lists

    words = [x for x in others if x.get("text") and x["kind"] != "event" and x.get("state") != "APPROVED"]
    asked = any(x.get("state") == "CHANGES_REQUESTED" for x in others)
    to, said = _stage_by_checks({**rec, "stage": "created" if stage == "maintainer-hold" else stage}, line), None
    if verdict.get("stage"):
        to = to if verdict["stage"] == "clear" else verdict["stage"]
        to = "waiting-for-review" if to == "commented" and verdict["stage"] == "clear" else to
        said = verdict.get("summary")
    elif asked:
        to = "requested-change"
    elif words or stage in STICKY and by_us:
        choices = ["commented-action", "commented", *(["clear"] if stage in (*STICKY, "commented") else [])]
        return w, {"why": "a comment asks for something (commented-action), or not (commented)" if words else
                   "the user acted: does it settle the request (clear)?", "now": stage, "new": new,
                   "choices": choices if words else [stage, "clear"]}, lists
    elif stage in STICKY:
        to = stage
    if to == "commented" and stage in STICKY and verdict.get("stage") == "commented":
        to = stage  # a comment that needs nothing does not settle an earlier request
    c = line.get("checks")
    count = {"failure": c["failure"], "total": sum(c.values())} if isinstance(c, dict) else {"failure": 0, "total": 0}
    if to != stage:
        w.update(stage=to, summary=said or SUMMARY[to].format(**count))
    elif said:
        w["summary"] = said
    elif to in STICKY and count["failure"] and "check" not in (rec.get("summary") or ""):
        w["summary"] = f"{SUMMARY[to].rstrip('.')}; {count['failure']} checks failed."
    elif any(x.get("state") == "APPROVED" for x in others):
        w["summary"] = "Approved; a maintainer merges."
    return w, None, lists


def plan(records, lines, checked, verdicts=None, held=(), rules=None):
    """The output of `decide` for every line."""
    ops, judge, lists, changed, same, verdicts = [], [], {}, [], 0, verdicts or {}
    theirs = {x["id"][:-7]: x for x in lines if x["id"].endswith(" theirs")}
    for line in lines:
        i = line["id"]
        rec = records.get(i)
        if not rec or rec.get("repo") in held:
            continue
        w, ask, said = decide(rec, line, checked, verdicts.get(i), (rules or {}).get(rec.get("repo")))
        for name, why in said:
            lists.setdefault(name, []).append(f"{i} ({why})" if why else i)
        their = theirs.get(i)
        if their and (their["state"] == "merged" or their["state"] == "open" and not their.get("draft")):
            lists.setdefault("to decide", []).append(f"{i} (someone else's {their.get('pr')}: {their['state']})")
        if ask:
            judge.append({"id": i, "repo": rec.get("repo"), "pr": line.get("pr"), "summary": rec.get("summary"), **ask})
            continue
        read = line.get("new") not in (None, "unknown") and rec["stage"] != "already-open"
        stamp = {"pr_checked_at": checked} if read and (w or line["new"]) else {}
        if not w and not stamp:
            same += 1
            continue
        if set(w) - {"draft"}:
            w.update(updated_at=now(), updated_by=WHO)
        ops.append({"op": "update", "path": f"data/flaky/fixes/{i}", "ifVersion": rec["_version"], "data": {**w, **stamp}})
        if w.get("stage"):
            changed.append(f"{i}: {rec['stage']} → {w['stage']}")
        elif w.get("summary"):
            changed.append(f"{i}: {rec['stage']} ({w['summary']})")
        else:
            same += 1
    return {"calls": [ops[n:n + OPS_PER_CALL] for n in range(0, len(ops), OPS_PER_CALL)], "judge": judge, "lists": lists,
            "changed": changed, "unchanged": same}


PIPE = ("to_classify", "candidates", "alerts", "pending", "at", "scanned_at")
OPEN = {"triaged_on": ("to_classify", "alerts", "again"), "analysed_on": ("to_classify", "alerts", "again", "candidates")}


def cleared(x, document):
    """The dates a scan moves: each says when the repository was last checked with nothing left open, so a scan that leaves
    nothing of its kind counts as one. A count that is missing is not a zero; a date never goes back."""
    at = x.get("scanned_at") or ""
    return {k: at for k, counts in OPEN.items() if at and all(x.get(c) == 0 for c in counts) and at > (document.get(k) or "")}


def repos(documents, records, pipe, clock):
    """What waits per repository, written on its document, and the documents that look stale (named, never written)."""
    def days(t):
        return (datetime.fromisoformat(clock[:10]) - datetime.fromisoformat(t[:10])).days if t else 0
    of, ops, out = {d.get("repo"): i for i, d in documents.items()}, [], {"pending updated": [], "dates moved": [], "no repo document": [], "stale repos": []}
    for x in pipe:
        if x.get("on_hold") and "pending" not in x:
            continue
        if x["repo"] not in of:
            out["no repo document"].append(x["repo"])
            continue
        i = of[x["repo"]]
        want, had = {k: x[k] for k in PIPE if k in x}, documents[i].get("pipe") or {}
        had = json.loads(had) if isinstance(had, str) else had
        dates = cleared(x, documents[i])
        data = {**({"pipe": want} if want != {k: had[k] for k in PIPE if k in had} else {}), **dates}
        if data:
            ops.append({"op": "update", "path": f"data/flaky/repos/{i}", "ifVersion": documents[i]["_version"], "data": data})
            if dates:
                out["dates moved"].append(f"{x['repo']}: {', '.join(dates)}")
            if want.get("pending") != had.get("pending"):
                out["pending updated"].append(f"{x['repo']}: {had.get('pending')} → {want.get('pending')}")
    for i, d in sorted(documents.items()):
        if d.get("hold_at"):
            continue
        st, fixes = d.get("status"), [r for r in records.values() if r.get("repo") == d.get("repo")]
        done = max((r.get("updated_at") or "" for r in fixes if r.get("stage") in FINAL), default="")
        why = [w for w, bad in (
            ("to check for over 7 days", st == "unchecked" and d.get("decision") == "to-check" and days(d.get("decision_at")) > 7),
            ("scanned for over 30 days, no stack nor fix", st in ("scan", "partial") and not d.get("stack") and not fixes and days(d.get("updated_at")) > 30),
            (f"has a fork, status {st}", d.get("fork") and st not in ("tracked", "partial", "no")),
            ("scanned, no summary", d.get("pipe") and not d.get("summary")),
            ("a fix ended since its last update", done and d.get("updated_at") and days(d["updated_at"]) - days(done) > 2)) if bad]
        out["stale repos"] += [f"{d.get('repo') or i} ({'; '.join(why)})"] if why else []
    return {"calls": [ops[n:n + OPS_PER_CALL] for n in range(0, len(ops), OPS_PER_CALL)], **out}


def json_lines(path):
    with open(path, encoding="utf-8") as f:
        text = f.read().strip()
    return json.loads(text) if text.startswith("[") else [json.loads(x) for x in text.splitlines() if x.startswith("{")]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("inputs")
    a.add_argument("records")
    a.add_argument("--knowledge", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "KNOWLEDGE.md"))
    b = sub.add_parser("decide")
    b.add_argument("records")
    b.add_argument("status")
    b.add_argument("--checked", required=True)
    b.add_argument("--verdicts")
    b.add_argument("--rules", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "flaky-scan", "pr-rules.json"))
    for x in (a, b):
        x.add_argument("--hold", nargs="+", default=[])
    c = sub.add_parser("repos")
    for x in ("repos", "records", "pipe"):
        c.add_argument(x)
    args = ap.parse_args()
    if args.cmd == "inputs":
        out = inputs(docs(args.records), args.hold, forks(args.knowledge) if os.path.exists(args.knowledge) else {})
    elif args.cmd == "decide":
        verdicts = json.load(open(args.verdicts, encoding="utf-8")) if args.verdicts else {}
        long = [i for i, v in verdicts.items() if isinstance(v, dict) and len(v.get("summary", "").split()) > SUMMARY_WORDS]
        if long:
            sys.exit(f"summary over {SUMMARY_WORDS} words: {', '.join(long)}")
        out = plan(docs(args.records), json_lines(args.status), args.checked, verdicts, args.hold, load_rules(args.rules))
    else:
        out = repos(docs(args.repos), docs(args.records), json_lines(args.pipe), now())
    print(json.dumps(out, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
