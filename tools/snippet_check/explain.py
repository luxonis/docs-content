"""Turn raw checker findings into problems a docs writer can act on.

A finding is one checker message on one line (pyright or compiler wording).
A problem is what is actually wrong ("`dai.RawStereoDepthConfig` doesn't
exist"), with every place in the docs where it occurs. The same removed API
used on ten lines is one problem with ten locations; the symbol check and
pyright reporting the same line are merged.

Each location is resolved to the published page and the section heading it
appears under. A snippet in a partial is shown on the pages that include it.
"""

from __future__ import annotations

import re
import urllib.parse
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from .common import REPO_ROOT, Finding

DOCS_URL = "https://docs.luxonis.com"

# Kinds, in the order they are listed in the summary.
MISSING = "API doesn't exist"
WRONG_CALL = "Wrong call or usage"
SYNTAX = "Syntax error"
OTHER = "Other"
KINDS = (MISSING, WRONG_CALL, SYNTAX, OTHER)

LANG_NAMES = {"python": "Python", "cpp": "C++"}


@dataclass
class Problem:
    kind: str
    title: str  # Markdown, one line
    hint: str = ""  # Markdown, what to do instead
    findings: list[Finding] = field(default_factory=list)

    @property
    def langs(self) -> list[str]:
        return sorted({f.lang for f in self.findings}, key=lambda lang: list(LANG_NAMES).index(lang))

    @property
    def lines(self) -> list[tuple[str, int]]:
        return sorted({(f.file, f.line) for f in self.findings})

    @property
    def files(self) -> list[str]:
        return sorted({f.file for f in self.findings})


# --- Classification -------------------------------------------------------------

_Q = r"[`'\"‘’]"  # quotes used by the checkers


def _strip_dai(path: str) -> str:
    return re.sub(r"^(dai(::|\.))?(node(::|\.))?", "", path)


def classify(f: Finding) -> tuple[str, str, str, str]:
    """Return (group key, kind, title, hint) for a finding."""
    msg, code = f.message, f.code_line
    if f.lang == "python":
        return _classify_python(f, msg, code)
    return _classify_cpp(msg, code)


def _call_name(code: str) -> str:
    calls = re.findall(r"([\w.]+)\s*\(", code)
    return calls[-1] if calls else ""


def _classify_python(f: Finding, msg: str, code: str) -> tuple[str, str, str, str]:
    if f.check == "syntax":
        char = re.search(r"character (U\+[0-9A-Fa-f]{4,6})", msg)
        if char:
            return (f"char:{char.group(1)}", SYNTAX, f"Invisible character {char.group(1)} in the code",
                    "Delete and retype the spaces on this line; the character can't be seen in an editor.")
        if "indent" in msg:
            return ("indent", SYNTAX, "Wrong indentation", "")
        return (f"syntax:{msg}", SYNTAX, f"Python syntax error: {msg.removeprefix('SyntaxError: ')}", "")

    m = re.match(rf"{_Q}([\w.]+){_Q} has no attribute {_Q}(\w+){_Q}", msg)
    if m:
        full = f"{m.group(1)}.{m.group(2)}"
        return (f"attr:{_strip_dai(full)}", MISSING, f"`{full}` doesn't exist", "")
    m = re.match(r'Cannot access attribute "(\w+)" for class "(?:type\[)?(\w+)\]?"', msg)
    if m:
        full = f"{m.group(2)}.{m.group(1)}"
        return (f"attr:{full}", MISSING, f"`{full}` doesn't exist", "")

    on_class = re.search(r"\b(dai\.node\.(\w+))\.(\w+)\s*\(", code)
    if on_class and re.search(r"Argument missing|No parameter named|Expected \d+ positional", msg):
        node, method = on_class.group(2), on_class.group(3)
        return (f"classcall:{node}.{method}", WRONG_CALL,
                f"`{on_class.group(1)}.{method}(...)` is called on the class, not on a node",
                f"Create the node first: `pipeline.create(dai.node.{node}).{method}(...)`.")
    m = re.match(r'Argument of type "type\[(\w+)\]"', msg)
    if m:
        return (f"enumtype:{m.group(1)}", WRONG_CALL, f"Passes the enum type `{m.group(1)}` instead of one of its values",
                f"Pick a value, e.g. `{m.group(1)}.<VALUE>`.")
    if re.search(r"Argument|parameter|positional|No overloads", msg):
        func = re.search(r'(?:in function|No overloads for) "(\w+)"', msg)
        name = func.group(1) if func else _call_name(code).split(".")[-1]
        return (f"call:{name}", WRONG_CALL, f"`{name}(...)` is called with arguments it doesn't accept", "")
    return (f"other:{msg}", OTHER, msg, "")


