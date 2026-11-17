"""Syntax-check C++ DepthAI snippets against a configured depthai-core build tree.

Only a CMake *configure* of depthai-core is needed (it fetches the dependencies
and generates the config headers); the library itself is never built. The
compile flags of a depthai-core source file are taken from the build's
`compile_commands.json` and every snippet is compiled with `-fsyntax-only`.

Each snippet is wrapped into a translation unit:

    #include <depthai/depthai.hpp>  + common std headers
    <top-level declarations from the snippet: includes, classes, functions>
    int main() {
        <prelude: `pipeline`, `device`>
        { <the rest of the snippet> }
    }

A snippet that defines its own `main` is compiled as is. Errors about
unqualified names the fragment never declares (it relies on surrounding text)
are dropped; errors about `dai::` names, members and signatures are kept.

Usage: python -m tools.snippet_check.check_cpp --target release \
           --build-dir path/to/depthai-core/build --out result.json
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .common import Finding, Result, Snippet, collect_snippets, load_config

HEADER = """\
#include <depthai/depthai.hpp>
#include <atomic>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <deque>
#include <filesystem>
#include <functional>
#include <iostream>
#include <map>
#include <memory>
#include <optional>
#include <string>
#include <thread>
#include <tuple>
#include <unordered_map>
#include <utility>
#include <vector>
#if __has_include(<opencv2/opencv.hpp>)
#include <opencv2/opencv.hpp>
#endif
#if __has_include(<depthai/utility/EventsManager.hpp>)
#include <depthai/utility/EventsManager.hpp>
#endif
using namespace std::chrono_literals;
"""

_GLOBAL_START = re.compile(r"^\s*(#|class\s|struct\s|enum\s|namespace\s|template\s*<|using\s|typedef\s|static\s|extern\s)")
_KEYWORDS = {"return", "else", "if", "for", "while", "switch", "do", "case", "new", "delete", "throw", "auto"}
_FUNC_DEF = re.compile(r"^\s*(?P<first>[A-Za-z_][\w:<>,]*)[\w:<>,\s\*&]*?[\s\*&]+~?[A-Za-z_][\w:~]*\s*\([^;=]*\)\s*(const\s*)?(override\s*)?(noexcept\s*)?(->\s*[\w:<>]+\s*)?\{?\s*$")
# Follow-on errors that only repeat an earlier error on the same line.
_CASCADE = re.compile(r"<expression error>|^template argument \d+ is invalid$")
_PARSE_FOLLOW_ON = re.compile(r"^expected primary-expression before '[>)]' token$")
# ASCII quotes in compiler messages, so the ignore regexes match.
_ENV = {**os.environ, "LC_ALL": "C", "LANG": "C"}
_DIAG = re.compile(r"^(?P<file>[^:\n]+):(?P<line>\d+):(?P<col>\d+): (?:fatal )?error: (?P<msg>.*)$")


def _strip_comments_and_strings(line: str) -> str:
    line = re.sub(r'"(\\.|[^"\\])*"', '""', line)
    line = re.sub(r"'(\\.|[^'\\])*'", "''", line)
    return line.split("//", 1)[0]


def split_snippet(code: str) -> tuple[list[tuple[int, str]], list[tuple[int, str]]]:
    """Split snippet lines into (global, body) parts, keeping 1-based snippet line numbers.

    The snippet is cut into top-level chunks (a chunk ends when the brace depth
    returns to 0 at a `;` or `}`). Preprocessor lines, type/namespace/template
    declarations and function definitions go to global scope; everything else
    goes into main().
    """
    glob_lines: list[tuple[int, str]] = []
    body_lines: list[tuple[int, str]] = []
    chunk: list[tuple[int, str]] = []
    chunk_global = False
    depth = 0
    in_block_comment = False
    for n, line in enumerate(code.splitlines(), start=1):
        clean = _strip_comments_and_strings(line)
        if in_block_comment or clean.lstrip().startswith("/*"):
            in_block_comment = "*/" not in clean
            (chunk if chunk else body_lines).append((n, line))
            continue
        if not chunk:
            if not clean.strip():
                body_lines.append((n, line))
                continue
            if clean.lstrip().startswith("#"):
                glob_lines.append((n, line))
                continue
            m = _FUNC_DEF.match(clean)
            chunk_global = bool(_GLOBAL_START.match(clean)) or bool(
                m and m.group("first") not in _KEYWORDS and not clean.rstrip().endswith(";")
            )
        chunk.append((n, line))
        depth += clean.count("{") - clean.count("}")
        if depth <= 0 and clean.rstrip().endswith((";", "}")):
            (glob_lines if chunk_global else body_lines).extend(chunk)
            chunk, depth = [], 0
    (glob_lines if chunk_global else body_lines).extend(chunk)
    return glob_lines, body_lines


def wrap(snippet: Snippet, config: dict) -> tuple[str, dict[int, int]]:
    """Build the translation unit. Returns source and a map TU line -> snippet line."""
    out: list[str] = []
    line_map: dict[int, int] = {}

    def emit(text: str, snippet_line: int | None = None) -> None:
        for part in text.split("\n"):
            out.append(part)
            if snippet_line is not None:
                line_map[len(out)] = snippet_line

    emit(HEADER.rstrip("\n"))
    if re.search(r"\bint\s+main\s*\(", snippet.code):
        for n, line in enumerate(snippet.code.splitlines(), start=1):
            emit(line, n)
        return "\n".join(out) + "\n", line_map

    emit(config["cpp"]["prelude"].strip("\n"))
    glob_lines, body_lines = split_snippet(snippet.code)
    for n, line in glob_lines:
        emit(line, n)
    emit("int main() {")
    emit(config["cpp"]["main_prelude"].strip("\n"))
    emit("{")
    for n, line in body_lines:
        emit(line, n)
    emit("}")
    emit("return 0;")
    emit("}")
    return "\n".join(out) + "\n", line_map


def compiler_command(build_dir: Path) -> list[str]:
    """Compile command of a depthai-core source file, minus output/dependency/PCH flags."""
    entries = json.loads((build_dir / "compile_commands.json").read_text())
    preferred = [e for e in entries if e["file"].replace("\\", "/").endswith("src/pipeline/Pipeline.cpp")]
    entry = (preferred or [e for e in entries if "/src/" in e["file"] and e["file"].endswith(".cpp")])[0]
    args = entry.get("arguments") or shlex.split(entry["command"])
    cmd: list[str] = []
    skip_next = False
    for i, arg in enumerate(args):
        if skip_next:
            skip_next = False
            continue
        if arg in ("-o", "-MF", "-MT", "-MQ"):
            skip_next = True
            continue
        if arg == "-include" and i + 1 < len(args) and "cmake_pch" in args[i + 1]:
            skip_next = True
            continue
        if arg in ("-c", "-MD", "-MMD", "-Winvalid-pch") or arg == entry["file"] or arg.startswith("-Werror"):
            continue
        cmd.append(arg)
    extra = shlex.split(os.environ.get("SNIPPET_CHECK_EXTRA_CXXFLAGS", ""))
    cache = build_dir / "CMakeCache.txt"
    if "-DDEPTHAI_HAVE_BETA" not in cmd + extra and cache.exists() and "DEPTHAI_BUILD_BETA:" not in cache.read_text(errors="replace"):
        print(f"warning: {build_dir} looks configured by an older depthai-core (no DEPTHAI_BUILD_BETA in its cache): "
              "dai::beta APIs will be reported as missing. Re-run cmake on it, or set "
              "SNIPPET_CHECK_EXTRA_CXXFLAGS=-DDEPTHAI_HAVE_BETA.", file=sys.stderr)
    return cmd + extra + ["-fsyntax-only", "-w", "-fmax-errors=50", "-x", "c++"]


class CompilerCrash(Exception):
    """The compiler died without a diagnostic (e.g. killed when out of memory)."""


_RETRY_LOCK = threading.Lock()


def _compile(cmd: list[str], path: Path, workdir: Path) -> subprocess.CompletedProcess:
    return subprocess.run([*cmd, str(path)], capture_output=True, text=True, cwd=workdir, env=_ENV)


def check_one(snippet: Snippet, cmd: list[str], workdir: Path, name: str, config: dict) -> list[Finding]:
    source, line_map = wrap(snippet, config)
    path = workdir / name
    path.write_text(source)
    proc = _compile(cmd, path, workdir)
    if proc.returncode != 0 and not any(_DIAG.match(l) for l in proc.stderr.splitlines()):
        # No diagnostic at all: the compiler was killed or crashed, which says
        # nothing about the snippet. Retry once, alone, before giving up.
        with _RETRY_LOCK:
            proc = _compile(cmd, path, workdir)
        if proc.returncode != 0 and not any(_DIAG.match(l) for l in proc.stderr.splitlines()):
            raise CompilerCrash(f"{snippet.id}: exit {proc.returncode}: {proc.stderr.strip()[-300:] or 'no output'}")
    if proc.returncode == 0:
        return []

    ignore = [re.compile(p) for p in config["cpp"]["ignore_errors"]]
    own: list[tuple[int, str]] = []  # (TU line, message) of errors located in the snippet file
    header_errors: list[str] = []
    for raw in proc.stderr.splitlines():
        m = _DIAG.match(raw)
        if not m:
            continue
        msg = m.group("msg").strip()
        if Path(m.group("file")).name == name:
            own.append((int(m.group("line")), msg))
        else:
            header_errors.append(f"{Path(m.group('file')).name}:{m.group('line')}: {msg}")

    # Lines where the fragment uses a name it never declares. Parse errors on
    # such a line (`queue->get<dai::ImgFrame>()` with an undeclared `queue`
    # parses as a comparison) are follow-ons, not API breakage.
    context_lines = {line for line, msg in own if any(p.search(msg) for p in ignore)}
    tainted = _tainted_names(source.splitlines(), context_lines)
    kept = [
        (line, msg) for line, msg in own
        if not any(p.search(msg) for p in ignore)
        and not (line in context_lines and _PARSE_FOLLOW_ON.match(msg))
        and not _uses(source.splitlines()[line - 1], tainted)
        and line in line_map  # errors on wrapper/prelude lines are not the snippet's
    ]
    root_lines = {line for line, msg in kept if not _CASCADE.search(msg)}
    code_lines = snippet.code.splitlines()
    findings: dict[tuple[int, str], Finding] = {}
    for line, msg in kept:
        if _CASCADE.search(msg) and line in root_lines:
            continue
        snippet_line = line_map[line]
        findings[(snippet_line, msg)] = Finding(
            file=snippet.file,
            line=snippet.line + snippet_line - 1,
            lang="cpp",
            check="compile",
            message=msg,
            code_line=code_lines[snippet_line - 1].strip(),
        )
    if not findings and not context_lines:
        # The compile failed, but no error maps to a snippet line: an error in
        # an included header (template instantiated from the snippet), or on a
        # wrapper line (e.g. an unbalanced brace in the snippet). Report it at
        # the top of the snippet rather than losing it.
        first = (f"error in included header: {header_errors[0]}" if header_errors
                 else own[0][1] if own else "compilation failed without a diagnostic")
        return [Finding(snippet.file, snippet.line, "cpp", "compile", first)]
    return list(findings.values())


_DECL = re.compile(r"^\s*(?:const\s+)?(?:auto|[\w:<>,]+)\s*[*&]*\s+([A-Za-z_]\w*)\s*=")


def _uses(text: str, names: set[str]) -> bool:
    return bool(names) and any(re.search(rf"\b{re.escape(n)}\b", text) for n in names)


def _tainted_names(lines: list[str], context_lines: set[int]) -> set[str]:
    """Variables whose value depends on a name the fragment never declares.

    `auto* outB = camB->requestOutput(...)` with an undeclared `camB` gives
    `outB` an error type, so `build({outB, outC})` fails to resolve even though
    the call is correct. Errors on lines using such variables are follow-ons.
    """
    tainted: set[str] = set()
    for n in context_lines:
        m = _DECL.match(lines[n - 1])
        if m:
            tainted.add(m.group(1))
    changed = True
    while changed:
        changed = False
        for text in lines:
            m = _DECL.match(text)
            if m and m.group(1) not in tainted and _uses(text.split("=", 1)[1], tainted):
                tainted.add(m.group(1))
                changed = True
    return tainted


def sanity_check(cmd: list[str], workdir: Path) -> None:
    """Fail loudly if the build tree cannot compile a bare depthai include."""
    path = workdir / "sanity.cpp"
    path.write_text(HEADER + "int main() { dai::Pipeline* p = nullptr; (void)p; return 0; }\n")
    proc = subprocess.run([*cmd, str(path)], capture_output=True, text=True, cwd=workdir, env=_ENV)
    if proc.returncode != 0:
        raise RuntimeError("Build tree cannot compile `#include <depthai/depthai.hpp>`:\n" + proc.stderr[-4000:])


def run(target: str, build_dir: Path, core_sha: str, version: str, jobs: int) -> Result:
    config = load_config()
    result = Result(target=target, lang="cpp", depthai_version=version, core_sha=core_sha)
    snippets = collect_snippets(config, "cpp")
    result.snippets_checked = len(snippets)
    cmd = compiler_command(build_dir)
    with tempfile.TemporaryDirectory(prefix="snippet-check-cpp-") as tmp:
        workdir = Path(tmp)
        sanity_check(cmd, workdir)
        with ThreadPoolExecutor(max_workers=jobs) as pool:
            futures = [pool.submit(check_one, s, cmd, workdir, f"s{n:04d}.cpp", config) for n, s in enumerate(snippets)]
            crashes = []
            for fut in futures:
                try:
                    result.findings.extend(fut.result())
                except CompilerCrash as e:
                    crashes.append(str(e))
    if crashes:
        # Not a docs problem: the report shows this check as incomplete.
        result.error = f"compiler crashed on {len(crashes)} snippet(s), first: {crashes[0]}"
        print(f"error: {result.error}", file=sys.stderr)
    result.findings.sort(key=lambda f: (f.file, f.line))
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--target", required=True, choices=["release", "develop"])
    parser.add_argument("--build-dir", required=True, type=Path, help="Configured depthai-core build dir")
    parser.add_argument("--core-sha", default=os.environ.get("CORE_SHA", ""))
    parser.add_argument("--version", default="", help="DepthAI version label for the report")
    parser.add_argument("--jobs", type=int, default=os.cpu_count() or 2)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    result = run(args.target, args.build_dir.resolve(), args.core_sha, args.version, args.jobs)
    result.dump(args.out)
    print(f"[cpp/{args.target}] {result.depthai_version or args.core_sha}: "
          f"{result.snippets_checked} snippets, {len(result.findings)} findings")
    for f in result.findings:
        print(f"  {f.file}:{f.line} {f.message}")


if __name__ == "__main__":
    main()
