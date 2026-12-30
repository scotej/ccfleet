#!/usr/bin/env python3
"""Build what a release publishes: tests/release.py vX.Y.Z FOLDER

Refuses a tag that does not match the code or has no CHANGELOG entry, because
every installed copy adopts a release within a day.
"""
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main(tag, folder):
    tool = (ROOT / "ccfleet").read_bytes()
    version = re.search(rb'^__version__ = "([0-9.]+)"$', tool, re.M).group(1).decode()
    if tag != "v" + version:
        sys.exit("the tag is %s but ccfleet says %s" % (tag, version))
    changes = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    entry = re.search(r"^## \[%s\].*?\n(.*?)(?=^## |^\[|\Z)" % re.escape(version), changes, re.M | re.S)
    if not entry or not entry.group(1).strip():
        sys.exit("CHANGELOG.md has no entry for %s" % version)
    out = Path(folder)
    out.mkdir(parents=True, exist_ok=True)
    (out / "ccfleet").write_bytes(tool)
    (out / "install.sh").write_bytes((ROOT / "install.sh").read_bytes())
    (out / "release.json").write_text(json.dumps(
        {"version": version, "sha256": hashlib.sha256(tool).hexdigest()}, indent=2) + "\n")
    (ROOT / "notes.md").write_text(
        entry.group(1).strip() + "\n\nInstall or update:\n\n```sh\ncurl -fsSL "
        "https://raw.githubusercontent.com/scotej/ccfleet/main/install.sh | sh\n```\n", encoding="utf-8")
    print("built %s" % version)


if __name__ == "__main__":
    main(*sys.argv[1:])
