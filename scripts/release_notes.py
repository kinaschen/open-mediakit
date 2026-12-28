"""Require a version-matched tag and dated changelog entry before publishing."""

import re
import sys
import tomllib
from datetime import date
from pathlib import Path


def release_notes(tag, version, changelog):
    if tag != f"v{version}" or not re.fullmatch(r"v\d+\.\d+\.\d+", tag):
        raise ValueError("Tag must match the stable project version")
    section = changelog.split("\n## ", 2)[1:2]
    if not section:
        raise ValueError("Missing changelog entry")
    heading, _, notes = section[0].partition("\n")
    prefix = f"{version} — "
    if not heading.startswith(prefix) or not notes.strip():
        raise ValueError("First changelog entry must describe this version")
    date.fromisoformat(heading.removeprefix(prefix))
    return notes.strip()


if __name__ == "__main__":
    project = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))["project"]
    print(release_notes(sys.argv[1], project["version"], Path("docs/CHANGELOG.md").read_text("utf-8")))
