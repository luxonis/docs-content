"""Check Python DepthAI snippets against the depthai package installed in this interpreter.

Three checks run on every snippet:

1. syntax  - the snippet parses (`ast.parse`). Bodyless blocks such as a lone
             `def build(...):` signature get a `...` body first.
2. symbol  - every `dai.*` path (e.g. `dai.node.IMU`, `dai.ImgFrame.Type.NV12`)
             resolves on the installed wheel. Authoritative for removed/renamed
             nodes, classes and enum values.
3. types   - pyright with the wheel's bundled stubs, limited to attribute/call/
             argument errors. Catches removed or renamed methods and changed
             signatures on variables (`imu.setFoo(...)`).

Usage: python -m tools.snippet_check.check_python --target release --out result.json
"""

from __future__ import annotations

import argparse
import ast
import importlib
import json
import os
import re
import subprocess
import sys
import tempfile
import warnings
from pathlib import Path

from .common import Finding, Result, Snippet, collect_snippets, load_config

MAX_FIXUPS = 100


def prepare(code: str) -> tuple[str, list[int], SyntaxError | None]:
    """Make bodyless blocks parseable.

    Returns the fixed code, a map from fixed-code line (0-based) to snippet line
    (1-based) and the syntax error that remains, if any.
    """
    lines = code.splitlines()
    line_map = list(range(1, len(lines) + 1))
    for _ in range(MAX_FIXUPS):
        try:
            ast.parse("\n".join(lines))
            return "\n".join(lines), line_map, None
        except SyntaxError as e:
            m = re.match(r"expected an indented block after .* on line (\d+)", e.msg)
            if not m:
                return "\n".join(lines), line_map, e
            # "on line N" is the first line of the (possibly multi-line) header.
            # The body goes after the line that closes the header with ':'.
            header = int(m.group(1)) - 1
            indent = len(lines[header]) - len(lines[header].lstrip()) + 4
            end = header
            while end < len(lines) - 1 and not lines[end].split("#", 1)[0].rstrip().endswith(":"):
                end += 1
            lines.insert(end + 1, " " * indent + "...")
            line_map.insert(end + 1, line_map[end])
    return "\n".join(lines), line_map, SyntaxError("too many bodyless blocks")


