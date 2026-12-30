#!/usr/bin/env python3
"""Check what tests of the code cannot: file names, links and the release entry."""
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def anchors(path):
    text = re.sub(r"^```.*?^```", "", path.read_text(encoding="utf-8"), flags=re.M | re.S)
    return {re.sub(r"[^\w\- ]", "", re.sub(r"[`*]", "", title)).strip().lower().replace(" ", "-")
            for title in re.findall(r"^#+ (.+)$", text, re.M)}


def main():
    problems = []
    names = subprocess.run(["git", "ls-files", "-z"], cwd=str(ROOT), check=True, stdout=subprocess.PIPE).stdout.decode().split("\0")[:-1]
    for name in names:
        if not re.fullmatch(r"[A-Za-z0-9._/-]+", name):
            problems.append("a file name Windows cannot check out: %r" % name)
        if not name.endswith(".md"):
            continue
        page = ROOT / name
        text = re.sub(r"^```.*?^```", "", page.read_text(encoding="utf-8"), flags=re.M | re.S)
        for link in re.findall(r"\]\(([^)\s]+)\)", text) + re.findall(r'(?:src|srcset)="([^"]+)"', text):
            target, _, anchor = link.partition("#")
            if re.match(r"[a-z]+:", target):
                continue
            file = (page.parent / target).resolve() if target else page
            if not file.exists():
                problems.append("%s links to %s, which does not exist" % (name, link))
            elif anchor and file.suffix == ".md" and anchor not in anchors(file):
                problems.append("%s links to %s, but there is no such heading" % (name, link))
    version = re.search(r'^__version__ = "([0-9.]+)"$', (ROOT / "ccfleet").read_text(encoding="utf-8"), re.M).group(1)
    if "## [%s]" % version not in (ROOT / "CHANGELOG.md").read_text(encoding="utf-8"):
        problems.append("CHANGELOG.md has no entry for %s" % version)
    print("\n".join(problems) or "%d files are fine" % len(names))
    sys.exit(bool(problems))


if __name__ == "__main__":
    main()
