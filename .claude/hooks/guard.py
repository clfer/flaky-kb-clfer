#!/usr/bin/env python3
"""PreToolUse hook: refuses a tool call that breaks a rule a program can check, and says how to do it right.

- a board write whose fix record `board/record.py` finds wrong (stage, kind, summary length, clock, fields that go together);
- reading a whole BACKLOG.md or failures.jsonl (up to 100k tokens, paid again on every later turn);
- a force-push without --force-with-lease.
What git itself can refuse is in .githooks (flaky-scan/commits.py). A net, not a wall: a command built in a variable passes.
Any fault of the hook lets the call through.
"""
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
WHOLE = re.compile(r"(?:^|/)out/BACKLOG\.md$|(?:^|/)failures\.jsonl$")
SEEN = "`flaky_scan.py --dir <dir> seen --key/--run/--job` answers from it; or `grep` it"


def bash(command):
    # heredoc bodies and quoted text are data
    text = re.sub(r"<<-?\s*(['\"]?)(\w+)\1.*?^\s*\2\s*$", "", command, flags=re.S | re.M)
    text = re.sub(r"'[^']*'|\"[^\"]*\"", lambda m: m[0] if re.fullmatch(r"['\"][\w./~-]+['\"]", m[0]) else "''", text)
    for part in re.split(r"&&|\|\||;|\n", text):
        words = part.split("|")[0].replace('"', "").replace("'", "").split()
        if re.search(r"\bgit\b.*\bpush\b", part) and re.search(r"\s(-f|--force)(\s|$)", part):
            return "Force-push with --force-with-lease only, never on a default branch (KNOWLEDGE.md key Force-push)."
        if "|" not in part and ">" not in part and words[:1] == ["cat"] and any(WHOLE.search(w) for w in words[1:]):
            return f"Never print a whole backlog or failures.jsonl: {SEEN}."
    return ""


def verdict(tool, given):
    if tool == "Bash":
        return bash(str(given.get("command") or ""))
    if tool == "Read":
        return f"Never read it whole: {SEEN}." if WHOLE.search(str(given.get("file_path") or "")) and not given.get("limit") else ""
    if tool.endswith("__db_write"):
        sys.path.insert(0, os.path.join(ROOT, "board"))
        import record
        ops = given.get("ops") or []
        ops = json.loads(ops) if isinstance(ops, str) else ops
        found = [p for op in ops if isinstance(op, dict) for p in record.problems(op)]
        return "Board write refused, nothing was written:\n" + "\n".join(found) if found else ""
    return ""


if __name__ == "__main__":
    try:
        call = json.load(sys.stdin)
        why = verdict(call.get("tool_name") or "", call.get("tool_input") or {})
    except Exception:
        why = ""
    if why:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                                 "permissionDecisionReason": why}}))
