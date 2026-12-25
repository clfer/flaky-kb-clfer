#!/usr/bin/env python3
"""Which worktrees of finished fixes can go (used by the flaky-kb-board-refresh skill, "Cleanup").

usage: worktrees.py [--forks DIR] [--apply] [--remove PATH ...] < records.json
stdin: JSON array of every board record, {"id", "stage", "fix_branch"?, "fork_repo"?, "pr_url"?, "kb_worktree"?}.
stdout: one JSON line per worktree, the main checkouts left out:
  {"path", "kind": "kb"|"fix", "branch", "id"?, "stage"?, "keep": [reason, ...], "used_by": [process, ...], "removed"?}
  `kb`: a worktree of the analysis repository, `id` from the record's `kb_worktree`. `fix`: a worktree of a fork clone
  next to the analysis checkout (--forks: another directory), `id` from the record whose `fork_repo` and `fix_branch` it is.
  `keep` empty: nothing in it would be lost. `used_by`: processes that run in it (Linux), an idle session included.
--apply removes the `fix` worktrees of final records with no reason to keep them and no process in them.
--remove PATH removes these worktrees, of either kind, on the same two conditions, whatever their record.
Never --force, never a branch. Reasons to keep: the worktree is locked, holds modified or untracked files, a commit that is
neither on origin nor in its pull request, scan logs (flaky-scan/*/cache/), or ignored files that look hand-made (HANDMADE); the other
ignored files (dependencies, caches, test output) go with it.
Standard library only; needs `git`.
"""
import argparse
import fnmatch
import glob
import json
import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

FINAL = {"merged", "already-fixed", "rejected", "dropped"}
# Ignored files are mostly dependencies, caches and test output, which a command makes again. These look hand-made.
HANDMADE = (".env*", "*.env", "*.local", "*.local.*", "*.md", "*.txt", "*.patch", "*.diff", "*.sql", "*.sqlite*", "*.key", "*.pem")
SETTINGS = ".claude/settings.local.json"  # the app copies it from the main checkout


def git(cwd, *a):
    r = subprocess.run(["git", "-C", cwd, *a], capture_output=True, text=True)
    return r.returncode, r.stdout


def worktrees(repo):
    """[{path, branch, locked}] of a repository, its main checkout left out."""
    out = []
    for block in git(repo, "worktree", "list", "--porcelain")[1].strip().split("\n\n"):
        w = dict((ln.split(" ", 1) + [""])[:2] for ln in block.splitlines())
        out.append({"path": w.get("worktree", ""), "branch": w.get("branch", "").removeprefix("refs/heads/"), "locked": "locked" in w,
                    "gone": "prunable" in w})
    return [w for w in out[1:] if not w["gone"]]


def published(path, branch, pr_url):
    """Whether HEAD is on a branch of origin, or is what its pull request holds. Reads origin, writes no ref."""
    head = git(path, "rev-parse", "HEAD")[1].strip()
    if git(path, "branch", "-r", "--contains", head, "--format=%(refname)")[1].strip():
        return True
    refs = [("origin", f"refs/heads/{b}") for b in {branch, "main"} if b]
    m = re.fullmatch(r"https://github\.com/([^/]+/[^/]+)/pull/(\d+)/?", pr_url or "")
    if m:
        refs.append((f"https://github.com/{m[1]}", f"refs/pull/{m[2]}/head"))
    for remote, ref in refs:
        sha = git(path, "ls-remote", remote, ref)[1].split("\t")[0]
        if sha and (sha == head or git(path, "merge-base", "--is-ancestor", head, sha)[0] == 0):
            return True
    return False


def reasons(path, branch, locked, pr_url="", top=""):
    keep = ["locked"] if locked else []
    code, status = git(path, "status", "--porcelain", "--ignored", "--untracked-files=normal")
    if code:
        return keep + ["git status failed"]
    lines = status.splitlines()
    changed = [ln[3:] for ln in lines if not ln.startswith("!!")]
    if changed:
        keep.append(f"modified or untracked: {', '.join(changed[:3])}{', …' if len(changed) > 3 else ''}")
    ignored = [ln[3:].strip('"') for ln in lines if ln.startswith("!!")]
    if any(os.scandir(d) for d in glob.glob(os.path.join(glob.escape(path), "flaky-scan", "*", "cache"))):
        keep.append("scan logs in flaky-scan/*/cache/")
    made = [f for f in ignored if f != SETTINGS and any(fnmatch.fnmatch(os.path.basename(f.rstrip("/")), g) for g in HANDMADE)]
    if SETTINGS in ignored and text(os.path.join(path, SETTINGS)) != text(os.path.join(top, SETTINGS)):
        made.append(SETTINGS)
    if made:
        keep.append(f"ignored files: {', '.join(made[:3])}{', …' if len(made) > 3 else ''}")
    if not published(path, branch, pr_url):
        keep.append("a commit that is not on origin")
    return keep


def text(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return None


def used_by(path):
    out = []
    for cwd in glob.glob("/proc/[0-9]*/cwd"):
        try:
            at = os.readlink(cwd)
            if at == path or at.startswith(path + "/"):
                with open(os.path.join(os.path.dirname(cwd), "comm"), encoding="utf-8") as f:
                    out.append(f"{f.read().strip()} ({cwd.split('/')[2]})")
        except OSError:
            continue
    return sorted(out)


def main(records, analysis, forks, apply, remove):
    top = os.path.realpath(os.path.dirname(git(analysis, "rev-parse", "--path-format=absolute", "--git-common-dir")[1].strip()))
    forks = os.path.realpath(forks or os.path.dirname(top))
    by_branch = {(r["fork_repo"].split("/")[-1], r["fix_branch"]): r for r in records if r.get("fork_repo") and r.get("fix_branch")}
    by_path = {os.path.realpath(r["kb_worktree"]): r for r in records if r.get("kb_worktree")}
    remove = {os.path.realpath(x) for x in remove}
    rows = [("kb", top, w, by_path.get(os.path.realpath(w["path"]))) for w in worktrees(top)]
    for clone in sorted({f for f, _ in by_branch}):
        d = os.path.join(forks, clone)
        if os.path.isdir(os.path.join(d, ".git")):
            rows += [("fix", d, w, by_branch.get((clone, w["branch"]))) for w in worktrees(d)]
    with ThreadPoolExecutor(6) as pool:  # git status and ls-remote, one worktree each
        checks = list(pool.map(lambda x: reasons(x[2]["path"], x[2]["branch"], x[2]["locked"], (x[3] or {}).get("pr_url", ""), top), rows))
    for (kind, repo, w, rec), keep in zip(rows, checks):
        path = w["path"]
        row = {"path": path, "kind": kind, "branch": w["branch"]}
        if rec:
            row.update(id=rec["id"], stage=rec.get("stage"))
        row.update(keep=keep, used_by=used_by(os.path.realpath(path)))
        wanted = os.path.realpath(path) in remove or (apply and kind == "fix" and rec and rec.get("stage") in FINAL)
        if wanted and not keep and not row["used_by"]:
            row["removed"] = git(repo, "worktree", "remove", path)[0] == 0
        yield row


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--forks", help="directory of the fork clones (default: the one that holds the analysis checkout)")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--remove", nargs="+", default=[], metavar="PATH")
    a = ap.parse_args()
    for line in main(json.load(sys.stdin), os.path.dirname(os.path.abspath(__file__)), a.forks, a.apply, a.remove):
        print(json.dumps(line, ensure_ascii=False), flush=True)
