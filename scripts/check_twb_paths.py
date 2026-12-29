"""Fail when a Tableau workbook (.twb) holds a path of the computer it was built on.

Tableau stores the folder of every CSV file in the workbook XML. That folder
holds the Windows user name, so the workbook is checked before it is committed.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

_LOCAL_PATH_RE = re.compile(
    r"""
    (?<![A-Za-z])[A-Za-z]:[\\/]             # drive letter; the lookbehind lets https:// pass
    | [\\/]Users[\\/]                       # a user folder without its drive
    | \bdirectory\s*=\s*["'](?:/|\\\\)      # an absolute POSIX or network folder
    """,
    re.VERBOSE,
)
_SNIPPET_LENGTH = 160


def find_local_paths(xml_text: str) -> list[str]:
    """Return one 'line N: text' entry per line that holds a local path."""
    problems = []
    for number, line in enumerate(xml_text.splitlines(), start=1):
        match = _LOCAL_PATH_RE.search(line)
        if match:
            start = max(0, match.start() - _SNIPPET_LENGTH // 4)
            problems.append(f"line {number}: {line[start:start + _SNIPPET_LENGTH].strip()}")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("workbook", type=Path)
    path = parser.parse_args(argv).workbook
    try:
        problems = find_local_paths(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError) as error:
        print(f"error: cannot read {path}: {error}", file=sys.stderr)
        return 1
    if problems:
        print(f"error: {path} holds {len(problems)} local paths:", file=sys.stderr)
        print("\n".join(f"  {problem}" for problem in problems), file=sys.stderr)
        return 1
    print(f"OK: no local path in {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
