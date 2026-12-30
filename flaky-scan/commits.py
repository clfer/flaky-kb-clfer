#!/usr/bin/env python3
"""The commit rules, as code. In an analysis or method checkout they run as git hooks (.githooks/); on a fix branch, by hand.

    commits.py install [--quiet]    once per clone, worktrees included (Claude Code does it at session start): the hooks, the
                                    commit identity of KNOWLEDGE.md (unsigned), and in an analysis the remote `method`, push disabled
    commits.py fix-branch FORK BRANCH BASE [--trailer TEXT | --no-trailer]
                                    author, committer, signature and message of each commit of BASE..BRANCH in the clone FORK.
                                    --trailer: what the stack's checklist asks for in place of `Co-Authored-By: Claude`
    commits.py commit-msg FILE | pre-rebase UPSTREAM [BRANCH] | pre-push REMOTE URL    called by git

What the hooks refuse:
- a message with a session line, private text (flaky_scan.py PRIVATE_TEXT), an upstream reference (`owner/repo#1`, its address) or an
  `@name`: GitHub turns the last two into public mentions;
- `[A]` on method files, `[T] <piece>:` on others (METHOD-PATHS header);
- a rebase of `main` or of a branch that holds merges, which would drop the merges that took the method;
- on a push to `main`: anything but a fast-forward, another identity, a signature.
"""
import argparse
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
METHOD = "https://github.com/clfer/flaky-kb"
REF = re.compile(r"(?<![\w/.-])[\w.-]+/[\w.-]+#\d+\b|github\.com/[\w.-]+/[\w.-]+/(?:pull|issues)/\d+")
MENTION = re.compile(r"(?<![\w`./+-])@[A-Za-z][\w-]*(?![\w/-]|\.\w)")
IDENTITY = re.compile(r"\*\*Commit identity\*\*[^\n]*?`([^`<]+?) <([^`>]+)>`")
TAG = re.compile(r"\[([ATM])\] ")
PIECE = re.compile(r"\[T\] [a-z0-9][a-z0-9-]*: ")
ZERO = re.compile(r"^0+$")


def git(*a, cwd=None, ok=False):
    r = subprocess.run(["git", *(["-C", cwd] if cwd else []), *a], capture_output=True, text=True)
    if r.returncode and not ok:
        sys.exit(f"commits: git {a[0]}: {r.stderr.strip()}")
    return r.stdout.strip() if not r.returncode else ""


def private():
    sys.path.insert(0, HERE)
    import flaky_scan
    return flaky_scan.PRIVATE_TEXT


def message_problems(text, fix_branch=False):
    """What is wrong with a commit message. Lines git drops (`#`) are left out."""
    text = "\n".join(ln for ln in text.splitlines() if not ln.startswith("#"))
    out = []
    if "Claude-Session" in text:
        out.append("a `Claude-Session:` line")
    m = private().search(text)
    if m and "Claude-Session" not in text:
        out.append(f"private text ({m[0]})")
    # a trailer's address is no mention
    body = "\n".join(ln for ln in text.splitlines() if not re.match(r"[\w-]+-by: ", ln, re.I))
    for what, rx in (("an upstream reference", REF), ("a mention", MENTION)):
        m = rx.search(body)
        if m:
            out.append(f"{what}, `{m[0]}`: GitHub would post it there; " + (
                "only where the stack's checklist asks for it" if fix_branch else "name the board record or the short number"))
    return out


def scope_problems(subject, files, paths, covers):
    """What is wrong with the files of an `[A]` or `[T]` commit of an analysis."""
    tag = TAG.match(subject)
    mine = [f for f in files if covers(paths, f)]
    other = [f for f in files if f not in mine]
    if not tag:
        return ["the subject starts with `[A] ` (analysis) or `[T] <piece>: ` (a trial of the method)"]
    if tag[1] == "T" and not PIECE.match(subject):
        return ["a trial's subject is `[T] <piece>: <what>`"]
    if tag[1] == "T" and other:
        return [f"a trial touches method files only, not {', '.join(other[:3])}: commit them apart, as `[A]`"]
    if tag[1] == "A" and mine:
        return [f"{', '.join(mine[:3])}: method files (METHOD-PATHS), changed in a commit `[T] <piece>: …` of their own"]
    return []


def method_paths(top):
    with open(os.path.join(top, "METHOD-PATHS"), encoding="utf-8") as f:
        return [ln.strip() for ln in f if ln.strip() and not ln.startswith("#")]


def identity(top):
    """(name, email) of KNOWLEDGE.md, None in the method repository."""
    try:
        with open(os.path.join(top, "KNOWLEDGE.md"), encoding="utf-8") as f:
            m = IDENTITY.search(f.read())
    except OSError:
        return None
    return (m[1], m[2]) if m else None


def commit_problems(sha, who, cwd=None):
    """What is wrong with the author, committer and signature of a commit."""
    an, ae, cn, ce, sig = git("log", "-1", "--format=%an%x00%ae%x00%cn%x00%ce%x00%G?", sha, cwd=cwd).split("\0")
    out = [f"{role} {n} <{e}>, not {who[0]} <{who[1]}>" for role, n, e in (("author", an, ae), ("committer", cn, ce)) if who and (n, e) != who]
    return out + ([] if sig == "N" else ["signed: commit with --no-gpg-sign"])