def _clean_cpp_type(t: str) -> str:
    t = re.sub(r"std::__shared_ptr_access<([^,>]+).*", r"\1", t)
    return t.removeprefix("class ").removeprefix("struct ")


def _classify_cpp(msg: str, code: str) -> tuple[str, str, str, str]:
    mean = re.search(r"did you mean '([^']+)'", msg)
    hint = f"The compiler suggests `{mean.group(1)}`." if mean else ""

    m = re.search(r"'class std::shared_ptr<([^>]+)>' has no member named '(\w+)'", msg)
    if m:
        cls, member = m.group(1), m.group(2)
        return (f"ptrdot:{_strip_dai(cls)}::{member}", WRONG_CALL,
                f"`.{member}` used on a `std::shared_ptr<{cls}>`",
                f"Use `->{member}` if `{member}` is a member of `{cls}`; otherwise it was removed or renamed.")
    m = re.search(r"(?:aka '|^')(?:class |struct )?([\w:]+)'\}? has no member named '(\w+)'", msg)
    if m:
        full = f"{m.group(1)}::{m.group(2)}"
        return (f"attr:{_strip_dai(full).replace('::', '.')}", MISSING, f"`{full}` doesn't exist", hint)
    m = re.search(r"'(\w+)' is not a member of '([\w:]+)'", msg)
    if m:
        full = f"{m.group(2)}::{m.group(1)}"
        return (f"attr:{_strip_dai(full).replace('::', '.')}", MISSING, f"`{full}` doesn't exist", hint)
    m = re.search(r"'([\w:]+)' has not been declared", msg)
    if m:
        return (f"attr:{_strip_dai(m.group(1)).replace('::', '.')}", MISSING, f"`{m.group(1)}` doesn't exist", hint)
    if re.search(r"expected primary-expression before '\.' token", msg) and re.search(r"\bdai(?:::\w+)*\.\w", code):
        return ("py-in-cpp", SYNTAX, "Python syntax in a C++ snippet (`dai.` instead of `dai::`)",
                "Rewrite the line in C++, e.g. `dai::ImgFrame::Type::BGR888i`.")
    m = re.search(r"request for member '(\w+)' in '(\w+)', which is of pointer type", msg)
    if m:
        return (f"ptr:{m.group(1)}", WRONG_CALL, f"`.{m.group(1)}` used on a pointer",
                f"Use `{m.group(2)}->{m.group(1)}(...)`.")
    m = re.search(r"no matching function for call to '([^(']+)\(", msg)
    if m:
        name = _clean_cpp_type(m.group(1))
        return (f"call:{name}", WRONG_CALL, f"`{name}(...)` is called with arguments it doesn't accept", hint)
    m = re.search(r"cannot convert '([^']+)' to '([^']+)'", msg)
    if m:
        a, b = m.group(1), m.group(2)
        return (f"convert:{a}->{b}", WRONG_CALL, f"Passes `{a}` where `{b}` is expected", "")
    if re.search(r"expected|before .* token", msg):
        return (f"syntax:{msg}", SYNTAX, f"C++ syntax error: {msg}", "")
    return (f"other:{msg}", OTHER, msg, hint)


