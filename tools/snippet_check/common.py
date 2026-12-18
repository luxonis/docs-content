"""Snippet extraction and shared data types for the docs snippet check."""

from __future__ import annotations

import fnmatch
import json
import re
import textwrap
import tomllib
from dataclasses import asdict, dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = Path(__file__).with_name("config.toml")

LANGUAGES = {"python": "python", "py": "python", "cpp": "cpp", "c++": "cpp"}

_FENCE_OPEN = re.compile(r"^(?P<indent>[ \t]*)(?P<fence>`{3,}|~{3,})\s*(?P<lang>[\w+-]*)(?P<attrs>.*)$")


@dataclass
class Snippet:
    file: str  # repo-relative path
    line: int  # 1-based line of the first code line in the content file
    lang: str  # "python" | "cpp"
    code: str  # dedented code

    @property
    def id(self) -> str:
        return f"{self.file}:{self.line}"


@dataclass
class Finding:
    file: str
    line: int  # 1-based line in the content file
    lang: str
    check: str  # "syntax" | "symbol" | "types" | "compile"
    message: str
    code_line: str = ""
    hint: str = ""  # what to use instead, when the checker can tell (e.g. "Did you mean `getRGBFrame`?")

    def key(self) -> tuple:
        # The full message is not part of the key: stub and compiler wording
        # changes between versions would make an old problem look new on
        # develop. The first quoted name (the attribute, member or type the
        # error is about) is stable and tells different errors on one line apart.
        m = re.search(r"[\"'`]([^\"'`]+)[\"'`]", self.message)
        return (self.file, self.line, self.lang, self.check, m.group(1) if m else "")


@dataclass
class Result:
    """Output of one checker run against one DepthAI target."""

    target: str  # "release" | "develop"
    lang: str
    depthai_version: str
    core_sha: str = ""
    snippets_checked: int = 0
    findings: list[Finding] = field(default_factory=list)
    error: str = ""  # set when the checker itself could not run

    def dump(self, path: Path) -> None:
        path.write_text(json.dumps(asdict(self), indent=2) + "\n")

    @classmethod
    def load(cls, path: Path) -> "Result":
        data = json.loads(path.read_text())
        data["findings"] = [Finding(**f) for f in data["findings"]]
        return cls(**data)


def load_config() -> dict:
    with CONFIG_PATH.open("rb") as f:
        return tomllib.load(f)


def _matches(path: str, patterns: list[str]) -> bool:
    return any(fnmatch.fnmatch(path, p) for p in patterns)


def content_files(config: dict) -> list[Path]:
    files: set[Path] = set()
    for pattern in config["include"]:
        files.update(REPO_ROOT.glob(pattern))
    rel = sorted(p.relative_to(REPO_ROOT).as_posix() for p in files if p.is_file())
    return [REPO_ROOT / p for p in rel if not _matches(p, config.get("exclude", []))]


def _strip_indent(lines: list[str], indent: str) -> list[str]:
    """Remove the fence's own indentation (e.g. from a Markdown list item)."""
    return [line[len(indent):] if line.startswith(indent) else line.lstrip(" \t") for line in lines]


def extract_from_text(text: str, file: str) -> list[Snippet]:
    """Return all python/cpp fences of a Markdoc document (src-url fences excluded)."""
    snippets: list[Snippet] = []
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        m = _FENCE_OPEN.match(lines[i])
        if not m:
            i += 1
            continue
        fence = m.group("fence")
        close = re.compile(rf"^[ \t]*{re.escape(fence[0])}{{{len(fence)},}}\s*$")
        start = i + 1
        end = start
        while end < len(lines) and not close.match(lines[end]):
            end += 1
        lang = LANGUAGES.get(m.group("lang").lower())
        if lang and "src-url" not in m.group("attrs"):
            body = _strip_indent(lines[start:end], m.group("indent"))
            code = textwrap.dedent("\n".join(body))
            if code.strip():
                snippets.append(Snippet(file=file, line=start + 1, lang=lang, code=code))
        i = end + 1
    return snippets


def uses_depthai(snippet: Snippet) -> bool:
    if snippet.lang == "python":
        return bool(re.search(r"\bdai\.|\bimport depthai\b|\bfrom depthai\b", snippet.code))
    return "dai::" in snippet.code or "depthai/" in snippet.code


def _skipped(snippet: Snippet, config: dict) -> bool:
    for entry in config.get("skip", []):
        if fnmatch.fnmatch(snippet.file, entry["file"]) and entry["contains"] in snippet.code:
            return True
    return False


def collect_snippets(config: dict, lang: str) -> list[Snippet]:
    result = []
    for path in content_files(config):
        rel = path.relative_to(REPO_ROOT).as_posix()
        for snippet in extract_from_text(path.read_text(encoding="utf-8"), rel):
            if snippet.lang == lang and uses_depthai(snippet) and not _skipped(snippet, config):
                result.append(snippet)
    return result
