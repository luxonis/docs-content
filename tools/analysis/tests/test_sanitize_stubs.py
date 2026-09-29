import ast
from pathlib import Path

from tools.analysis.sanitize_stubs import main, sanitize

VALID_STUB = """\
import typing
from depthai import node as node

class Foo:
    BAR: int
    @property
    def input(self) -> int: ...
    def method(self, to: int, point: float = 1.0) -> int: ...

def fn(cb: typing.Callable = None, *args, **kwargs) -> None: ...
"""


def write(tmp_path: Path, name: str, source: str) -> Path:
    stub = tmp_path / name
    stub.parent.mkdir(parents=True, exist_ok=True)
    stub.write_text(source, encoding="utf-8")
    return stub


def test_valid_stub_is_left_untouched(tmp_path: Path) -> None:
    stub = write(tmp_path, "valid.py", VALID_STUB)

    assert sanitize(stub) == ("clean", [])
    assert stub.read_text(encoding="utf-8") == VALID_STUB


def test_keyword_parameter_is_renamed(tmp_path: Path) -> None:
    stub = write(
        tmp_path,
        "param.py",
        "class ImgTransformation:\n"
        "    def remapPointFrom(self, from: ImgTransformation, point: Point2f) -> Point2f: ...\n",
    )

    status, renamed = sanitize(stub)

    assert status == "fixed"
    assert renamed == ["from"]
    source = stub.read_text(encoding="utf-8")
    assert "from_: ImgTransformation" in source
    assert "point: Point2f" in source
    ast.parse(source)


def test_keyword_property_is_renamed(tmp_path: Path) -> None:
    stub = write(
        tmp_path,
        "prop.py",
        "class XLinkOutHost:\n    @property\n    def in(self) -> Input: ...\n",
    )

    status, renamed = sanitize(stub)

    assert status == "fixed"
    assert renamed == ["in"]
    ast.parse(stub.read_text(encoding="utf-8"))


def test_unrelated_syntax_error_is_reported_and_file_kept(tmp_path: Path) -> None:
    original = "class Foo:\n    def bad(self, y: int) -> int\n        ...\n"
    stub = write(tmp_path, "broken.py", original)

    status, _ = sanitize(stub)

    assert status == "unfixable"
    assert stub.read_text(encoding="utf-8") == original


def test_main_fails_when_a_stub_cannot_be_repaired(tmp_path: Path) -> None:
    write(tmp_path, "valid.py", VALID_STUB)
    write(tmp_path, "broken.py", "def bad(self) -> int\n    ...\n")

    assert main(["sanitize_stubs.py", str(tmp_path)]) == 1


def test_main_succeeds_and_recurses_into_subpackages(tmp_path: Path) -> None:
    write(tmp_path, "valid.py", VALID_STUB)
    nested = write(
        tmp_path,
        "node/internal.py",
        "class XLinkOutHost:\n    @property\n    def in(self) -> Input: ...\n",
    )

    assert main(["sanitize_stubs.py", str(tmp_path)]) == 0
    ast.parse(nested.read_text(encoding="utf-8"))
