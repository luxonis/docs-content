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
import difflib
import importlib
import json
import os
import re
import subprocess
import sys
import tempfile
import warnings
from collections.abc import Mapping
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


def _public(obj) -> list[str]:
    return [n for n in dir(obj) if not n.startswith("_")]


def suggest(name: str, owner, dai_module=None, owner_path: str = "") -> str:
    """What the docs probably meant by the missing `owner.name`, or "".

    Tries, in order: a different capitalisation (`getRgbFrame` -> `getRGBFrame`),
    the same name under `dai.node` for a missing top-level `dai.X`, close
    spellings, and finally the valid values of an enum.
    """
    members = _public(owner)
    prefix = f"{owner_path}." if owner_path else ""
    same = [m for m in members if m.lower() == name.lower()]
    if same:
        return f"Did you mean `{prefix}{same[0]}`?"
    if dai_module is not None and owner is dai_module and hasattr(getattr(dai_module, "node", None), name):
        return f"Did you mean `dai.node.{name}`?"
    close = difflib.get_close_matches(name, members, n=2, cutoff=0.75)
    if close:
        return "Did you mean " + " or ".join(f"`{prefix}{c}`" for c in close) + "?"
    values = getattr(owner, "__members__", None)
    # Only for an enum itself, not a class that happens to contain one.
    if isinstance(values, Mapping) and values and all(isinstance(v, owner) for v in values.values()):
        return "Valid values: " + ", ".join(f"`{v}`" for v in list(values)[:12]) + "."
    return ""


def check_symbols(tree: ast.AST, dai_module) -> list[tuple[int, str, str]]:
    """Return (snippet line, message, hint) for every `dai.*` path that does not resolve."""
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
                problems.append((node.lineno, f"`{where}` has no attribute `{part}`",
                                 suggest(part, obj, dai_module, where)))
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


class StubGaps:
    """Where the wheel's stubs are less complete than the runtime module.

    pybind11 stub generation drops overloads it cannot render (for example
    `NeuralNetwork.build(camera, modelDesc, fps)` is missing, only the
    `build(output, nnArchive)` overload is declared) and occasionally whole
    members. pyright then flags correct code, so its findings are checked
    against the runtime before they are reported.

    The stubs also don't say that pybind11 bound vectors (`dai.VectorPoint2f`,
    ...) are implicitly created from a Python list, so pyright rejects
    `warp.setWarpMesh([dai.Point2f(...), ...], 2, 2)`, which works.
    """

    _OVERLOAD_DOC = r"^\s*\d+\. {name}\("
    # A parameter typed as a bound vector in a runtime signature: `x: depthai.VectorPoint2f`.
    _VECTOR_PARAM = re.compile(r"\w+: depthai\.Vector\w+[,)]")

    def __init__(self, dai_module) -> None:
        stub_defs: dict[tuple[str, str], int] = {}
        for pyi in Path(dai_module.__file__).parent.rglob("*.pyi"):
            for node in ast.walk(ast.parse(pyi.read_text(encoding="utf-8"))):
                if isinstance(node, ast.ClassDef):
                    for item in node.body:
                        if isinstance(item, ast.FunctionDef):
                            key = (node.name, item.name)
                            stub_defs[key] = stub_defs.get(key, 0) + 1

        self.classes: dict[str, list[type]] = {}
        self.incomplete: set[tuple[str, str]] = set()  # (class, method)
        self.vector_params: set[tuple[str, str]] = set()  # (class, method) taking a bound vector
        seen: set[int] = set()
        pending = [dai_module]
        while pending:  # walk modules and (nested) classes of the wheel
            obj = pending.pop()
            for value in list(vars(obj).values()):
                if id(value) in seen or not (isinstance(value, type) or type(value).__name__ == "module"):
                    continue
                if type(value).__name__ == "module" and not value.__name__.startswith("depthai"):
                    continue
                seen.add(id(value))
                pending.append(value)
                if not isinstance(value, type):
                    continue
                self.classes.setdefault(value.__name__, []).append(value)
                for name, member in list(vars(value).items()):
                    doc = getattr(member, "__doc__", None)
                    if not isinstance(doc, str):
                        continue
                    runtime = len(re.findall(self._OVERLOAD_DOC.format(name=re.escape(name)), doc, re.M))
                    if runtime > stub_defs.get((value.__name__, name), 0):
                        self.incomplete.add((value.__name__, name))
                    signatures = re.findall(rf"^\s*(?:\d+\. )?{re.escape(name)}\((.*)\)\s*->", doc, re.M)
                    if any(self._VECTOR_PARAM.search(s + ")") for s in signatures):
                        self.vector_params.add((value.__name__, name))

    def attribute_exists(self, cls_name: str, attr: str) -> bool:
        return any(hasattr(cls, attr) for cls in self.classes.get(cls_name, []))

    def calls_incomplete_method(self, code_line: str, snippet_code: str) -> bool:
        """True if the line calls a method whose stub lacks runtime overloads."""
        return self._calls_any(code_line, snippet_code, self.incomplete)

    def calls_vector_method(self, code_line: str, snippet_code: str) -> bool:
        """True if the line calls a method that takes a bound vector, which a list converts to."""
        return self._calls_any(code_line, snippet_code, self.vector_params)

    @staticmethod
    def _calls_any(code_line: str, snippet_code: str, methods: set[tuple[str, str]]) -> bool:
        """True if the line calls one of `methods` ((class, method) pairs).

        The receiver's class is taken from `pipeline.create(dai.node.X)`
        (inline or assigned to a variable earlier in the snippet). When it is
        unknown, any class with a method of that name in `methods` counts.
        """
        var_types = dict(re.findall(r"(\w+)\s*=\s*\w+\.create\(\s*dai\.node\.(\w+)\s*\)", snippet_code))
        for receiver, method in re.findall(r"([\w.]+|\))\.(\w+)\s*\(", code_line):
            if receiver.startswith("dai."):
                continue  # called on the class itself (`dai.node.X.build(...)`), a real error
            inline = re.search(r"create\(\s*dai\.node\.(\w+)\s*\)\." + re.escape(method) + r"\s*\(", code_line)
            cls = inline.group(1) if inline else var_types.get(receiver)
            if cls is not None:
                if (cls, method) in methods:
                    return True
            elif any(m == method for _, m in methods):
                return True
        return False