def refuse(what, found):
    sys.exit(f"{what}:\n" + "\n".join(f"- {x}" for x in found)) if found else None


def commit_msg(args):
    top = git("rev-parse", "--show-toplevel")
    if git("rev-parse", "-q", "--verify", "MERGE_HEAD", ok=True):
        return
    with open(args.file, encoding="utf-8") as f:
        text = f.read()
    found = message_problems(text)
    if os.path.exists(os.path.join(top, "KNOWLEDGE.md")):
        sys.path.insert(0, HERE)
        from flaky_scan import method_path_covers
        files = [f for f in git("diff", "--cached", "--name-only").split("\n") if f]
        found += scope_problems(text.split("\n")[0], files, method_paths(top), method_path_covers)
    refuse("Commit refused, its message or files break a rule (flaky-scan/commits.py)", found)


def pre_rebase(args):
    branch = args.branch or git("symbolic-ref", "-q", "--short", "HEAD", ok=True)
    if branch == "main" or git("rev-list", "--merges", f"{args.upstream}..{args.branch or 'HEAD'}", ok=True):
        sys.exit(f"Rebase refused: {branch or 'this branch'} holds, or may hold, the merges that took the method. "
                 "Run `git pull --no-rebase origin main`.")


def pre_push(args):
    who, found = identity(git("rev-parse", "--show-toplevel")), []
    for line in sys.stdin:
        _, local, ref, remote = line.split()
        if ref != "refs/heads/main":
            continue
        if ZERO.match(local):
            found.append("this deletes main")
            continue
        if not ZERO.match(remote) and subprocess.run(["git", "merge-base", "--is-ancestor", remote, local], capture_output=True).returncode:
            found.append("not a fast-forward of main: git pull --no-rebase origin main, then push again")
            continue
        news = git("rev-list", local, *([f"^{remote}"] if not ZERO.match(remote) else ["-1"]), "--not", "--remotes").split()
        found += [f"{sha[:10]}: {x}" for sha in news for x in commit_problems(sha, who)]
    refuse("Push refused (flaky-scan/commits.py)", found)


def fix_branch(args):
    who, found = identity(os.path.dirname(HERE)), []
    shas = git("rev-list", "--reverse", f"{args.base}..{args.branch}", cwd=args.fork).split()
    if not shas:
        sys.exit(f"no commit in {args.base}..{args.branch}")
    want = None if args.no_trailer else args.trailer or "Co-Authored-By: Claude"
    for sha in shas:
        text = git("log", "-1", "--format=%B", sha, cwd=args.fork)
        bad = commit_problems(sha, who, args.fork) + message_problems(text, fix_branch=True)
        if want and want not in text:
            bad.append(f"no `{want}` line")
        if args.no_trailer and re.search(r"claude|generated with", text, re.I):
            bad.append("names an AI tool, which this upstream forbids")
        found += [f"{sha[:10]}: {x}" for x in bad]
    refuse(f"{args.branch}: {len(found)} to correct", found)
    print(f"{args.branch}: {len(shas)} commits, all as they should be")


def install(args):
    top = git("rev-parse", "--show-toplevel", cwd=HERE)
    who, did = identity(top), []

    def put(key, value):
        if git("config", "--local", key, cwd=top, ok=True) != value:
            git("config", "--local", key, value, cwd=top)
            did.append(f"{key} = {value}")
    old = git("config", "core.hooksPath", cwd=top, ok=True)
    if old not in ("", ".githooks"):
        print(f"commits: core.hooksPath is {old}, left as it is: the hooks of .githooks do not run", file=sys.stderr)
    else:
        put("core.hooksPath", ".githooks")
    if who:
        put("user.name", who[0])
        put("user.email", who[1])
        put("commit.gpgsign", "false")
        if not git("remote", "get-url", "method", cwd=top, ok=True):
            git("remote", "add", "method", METHOD, cwd=top)
            did.append(f"remote method = {METHOD}")
        if git("remote", "get-url", "--push", "method", cwd=top) != "DISABLED":
            git("remote", "set-url", "--push", "method", "DISABLED", cwd=top)
            did.append("remote method: push disabled")
    if not args.quiet:
        print("\n".join(did) or "nothing to change")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, fn, names in (("commit-msg", commit_msg, ["file"]), ("pre-rebase", pre_rebase, ["upstream"]), ("pre-push", pre_push, ["remote", "url"]),
                            ("fix-branch", fix_branch, ["fork", "branch", "base"]), ("install", install, [])):
        s = sub.add_parser(name)
        s.set_defaults(fn=fn)
        for n in names:
            s.add_argument(n)
        if name == "pre-rebase":
            s.add_argument("branch", nargs="?")
        if name == "install":
            s.add_argument("--quiet", action="store_true")
        if name == "fix-branch":
            g = s.add_mutually_exclusive_group()
            g.add_argument("--trailer")
            g.add_argument("--no-trailer", action="store_true")
    args = ap.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
