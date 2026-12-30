#!/usr/bin/env python3
"""Lints the files agents read: the references between them, the keys of KNOWLEDGE.md, their size.

    python3 flaky-scan/check_text.py            the faults, one per line; exit code 1 when there are any
    python3 flaky-scan/check_text.py --sizes    what each role reads, in tokens (about 4 characters each)

- a file (checked in an analysis only), a heading, a command or an option of flaky_scan.py that a document cites exists;
- in an analysis, KNOWLEDGE.md holds every key the method cites (`KNOWLEDGE.md` key **Name**, "This analysis", key **Name**);
- in an analysis, .github/workflows/{pages,scan}.yml do what flaky-scan/workflows/ says, names and comments apart;
- what a role reads stays within BUDGET: text that grows past it is replaced by code, or cut, or the budget is raised on purpose.
"""
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TOP = os.path.dirname(HERE)
SKILL = ".claude/skills/{}/SKILL.md"
# What a session of each role has in its context before it works, in tokens. Set a little above the size on 2026-12-30.
ROLES = {
    "every session": ["CLAUDE.md"],
    "fixer": ["CLAUDE.md", "PROTOCOL.md", "FIXER.md", "LOCAL.md", "KNOWLEDGE.md", "PATTERNS.md", "REVIEW-ARTIFACT.md"],
    "reviewer": ["CLAUDE.md", ".claude/agents/flaky-reviewer.md", "FIXER.md", "LOCAL.md", "KNOWLEDGE.md", "PATTERNS.md"],
    "page reviewer": ["CLAUDE.md", ".claude/agents/flaky-page-reviewer.md", "REVIEW-ARTIFACT.md"],
    "morning run": ["CLAUDE.md", SKILL.format("flaky-kb-board-refresh"), "PROTOCOL.md"],
    "picks": ["CLAUDE.md", SKILL.format("flaky-next")],
    "triage": ["CLAUDE.md", SKILL.format("flaky-scan"), "PROTOCOL.md", "PATTERNS.md"],
}
BUDGET = {"every session": 1000, "fixer": 23100, "reviewer": 18500, "page reviewer": 4300,
          "morning run": 9700, "picks": 3200, "triage": 12800}
OPTIONAL = {"token use", "trials"}  # keys only some analyses have (PROTOCOL.md's introduction says which)
FILE = r"`((?:\.claude/|board/|discovery/|flaky-scan/|repro/|phpunit/)?[\w./-]*[\w-]+\.(?:md|py|html|yml|json))`"
CITED = re.compile(FILE + r"(?:,? \(?(?:section )?\"([^\"\n]+)\")?")
SECTION = re.compile(r"`([\w./-]+\.md)`,? \(?sections? (\d+[a-z]?(?:\.\d+)?)")
KEY = re.compile(r"KNOWLEDGE\.md`(?:,? \"This analysis\")?,? \(?keys? \*\*([^*]+)\*\*((?:(?:, | and |, and )\*\*[^*]+\*\*)*)")


def tracked(top):
    out = subprocess.run(["git", "-C", top, "ls-files", "-z", "--cached", "--others", "--exclude-standard"], capture_output=True, text=True)
    return {f for f in out.stdout.split("\0") if f and os.path.exists(os.path.join(top, f))}


def read(top, path):
    with open(os.path.join(top, path), encoding="utf-8") as f:
        return f.read()


def covered(top, files):
    paths = [ln.strip() for ln in read(top, "METHOD-PATHS").splitlines() if ln.strip() and not ln.startswith("#")]
    return {f for f in files if any(f == p or p.endswith("/") and f.startswith(p) for p in paths)}


def names(text):
    """What `"…"` after a file's name may cite: its headings, and the bold words that open a paragraph, a list item or a row."""
    text = re.sub(r"```.*?```", "", text, flags=re.S)
    heads = re.findall(r"^#{1,6} +(?:\d+[a-z]?(?:\.\d+)?\.? +)?(.+?)\s*$", text, re.M)
    return heads + re.findall(r"^\W*(?:\d+[a-z]?\.\s*)?\*\*([^*]+)\*\*", text, re.M)


def plain(x):
    return re.sub(r"[`*.:,]|\(.*", "", x).strip().lower()