_MISSING_ATTR = re.compile(r'Cannot access attribute "(\w+)" for class "(?:type\[)?(\w+)\]?"')
_LIST_ARGUMENT = re.compile(r'Argument of type "(?:list|tuple)\[')


def run_pyright(files: dict[str, tuple[Snippet, list[int], int]], workdir: Path, config: dict,
                gaps: StubGaps) -> list[Finding]:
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
        code_lines = snippet.code.splitlines()
        code_line = code_lines[snippet_line - 1] if 0 < snippet_line <= len(code_lines) else ""
        for message in messages:
            if any(s in message for s in ignore):
                continue
            if _GENERIC_OVERLOAD.match(message) and len(messages) > 1:
                continue
            missing = _MISSING_ATTR.search(message)
            if missing and gaps.attribute_exists(missing.group(2), missing.group(1)):
                continue  # exists at runtime, the stub is incomplete
            if not missing and gaps.calls_incomplete_method(code_line, snippet.code):
                continue  # call/argument error on a method whose stub lacks overloads
            if _LIST_ARGUMENT.match(message) and gaps.calls_vector_method(code_line, snippet.code):
                continue  # a list passed where a bound vector is accepted
            hint = ""
            if missing:
                # Several runtime classes can share a name (`Device` is also an enum).
                # `type[X]` means access on the class, else on an instance: then skip enums.
                on_class = f'"type[{missing.group(2)}]"' in message
                owners = [c for c in gaps.classes.get(missing.group(2), [])
                          if on_class or not isinstance(getattr(c, "__members__", None), Mapping)]
                hint = next((h for cls in owners if (h := suggest(missing.group(1), cls))), "")
            findings.append(_finding(snippet, snippet_line, "types", message, hint))
    return findings


_GENERIC_OVERLOAD = re.compile(r'No overloads for "\w+" match the provided arguments$')


def _finding(snippet: Snippet, snippet_line: int, check: str, message: str, hint: str = "") -> Finding:
    code_lines = snippet.code.splitlines()
    code_line = code_lines[snippet_line - 1].strip() if 0 < snippet_line <= len(code_lines) else ""
    return Finding(
        file=snippet.file,
        line=snippet.line + snippet_line - 1,
        lang="python",
        check=check,
        message=message,
        code_line=code_line,
        hint=hint,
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
            for lineno, message, hint in check_symbols(tree, dai):
                result.findings.append(_finding(snippet, line_map[lineno - 1], "symbol", message, hint))
            prelude = prelude_for(tree, config)
            name = f"s{n:04d}.py"
            (workdir / name).write_text("\n".join(prelude) + "\n" + code + "\n")
            files[name] = (snippet, line_map, len(prelude))
        result.findings.extend(run_pyright(files, workdir, config, StubGaps(dai)))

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