def group(findings: list[Finding]) -> list[Problem]:
    """Group findings into problems, most widespread first.

    A missing API is one problem across Python and C++. A C++ `.member` on a
    `shared_ptr` joins it when the same member is reported missing elsewhere:
    the member is gone, the `.` is secondary. Other problems stay per language.
    """
    classified = [(f, *classify(f)) for f in findings]
    missing = {key for _, key, kind, _, _ in classified if kind == MISSING}
    problems: dict[str, Problem] = {}
    best: dict[str, int] = {}  # rank of the finding the title was taken from
    for f, key, kind, title, hint in classified:
        if key.startswith("ptrdot:"):
            cls, member = key.removeprefix("ptrdot:").rsplit("::", 1)
            joined = f"attr:{cls.split('::')[-1]}.{member}"
            if joined in missing:
                key, kind, title, hint = joined, MISSING, f"`{cls}::{member}` doesn't exist", ""
        if not key.startswith("attr:"):
            key = f"{f.lang}:{key}"
        # Title preference: the symbol check's full `dai.` path, then other Python, then C++.
        rank = 0 if f.check == "symbol" else 1 if f.lang == "python" else 2
        p = problems.setdefault(key, Problem(kind, title, hint))
        if rank < best.get(key, 3):
            best[key], p.title = rank, title
        p.hint = p.hint or f.hint or hint
        p.findings.append(f)
    return sorted(problems.values(), key=lambda p: (-len(p.lines), KINDS.index(p.kind), p.title))


# --- Locations --------------------------------------------------------------------

_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*(\{%.*%\})?\s*$")


@lru_cache(maxsize=None)
def _lines(path: str) -> tuple[str, ...]:
    try:
        return tuple((REPO_ROOT / path).read_text(encoding="utf-8").splitlines())
    except OSError:
        return ()


def _title(path: str) -> str:
    for line in _lines(path)[:15]:
        m = re.match(r'^title\s*=\s*"(.+)"', line)
        if m:
            return m.group(1)
    for line in _lines(path):
        m = _HEADING.match(line)
        if m and len(m.group(1)) == 1:
            return m.group(2)
    return Path(path).stem.replace("_", " ").title()


def _heading_before(path: str, line: int) -> str:
    """The nearest heading above `line`, outside code fences."""
    in_fence, last = False, ""
    for text in _lines(path)[: line - 1]:
        if re.match(r"^\s*(```|~~~)", text):
            in_fence = not in_fence
            continue
        m = None if in_fence else _HEADING.match(text)
        if m and len(m.group(1)) > 1:
            last = m.group(2)
    return last


def page_url(path: str, heading: str = "") -> str:
    rel = path.removeprefix("docs/").removesuffix(".mdoc")
    rel = rel.removesuffix("_index").rstrip("/")
    url = f"{DOCS_URL}/{rel}/" if rel else f"{DOCS_URL}/"
    # The site uses the heading text, URL-encoded, as the anchor.
    return url + ("#" + urllib.parse.quote(heading, safe="") if heading else "")


@lru_cache(maxsize=None)
def _includers(partial: str) -> tuple[tuple[str, int], ...]:
    """(docs page, line of the include) for every page that shows `partial`, also via other partials."""
    name = partial.removeprefix("partials/").removesuffix(".mdoc")
    pattern = re.compile(r'\{%\s*partial\s+file="' + re.escape(name) + r'(\.mdoc)?"')
    out: list[tuple[str, int]] = []
    for root in ("docs", "partials"):
        for p in sorted((REPO_ROOT / root).rglob("*.mdoc")):
            rel = p.relative_to(REPO_ROOT).as_posix()
            if rel == partial:
                continue
            for n, text in enumerate(_lines(rel), start=1):
                if pattern.search(text):
                    if root == "docs":
                        out.append((rel, n))
                    else:
                        out.extend(_includers(rel))
    return tuple(dict.fromkeys(out))


@dataclass
class Location:
    page: str  # docs page path
    page_title: str
    section: str
    url: str


def locate(path: str, line: int) -> list[Location]:
    """Where readers see `path:line`: one location per docs page."""
    if not path.startswith("partials/"):
        section = _heading_before(path, line)
        return [Location(path, _title(path), section, page_url(path, section))]
    inner = _heading_before(path, line)
    out = []
    for page, include_line in _includers(path):
        section = inner or _heading_before(page, include_line)
        out.append(Location(page, _title(page), section, page_url(page, section)))
    return out


def ranges(lines: list[int]) -> list[tuple[int, int]]:
    """Collapse sorted line numbers into (first, last) runs of consecutive lines."""
    out: list[tuple[int, int]] = []
    for n in lines:
        if out and n == out[-1][1] + 1:
            out[-1] = (out[-1][0], n)
        else:
            out.append((n, n))
    return out
