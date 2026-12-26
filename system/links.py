#!/usr/bin/env python3
"""Broken-link checker for the Aglow vault: finds [[wikilinks]] that point nowhere.

Obsidian [[wikilinks]] break when notes are renamed. This walks the vault, collects
every note name and relative path, and reports links whose target matches nothing.

    aglow links
    links.py
"""

import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

# group 1 is the target; "#heading" and "|alias" parts are optional and ignored
LINK = re.compile(r"\[\[([^\]|#]+)(?:#[^\]|]*)?(?:\|[^\]]*)?\]\]")
SKIP_FOLDERS = {"06_Private"}  # private notes are never opened
FENCE = re.compile(r"^\s*```")
INLINE_CODE = re.compile(r"`[^`]*`")


def _walk(vault):
    """Yield (relative_posix_path, Path) for every file, skipping dot-folders and 06_Private."""
    for dirpath, dirnames, filenames in os.walk(vault):
        dirnames[:] = [d for d in dirnames if not d.startswith(".") and d not in SKIP_FOLDERS]
        for name in filenames:
            path = Path(dirpath) / name
            yield path.relative_to(vault).as_posix(), path


def note_names(vault):
    """Every valid link target: .md names and relative paths (without .md), plus full file names."""
    names = set()
    for rel, path in _walk(vault):
        if path.suffix.lower() == ".md":
            names.add(path.stem)
            names.add(rel[:-3])  # vault-relative path without .md
        else:
            names.add(path.name)  # e.g. diagram.png
    return names


def broken_links(vault):
    """List of (relative_file, line_number, target) for every [[link]] that resolves to nothing."""
    names = note_names(vault)
    broken = []
    for rel, path in _walk(vault):
        if path.suffix.lower() != ".md":
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        in_fence = False
        for lineno, line in enumerate(text.splitlines(), start=1):
            if FENCE.match(line):
                in_fence = not in_fence
                continue
            if in_fence:
                continue
            for m in LINK.finditer(INLINE_CODE.sub("", line)):
                target = m.group(1).strip()
                if target not in names:
                    broken.append((rel, lineno, target))
    return broken


def main():
    import aglow
    vault = aglow.load_config()["paths"]["vault"]
    broken = broken_links(vault)
    for rel, lineno, target in broken:
        print(f"{rel}:{lineno} → [[{target}]]")
    if broken:
        notes = len({rel for rel, _, _ in broken})
        print(f"{len(broken)} broken links in {notes} notes")
    else:
        print("no broken links")
    return 0


if __name__ == "__main__":
    sys.exit(main())