def depthai_aliases(tree: ast.AST) -> set[str]:
    aliases = {"dai"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "depthai":
                    aliases.add(alias.asname or "depthai")
    return aliases


def _dotted(node: ast.Attribute) -> list[str] | None:
    parts = []
    cur: ast.AST = node
    while isinstance(cur, ast.Attribute):
        parts.append(cur.attr)
        cur = cur.value
    if not isinstance(cur, ast.Name):
        return None
    parts.append(cur.id)
    return parts[::-1]


def check_symbols(tree: ast.AST, dai_module) -> list[tuple[int, str]]:
    """Return (snippet line, message) for every `dai.*` path that does not resolve."""
    warnings.simplefilter("ignore", DeprecationWarning)  # deprecated aliases still resolve
    aliases = depthai_aliases(tree)
    inner = {id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    problems = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Attribute) or id(node) in inner:
            continue
        parts = _dotted(node)
        if not parts or parts[0] not in aliases:
            continue
        obj = dai_module
        for i, part in enumerate(parts[1:], start=1):
            # Only modules and classes are walked; past an instance or a
            # method the path is no longer statically meaningful.
            if not (isinstance(obj, type) or type(obj).__name__ == "module"):
                break
            if not hasattr(obj, part):
                where = ".".join(["dai", *parts[1:i]])
                problems.append((node.lineno, f"`{where}` has no attribute `{part}`"))
                break
            obj = getattr(obj, part)
    return problems


def unassigned_names(tree: ast.AST) -> set[str]:
    loaded, stored = set(), set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            (stored if isinstance(node.ctx, (ast.Store, ast.Del)) else loaded).add(node.id)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            stored.add(node.name)
        elif isinstance(node, ast.arg):
            stored.add(node.arg)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            stored.update((a.asname or a.name).split(".")[0] for a in node.names)
    return loaded - stored


def prelude_for(tree: ast.AST, config: dict) -> list[str]:
    lines = ["import depthai as dai"]
    missing = unassigned_names(tree)
    for name, type_ in config["python"]["prelude_names"].items():
        if name in missing:
            lines.append(f"{name}: {type_} = ...  # type: ignore")
    return lines


def run_pyright(files: dict[str, tuple[Snippet, list[int], int]], workdir: Path, config: dict) -> list[Finding]:
    rules = {rule: "error" for rule in config["python"]["pyright_rules"]}
    pyright_config = {"typeCheckingMode": "off", **rules}
    (workdir / "pyrightconfig.json").write_text(json.dumps(pyright_config))
    proc = subprocess.run(
        [sys.executable, "-m", "pyright", "--outputjson", "--pythonpath", sys.executable, "."],
        cwd=workdir,
        capture_output=True,
        text=True,
    )
    try:
        report = json.loads(proc.stdout)
    except json.JSONDecodeError as e:
        raise RuntimeError(f"pyright failed (exit {proc.returncode}):\n{proc.stderr or proc.stdout}") from e

    ignore = config["python"]["ignore_messages"]
    by_line: dict[tuple[str, int], list[str]] = {}
    for diag in report.get("generalDiagnostics", []):
        if diag.get("severity") != "error" or diag.get("rule") not in rules:
            continue
        name = Path(diag["file"]).name
        fixed_line = diag["range"]["start"]["line"] - files[name][2]  # 0-based in fixed code
        if fixed_line < 0:
            continue  # prelude
        by_line.setdefault((name, fixed_line), []).append(" ".join(diag["message"].split()))

    findings = []
    for (name, fixed_line), messages in by_line.items():
        snippet, line_map, _ = files[name]
        snippet_line = line_map[min(fixed_line, len(line_map) - 1)]
        for message in messages:
            if any(s in message for s in ignore):
                continue
            if _GENERIC_OVERLOAD.match(message) and len(messages) > 1:
                continue
            findings.append(_finding(snippet, snippet_line, "types", message))
    return findings


_GENERIC_OVERLOAD = re.compile(r'No overloads for "\w+" match the provided arguments$')


def _finding(snippet: Snippet, snippet_line: int, check: str, message: str) -> Finding:
    code_lines = snippet.code.splitlines()
    code_line = code_lines[snippet_line - 1].strip() if 0 < snippet_line <= len(code_lines) else ""
    return Finding(
        file=snippet.file,
        line=snippet.line + snippet_line - 1,
        lang="python",
        check=check,
        message=message,
        code_line=code_line,
    )


def run(target: str, core_sha: str) -> Result:
    config = load_config()
    dai = importlib.import_module("depthai")
    result = Result(target=target, lang="python", depthai_version=dai.__version__, core_sha=core_sha)
    snippets = collect_snippets(config, "python")
    result.snippets_checked = len(snippets)

    with tempfile.TemporaryDirectory(prefix="snippet-check-py-") as tmp:
        workdir = Path(tmp)
        files = {}
        for n, snippet in enumerate(snippets):
            code, line_map, error = prepare(snippet.code)
            if error is not None:
                lineno = error.lineno or 1
                snippet_line = line_map[max(1, min(lineno, len(line_map))) - 1] if line_map else 1
                result.findings.append(_finding(snippet, snippet_line, "syntax", f"SyntaxError: {error.msg}"))
                continue
            tree = ast.parse(code)
            for lineno, message in check_symbols(tree, dai):
                result.findings.append(_finding(snippet, line_map[lineno - 1], "symbol", message))
            prelude = prelude_for(tree, config)
            name = f"s{n:04d}.py"
            (workdir / name).write_text("\n".join(prelude) + "\n" + code + "\n")
            files[name] = (snippet, line_map, len(prelude))
        result.findings.extend(run_pyright(files, workdir, config))

    result.findings.sort(key=lambda f: (f.file, f.line, f.check))
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--target", required=True, choices=["release", "develop"])
    parser.add_argument("--core-sha", default=os.environ.get("CORE_SHA", ""))
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    result = run(args.target, args.core_sha)
    result.dump(args.out)
    print(f"[python/{args.target}] depthai {result.depthai_version}: "
          f"{result.snippets_checked} snippets, {len(result.findings)} findings")
    for f in result.findings:
        print(f"  {f.file}:{f.line} [{f.check}] {f.message}")


if __name__ == "__main__":
    main()