def cited(top, files, method):
    out = []
    by_name = {}
    for f in files:
        by_name.setdefault(os.path.basename(f), []).append(f)
    texts = {f: read(top, f) for f in files if f.endswith(".md")}
    for f in sorted(method):
        if not f.endswith(".md"):
            continue
        for m in CITED.finditer(texts[f]):
            path, head = m[1], m[2]
            at = [x for x in dict.fromkeys((path, os.path.normpath(os.path.join(os.path.dirname(f), path)), f"flaky-scan/{path}", f"board/{path}")) if x in files][:1]
            at = at or ([] if "/" in path else by_name.get(path, []))
            if not at:  # the method repository has none of an analysis's files
                if "KNOWLEDGE.md" in files and "/" in path and not re.search(r"^(out|cache|flaky-scan/\w+/out|artifact-type|src|shared|files)/|/out/|/cache/", path) and path.split("/")[0] in (
                        ".claude", "board", "discovery", "repro") or path.isupper():
                    out.append(f"{f}: cites `{path}`, which does not exist")
                continue
            if head and at[0].endswith(".md") and len(at) == 1 and at[0] in method:
                have = [plain(x) for x in names(texts[at[0]])]
                if not any(h.startswith(plain(head)) or plain(head) in h for h in have):
                    out.append(f"{f}: cites `{at[0]}`, \"{head}\", which it does not hold")
        for path, n in SECTION.findall(texts[f]):
            at = path if path in texts else None
            if at in method and not re.search(rf"^#+ {re.escape(n)}[. ]", texts[at], re.M):
                out.append(f"{f}: cites `{path}` section {n}, which it does not hold")
    return out


def keys(top, method):
    have = read(top, "KNOWLEDGE.md")
    have = {plain(x) for x in re.findall(r"^(?:\| |- |### )\**([^*|\n]+?)\**(?: \||[:.(]| \(|$)", have, re.M)} | {
        plain(x) for x in re.findall(r"\*\*([^*]+)\*\*", have)}
    out = []
    for f in sorted(method):
        if f.endswith(".md"):
            for m in KEY.finditer(re.sub(r"\s*\n\s*", " ", read(top, f))):
                for k in [m[1], *re.findall(r"\*\*([^*]+)\*\*", m[2])]:
                    if plain(k) not in have | OPTIONAL:
                        out.append(f"{f}: needs the key **{k}**, which KNOWLEDGE.md does not hold")
    return sorted(set(out))


def commands(top, method):
    """Subcommands and options of flaky_scan.py that a document cites in code and that the script does not define."""
    src = read(top, "flaky-scan/flaky_scan.py")
    known = set(re.findall(r'add_parser\(\s*"([\w-]+)"', src))
    options = set(re.findall(r'"(--[\w-]+)"', src)) | {"--help"}
    out = []
    for f in sorted(method):
        if not f.endswith(".md"):
            continue
        for m in re.finditer(r"python3 (?:flaky-scan/)?flaky_scan\.py((?: +(?:'[^']*'|<[^>\n]*>|[^\s`']+))*)", read(top, f)):
            words = re.sub(r"'[^']*'|<[^>]*>", "''", m[1].split(" #")[0].split(" 2>")[0]).split()
            rest = [w for n, w in enumerate(words) if w not in ("--dir", "--quiet") and (n == 0 or words[n - 1] != "--dir")]
            cmd = rest[0].strip("[].,;:)") if rest else ""
            bad = [cmd] if re.fullmatch(r"[a-z][a-z-]+", cmd) and cmd not in known else []
            bad += [w for w in (re.match(r"\[?(--[\w-]+)", x) for x in rest) if w and w[1] not in options]
            out += [f"{f}: `flaky_scan.py {cmd}`: no such {'option ' + b[1] if hasattr(b, 'group') else 'command'}" for b in bad]
    return sorted(set(out))


def workflow(text):
    """A workflow without its comments nor the four lines that name the committer."""
    return [ln.rstrip() for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith("#") and not re.match(r"\s*GIT_(AUTHOR|COMMITTER)_", ln)]


def workflows(top, files):
    return [f".github/workflows/{n}.yml does not do what flaky-scan/workflows/{n}.yml says: copy it, with your committer's lines"
            for n in ("pages", "scan") if f".github/workflows/{n}.yml" in files
            and workflow(read(top, f".github/workflows/{n}.yml")) != workflow(read(top, f"flaky-scan/workflows/{n}.yml"))]


def sizes(top):
    return {role: sum(len(read(top, f)) for f in fs if os.path.exists(os.path.join(top, f))) // 4 for role, fs in ROLES.items()}


def problems(top=TOP):
    files = tracked(top)
    method = covered(top, files)
    out = cited(top, files, method) + commands(top, method)
    if "KNOWLEDGE.md" in files:
        out += keys(top, method) + workflows(top, files)
    return out + [f"what a {role} reads is {n} tokens, over its budget of {BUDGET[role]} (flaky-scan/check_text.py)"
                  for role, n in sizes(top).items() if n > BUDGET.get(role, n)]


if __name__ == "__main__":
    if "--sizes" in sys.argv:
        for role, n in sizes(TOP).items():
            print(f"{n:6d}  budget {BUDGET.get(role, 0):6d}  {role}")
    else:
        found = problems()
        print("\n".join(found) or "ok")
        sys.exit(bool(found))
