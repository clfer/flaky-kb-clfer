#!/usr/bin/env python3
"""Count the English words of a review page (REVIEW-ARTIFACT.md, "Length").

    python3 board/page_words.py <page.html>

Left out: code (`pre`), drawings (`svg`), the language and theme controls, and the French text (class `fr` or `lang="fr"`).
Tables count.
"""
import sys
from html.parser import HTMLParser

VOID = set("area base br col embed hr img input link meta source track wbr".split())
SKIPPED = {"pre", "svg", "script", "style", "title"}


class Words(HTMLParser):
    def __init__(self):
        super().__init__()
        self.open, self.count = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in VOID:
            return
        attrs = dict(attrs)
        french = tag != "html" and (attrs.get("lang") or "").startswith("fr")
        classes = set((attrs.get("class") or "").split())
        self.open.append((tag, tag in SKIPPED or french or bool(classes & {"fr", "controls"})))

    def handle_startendtag(self, tag, attrs):
        pass

    def handle_endtag(self, tag):
        for i in range(len(self.open) - 1, -1, -1):
            if self.open[i][0] == tag:
                del self.open[i:]
                return

    def handle_data(self, data):
        if not any(skipped for _, skipped in self.open):
            self.count += len(data.split())


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    words = Words()
    with open(sys.argv[1], encoding="utf-8") as page:
        words.feed(page.read())
    print(words.count)
