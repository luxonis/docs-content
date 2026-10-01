#!/usr/bin/env python3
"""Rewrite Python keywords used as identifiers in generated pybind11 stubs.

pybind11 binds C++ names verbatim, so `py::arg("from")` or
`.def_readonly("in", ...)` produce stubs that are not valid Python:

    def project3DPointFrom(self, from: ImgTransformation, ...) -> Point2f: ...
    def in(self) -> depthai.Node.Input: ...

pydoctor parses each module with `ast`, so one such name makes it drop the
whole module. depthai 3.6.0 introduced `py::arg("from")` on ImgTransformation
and every top-level class -- Device, Pipeline, RemoteConnection -- silently
vanished from the API reference.

Appending an underscore is what PEP 8 prescribes for names that collide with a
keyword, and it is what the bindings themselves should use.

Only files that already fail to parse are rewritten, and a rewrite is kept only
when it makes the file parse, so valid stubs are never modified.
"""

import ast
import keyword
import re
import sys
from pathlib import Path

# Keywords that can legitimately appear before a colon in a statement (`else:`,
# `try:`, `lambda: ...`) or as a literal default, and that no C++ member is
# plausibly named. Rewriting those would corrupt otherwise fine code.
NOT_IDENTIFIERS = {"else", "try", "finally", "lambda", "None", "True", "False"}
KEYWORDS = sorted(
    (kw for kw in keyword.kwlist if kw not in NOT_IDENTIFIERS),
    key=len,
    reverse=True,
)
ANY_KEYWORD = "|".join(re.escape(kw) for kw in KEYWORDS)

PATTERNS = (
    # `def from(...)`, `class in(...)`, `class is:`
    re.compile(rf"(?P<lead>\b(?:def|class)\s+)(?P<name>{ANY_KEYWORD})(?=\s*[(:])"),
    # parameter names: `(from: X`, `, in = 1`, `, is)`
    re.compile(rf"(?P<lead>[(,]\s*\*{{0,2}})(?P<name>{ANY_KEYWORD})(?=\s*[:=,)])"),
    # attribute annotations, e.g. an enum value bound as `.value("in", ...)`
    re.compile(rf"(?m)^(?P<lead>[ \t]*)(?P<name>{ANY_KEYWORD})(?=\s*:\s*\S)"),
)


def rewrite(source: str) -> tuple[str, list[str]]:
    renamed: list[str] = []

    def replace(match: re.Match) -> str:
        name = match.group("name")
        renamed.append(name)
        return f"{match.group('lead')}{name}_"

    for pattern in PATTERNS:
        source = pattern.sub(replace, source)
    return source, renamed


def sanitize(path: Path) -> tuple[str, list[str]]:
    original = path.read_text(encoding="utf-8")
    try:
        ast.parse(original)
        return "clean", []
    except SyntaxError:
        pass

    updated, renamed = rewrite(original)
    if not renamed:
        return "unfixable", []
    try:
        ast.parse(updated)
    except SyntaxError:
        return "unfixable", renamed

    path.write_text(updated, encoding="utf-8")
    return "fixed", renamed


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: sanitize_stubs.py <stubs-directory>", file=sys.stderr)
        return 2

    root = Path(argv[1])
    if not root.is_dir():
        print(f"not a directory: {root}", file=sys.stderr)
        return 2

    unfixable = []
    for stub in sorted(root.rglob("*.py")):
        status, renamed = sanitize(stub)
        if status == "clean":
            continue
        relative = stub.relative_to(root)
        if status == "fixed":
            print(f"sanitized {relative}: renamed {', '.join(sorted(set(renamed)))}")
        else:
            print(f"cannot sanitize {relative}", file=sys.stderr)
            unfixable.append(relative)

    if unfixable:
        print(
            f"{len(unfixable)} stub(s) are not valid Python and could not be "
            "repaired; pydoctor would silently drop them",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
