from pathlib import Path, PurePosixPath
from types import SimpleNamespace

import pytest

import tools.pydoctor_reference.export_pydoctor_reference as exporter
from tools.pydoctor_reference.export_pydoctor_reference import (
    HtmlTreeBuilder,
    PageTarget,
    field_label_and_type,
    badge_kind,
    format_attribute_signature,
    format_class_signature,
    format_function_signature,
    html_cells,
    inline_code,
    is_simple_block,
    build_heading_id,
    heading_anchor,
    signature_parameter_defaults,
    split_annotated,
    table_cell_from_blocks,
    wrap_bracketed,
    html_rows,
    render_docstring_html,
    should_render_empty_page_placeholder,
)


class FakeDocumentable:
    def __init__(
        self,
        full_name: str,
        source_path: Path,
        privacy_class: object,
        parent: "FakeDocumentable | None" = None,
    ) -> None:
        self._full_name = full_name
        self.source_path = source_path
        self.privacyClass = privacy_class
        self.parent = parent

    def fullName(self) -> str:
        return self._full_name


def test_build_page_members_includes_direct_module_members(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    public = object()
    monkeypatch.setattr(
        exporter,
        "model",
        SimpleNamespace(PrivacyClass=SimpleNamespace(PUBLIC=public)),
    )
    monkeypatch.setattr(exporter, "member_sort_key", lambda obj: obj.fullName())
    source_path = Path("pkg/module.py")
    module = FakeDocumentable("pkg.module", source_path, public)
    function = FakeDocumentable(
        "pkg.module.function", source_path, public, parent=module
    )
    class_ = FakeDocumentable("pkg.module.Class", source_path, public, parent=module)
    method = FakeDocumentable(
        "pkg.module.Class.method", source_path, public, parent=class_
    )
    system = SimpleNamespace(
        allobjects={obj.fullName(): obj for obj in (module, function, class_, method)}
    )

    members = exporter.build_page_members(
        system,
        [module],
        SimpleNamespace(package="pkg"),
    )

    assert [obj.fullName() for obj in members[module.fullName()]] == [
        "pkg.module.Class",
        "pkg.module.function",
    ]


def test_field_label_and_type_handles_wbr() -> None:
    html = (
        '<table class="fieldTable">'
        '<tr class="fieldStart"><td class="fieldName" colspan="2">Parameters</td></tr>'
        '<tr><td class="fieldArgContainer">'
        '<span class="fieldArg">base<wbr></wbr>_dir:</span><code>Path</code>'
        "</td><td>Directory relative paths are resolved against.</td></tr>"
        "</table>"
    )

    parser = HtmlTreeBuilder()
    parser.feed(html)
    parser.close()

    rows = html_rows(parser.root.children[0])
    label, type_text = field_label_and_type(html_cells(rows[1])[0], "Parameters")

    assert label == "base_dir"
    assert type_text == "Path"


def test_render_docstring_html_renders_markdoc_links_and_headings() -> None:
    lookup = {
        "pkg.foo": PageTarget(
            rel_path=PurePosixPath("pkg/foo.mdoc"),
            article_path="docs.pkg.pkg.foo",
            page_title="foo",
        )
    }
    html = """
    <div>
      <p>See <a href="pkg.foo.html" title="pkg.foo">Foo</a>.</p>
      <div class="rst-topic rst-contents">
        <p class="rst-topic-title">Table of Contents</p>
        <ul class="rst-simple">
          <li><a href="#section">Section</a></li>
        </ul>
      </div>
      <div class="rst-section">
        <h2 class="heading"><a href="#section">Section</a></h2>
        <p>Body</p>
      </div>
    </div>
    """

    result = render_docstring_html(
        html,
        page_lookup=lookup,
        current_page_title="bar",
        current_article_path="docs.pkg.pkg.bar",
        current_heading_level=1,
    )

    assert (
        '{% link href="article://docs.pkg.pkg.foo" %}Foo{% /link %}' in result.content
    )
    assert "Table of Contents" in result.content
    assert (
        '{% link href="article://docs.pkg.pkg.bar" '
        'scroll-to="bar-Section" %}Section{% /link %}'
    ) in result.content
    assert "## Section" in result.content


def test_contents_links_preserve_nested_heading_hierarchy() -> None:
    result = render_docstring_html(
        '''<div class="rst-topic rst-contents"><ul>
          <li><a href="#detection">Object detection</a></li>
          <li><a href="#processing">Image processing</a></li>
        </ul></div>
        <div class="rst-section" id="parsers">
          <h2><a href="#toc-1">Host parsers</a></h2>
          <div class="rst-section" id="detection">
            <h3><a href="#toc-2">Object detection</a></h3>
          </div>
        </div>
        <div class="rst-section" id="utilities">
          <h2><a href="#toc-3">Utility nodes</a></h2>
          <div class="rst-section" id="processing">
            <h3><a href="#toc-4">Image processing</a></h3>
          </div>
        </div>''',
        page_lookup={},
        current_page_title="node",
        current_article_path="docs.pkg.node",
        current_heading_level=1,
    )

    assert 'scroll-to="node-Host-parsers-Object-detection"' in result.content
    assert 'scroll-to="node-Utility-nodes-Image-processing"' in result.content
    assert not result.unresolved_targets


def test_render_docstring_html_same_page_root_link_is_not_unresolved() -> None:
    lookup = {
        "pkg.bar": PageTarget(
            rel_path=PurePosixPath("pkg/bar.mdoc"),
            article_path="docs.pkg.pkg.bar",
            page_title="bar",
        )
    }
    html = '<p>Import from <code><a href="pkg.bar.html" title="pkg.bar">pkg.bar</a></code>.</p>'

    result = render_docstring_html(
        html,
        page_lookup=lookup,
        current_page_title="bar",
        current_article_path="docs.pkg.pkg.bar",
        current_heading_level=1,
    )

    assert result.unresolved_targets == ()
    assert "Import from" in result.content


def test_render_docstring_html_class_link_targets_module_anchor() -> None:
    lookup = {
        "pkg.foo": PageTarget(
            rel_path=PurePosixPath("pkg/foo.mdoc"),
            article_path="docs.pkg.pkg.foo",
            page_title="foo",
        ),
        "pkg.foo.Thing": PageTarget(
            rel_path=PurePosixPath("pkg/foo.mdoc"),
            article_path="docs.pkg.pkg.foo",
            page_title="foo",
            scroll_id="foo-Classes-Thing",
        ),
    }
    html = '<p>See <a href="pkg.foo.html#Thing" title="pkg.foo.Thing">Thing</a>.</p>'

    result = render_docstring_html(
        html,
        page_lookup=lookup,
        current_page_title="bar",
        current_article_path="docs.pkg.pkg.bar",
        current_heading_level=1,
    )

    assert (
        '{% link href="article://docs.pkg.pkg.foo" '
        'scroll-to="foo-Classes-Thing" %}Thing{% /link %}'
    ) in result.content


def test_render_docstring_html_same_page_nested_anchor_uses_heading_path() -> None:
    lookup = {
        "pkg.foo": PageTarget(
            rel_path=PurePosixPath("pkg/foo.mdoc"),
            article_path="docs.pkg.pkg.foo",
            page_title="foo",
        )
    }
    html = '<p>Jump to <a href="#Examples">Examples</a>.</p>'

    result = render_docstring_html(
        html,
        page_lookup=lookup,
        current_page_title="foo",
        current_article_path="docs.pkg.pkg.foo",
        current_heading_path=("Classes", "Thing"),
        current_heading_level=3,
    )

    assert (
        '{% link href="article://docs.pkg.pkg.foo" '
        'scroll-to="foo-Classes-Thing-Examples" %}Examples{% /link %}'
    ) in result.content


def test_render_docstring_html_bare_fragment_with_full_name_links_to_its_page() -> None:
    lookup = {
        "pkg.cli": PageTarget(
            rel_path=PurePosixPath("pkg/cli.mdoc"),
            article_path="docs.pkg.pkg.cli",
            page_title="cli",
        ),
        "pkg.shared.skip": PageTarget(
            rel_path=PurePosixPath("pkg/shared.mdoc"),
            article_path="docs.pkg.pkg.shared",
            page_title="shared",
            scroll_id="shared-Functions-skip",
        ),
    }
    # pydoctor's link to a name imported into the current module.
    html = '<p>Use <a href="#skip"><code>pkg.shared.skip</code></a>.</p>'

    result = render_docstring_html(
        html,
        page_lookup=lookup,
        current_page_title="cli",
        current_article_path="docs.pkg.pkg.cli",
        current_heading_path=("Functions", "instrument"),
        current_heading_level=3,
    )

    assert (
        '{% link href="article://docs.pkg.pkg.shared" '
        'scroll-to="shared-Functions-skip" %}'
    ) in result.content
    assert "cli-Functions-instrument-pkg.shared.skip" not in result.content


def test_render_docstring_html_contents_topic_flattens_nested_links() -> None:
    lookup = {
        "pkg.foo": PageTarget(
            rel_path=PurePosixPath("pkg/foo.mdoc"),
            article_path="docs.pkg.pkg.foo",
            page_title="foo",
        ),
        "pkg.bar": PageTarget(
            rel_path=PurePosixPath("pkg/bar.mdoc"),
            article_path="docs.pkg.pkg.bar",
            page_title="bar",
        ),
    }
    html = """
    <div>
      <div class="rst-topic rst-contents">
        <p class="rst-topic-title">Table of Contents</p>
        <ul class="rst-simple">
          <li><a href="#foo"><code><a href="pkg.foo.html" title="pkg.foo">Foo</a></code></a></li>
        </ul>
      </div>
      <div class="rst-section">
        <h2 class="heading"><code><a href="pkg.foo.html" title="pkg.foo">Foo</a></code></h2>
      </div>
    </div>
    """

    result = render_docstring_html(
        html,
        page_lookup=lookup,
        current_page_title="bar",
        current_article_path="docs.pkg.pkg.bar",
        current_heading_level=1,
    )

    assert (
        '{% link href="article://docs.pkg.pkg.bar" scroll-to="bar-Foo" %}Foo{% /link %}'
    ) in result.content
    assert (
        '{% link href="article://docs.pkg.pkg.foo" %}Foo{% /link %}'
    ) not in result.content


def test_render_docstring_html_omits_undocumented_placeholders() -> None:
    lookup = {
        "pkg.bar": PageTarget(
            rel_path=PurePosixPath("pkg/bar.mdoc"),
            article_path="docs.pkg.pkg.bar",
            page_title="bar",
        )
    }
    html = """
    <div>
      <p class="undocumented">Undocumented</p>
      <table class="fieldTable">
        <tr class="fieldStart"><td class="fieldName" colspan="2">Returns</td></tr>
        <tr>
          <td><code>Self</code></td>
          <td><p class="undocumented">Undocumented</p></td>
        </tr>
      </table>
    </div>
    """

    result = render_docstring_html(
        html,
        page_lookup=lookup,
        current_page_title="bar",
        current_article_path="docs.pkg.pkg.bar",
        current_heading_level=1,
    )

    assert "No docstring provided." not in result.content
    assert result.content == (
        "**Returns**\n\n| Type | Description |\n| --- | --- |\n| `Self` |  |"
    )


def test_should_render_empty_page_placeholder_only_for_truly_empty_pages() -> None:
    assert should_render_empty_page_placeholder(
        page_markdown="",
        has_child_pages=False,
        member_sections=[],
    )
    assert not should_render_empty_page_placeholder(
        page_markdown="Overview",
        has_child_pages=False,
        member_sections=[],
    )
    assert not should_render_empty_page_placeholder(
        page_markdown="",
        has_child_pages=True,
        member_sections=[],
    )
    assert not should_render_empty_page_placeholder(
        page_markdown="",
        has_child_pages=False,
        member_sections=["## Classes", "", "### Foo"],
    )


def test_format_function_signature_renders_python_def() -> None:
    assert (
        format_function_signature(
            name="__init__",
            full_name="pkg.mod.Class.__init__",
            signature="__init__(self, value: int) -> None",
        )
        == "def __init__(value: int) -> None"
    )


def test_format_function_signature_drops_lone_self() -> None:
    assert (
        format_function_signature(
            name="__init__",
            full_name="pkg.mod.Class.__init__",
            signature="__init__(self)",
        )
        == "def __init__()"
    )


def test_format_function_signature_wraps_long_parameter_lists() -> None:
    assert format_function_signature(
        name="build",
        full_name="pkg.mod.Node.build",
        signature=(
            "build(self, tracklets: dai.Node.Output, detections: dai.Node.Output, "
            "maskSize: tuple[int, int]) -> Node"
        ),
    ) == (
        "def build(\n"
        "    tracklets: dai.Node.Output,\n"
        "    detections: dai.Node.Output,\n"
        "    maskSize: tuple[int, int],\n"
        ") -> Node"
    )


def test_wrap_bracketed_ignores_commas_in_strings_and_nested_brackets() -> None:
    code = "def f(a: dict[str, int] = {'x': 1}, b: str = 'a, (b', c: int = 0) -> None:"
    assert wrap_bracketed(code, max_width=40) == (
        "def f(\n"
        "    a: dict[str, int] = {'x': 1},\n"
        "    b: str = 'a, (b',\n"
        "    c: int = 0,\n"
        ") -> None:"
    )
    assert wrap_bracketed("short(a, b)") == "short(a, b)"


def test_signature_parameter_defaults() -> None:
    assert signature_parameter_defaults(
        "def f(a: int, b: str = 'x=1', *args, c: dict[str, int] = {}, **kw) -> None"
    ) == {"a": None, "b": "'x=1'", "args": "", "c": "{}", "kw": ""}
    assert signature_parameter_defaults("def f(x: int == 1)") == {"x": None}
    assert signature_parameter_defaults("") is None


def test_class_and_attribute_signatures() -> None:
    assert format_class_signature("Node", []) == "class Node"
    assert format_class_signature("Node", ["dai.node.HostNode"]) == (
        "class Node(dai.node.HostNode)"
    )
    assert format_attribute_signature("x", "int", None) == "x: int"
    assert format_attribute_signature("x", None, None) == ""
    assert format_attribute_signature("X", None, "(" + ", ".join(["1"] * 40) + ")") == (
        "X = ..."
    )


def test_table_cells_reject_block_content() -> None:
    assert table_cell_from_blocks(["Uses a | pipe", "and more"]) == (
        r"Uses a \| pipe and more"
    )
    assert table_cell_from_blocks(["- a list"]) is None
    assert table_cell_from_blocks(["```python\nx\n```"]) is None
    assert is_simple_block('{% link href="article://x" %}X{% /link %} text')
    assert not is_simple_block('{% alert status="info" %}')


def test_badge_kind_groups_member_kinds() -> None:
    assert badge_kind("class") == "class"
    assert badge_kind("exception") == "class"
    assert badge_kind("method") == "function"
    assert badge_kind("class method") == "function"
    assert badge_kind("function") == "function"
    assert badge_kind("constant") == "data"
    assert badge_kind("property") == "data"


def test_split_annotated_unwraps_pydantic_fields() -> None:
    import ast

    node = ast.parse(
        "Annotated[Name | None, Field(description='Name of it.', title='Name')]",
        mode="eval",
    ).body
    assert split_annotated(node) == ("Name | None", "Name of it.")
    assert split_annotated(ast.parse("int | None", mode="eval").body) == (
        "int | None",
        "",
    )
    assert split_annotated(None) == ("", "")


def test_heading_ids_survive_url_encoding() -> None:
    from urllib.parse import quote

    anchor = build_heading_id("box", "Module Attributes", "CURRENT_STATUSES")
    assert anchor == "box-Module-Attributes-CURRENT_STATUSES"
    assert quote(anchor, safe="") == anchor
    assert build_heading_id("mod", "Classes", "Foo", "__init__") == (
        "mod-Classes-Foo-__init__"
    )
    assert heading_anchor("a-b") == ' {% id="a-b" %}'
    assert heading_anchor("") == ""


def test_inline_code_wraps_member_names() -> None:
    assert inline_code("__init__") == "`__init__`"


def test_export_includes_explicit_private_module_and_annotated_metadata(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    package_dir = tmp_path / "sample_pkg"
    package_dir.mkdir()
    (package_dir / "__init__.py").write_text(
        '''"""Public package docs."""

DEFAULTS: tuple[int, ...] = (1, 2)
"""Default values."""


class Base:
    """Base class."""


class Widget(Base):
    """A widget.

    Attributes:
        size: Size in pixels.
    """

    size: int

    def run(self, count: int, label: str = "x") -> bool:
        """Run the widget.

        Args:
            count: How many times.
            label: Display label.

        Returns:
            Whether it ran.
        """
        return True


def public_function(value: int) -> int:
    """Return the supplied value."""
    return value
''',
        encoding="utf-8",
    )
    (package_dir / "__main__.py").write_text(
        '''"""Command-line interface."""

from typing import Annotated

def command(
    force: Annotated[
        bool,
        Parameter(alias="-f", negative=""),
    ] = False,
) -> None:
    """Run the command.

    Args:
        force: Run even when the destination exists.
    """
''',
        encoding="utf-8",
    )
    data_dir = package_dir / "data"
    data_dir.mkdir()
    (data_dir / "__init__.py").write_text('"""Data helpers."""\n', encoding="utf-8")
    output_dir = tmp_path / "export"
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        "sys.argv",
        [
            "export_pydoctor_reference.py",
            "--package",
            "sample_pkg",
            "--source-root",
            str(tmp_path),
            "--source-path",
            str(package_dir),
            "--project-name",
            "Sample",
            "--article-root",
            "docs.sample",
            "--output-dir",
            str(output_dir),
            "--source-ref",
            "v1.2.3",
            "--source-sha",
            "a" * 40,
            "--include-module",
            "sample_pkg.__main__",
            "--page-title",
            "sample_pkg.__main__=CLI reference",
            "--strict",
        ],
    )

    exporter.main()

    reference_root = output_dir
    package_page = (reference_root / "_index.mdoc").read_text(encoding="utf-8")
    cli_page = (reference_root / "__main__.mdoc").read_text(encoding="utf-8")
    navigation = (reference_root / "_data.toml").read_text(encoding="utf-8")

    assert "# Sample API Reference" in package_page
    assert "Source version: `v1.2.3` (commit `" + "a" * 40 + "`)" in package_page
    assert "public_function" in package_page
    assert "# CLI reference" in cli_page
    assert "def command(" in cli_page
    assert '### {% badge kind="function" %}function{% /badge %} `command`' in cli_page
    assert "| Name | Type | Description | Default |" in cli_page
    assert "## Module Attributes" in package_page
    assert "`DEFAULTS`" in package_page
    assert "DEFAULTS: tuple[int, ...] = (1, 2)" in package_page
    assert "## Classes" in package_page
    assert "class Widget(Base)" in package_page
    assert '#### {% badge kind="function" %}method{% /badge %} `run`' in package_page
    assert "**Methods**" in package_page
    assert "| `size` | `int` | Size in pixels. |" in package_page
    assert "Run even when the destination exists." in cli_page
    assert '"__main__"' in navigation
    assert '"data"' in navigation
    assert (reference_root / "data" / "_index.mdoc").is_file()


def test_export_links_unrendered_dunder_to_its_class(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    package_dir = tmp_path / "sample_pkg"
    package_dir.mkdir()
    (package_dir / "__init__.py").write_text(
        '''"""Public package docs."""

from typing import Protocol


class Selector(Protocol):
    """Decide whether a rule applies."""

    def __call__(self, name: str) -> bool:
        """Check one name."""
        ...


def build() -> None:
    """Build a selector with the arguments of `Selector.__call__`."""
''',
        encoding="utf-8",
    )
    output_dir = tmp_path / "export"
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        "sys.argv",
        [
            "export_pydoctor_reference.py",
            "--package",
            "sample_pkg",
            "--source-root",
            str(tmp_path),
            "--source-path",
            str(package_dir),
            "--project-name",
            "Sample",
            "--article-root",
            "docs.sample",
            "--output-dir",
            str(output_dir),
            "--strict",
        ],
    )

    exporter.main()

    page = (output_dir / "_index.mdoc").read_text(encoding="utf-8")
    # Class sections leave out __call__, so the link must target the class.
    assert "`__call__`" not in page
    class_id = build_heading_id("Sample API Reference", "Classes", "Selector")
    assert f'{{% id="{class_id}" %}}' in page
    assert f'scroll-to="{class_id}" %}}Selector.__call__' in page
    assert "Selector-__call__" not in page


def test_parse_dotted_names_rejects_modules_outside_package() -> None:
    with pytest.raises(SystemExit, match="must be inside sample_pkg"):
        exporter.parse_dotted_names(
            ["other_pkg.cli"],
            option_name="--include-module",
            package="sample_pkg",
        )


def test_strict_export_fails_on_render_time_pydoctor_diagnostics(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    package_dir = tmp_path / "sample_pkg"
    package_dir.mkdir()
    (package_dir / "__init__.py").write_text(
        '''def public_function() -> None:
    """Reference an unresolved `missing_target`."""
''',
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        "sys.argv",
        [
            "export_pydoctor_reference.py",
            "--package",
            "sample_pkg",
            "--source-root",
            str(tmp_path),
            "--source-path",
            str(package_dir),
            "--project-name",
            "Sample",
            "--article-root",
            "docs.sample",
            "--output-dir",
            str(tmp_path / "export"),
            "--strict",
        ],
    )

    with pytest.raises(SystemExit, match="pydoctor emitted warnings"):
        exporter.main()


def test_output_dir_is_the_exact_reference_tree(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    package_dir = tmp_path / "sample_pkg"
    package_dir.mkdir()
    (package_dir / "__init__.py").write_text(
        '"""Sample package."""\n', encoding="utf-8"
    )
    output_dir = tmp_path / "generated-reference"
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        "sys.argv",
        [
            "export_pydoctor_reference.py",
            "--package",
            "sample_pkg",
            "--source-root",
            str(tmp_path),
            "--source-path",
            str(package_dir),
            "--project-name",
            "Sample",
            "--article-root",
            "docs.sample",
            "--output-dir",
            str(output_dir),
        ],
    )

    exporter.main()

    assert (output_dir / "_index.mdoc").is_file()
    assert not (output_dir / "reference").exists()
