#!/usr/bin/env python3
"""Build and check a review page (REVIEW-ARTIFACT.md), so that nobody copies its fixed parts nor counts by eye.

    python3 board/page_check.py build DRAFT --repo OWNER/REPO [--private] > PAGE
        replaces, in the draft, <!--icon--> by the analysis's drawing linked to OWNER/REPO (--private: no link) and
        <!--controls--> by the language and theme controls (board/page_controls.html)
    python3 board/page_check.py check PAGE    what is wrong, one line each; exit code 1 when there is an `error`

A `warning` is for a person to weigh: the words over the limit, which a complex case may pass.
"""
import argparse
import os
import re
import sys
from html.parser import HTMLParser

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from page_words import Words  # noqa: E402

LIMIT = 800  # English words
LOCAL = re.compile(r"/home/[\w.-]+/|/Users/[\w.-]+/|/tmp/[\w.-]+")


def read(*path):
    with open(os.path.join(HERE, *path), encoding="utf-8") as f:
        return f.read()


def drawing():
    return re.search(r"<g\b.*</g>", read("pages", "icon.svg"), re.S)[0]


def icon(repo, private=False):
    link = "" if private else f' href="https://github.com/{repo}/" title="{repo}"'
    return (f'<a{link} aria-label="{repo}" style="display:inline-block;margin:0 8px 0 0;vertical-align:middle;color:var(--ctl)">'
            '<svg viewBox="0 0 32 32" aria-hidden="true" style="display:block;margin:0!important;width:28px;height:28px">'
            f"{drawing()}</svg></a>")


def build(draft, repo, private=False):
    for mark in ("<!--icon-->", "<!--controls-->"):
        if draft.count(mark) != 1:
            sys.exit(f"page_check: the draft holds {mark} {draft.count(mark)} times, once is needed")
    return draft.replace("<!--icon-->", icon(repo, private)).replace("<!--controls-->", read("page_controls.html").strip())


class Shape(HTMLParser):
    """How many passages each language has, the external resources, the tables of contents."""
    def __init__(self):
        super().__init__()
        self.en, self.fr, self.external = 0, 0, []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        classes = (a.get("class") or "").split()
        self.en += "en" in classes
        self.fr += "fr" in classes
        src = a.get("src") or (a.get("href") if tag == "link" else "") or ""
        if re.match(r"(https?:)?//", src):
            self.external.append(src)


def problems(page):
    out, shape, words = [], Shape(), Words()
    shape.feed(page)
    words.feed(page)
    if read("page_controls.html").strip() not in page:
        out.append("error: the controls block is absent or changed: `build` puts it in")
    if drawing() not in page:
        out.append("error: the drawing of the header is absent or changed: `build` puts it in")
    css = re.sub(r"\s+", "", page.replace(read("page_controls.html").strip(), ""))
    for want, what in (("--ctl:", "header{--ctl:…;--ctl-on:…}"), ("--ctl-on:", "--ctl-on"), ("light-dark(", "colours with light-dark()"),
                       ("html[lang=en].fr", "html[lang=en] .fr,html[lang=fr] .en{display:none}")):
        if want not in css:
            out.append(f"error: the page's style lacks {what}")
    if not shape.fr or shape.en != shape.fr:
        out.append(f"error: {shape.en} passages in English, {shape.fr} in French")
    out += [f"error: loads {x}: the page is self-contained" for x in shape.external]
    m = LOCAL.search(page)
    if m:
        out.append(f"error: a local path, {m[0]}")
    sys.path.insert(0, os.path.join(HERE, "..", "flaky-scan"))
    from flaky_scan import PRIVATE_TEXT
    m = PRIVATE_TEXT.search(page)
    if m:
        out.append(f"error: private text, {m[0]}")
    if words.count > LIMIT:
        out.append(f"warning: {words.count} words, limit {LIMIT}: take out a whole fact, or say why in the reply")
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    b, c = sub.add_parser("build"), sub.add_parser("check")
    b.add_argument("page")
    b.add_argument("--repo", required=True)
    b.add_argument("--private", action="store_true")
    c.add_argument("page")
    args = ap.parse_args()
    with open(args.page, encoding="utf-8") as f:
        page = f.read()
    if args.cmd == "build":
        sys.stdout.write(build(page, args.repo, args.private))
        return
    found = problems(page)
    print("\n".join(found) or "ok")
    sys.exit(any(x.startswith("error") for x in found))


if __name__ == "__main__":
    main()
