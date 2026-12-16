"""Export pydoctor API docs as native docs-content files."""

from __future__ import annotations

import argparse
import ast
import html
import io
import logging
import re
import shutil
from collections import defaultdict
from collections.abc import Iterator
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

try:
    from pydoctor import astutils, driver, epydoc2stan, model, options
    from twisted.web.template import flattenString
except ImportError as exc:  # pragma: no cover - exercised via require_pydoctor
    astutils = driver = epydoc2stan = model = options = flattenString = None
    PYDOCTOR_IMPORT_ERROR: ImportError | None = exc
else:  # pragma: no cover - depends on optional dependency
    PYDOCTOR_IMPORT_ERROR = None

if TYPE_CHECKING:  # pragma: no cover - typing only
    from pydoctor import model as pydoctor_model

DEFAULT_SIDEBAR_NAME = "API Reference"
SIGNATURE_MAX_WIDTH = 88
SECTION_RANKS = {
    "Classes": 0,
    "Functions": 1,
    "Methods": 1,
    "Attributes": 2,
    "Module Attributes": 2,
    "Members": 3,
}
# Inside a class, Ultralytics-style summary tables lead with data members.
CLASS_SECTION_RANKS = {
    "Attributes": 0,
    "Properties": 1,
    "Methods": 2,
}
FIELD_TABLE_TITLES = {
    "Parameters": "Args",
    "Keyword Parameters": "Keyword Args",
}
TYPE_ONLY_FIELD_HEADINGS = {"Returns", "Return", "Yields", "Raises"}
ARGUMENT_FIELD_HEADINGS = {"Parameters", "Keyword Parameters"}


@dataclass(frozen=True)
class ExportConfig:
    package: str
    source_root: Path
    source_path: Path
    project_name: str
    article_root: str
    output_dir: Path
    include_modules: tuple[str, ...]
    page_titles: dict[str, str]
    source_ref: str | None
    source_sha: str | None
    strict: bool


@dataclass(frozen=True)
class PageTarget:
    rel_path: PurePosixPath
    article_path: str
    page_title: str
    scroll_id: str | None = None


@dataclass(frozen=True)
class NavNode:
    child_name: str
    obj: pydoctor_model.Documentable


@dataclass(frozen=True)
class RenderResult:
    content: str
    unresolved_targets: tuple[str, ...] = ()


@dataclass
class IssueReporter:
    strict: bool
    seen_issues: set[tuple[str, str, str]] = field(default_factory=set)

    def report_pydoctor_output(self, stdout: str, stderr: str) -> None:
        messages = [line.strip() for line in (stdout + "\n" + stderr).splitlines()]
        warning_lines = [line for line in messages if line]
        if not warning_lines:
            return

        joined = "\n".join(f"  {line}" for line in warning_lines)
        if self.strict:
            raise SystemExit(f"pydoctor emitted warnings or diagnostics:\n{joined}")

        logging.warning("pydoctor emitted warnings or diagnostics:\n%s", joined)

    def report_unresolved_targets(
        self,
        *,
        owner_name: str,
        page_path: PurePosixPath,
        targets: tuple[str, ...],
    ) -> None:
        for target in sorted(set(targets)):
            issue = ("unresolved-link", owner_name, target)
            if issue in self.seen_issues:
                continue
            self.seen_issues.add(issue)
            message = (
                f"Unresolved API reference in {owner_name} "
                f"({page_path.as_posix()}): {target}"
            )
            if self.strict:
                raise SystemExit(message)
            logging.warning(message)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

    args = parse_args()
    workspace_root = Path.cwd().resolve()
    config = build_config(args)
    reference_root = config.output_dir
    reporter = IssueReporter(strict=config.strict)

    validate_output_path(reference_root, workspace_root)
    clean_output(reference_root)
    system = build_system(config, reporter)
    render_stdout = io.StringIO()
    with redirect_stdout(render_stdout):
        pages = collect_export_pages(system, config)
        page_lookup = build_page_lookup(system, pages, config)
        page_members = build_page_members(system, pages, config)
        nav_tree = build_nav_tree(pages, config)

        write_navigation_files(reference_root, nav_tree)
        for page in pages:
            write_page(
                reference_root,
                page,
                page_lookup,
                page_members,
                nav_tree,
                config,
                reporter,
            )
    reporter.report_pydoctor_output(render_stdout.getvalue(), "")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Generate docs-content .mdoc pages and _data.toml files from "
            "pydoctor metadata."
        )
    )
    parser.add_argument(
        "--package",
        required=True,
        help=('Dotted package or module name to export, for example "hubai_sdk".'),
    )
    parser.add_argument(
        "--source-root",
        type=Path,
        required=True,
        help="Root directory of the cloned package source checkout.",
    )
    parser.add_argument(
        "--source-path",
        type=Path,
        required=True,
        help=(
            "Path to the package or module inside --source-root that pydoctor "
            "will document."
        ),
    )
    parser.add_argument(
        "--project-name",
        required=True,
        help="Display name shown in page titles and root index.",
    )
    parser.add_argument(
        "--article-root",
        required=True,
        help=(
            "Article route prefix used for internal docs-content links, "
            'for example "software-v3.ai-inference.model-source.training.'
            'luxonis-ml".'
        ),
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        required=True,
        help=(
            "Exact staging directory for the generated reference tree. Its "
            "existing contents are replaced."
        ),
    )
    parser.add_argument(
        "--include-module",
        action="append",
        default=[],
        metavar="DOTTED_MODULE",
        help=(
            "Include an otherwise-private module as an API page. May be "
            "repeated. The module must be inside --package."
        ),
    )
    parser.add_argument(
        "--page-title",
        action="append",
        default=[],
        metavar="DOTTED_NAME=TITLE",
        help=(
            "Override the display title of an exported package or module. "
            "May be repeated."
        ),
    )
    parser.add_argument(
        "--source-ref",
        help="Optional release tag or commit selected for this export.",
    )
    parser.add_argument(
        "--source-sha",
        help="Optional immutable commit SHA selected for this export.",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help=(
            "Stop the export on any pydoctor diagnostic or unresolved "
            "internal API reference."
        ),
    )
    return parser.parse_args()


def build_config(args: argparse.Namespace) -> ExportConfig:
    source_root = args.source_root.resolve()
    source_path = args.source_path.resolve()
    if not source_root.is_dir():
        raise SystemExit(f"Source root is not a directory: {source_root}")
    if not source_path.exists():
        raise SystemExit(f"Source path does not exist: {source_path}")
    if not source_path.is_relative_to(source_root):
        raise SystemExit(
            "Source path must be inside --source-root: "
            f"{source_path} is outside {source_root}"
        )

    include_modules = parse_dotted_names(
        args.include_module,
        option_name="--include-module",
        package=args.package,
    )
    page_titles = parse_page_titles(args.page_title, args.package)

    return ExportConfig(
        package=args.package,
        source_root=source_root,
        source_path=source_path,
        project_name=args.project_name,
        article_root=args.article_root.strip("."),
        output_dir=args.output_dir.resolve(),
        include_modules=include_modules,
        page_titles=page_titles,
        source_ref=optional_value(args.source_ref),
        source_sha=optional_value(args.source_sha),
        strict=args.strict,
    )


def optional_value(value: str | None) -> str | None:
    return value.strip() if value and value.strip() else None


def parse_dotted_names(
    values: list[str],
    *,
    option_name: str,
    package: str,
) -> tuple[str, ...]:
    names: list[str] = []
    for value in values:
        name = value.strip()
        if not re.fullmatch(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*", name):
            raise SystemExit(f"Invalid dotted name for {option_name}: {value}")
        if name != package and not name.startswith(f"{package}."):
            raise SystemExit(f"{option_name} target must be inside {package}: {name}")
        if name not in names:
            names.append(name)
    return tuple(names)


def parse_page_titles(values: list[str], package: str) -> dict[str, str]:
    page_titles: dict[str, str] = {}
    for value in values:
        name, separator, title = value.partition("=")
        if not separator or not title.strip():
            raise SystemExit(
                f"--page-title must use the form DOTTED_NAME=TITLE: {value}"
            )
        dotted_name = parse_dotted_names(
            [name],
            option_name="--page-title",
            package=package,
        )[0]
        page_titles[dotted_name] = title.strip()
    return page_titles


def validate_output_path(reference_root: Path, workspace_root: Path) -> None:
    if reference_root == reference_root.parent:
        raise SystemExit("Refusing to use the filesystem root as export output.")
    blocked_paths = {
        workspace_root: "Refusing to use the workspace root as export output.",
        workspace_root.parent: (
            "Refusing to use the parent of the workspace as export output."
        ),
    }
    if message := blocked_paths.get(reference_root):
        raise SystemExit(message)


def clean_output(reference_root: Path) -> None:
    if reference_root.exists():
        shutil.rmtree(reference_root)
    reference_root.mkdir(parents=True, exist_ok=True)


def require_pydoctor() -> None:
    if PYDOCTOR_IMPORT_ERROR is None:
        return
    raise SystemExit(
        "This script requires pydoctor and its dependencies. "
        "Install them with: python3 -m pip install 'pydoctor~=25.10'"
    ) from PYDOCTOR_IMPORT_ERROR


def build_system(
    config: ExportConfig,
    reporter: IssueReporter,
) -> pydoctor_model.System:
    require_pydoctor()
    assert options is not None
    assert driver is not None

    option_args = [
        "--docformat=google",
        "--project-name",
        config.project_name,
        "--project-base-dir",
        str(config.source_root),
        str(config.source_path),
    ]

    opts = options.Options.from_args(option_args)
    opts.verbosity = -1
    stdout = io.StringIO()
    stderr = io.StringIO()
    with (
        patched_pydoctor_annotation_parser(),
        redirect_stdout(stdout),
        redirect_stderr(stderr),
    ):
        system = driver.get_system(opts)
    reporter.report_pydoctor_output(stdout.getvalue(), stderr.getvalue())
    return system


@contextmanager
def patched_pydoctor_annotation_parser() -> Iterator[None]:
    """Prevent pydoctor from parsing ``Annotated`` metadata as types.

    Pydoctor recursively parses every string inside an annotation as a
    forward reference. PEP 593 metadata is arbitrary runtime data, however,
    so strings nested in ``Annotated[T, metadata]`` must be left untouched.
    """

    assert astutils is not None
    original_parser = astutils._AnnotationStringParser

    class AnnotationStringParser(original_parser):
        def visit_Subscript(self, node: ast.Subscript) -> ast.Subscript:
            value = self.visit(node.value)
            is_annotated = (
                isinstance(value, ast.Name) and value.id == "Annotated"
            ) or (isinstance(value, ast.Attribute) and value.attr == "Annotated")
            if is_annotated and isinstance(node.slice, ast.Tuple) and node.slice.elts:
                annotated_type = self.visit(node.slice.elts[0])
                slice_node = ast.copy_location(
                    ast.Tuple(
                        elts=[annotated_type, *node.slice.elts[1:]],
                        ctx=node.slice.ctx,
                    ),
                    node.slice,
                )
                return ast.copy_location(
                    ast.Subscript(
                        value=value,
                        slice=slice_node,
                        ctx=node.ctx,
                    ),
                    node,
                )
            return super().visit_Subscript(node)

    astutils._AnnotationStringParser = AnnotationStringParser
    try:
        yield
    finally:
        astutils._AnnotationStringParser = original_parser


def collect_export_pages(
    system: pydoctor_model.System,
    config: ExportConfig,
) -> list[pydoctor_model.Documentable]:
    assert model is not None
    included_modules = set(config.include_modules)
    invalid_modules = [
        name
        for name in config.include_modules
        if not isinstance(system.allobjects.get(name), model.Module)
    ]
    if invalid_modules:
        joined = ", ".join(invalid_modules)
        raise SystemExit(
            f"Included module(s) were not found in the pydoctor system: {joined}"
        )

    pages = [
        obj
        for obj in system.allobjects.values()
        if (
            obj.fullName() == config.package
            or obj.fullName().startswith(f"{config.package}.")
        )
        and (
            obj.privacyClass is model.PrivacyClass.PUBLIC
            or obj.fullName() in included_modules
        )
        and obj.documentation_location is model.DocLocation.OWN_PAGE
        and isinstance(obj, (model.Package, model.Module))
    ]
    return sorted(pages, key=page_sort_key)


def page_sort_key(
    obj: pydoctor_model.Documentable,
) -> tuple[int, int, str, str]:
    return (
        len(obj.fullName().split(".")),
        kind_rank(obj),
        obj.name.lower(),
        obj.fullName(),
    )


def kind_rank(obj: pydoctor_model.Documentable) -> int:
    assert model is not None
    if isinstance(obj, model.Package):
        return 0
    if isinstance(obj, model.Module):
        return 1
    if isinstance(obj, model.Class):
        return 2
    return 3


def build_page_lookup(
    system: pydoctor_model.System,
    pages: list[pydoctor_model.Documentable],
    config: ExportConfig,
) -> dict[str, PageTarget]:
    assert model is not None
    page_paths = {page.fullName(): rel_page_path(page, config) for page in pages}
    page_objects = {page.fullName(): page for page in pages}
    source_pages = build_source_page_lookup(pages)
    page_assignments: list[
        tuple[pydoctor_model.Documentable, pydoctor_model.Documentable]
    ] = []
    lookup: dict[str, PageTarget] = {}

    for obj in system.allobjects.values():
        if obj.fullName() != config.package and not obj.fullName().startswith(
            f"{config.package}."
        ):
            continue
        if (
            obj.privacyClass is not model.PrivacyClass.PUBLIC
            and obj.fullName() not in config.include_modules
        ):
            continue

        page_obj = export_page_for_object(obj, page_objects, source_pages)
        if page_obj is None:
            continue
        page_assignments.append((obj, page_obj))
        target_path = page_paths[page_obj.fullName()]

        lookup[obj.fullName()] = PageTarget(
            rel_path=target_path,
            article_path=article_path_for_object(page_obj, config),
            page_title=page_title(page_obj, config),
        )

    for obj, page_obj in page_assignments:
        name = obj.fullName()
        if name == page_obj.fullName():
            continue
        target = lookup[name]
        lookup[name] = PageTarget(
            rel_path=target.rel_path,
            article_path=target.article_path,
            page_title=target.page_title,
            scroll_id=scroll_id_for_object(page_obj, obj, lookup, config),
        )

    return lookup


def build_page_members(
    system: pydoctor_model.System,
    pages: list[pydoctor_model.Documentable],
    config: ExportConfig,
) -> dict[str, list[pydoctor_model.Documentable]]:
    assert model is not None
    page_objects = {page.fullName(): page for page in pages}
    source_pages = build_source_page_lookup(pages)
    members: dict[str, list[pydoctor_model.Documentable]] = {
        page.fullName(): [] for page in pages
    }

    for obj in system.allobjects.values():
        if obj.fullName() != config.package and not obj.fullName().startswith(
            f"{config.package}."
        ):
            continue
        if (
            obj.privacyClass is not model.PrivacyClass.PUBLIC
            and obj.fullName() not in config.include_modules
        ):
            continue

        page_obj = export_page_for_object(obj, page_objects, source_pages)
        if page_obj is None or obj is page_obj:
            continue

        parent_page = None
        if obj.parent is not None:
            parent_page = export_page_for_object(obj.parent, page_objects, source_pages)
        # Direct children of a module/package belong on that page.  Only
        # descendants of those children (for example, class methods) must be
        # omitted here: they are rendered recursively with their owner and
        # would otherwise be duplicated on the module/package page.
        if parent_page is page_obj and obj.parent is not page_obj:
            continue

        members[page_obj.fullName()].append(obj)

    for page_members in members.values():
        page_members.sort(key=member_sort_key)
    return members


def build_source_page_lookup(
    pages: list[pydoctor_model.Documentable],
) -> dict[Path, pydoctor_model.Documentable]:
    source_pages: dict[Path, pydoctor_model.Documentable] = {}
    for page in pages:
        source_path = getattr(page, "source_path", None)
        if source_path is None:
            continue
        source_pages[Path(source_path).resolve()] = page
    return source_pages


def export_page_for_object(
    obj: pydoctor_model.Documentable,
    page_objects: dict[str, pydoctor_model.Documentable],
    source_pages: dict[Path, pydoctor_model.Documentable],
) -> pydoctor_model.Documentable | None:
    source_path = getattr(obj, "source_path", None)
    if source_path is not None:
        source_page = source_pages.get(Path(source_path).resolve())
        if source_page is not None:
            return source_page

    current: pydoctor_model.Documentable | None = obj
    while current is not None:
        page_obj = page_objects.get(current.fullName())
        if page_obj is not None:
            return page_obj
        current = current.parent
    return None


def build_nav_tree(
    pages: list[pydoctor_model.Documentable], config: ExportConfig
) -> dict[PurePosixPath, list[NavNode]]:
    nav: dict[PurePosixPath, list[NavNode]] = defaultdict(list)
    for page in pages:
        if page.fullName() == config.package:
            continue
        page_path = rel_page_path(page, config)
        parent_dir = page_path.parent
        if model is not None and isinstance(page, model.Package):
            parent_dir = parent_dir.parent
        nav[parent_dir].append(
            NavNode(
                child_name=child_route_name(page),
                obj=page,
            )
        )

    for nodes in nav.values():
        nodes.sort(key=lambda node: child_sort_key(node.obj, node.child_name))

    return nav


def child_sort_key(
    obj: pydoctor_model.Documentable,
    child_name: str,
) -> tuple[int, str, str]:
    return (kind_rank(obj), child_name.lower(), child_name)


def write_navigation_files(
    reference_root: Path,
    nav_tree: dict[PurePosixPath, list[NavNode]],
) -> None:
    nav_tree[PurePosixPath()]
    for directory, nodes in nav_tree.items():
        fs_dir = reference_root / Path(*directory.parts)
        fs_dir.mkdir(parents=True, exist_ok=True)
        children = ", ".join(f'"{node.child_name}"' for node in nodes)
        sidebar = DEFAULT_SIDEBAR_NAME if not directory.parts else directory.name
        content = (
            f"children_order = [{children}]\n"
            f'sidebar_name = "{escape_toml_string(sidebar)}"\n'
        )
        (fs_dir / "_data.toml").write_text(content, encoding="utf-8")


def write_page(
    reference_root: Path,
    page_obj: pydoctor_model.Documentable,
    page_lookup: dict[str, PageTarget],
    page_members: dict[str, list[pydoctor_model.Documentable]],
    nav_tree: dict[PurePosixPath, list[NavNode]],
    config: ExportConfig,
    reporter: IssueReporter,
) -> None:
    rel_path = rel_page_path(page_obj, config)
    output_path = reference_root / Path(*rel_path.parts)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    sections = [
        frontmatter(page_obj, config),
        f"# {page_title(page_obj, config)}",
        "",
        f"Python API: `{page_obj.fullName()}`",
        "",
    ]
    if page_obj.fullName() == config.package:
        sections.extend(source_provenance(config))

    signature = render_signature(page_obj)
    if signature:
        sections.extend([signature, ""])

    page_markdown = render_markdown(
        page_obj,
        page_obj,
        page_lookup,
        rel_path,
        config,
        reporter,
        current_heading_level=1,
    )
    if page_markdown:
        sections.extend([page_markdown, ""])

    child_pages = nav_tree.get(rel_path.parent, [])
    direct_child_pages = [node for node in child_pages if node.obj.parent is page_obj]
    if direct_child_pages:
        sections.extend(["## Child Pages", ""])
        for node in direct_child_pages:
            sections.append(
                "- "
                + render_internal_link(
                    text=page_title(node.obj, config),
                    article_path=article_path_for_object(node.obj, config),
                )
            )
        sections.append("")

    member_sections = render_member_sections(
        page_obj,
        page_obj,
        page_lookup,
        page_members,
        rel_path,
        config,
        reporter,
        heading_level=2,
    )
    if should_render_empty_page_placeholder(
        page_markdown=page_markdown,
        has_child_pages=bool(direct_child_pages),
        member_sections=member_sections,
    ):
        sections.extend([empty_page_placeholder(page_obj), ""])
    sections.extend(member_sections)

    output_path.write_text("\n".join(sections).rstrip() + "\n", encoding="utf-8")


def source_provenance(config: ExportConfig) -> list[str]:
    if config.source_ref and config.source_sha:
        if config.source_ref == config.source_sha:
            return [f"Source commit: `{config.source_sha}`", ""]
        return [
            f"Source version: `{config.source_ref}` (commit `{config.source_sha}`)",
            "",
        ]
    if config.source_ref:
        return [f"Source version: `{config.source_ref}`", ""]
    if config.source_sha:
        return [f"Source commit: `{config.source_sha}`", ""]
    return []


def frontmatter(
    page_obj: pydoctor_model.Documentable,
    config: ExportConfig,
) -> str:
    description = f"Generated API reference for {page_obj.fullName()}."
    return "\n".join(
        [
            "---",
            f'title = "{escape_toml_string(page_title(page_obj, config))}"',
            f'description = "{escape_toml_string(description)}"',
            'layout = "article"',
            "---",
            "",
        ]
    )


def should_render_empty_page_placeholder(
    *,
    page_markdown: str,
    has_child_pages: bool,
    member_sections: list[str],
) -> bool:
    return (
        not page_markdown.strip()
        and not has_child_pages
        and not any(section.strip() for section in member_sections)
    )


def empty_page_placeholder(
    page_obj: pydoctor_model.Documentable,
) -> str:
    assert model is not None
    if isinstance(page_obj, model.Package):
        return "No package-level documentation provided."
    return "No module-level documentation provided."


def page_title(
    page_obj: pydoctor_model.Documentable,
    config: ExportConfig,
) -> str:
    if title := config.page_titles.get(page_obj.fullName()):
        return title
    if page_obj.fullName() == config.package:
        return f"{config.project_name} API Reference"
    return page_obj.name


def iter_page_members(
    owner: pydoctor_model.Documentable,
    page_obj: pydoctor_model.Documentable,
    page_lookup: dict[str, PageTarget],
    page_members: dict[str, list[pydoctor_model.Documentable]],
) -> list[pydoctor_model.Documentable]:
    assert model is not None
    if owner is page_obj:
        return page_members.get(page_obj.fullName(), [])

    contents = getattr(owner, "contents", {})
    page_path = page_lookup[page_obj.fullName()].rel_path
    members = [
        child
        for child in contents.values()
        if child.privacyClass is model.PrivacyClass.PUBLIC
        and page_lookup.get(child.fullName()) is not None
        and page_lookup[child.fullName()].rel_path == page_path
        and renders_in_owner_section(child.name)
    ]
    return sorted(members, key=member_sort_key)


def renders_in_owner_section(name: str) -> bool:
    """Whether a member nested in a class gets its own section there.

    ``__init__`` is the only underscore-named member that is rendered.
    """
    return not name.startswith("_") or name == "__init__"


def render_member_sections(
    owner: pydoctor_model.Documentable,
    page_obj: pydoctor_model.Documentable,
    page_lookup: dict[str, PageTarget],
    page_members: dict[str, list[pydoctor_model.Documentable]],
    current_page: PurePosixPath,
    config: ExportConfig,
    reporter: IssueReporter,
    *,
    heading_level: int,
) -> list[str]:
    """Render the members of a module or class.

    Module members are grouped under headings (``## Classes``) with a summary
    table followed by one section per member.  Class members are summarised in
    bold-labelled tables and their sections follow directly at
    ``heading_level``, matching the Ultralytics reference layout.
    """
    assert model is not None
    members = list(iter_page_members(owner, page_obj, page_lookup, page_members))
    groups = group_page_members(owner, members)
    owner_is_class = isinstance(owner, model.Class)

    def summary(group_members: list[pydoctor_model.Documentable]) -> str:
        return render_member_summary_table(
            group_members,
            page_obj,
            page_lookup,
            current_page,
            config,
            reporter,
        )

    def detail(member: pydoctor_model.Documentable, level: int) -> list[str]:
        return render_member_section(
            member,
            page_obj,
            page_lookup,
            page_members,
            current_page,
            config,
            reporter,
            heading_level=level,
        )

    sections: list[str] = []
    if owner_is_class:
        for heading, group_members in groups:
            sections.extend([f"**{heading}**", "", summary(group_members), ""])
        for _, group_members in groups:
            for member in group_members:
                if not is_table_only_member(member):
                    sections.extend(detail(member, heading_level))
        return sections

    for heading, group_members in groups:
        anchor = build_heading_id(
            page_title(page_obj, config),
            *heading_path_for_object(page_obj, owner, page_lookup),
            heading,
        )
        sections.extend(
            [
                f"{'#' * heading_level} {heading}{heading_anchor(anchor)}",
                "",
                summary(group_members),
                "",
            ]
        )
        for member in group_members:
            sections.extend(detail(member, heading_level + 1))
    return sections


def render_member_section(
    member: pydoctor_model.Documentable,
    page_obj: pydoctor_model.Documentable,
    page_lookup: dict[str, PageTarget],
    page_members: dict[str, list[pydoctor_model.Documentable]],
    current_page: PurePosixPath,
    config: ExportConfig,
    reporter: IssueReporter,
    *,
    heading_level: int,
) -> list[str]:
    sections = [
        member_heading_markdown(
            member,
            heading_level,
            anchor=scroll_id_for_object(page_obj, member, page_lookup, config),
        ),
        "",
    ]

    signature = (
        signature_text(member)
        or class_signature_text(member)
        or attribute_signature_text(member)
    )
    if signature:
        sections.extend([f"```python\n{signature}\n```", ""])

    sections.extend(
        [
            render_markdown(
                member,
                page_obj,
                page_lookup,
                current_page,
                config,
                reporter,
                current_heading_level=heading_level,
                parameter_defaults=signature_parameter_defaults(
                    signature_text(member)
                ),
            ),
            "",
        ]
    )
    sections.extend(
        render_member_sections(
            member,
            page_obj,
            page_lookup,
            page_members,
            current_page,
            config,
            reporter,
            heading_level=heading_level + 1,
        )
    )
    return sections


def member_heading_markdown(
    member: pydoctor_model.Documentable,
    heading_level: int,
    *,
    anchor: str = "",
) -> str:
    """Return ``### {% badge kind="function" %}method{% /badge %} `name` ``.

    ``anchor`` pins the heading id to the target that generated links use;
    without it the runtime would derive a flat id from the heading text.
    """
    label = member_kind_label(member)
    badge = f'{{% badge kind="{badge_kind(label)}" %}}{label}{{% /badge %}}'
    return (
        f"{'#' * heading_level} {badge} {inline_code(member.name)}"
        f"{heading_anchor(anchor)}"
    )


def badge_kind(label: str) -> str:
    """Map a member kind label to its badge colour group."""
    if label in {"class", "exception"}:
        return "class"
    if label.endswith(("function", "method")):
        return "function"
    return "data"


# pydoctor kinds collapsed into one badge label; others use their own name.
KIND_LABEL_ALIASES = {
    "INSTANCE_VARIABLE": "attribute",
    "CLASS_VARIABLE": "attribute",
    "SCHEMA_FIELD": "attribute",
    "INTERFACE": "class",
}


def member_kind_label(obj: pydoctor_model.Documentable) -> str:
    """Badge label such as ``class``, ``method``, ``property`` or ``constant``."""
    assert model is not None
    kind_name = getattr(getattr(obj, "kind", None), "name", None)
    if isinstance(kind_name, str) and kind_name:
        return KIND_LABEL_ALIASES.get(kind_name, kind_name.lower().replace("_", " "))
    if isinstance(obj, model.Class):
        return "class"
    if isinstance(obj, model.Function):
        return "method" if isinstance(obj.parent, model.Class) else "function"
    if isinstance(obj, model.Attribute):
        return "attribute"
    return "member"


def is_property(obj: pydoctor_model.Documentable) -> bool:
    return getattr(getattr(obj, "kind", None), "name", "") == "PROPERTY"


def is_table_only_member(obj: pydoctor_model.Documentable) -> bool:
    """Whether a class attribute is fully described by its summary table row.

    Plain class/instance attributes with a one-paragraph docstring render only
    as an Attributes table row; anything richer keeps its own section.
    """
    assert model is not None
    if not isinstance(obj, model.Attribute) or is_property(obj):
        return False
    if not isinstance(obj.parent, model.Class):
        return False
    docstring = (obj.docstring or "").strip()
    return not any(marker in docstring for marker in ("\n\n", "```", "::", ">>>"))


def render_member_summary_table(
    members: list[pydoctor_model.Documentable],
    page_obj: pydoctor_model.Documentable,
    page_lookup: dict[str, PageTarget],
    current_page: PurePosixPath,
    config: ExportConfig,
    reporter: IssueReporter,
) -> str:
    """Render a ``Name | [Type |] Description`` table linking to each member."""
    rows: list[tuple[str, str, str]] = []
    for member in members:
        name = inline_code(member.name)
        if not is_table_only_member(member):
            target = page_lookup.get(member.fullName())
            name = render_internal_link(
                text=name,
                article_path=(
                    target.article_path
                    if target is not None
                    else article_path_for_object(page_obj, config)
                ),
                scroll_to=scroll_id_for_object(page_obj, member, page_lookup, config),
            )
        description = render_markdown(
            member,
            page_obj,
            page_lookup,
            current_page,
            config,
            reporter,
            current_heading_level=6,
        )
        if is_table_only_member(member):
            cell = table_cell_from_blocks(split_markdown_blocks(description))
        else:
            cell = summary_cell(description)
        annotation, field_description = split_annotated(
            getattr(member, "annotation", None)
        )
        if not cell and field_description:
            cell = escape_table_cell(" ".join(field_description.split()))
        type_cell = escape_table_cell(inline_code(annotation)) if annotation else ""
        rows.append((name, type_cell, cell or ""))

    if any(type_cell for _, type_cell, _ in rows):
        return markdown_table(
            ["Name", "Type", "Description"],
            [list(row) for row in rows],
        )
    return markdown_table(
        ["Name", "Description"],
        [[name, description] for name, _, description in rows],
    )


def markdown_table(header: list[str], rows: list[list[str]]) -> str:
    lines = [
        "| " + " | ".join(header) + " |",
        "| " + " | ".join(["---"] * len(header)) + " |",
    ]
    for row in rows:
        lines.append("| " + " | ".join(row) + " |")
    return "\n".join(lines)


def split_markdown_blocks(markdown: str) -> list[str]:
    return [block for block in re.split(r"\n{2,}", markdown.strip()) if block]


def is_simple_block(block: str) -> bool:
    """Whether a rendered block can live inside a single table cell."""
    stripped = block.lstrip()
    if re.match(r"\{%(?!\s*/?link\b)", stripped):
        return False  # block-level tag such as an alert
    return not (stripped.startswith(("```", "|", "#", ">")) or is_list_block(stripped))


def table_cell_from_blocks(blocks: list[str]) -> str | None:
    if not all(is_simple_block(block) for block in blocks):
        return None
    return escape_table_cell(" ".join(" ".join(blocks).split()))


def summary_cell(markdown: str) -> str:
    """First paragraph of a member description, flattened for a table cell."""
    blocks = split_markdown_blocks(markdown)
    if not blocks or not is_simple_block(blocks[0]):
        return ""
    return table_cell_from_blocks(blocks[:1]) or ""


def member_sort_key(obj: pydoctor_model.Documentable) -> tuple[int, str, str]:
    return (member_group_rank(obj), obj.name.lower(), obj.fullName())


def member_group_rank(obj: pydoctor_model.Documentable) -> int:
    assert model is not None
    if isinstance(obj, model.Class):
        return 0
    if isinstance(obj, model.Function):
        return 1
    if isinstance(obj, model.Attribute):
        return 2
    return 3


def group_page_members(
    page_obj: pydoctor_model.Documentable,
    members: list[pydoctor_model.Documentable],
) -> list[tuple[str, list[pydoctor_model.Documentable]]]:
    assert model is not None
    groups: dict[str, list[pydoctor_model.Documentable]] = defaultdict(list)
    for member in members:
        groups[member_heading(page_obj, member)].append(member)

    ranks = CLASS_SECTION_RANKS if isinstance(page_obj, model.Class) else SECTION_RANKS
    ordered_headings = sorted(
        groups,
        key=lambda heading: (
            ranks.get(heading, 99),
            heading.lower(),
        ),
    )
    return [(heading, groups[heading]) for heading in ordered_headings]


def member_heading(
    owner: pydoctor_model.Documentable,
    member: pydoctor_model.Documentable,
) -> str:
    assert model is not None
    if isinstance(member, model.Class):
        return "Classes"
    if isinstance(member, model.Function):
        if isinstance(owner, model.Class):
            return "Methods"
        return "Functions"
    if isinstance(member, model.Attribute):
        if isinstance(owner, model.Class):
            return "Properties" if is_property(member) else "Attributes"
        # Distinguish module-level attributes from the "Attributes" section
        # rendered under each class on the same page.
        return "Module Attributes"
    return "Members"


def section_rank(heading: str) -> int:
    return SECTION_RANKS.get(heading, 99)


def render_signature(
    obj: pydoctor_model.Documentable,
) -> str:
    signature = signature_text(obj)
    return f"```python\n{signature}\n```" if signature else ""


def signature_text(
    obj: pydoctor_model.Documentable,
) -> str:
    assert epydoc2stan is not None
    assert model is not None
    if not isinstance(obj, model.Function):
        return ""

    parsed = epydoc2stan.get_parsed_signature(obj)
    if parsed is None:
        return ""

    signature_html = flatten_to_html(parsed.to_stan(obj.docstring_linker))
    signature = normalize_text(extract_text_content(signature_html))
    if not signature:
        return ""

    return format_function_signature(
        name=obj.name,
        full_name=obj.fullName(),
        signature=signature,
    )


def class_signature_text(
    obj: pydoctor_model.Documentable,
) -> str:
    """Render ``class Name(Base, ...)`` for a class."""
    assert model is not None
    if not isinstance(obj, model.Class):
        return ""

    bases: list[str] = []
    for base in getattr(obj, "rawbases", None) or getattr(obj, "bases", None) or []:
        if isinstance(base, tuple):
            base = base[0]
        if isinstance(base, ast.AST):
            base = unparse_expression(base)
        if isinstance(base, str) and base and base not in {"object", "builtins.object"}:
            bases.append(base)
    return format_class_signature(obj.name, bases)


def format_class_signature(name: str, bases: list[str]) -> str:
    if not bases:
        return f"class {name}"
    return wrap_bracketed(f"class {name}({', '.join(bases)})")


def attribute_signature_text(
    obj: pydoctor_model.Documentable,
) -> str:
    """Render ``name: annotation = value`` for an attribute when known."""
    assert model is not None
    if not isinstance(obj, model.Attribute):
        return ""

    annotation, _ = split_annotated(getattr(obj, "annotation", None))
    value = None if is_property(obj) else unparse_expression(getattr(obj, "value", None))
    return format_attribute_signature(obj.name, annotation, value)


def format_attribute_signature(
    name: str,
    annotation: str | None,
    value: str | None,
) -> str:
    if not annotation and not value:
        return ""

    declaration = name
    if annotation:
        declaration = f"{declaration}: {annotation}"
    if not value:
        return declaration

    rendered = wrap_bracketed(f"{declaration} = {value}", search_from=len(declaration))
    # Large literals (lookup tables, long strings) add noise rather than
    # information; keep the declaration and elide the value.
    if rendered.count("\n") > 12:
        return f"{declaration} = ..."
    return rendered


def signature_parameter_defaults(signature: str) -> dict[str, str | None] | None:
    """Map each parameter of a ``def`` signature to its default.

    ``None`` marks a required parameter and ``""`` a variadic one.  Returns
    ``None`` when the text is not a function signature.
    """
    if not signature:
        return None
    open_index = signature.find("(")
    if open_index < 0:
        return None
    close_index = matching_bracket_index(signature, open_index)
    if close_index is None:
        return None

    defaults: dict[str, str | None] = {}
    for item in split_top_level(signature[open_index + 1 : close_index]):
        if item in {"/", "*"}:
            continue
        if item.startswith("*"):
            defaults[item.lstrip("*").split(":")[0].strip()] = ""
            continue
        equals = top_level_assignment_index(item)
        head = item if equals is None else item[:equals]
        name = head.split(":")[0].strip()
        defaults[name] = None if equals is None else item[equals + 1 :].strip()
    return defaults


def top_level_assignment_index(code: str) -> int | None:
    depth = 0
    quote: str | None = None
    index = 0
    while index < len(code):
        char = code[index]
        if quote:
            if char == "\\":
                index += 1
            elif char == quote:
                quote = None
        elif char in "'\"":
            quote = char
        elif char in "([{":
            depth += 1
        elif char in ")]}":
            depth -= 1
        elif (
            char == "="
            and depth == 0
            and code[index + 1 : index + 2] != "="
            and code[index - 1 : index] not in {"=", "!", "<", ">"}
        ):
            return index
        index += 1
    return None


def split_annotated(node: object) -> tuple[str, str]:
    """Return ``(type, description)`` for an attribute annotation.

    ``Annotated[T, Field(description="...")]`` (pydantic models) is shown as
    ``T``; the metadata's ``description`` is returned for use when the
    attribute has no docstring of its own.
    """
    if not isinstance(node, ast.Subscript):
        return unparse_expression(node), ""
    target = unparse_expression(node.value)
    if target.rsplit(".", 1)[-1] != "Annotated" or not isinstance(node.slice, ast.Tuple):
        return unparse_expression(node), ""
    elements = node.slice.elts
    if not elements:
        return unparse_expression(node), ""
    description = ""
    for metadata in elements[1:]:
        if not isinstance(metadata, ast.Call):
            continue
        for keyword in metadata.keywords:
            if (
                keyword.arg == "description"
                and isinstance(keyword.value, ast.Constant)
                and isinstance(keyword.value.value, str)
            ):
                description = keyword.value.value
    return unparse_expression(elements[0]), description


def unparse_expression(node: object) -> str:
    if not isinstance(node, ast.AST):
        return ""
    try:
        return ast.unparse(node)
    except Exception:  # pragma: no cover - defensive against odd ASTs
        return ""


def inline_code(text: str) -> str:
    fence = "``" if "`" in text else "`"
    padding = " " if text.startswith("`") or text.endswith("`") else ""
    return f"{fence}{padding}{text}{padding}{fence}"


def render_markdown(
    obj: pydoctor_model.Documentable,
    page_obj: pydoctor_model.Documentable,
    page_lookup: dict[str, PageTarget],
    current_page: PurePosixPath,
    config: ExportConfig,
    reporter: IssueReporter,
    *,
    current_heading_level: int,
    parameter_defaults: dict[str, str | None] | None = None,
) -> str:
    assert epydoc2stan is not None
    rendered_html = restore_code_block_languages(
        flatten_to_html(epydoc2stan.format_docstring(obj)),
        obj.docstring or "",
    )

    render_result = render_docstring_html(
        rendered_html,
        page_lookup=page_lookup,
        current_page_title=(
            page_lookup[obj.fullName()].page_title
            if obj.fullName() in page_lookup
            else page_title(page_obj, config)
        ),
        current_article_path=(
            page_lookup[obj.fullName()].article_path
            if obj.fullName() in page_lookup
            else article_path_for_object(page_obj, config)
        ),
        current_heading_path=heading_path_for_object(page_obj, obj, page_lookup),
        current_heading_level=current_heading_level,
        parameter_defaults=parameter_defaults,
    )

    reporter.report_unresolved_targets(
        owner_name=obj.fullName(),
        page_path=current_page,
        targets=render_result.unresolved_targets,
    )
    return render_result.content


def flatten_to_html(stan: object) -> str:
    assert flattenString is not None
    return flattenString(None, stan).result.decode()


def restore_code_block_languages(source: str, raw_docstring: str) -> str:
    languages = extract_code_block_languages(raw_docstring)
    parser = PreCodeBlockRewriter(languages)
    parser.feed(source)
    parser.close()
    return parser.rendered()


def extract_code_block_languages(raw_docstring: str) -> list[str]:
    lines = raw_docstring.splitlines()
    languages: list[str] = []
    i = 0
    while i < len(lines):
        stripped = lines[i].lstrip()

        directive_lang = parse_code_directive_language(stripped)
        if directive_lang is not None:
            languages.append(directive_lang)
            i = skip_directive_block(lines, i)
            continue

        if stripped.startswith(">>>"):
            languages.append("pycon")
            block_indent = leading_spaces(lines[i])
            i += 1
            while i < len(lines):
                raw_line = lines[i]
                candidate = raw_line.lstrip()
                if candidate == "":
                    i += 1
                    continue
                if leading_spaces(raw_line) < block_indent:
                    break
                i += 1
            continue

        i += 1

    return languages


def parse_code_directive_language(line: str) -> str | None:
    if line.startswith(".. python::"):
        return "python"

    for prefix in (".. code-block::", ".. code::"):
        if line.startswith(prefix):
            language = line.removeprefix(prefix).strip()
            return language or "text"

    return None


def skip_directive_block(lines: list[str], start: int) -> int:
    i = start + 1
    while i < len(lines):
        stripped = lines[i].strip()
        if stripped.startswith(":") or stripped == "":
            i += 1
            continue
        break

    if i >= len(lines):
        return i

    block_indent = leading_spaces(lines[i])
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if stripped == "":
            i += 1
            continue
        if leading_spaces(line) < block_indent:
            break
        i += 1
    return i


def leading_spaces(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def guess_code_block_language(
    block_html: str,
    pre_attrs: list[tuple[str, str | None]] | None = None,
) -> str:
    if pre_attrs is not None:
        class_names = dict(pre_attrs).get("class", "") or ""
        if "py-doctest" in class_names:
            return "pycon"
        if class_names.startswith("py-"):
            return "python"
    if 'class="py-prompt"' in block_html:
        return "pycon"
    if 'class="py-' in block_html:
        return "python"
    return "text"


def rel_page_path(
    obj: pydoctor_model.Documentable, config: ExportConfig
) -> PurePosixPath:
    assert model is not None
    full_name = obj.fullName()
    if full_name == config.package:
        return PurePosixPath("_index.mdoc")
    parts = full_name.removeprefix(f"{config.package}.").split(".")
    if isinstance(obj, model.Package):
        return PurePosixPath(*parts) / "_index.mdoc"
    return PurePosixPath(*parts[:-1]) / f"{parts[-1]}.mdoc"


def child_route_name(obj: pydoctor_model.Documentable) -> str:
    assert model is not None
    if isinstance(obj, model.Package):
        return obj.name
    return obj.name


def article_path_for_name(name: str, config: ExportConfig) -> str:
    if name == config.package:
        return config.article_root
    relative_name = name.removeprefix(f"{config.package}.")
    return f"{config.article_root}.{relative_name}"


def article_path_for_object(
    obj: pydoctor_model.Documentable,
    config: ExportConfig,
) -> str:
    return article_path_for_name(obj.fullName(), config)


def build_heading_id(*titles: str) -> str:
    """Build a heading anchor from its title path, e.g. ``mod-Classes-Foo-run``.

    Only ``[A-Za-z0-9_.-]`` is kept: the runtime appends the id to links with
    ``encodeURIComponent`` and matches the raw hash against the DOM id, so any
    character that encoding changes would make the link miss its heading.
    """
    slugs = (heading_id_slug(title) for title in titles if title)
    return "-".join(slug for slug in slugs if slug)


def heading_id_slug(title: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "-", title).strip("-")


def heading_anchor(anchor_id: str) -> str:
    """Markdoc annotation that pins a heading's id to ``anchor_id``."""
    return f' {{% id="{escape_markdoc_attr(anchor_id)}" %}}' if anchor_id else ""


def heading_path_for_object(
    page_obj: pydoctor_model.Documentable,
    obj: pydoctor_model.Documentable,
    page_lookup: dict[str, PageTarget],
) -> tuple[str, ...]:
    if obj is page_obj:
        return ()

    parent = obj.parent
    if parent is None:
        return (member_heading(page_obj, obj), obj.name)
    obj_target = page_lookup.get(obj.fullName())
    parent_target = page_lookup.get(parent.fullName())
    if obj_target is None or parent_target is None:
        return (member_heading(page_obj, obj), obj.name)
    if parent_target.rel_path != obj_target.rel_path:
        return (member_heading(page_obj, obj), obj.name)
    assert model is not None
    if is_table_only_member(obj) or (
        isinstance(parent, model.Class) and not renders_in_owner_section(obj.name)
    ):
        # No section of its own (a table row only, or a member such as
        # ``__call__`` that is not rendered): link to the owning class instead.
        return heading_path_for_object(page_obj, parent, page_lookup)
    if isinstance(parent, model.Class):
        return (*heading_path_for_object(page_obj, parent, page_lookup), obj.name)
    return (
        *heading_path_for_object(page_obj, parent, page_lookup),
        member_heading(parent, obj),
        obj.name,
    )


def scroll_id_for_object(
    page_obj: pydoctor_model.Documentable,
    obj: pydoctor_model.Documentable,
    page_lookup: dict[str, PageTarget],
    config: ExportConfig,
) -> str:
    return build_heading_id(
        page_title(page_obj, config),
        *heading_path_for_object(page_obj, obj, page_lookup),
    )


def escape_markdoc_attr(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def render_internal_link(
    *,
    text: str,
    article_path: str,
    scroll_to: str | None = None,
) -> str:
    attrs = [f'href="article://{escape_markdoc_attr(article_path)}"']
    if scroll_to:
        attrs.append(f'scroll-to="{escape_markdoc_attr(scroll_to)}"')
    return f"{{% link {' '.join(attrs)} %}}{text}{{% /link %}}"


def render_scroll_link(*, text: str, title: str) -> str:
    return (
        f'{{% link href="scroll-to://{escape_markdoc_attr(title)}" %}}'
        f"{text}"
        "{% /link %}"
    )


def format_function_signature(*, name: str, full_name: str, signature: str) -> str:
    if signature.startswith("("):
        signature = f"{name}{signature}"

    if "." in full_name:
        signature = re.sub(
            rf"^{re.escape(name)}\((self|cls)(,\s*|\))",
            lambda match: f"{name}(" + (")" if match.group(2) == ")" else ""),
            signature,
        )

    if signature.startswith(("def ", "async def ")):
        rendered = signature
    else:
        rendered = f"def {signature}"

    return wrap_bracketed(rendered.removesuffix(":"))


def wrap_bracketed(
    code: str,
    *,
    search_from: int = 0,
    max_width: int = SIGNATURE_MAX_WIDTH,
) -> str:
    """Put each top-level item of the first bracket pair on its own line.

    Mirrors Black's "magic trailing comma" layout so long signatures and
    literals stay readable instead of scrolling horizontally.
    """
    if len(code) <= max_width:
        return code

    open_index = next(
        (i for i in range(search_from, len(code)) if code[i] in "([{"), None
    )
    if open_index is None:
        return code
    close_index = matching_bracket_index(code, open_index)
    if close_index is None:
        return code

    items = split_top_level(code[open_index + 1 : close_index])
    if not items:
        return code

    body = "".join(f"    {item},\n" for item in items)
    return f"{code[: open_index + 1]}\n{body}{code[close_index:]}"


BRACKET_PAIRS = {"(": ")", "[": "]", "{": "}"}


def matching_bracket_index(code: str, open_index: int) -> int | None:
    stack: list[str] = []
    quote: str | None = None
    index = open_index
    while index < len(code):
        char = code[index]
        if quote:
            if char == "\\":
                index += 1
            elif char == quote:
                quote = None
        elif char in "'\"":
            quote = char
        elif char in BRACKET_PAIRS:
            stack.append(BRACKET_PAIRS[char])
        elif stack and char == stack[-1]:
            stack.pop()
            if not stack:
                return index
        index += 1
    return None


def split_top_level(code: str) -> list[str]:
    items: list[str] = []
    depth = 0
    quote: str | None = None
    start = 0
    index = 0
    while index < len(code):
        char = code[index]
        if quote:
            if char == "\\":
                index += 1
            elif char == quote:
                quote = None
        elif char in "'\"":
            quote = char
        elif char in "([{":
            depth += 1
        elif char in ")]}":
            depth -= 1
        elif char == "," and depth == 0:
            items.append(code[start:index].strip())
            start = index + 1
        index += 1
    tail = code[start:].strip()
    if tail:
        items.append(tail)
    return items


def escape_toml_string(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


@dataclass
class HtmlTextNode:
    text: str


@dataclass
class HtmlElementNode:
    tag: str
    attrs: dict[str, str | None]
    children: list[HtmlNode] = field(default_factory=list)


HtmlNode = HtmlTextNode | HtmlElementNode


class HtmlTreeBuilder(HTMLParser):
    void_tags = {"br", "col", "hr", "img", "wbr"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.root = HtmlElementNode("document", {})
        self.stack: list[HtmlElementNode] = [self.root]

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        node = HtmlElementNode(tag, dict(attrs))
        self.stack[-1].children.append(node)
        if tag not in self.void_tags:
            self.stack.append(node)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.stack[-1].children.append(HtmlElementNode(tag, dict(attrs)))

    def handle_endtag(self, tag: str) -> None:
        if tag in self.void_tags:
            return
        while len(self.stack) > 1:
            node = self.stack.pop()
            if node.tag == tag:
                return

    def handle_data(self, data: str) -> None:
        if data:
            self.stack[-1].children.append(HtmlTextNode(data))

    def handle_entityref(self, name: str) -> None:
        self.stack[-1].children.append(HtmlTextNode(html.unescape(f"&{name};")))

    def handle_charref(self, name: str) -> None:
        self.stack[-1].children.append(HtmlTextNode(html.unescape(f"&#{name};")))


class MarkdownRenderer:
    inline_tags = {
        "a",
        "br",
        "code",
        "em",
        "i",
        "span",
        "strong",
        "sub",
        "sup",
        "tt",
        "wbr",
    }

    def __init__(
        self,
        *,
        page_lookup: dict[str, PageTarget],
        current_page_title: str,
        current_article_path: str,
        current_heading_path: tuple[str, ...],
        current_heading_level: int,
        parameter_defaults: dict[str, str | None] | None = None,
    ) -> None:
        self.parameter_defaults = parameter_defaults
        self.page_lookup = page_lookup
        self.current_page_title = current_page_title
        self.current_article_path = current_article_path
        self.current_heading_path = current_heading_path
        self.current_heading_level = current_heading_level
        self.unresolved_targets: list[str] = []
        self.docstring_heading_targets: dict[str, str] = {}
        # (level, title) of the docstring headings rendered so far, mirroring
        # index_docstring_headings so each heading gets the id links target.
        self.rendered_heading_stack: list[tuple[int, str]] = []

    def render(self, source: str) -> RenderResult:
        parser = HtmlTreeBuilder()
        parser.feed(source)
        parser.close()
        self.index_docstring_headings(parser.root.children)
        content = "\n\n".join(
            block
            for block in self.render_blocks(
                parser.root.children,
                heading_base=self.current_heading_level,
            )
            if block.strip()
        ).strip()
        return RenderResult(
            content=content,
            unresolved_targets=tuple(self.unresolved_targets),
        )

    def index_docstring_headings(self, nodes: list[HtmlNode]) -> None:
        """Resolve contents links against the full rendered heading hierarchy."""
        headings: list[tuple[int, str]] = []

        def visit(items: list[HtmlNode], section_id: str | None = None) -> None:
            for node in items:
                if not isinstance(node, HtmlElementNode):
                    continue
                if node.tag in {"h2", "h3", "h4"}:
                    title = normalize_text(self.plain_text(node.children))
                    if not title:
                        continue
                    level = min(
                        4, max(2, self.current_heading_level + int(node.tag[1]) - 1)
                    )
                    while headings and headings[-1][0] >= level:
                        headings.pop()
                    headings.append((level, title))
                    target = build_heading_id(
                        self.current_page_title,
                        *self.current_heading_path,
                        *(text for _, text in headings),
                    )
                    # Docutils puts the target id on the enclosing section and
                    # a TOC back-link inside its heading.
                    def remember(items: list[HtmlNode]) -> None:
                        for item in items:
                            if isinstance(item, HtmlElementNode):
                                href = item.attrs.get("href")
                                if href and href.startswith("#"):
                                    self.docstring_heading_targets[href] = target
                                remember(item.children)

                    if node.attrs.get("id"):
                        self.docstring_heading_targets[f'#{node.attrs["id"]}'] = target
                    if section_id:
                        self.docstring_heading_targets[f"#{section_id}"] = target
                    remember(node.children)
                else:
                    visit(node.children, node.attrs.get("id"))

        visit(nodes)

    def render_blocks(
        self,
        nodes: list[HtmlNode],
        *,
        heading_base: int,
    ) -> list[str]:
        blocks: list[str] = []
        inline_buffer: list[HtmlNode] = []

        def flush_inline() -> None:
            if not inline_buffer:
                return
            text = normalize_text(self.render_inline_nodes(inline_buffer, table=False))
            inline_buffer.clear()
            if not text or text == "Undocumented":
                return
            blocks.append(text)

        for node in nodes:
            if isinstance(node, HtmlTextNode):
                if node.text.strip():
                    inline_buffer.append(node)
                elif inline_buffer:
                    inline_buffer.append(HtmlTextNode(" "))
                continue

            if node.tag in self.inline_tags:
                inline_buffer.append(node)
                continue

            flush_inline()
            blocks.extend(self.render_block(node, heading_base=heading_base))

        flush_inline()
        return blocks

    def render_block(
        self,
        node: HtmlElementNode,
        *,
        heading_base: int,
    ) -> list[str]:
        classes = class_names(node)
        tag = node.tag

        if tag == "div":
            if "rst-topic" in classes and "rst-contents" in classes:
                return self.render_contents_topic(node, heading_base=heading_base)
            if classes & {
                "rst-admonition",
                "rst-deprecated",
                "rst-important",
                "rst-note",
                "rst-seealso",
                "rst-warning",
            }:
                return [self.render_alert(node, heading_base=heading_base)]
            return self.render_blocks(node.children, heading_base=heading_base)

        if tag == "p":
            text = normalize_text(self.render_inline_nodes(node.children))
            if not text:
                return []
            if "undocumented" in classes:
                return []
            return [text]

        if tag in {"h2", "h3", "h4"}:
            title = normalize_text(self.plain_text(node.children))
            if not title:
                return []
            level = min(4, max(2, heading_base + int(tag[1]) - 1))
            stack = self.rendered_heading_stack
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, title))
            anchor = build_heading_id(
                self.current_page_title,
                *self.current_heading_path,
                *(text for _, text in stack),
            )
            return [f"{'#' * level} {title}{heading_anchor(anchor)}"]

        if tag == "pre":
            return [render_code_block(node)]

        if tag in {"ul", "ol"}:
            return [
                self.render_list(
                    node,
                    heading_base=heading_base,
                    ordered=tag == "ol",
                )
            ]

        if tag == "blockquote":
            inner = self.render_blocks(node.children, heading_base=heading_base)
            if not inner:
                return []
            if len(inner) == 1 and is_list_block(inner[0]):
                return inner
            return [blockquote_block(inner)]

        if tag == "table":
            if "fieldTable" in classes:
                return self.render_field_table(node, heading_base=heading_base)
            return self.render_generic_table(node, heading_base=heading_base)

        if tag == "dl":
            return [self.render_definition_list(node, heading_base=heading_base)]

        if tag == "img":
            image = render_image_tag(node)
            return [image] if image else []

        if tag == "hr":
            return ["---"]

        return self.render_blocks(node.children, heading_base=heading_base)

    def render_inline_nodes(
        self,
        nodes: list[HtmlNode],
        *,
        table: bool = False,
    ) -> str:
        parts: list[str] = []
        for node in nodes:
            if isinstance(node, HtmlTextNode):
                parts.append(normalize_text_fragment(node.text))
                continue
            parts.append(self.render_inline(node, table=table))

        rendered = "".join(parts)
        rendered = re.sub(r" {2,}", " ", rendered)
        return rendered.strip()

    def render_inline(
        self,
        node: HtmlElementNode,
        *,
        table: bool = False,
    ) -> str:
        if node.tag == "a":
            return self.render_link(node, table=table)
        if node.tag in {"code", "tt"}:
            anchor_children = [
                child
                for child in node.children
                if isinstance(child, HtmlElementNode) and child.tag == "a"
            ]
            if (
                len(anchor_children) == 1
                and normalize_text(
                    self.plain_text(
                        [
                            child
                            for child in node.children
                            if child is not anchor_children[0]
                        ]
                    )
                )
                == ""
            ):
                return self.render_link(anchor_children[0], table=table)
            content = normalize_text(self.plain_text(node.children))
            return f"`{content}`" if content else ""
        if node.tag == "strong":
            content = self.render_inline_nodes(node.children, table=table)
            return f"**{content}**" if content else ""
        if node.tag in {"em", "i"}:
            content = self.render_inline_nodes(node.children, table=table)
            return f"*{content}*" if content else ""
        if node.tag in {"sub", "sup"}:
            return self.plain_text(node.children)
        if node.tag == "wbr":
            return ""
        if node.tag == "br":
            return "\n"
        return self.render_inline_nodes(node.children, table=table)

    def render_link(self, node: HtmlElementNode, *, table: bool) -> str:
        text = self.render_inline_nodes(node.children, table=table)
        plain_text = normalize_text(self.plain_text(node.children))
        label = (
            plain_text if contains_nested_anchor(node.children) else text or plain_text
        )
        href = node.attrs.get("href")
        title = node.attrs.get("title")

        if href is None:
            return label

        if href.startswith(("http://", "https://")):
            return f"[{label}]({href})"

        resolved = self.resolve_link_target(
            href=href,
            title=title,
            plain_text=plain_text,
        )
        if resolved is None:
            issue = title or target_name_from_href(href) or href
            if should_report_unresolved_href(href, title):
                self.unresolved_targets.append(issue)
            return label

        if resolved["kind"] == "same-page-root":
            return label

        return render_internal_link(
            text=label,
            article_path=resolved["article_path"],
            scroll_to=resolved.get("scroll_to"),
        )

    def resolve_link_target(
        self,
        *,
        href: str,
        title: str | None,
        plain_text: str,
    ) -> dict[str, str] | None:
        direct_target = None
        resolved_title = title or target_name_from_href(href)
        if resolved_title is not None:
            direct_target = self.page_lookup.get(resolved_title) or prefix_match_target(
                self.page_lookup, resolved_title
            )
        elif href.startswith("#") and plain_text:
            # pydoctor links a name imported into the current module as a bare
            # "#name" fragment with no title. When the link text is the full
            # dotted name of a documented object, link to where it is documented
            # rather than to a heading this page does not have.
            direct_target = self.page_lookup.get(plain_text)

        if direct_target is not None:
            if direct_target.article_path == self.current_article_path:
                if direct_target.scroll_id:
                    return {
                        "kind": "article",
                        "article_path": direct_target.article_path,
                        "scroll_to": direct_target.scroll_id,
                    }
                return {"kind": "same-page-root"}

            result = {
                "kind": "article",
                "article_path": direct_target.article_path,
            }
            if direct_target.scroll_id:
                result["scroll_to"] = direct_target.scroll_id
            return result

        if href.startswith("#") and plain_text:
            return {
                "kind": "article",
                "article_path": self.current_article_path,
                "scroll_to": (
                    self.docstring_heading_targets.get(href)
                    or build_heading_id(
                        self.current_page_title,
                        *self.current_heading_path,
                        plain_text,
                    )
                ),
            }

        page_name = page_name_from_href(href)
        if page_name is None:
            return None

        page_target = self.page_lookup.get(page_name)
        if page_target is None:
            return None

        if page_target.article_path == self.current_article_path:
            if "#" in href and plain_text:
                return {
                    "kind": "article",
                    "article_path": page_target.article_path,
                    "scroll_to": build_heading_id(
                        page_target.page_title,
                        plain_text,
                    ),
                }
            return None

        result = {
            "kind": "article",
            "article_path": page_target.article_path,
        }
        if "#" in href and plain_text:
            result["scroll_to"] = build_heading_id(
                page_target.page_title,
                plain_text,
            )
        return result

    def render_contents_topic(
        self,
        node: HtmlElementNode,
        *,
        heading_base: int,
    ) -> list[str]:
        title = "Table of Contents"
        children: list[HtmlNode] = []
        for child in node.children:
            if (
                isinstance(child, HtmlElementNode)
                and child.tag == "p"
                and normalize_text(self.plain_text(child.children)).lower()
                == "table of contents"
            ):
                extracted = normalize_text(self.plain_text(child.children))
                if extracted:
                    title = extracted
                continue
            children.append(child)
        if not children:
            return []
        return [
            title,
            *self.render_blocks(children, heading_base=heading_base),
        ]

    def render_alert(
        self,
        node: HtmlElementNode,
        *,
        heading_base: int,
    ) -> str:
        classes = class_names(node)
        title = alert_title_from_node(node)
        body_children = body_children_without_alert_title(node)
        content = "\n\n".join(
            self.render_blocks(body_children, heading_base=heading_base)
        ).strip()
        status = (
            "warning"
            if classes
            & {
                "rst-warning",
                "rst-important",
                "rst-deprecated",
            }
            else "info"
        )
        title_attr = escape_markdoc_attr(title or "Note")
        if content:
            return (
                f'{{% alert status="{status}" title="{title_attr}" %}}\n'
                f"{content}\n"
                "{% /alert %}"
            )
        return f'{{% alert status="{status}" title="{title_attr}" /%}}'

    def render_list(
        self,
        node: HtmlElementNode,
        *,
        heading_base: int,
        ordered: bool,
    ) -> str:
        items: list[str] = []
        list_items = [
            child
            for child in node.children
            if isinstance(child, HtmlElementNode) and child.tag == "li"
        ]
        for index, item in enumerate(list_items, start=1):
            marker = f"{index}." if ordered else "-"
            item_blocks = self.render_blocks(
                item.children,
                heading_base=heading_base,
            )
            if not item_blocks:
                items.append(marker)
                continue

            first, *rest = item_blocks
            if is_list_block(first):
                item_lines = [marker, indent_block(first, "  ")]
            else:
                item_lines = [f"{marker} {first}"]
            for block in rest:
                item_lines.append(indent_block(block, "  "))
            items.append("\n".join(item_lines))
        return "\n".join(items)

    def render_field_table(
        self,
        node: HtmlElementNode,
        *,
        heading_base: int,
    ) -> list[str]:
        rows = html_rows(node)
        if not rows:
            return []

        heading = normalize_text(self.plain_text(rows[0].children))
        table = self.render_field_rows_as_table(rows[1:], heading, heading_base)
        if table is not None:
            return table

        items: list[str] = []
        for row in rows[1:]:
            cells = html_cells(row)
            if not cells:
                continue
            if len(cells) == 1:
                blocks = self.render_blocks(
                    cells[0].children, heading_base=heading_base
                )
                if not blocks:
                    continue
                items.append(format_freeform_list_item(blocks))
                continue

            label, type_text = field_label_and_type(cells[0], heading)
            desc_blocks = self.render_blocks(
                cells[1].children,
                heading_base=heading_base,
            )
            items.append(
                format_named_list_item(
                    label=label,
                    type_text=type_text,
                    blocks=desc_blocks,
                )
            )

        if not heading or not items:
            return items
        return [f"**{FIELD_TABLE_TITLES.get(heading, heading)}**", "\n".join(items)]

    def render_field_rows_as_table(
        self,
        rows: list[HtmlElementNode],
        heading: str,
        heading_base: int,
    ) -> list[str] | None:
        """Render a docstring field list as an Ultralytics-style table.

        Returns ``None`` when a description cannot fit in a table cell (lists,
        code blocks), in which case the caller falls back to a bullet list.
        """
        entries: list[tuple[str, str, str]] = []
        for row in rows:
            cells = html_cells(row)
            if not cells:
                continue
            if len(cells) == 1:
                label, type_text = "", ""
                description_cell = cells[0]
            else:
                label, type_text = field_label_and_type(cells[0], heading)
                description_cell = cells[1]
            description = table_cell_from_blocks(
                self.render_blocks(
                    description_cell.children, heading_base=heading_base
                )
            )
            if description is None:
                return None
            entries.append(
                (label.strip("`"), type_text.strip("`"), description)
            )

        if not heading or not entries:
            return None
        title = f"**{FIELD_TABLE_TITLES.get(heading, heading)}**"

        def code(text: str) -> str:
            return escape_table_cell(inline_code(text)) if text else ""

        if heading in TYPE_ONLY_FIELD_HEADINGS:
            rows_out = [
                [code(type_text or label), description]
                for label, type_text, description in entries
            ]
            return [title, markdown_table(["Type", "Description"], rows_out)]

        if heading in ARGUMENT_FIELD_HEADINGS and self.parameter_defaults is not None:
            defaults = self.parameter_defaults
            rows_out = []
            for label, type_text, description in entries:
                name = label.lstrip("*")
                if name not in defaults:
                    default = ""
                elif defaults[name] is None:
                    default = "_required_"
                else:
                    default = code(defaults[name] or "")
                rows_out.append([code(label), code(type_text), description, default])
            return [
                title,
                markdown_table(["Name", "Type", "Description", "Default"], rows_out),
            ]

        if any(type_text for _, type_text, _ in entries):
            return [
                title,
                markdown_table(
                    ["Name", "Type", "Description"],
                    [
                        [code(label), code(type_text), description]
                        for label, type_text, description in entries
                    ],
                ),
            ]
        return [
            title,
            markdown_table(
                ["Name", "Description"],
                [[code(label), description] for label, _, description in entries],
            ),
        ]

    def render_generic_table(
        self,
        node: HtmlElementNode,
        *,
        heading_base: int,
    ) -> list[str]:
        caption = ""
        rows: list[list[str]] = []
        header: list[str] | None = None

        for child in node.children:
            if isinstance(child, HtmlElementNode) and child.tag == "caption":
                caption = normalize_text(self.render_inline_nodes(child.children))

        for row in html_rows(node):
            cells = html_cells(row)
            if not cells:
                continue
            rendered_cells = [
                escape_table_cell(
                    self.render_table_cell(cell, heading_base=heading_base)
                )
                for cell in cells
            ]
            if header is None and any(cell.tag == "th" for cell in cells):
                header = rendered_cells
            else:
                rows.append(rendered_cells)

        if header is None and rows:
            header = [f"Column {index}" for index in range(1, len(rows[0]) + 1)]

        if header is None:
            return []

        markdown_rows = [
            "| " + " | ".join(header) + " |",
            "| " + " | ".join(["---"] * len(header)) + " |",
        ]
        for row in rows:
            padded = row + [""] * (len(header) - len(row))
            markdown_rows.append("| " + " | ".join(padded[: len(header)]) + " |")

        blocks: list[str] = []
        if caption:
            blocks.append(f"**{caption}**")
        blocks.append("\n".join(markdown_rows))
        return blocks

    def render_table_cell(
        self,
        node: HtmlElementNode,
        *,
        heading_base: int,
    ) -> str:
        blocks = self.render_blocks(node.children, heading_base=heading_base)
        if blocks:
            return " / ".join(
                normalize_text(block.replace("\n", " ")) for block in blocks
            )
        return normalize_text(self.render_inline_nodes(node.children, table=True))

    def render_definition_list(
        self,
        node: HtmlElementNode,
        *,
        heading_base: int,
    ) -> str:
        items: list[str] = []
        pending_term = ""
        for child in node.children:
            if not isinstance(child, HtmlElementNode):
                continue
            if child.tag == "dt":
                pending_term = normalize_text(self.render_inline_nodes(child.children))
                continue
            if child.tag != "dd":
                continue

            blocks = self.render_blocks(child.children, heading_base=heading_base)
            items.append(
                format_named_list_item(
                    label=pending_term,
                    type_text="",
                    blocks=blocks,
                )
            )
            pending_term = ""
        return "\n".join(items)

    def plain_text(self, nodes: list[HtmlNode]) -> str:
        parts: list[str] = []
        for node in nodes:
            if isinstance(node, HtmlTextNode):
                parts.append(node.text)
                continue
            if node.tag == "wbr":
                continue
            parts.append(self.plain_text(node.children))
        return "".join(parts)


def render_docstring_html(
    source: str,
    *,
    page_lookup: dict[str, PageTarget],
    current_page_title: str,
    current_article_path: str,
    current_heading_path: tuple[str, ...] = (),
    current_heading_level: int,
    parameter_defaults: dict[str, str | None] | None = None,
) -> RenderResult:
    renderer = MarkdownRenderer(
        page_lookup=page_lookup,
        current_page_title=current_page_title,
        current_article_path=current_article_path,
        current_heading_path=current_heading_path,
        current_heading_level=current_heading_level,
        parameter_defaults=parameter_defaults,
    )
    return renderer.render(source)


def class_names(node: HtmlElementNode) -> set[str]:
    raw = node.attrs.get("class") or ""
    return {part for part in raw.split() if part}


def alert_title_from_node(node: HtmlElementNode) -> str:
    for child in node.children:
        if (
            isinstance(child, HtmlElementNode)
            and child.tag == "p"
            and "rst-admonition-title" in class_names(child)
        ):
            return normalize_text(extract_tree_text(child.children))

    classes = class_names(node)
    if "rst-deprecated" in classes:
        return "Deprecated"
    if "rst-warning" in classes:
        return "Warning"
    if "rst-important" in classes:
        return "Important"
    if "rst-seealso" in classes:
        return "See Also"
    if "rst-note" in classes:
        return "Note"
    if "rst-admonition-examples" in classes:
        return "Examples"
    if "rst-admonition-example" in classes:
        return "Example"
    return "Note"


def body_children_without_alert_title(node: HtmlElementNode) -> list[HtmlNode]:
    filtered: list[HtmlNode] = []
    removed = False
    for child in node.children:
        if (
            not removed
            and isinstance(child, HtmlElementNode)
            and child.tag == "p"
            and "rst-admonition-title" in class_names(child)
        ):
            removed = True
            continue
        filtered.append(child)
    return filtered


def extract_tree_text(nodes: list[HtmlNode]) -> str:
    parts: list[str] = []
    for node in nodes:
        if isinstance(node, HtmlTextNode):
            parts.append(node.text)
        elif node.tag != "wbr":
            parts.append(extract_tree_text(node.children))
    return "".join(parts)


def contains_nested_anchor(nodes: list[HtmlNode]) -> bool:
    for node in nodes:
        if not isinstance(node, HtmlElementNode):
            continue
        if node.tag == "a":
            return True
        if contains_nested_anchor(node.children):
            return True
    return False


def target_name_from_href(href: str) -> str | None:
    base, _, fragment = href.partition("#")
    if not base.endswith(".html"):
        return None
    dotted = base.removesuffix(".html")
    if not fragment:
        return dotted
    return f"{dotted}.{fragment}"


def page_name_from_href(href: str) -> str | None:
    if href.startswith("#"):
        return None
    base = href.partition("#")[0]
    if not base.endswith(".html"):
        return None
    return base.removesuffix(".html")


def prefix_match_target(
    page_lookup: dict[str, PageTarget],
    full_name: str,
) -> PageTarget | None:
    best_match = max(
        (
            (name, target)
            for name, target in page_lookup.items()
            if full_name == name or full_name.startswith(f"{name}.")
        ),
        key=lambda item: len(item[0]),
        default=None,
    )
    return None if best_match is None else best_match[1]


def should_report_unresolved_href(href: str, title: str | None) -> bool:
    return href.startswith("#") or title is not None or href.endswith(".html")


def html_rows(node: HtmlElementNode) -> list[HtmlElementNode]:
    rows: list[HtmlElementNode] = []
    for child in node.children:
        if not isinstance(child, HtmlElementNode):
            continue
        if child.tag == "tr":
            rows.append(child)
            continue
        if child.tag in {"thead", "tbody"}:
            rows.extend(html_rows(child))
    return rows


def html_cells(node: HtmlElementNode) -> list[HtmlElementNode]:
    return [
        child
        for child in node.children
        if isinstance(child, HtmlElementNode) and child.tag in {"td", "th"}
    ]


def field_label_and_type(
    cell: HtmlElementNode,
    heading: str,
) -> tuple[str, str]:
    label = ""
    type_text = ""
    for child in cell.children:
        if not isinstance(child, HtmlElementNode):
            continue
        if child.tag == "span" and "fieldArg" in class_names(child):
            label = normalize_text(extract_tree_text(child.children)).rstrip(":")
            continue
        if child.tag == "code":
            code_text = normalize_text(extract_tree_text(child.children))
            if code_text and not type_text:
                type_text = code_text

    if not label:
        label = normalize_text(extract_tree_text(cell.children)).rstrip(":")
        if label == type_text:
            type_text = ""

    if heading in {"Returns", "Raises"} and type_text and label == type_text:
        return type_text, ""
    return label, type_text


def format_named_list_item(
    *,
    label: str,
    type_text: str,
    blocks: list[str],
) -> str:
    label = label.strip("`")
    type_text = type_text.strip("`")
    head = "-"
    if label:
        head += f" `{label}`"
    if type_text:
        head += f" (`{type_text}`)"
    if not blocks:
        return head

    if len(blocks) == 1 and not is_list_block(blocks[0]) and "\n" not in blocks[0]:
        return f"{head}: {blocks[0]}"

    lines = [f"{head}:"]
    for block in blocks:
        lines.append(indent_block(block, "  "))
    return "\n".join(lines)


def format_freeform_list_item(blocks: list[str]) -> str:
    if not blocks:
        return "-"
    if len(blocks) == 1 and not is_list_block(blocks[0]) and "\n" not in blocks[0]:
        return f"- {blocks[0]}"
    lines = ["-"]
    for block in blocks:
        lines.append(indent_block(block, "  "))
    return "\n".join(lines)


def render_image_tag(node: HtmlElementNode) -> str:
    src = node.attrs.get("src")
    if not src:
        return ""
    alt = escape_markdoc_attr(node.attrs.get("alt") or "")
    attrs = [f'src="{escape_markdoc_attr(src)}"', f'alt="{alt}"']
    width_match = re.search(r"width:\s*(\d+)px", node.attrs.get("style") or "")
    if width_match is not None:
        attrs.append(f'max-width="{width_match.group(1)}"')
    return f"{{% img {' '.join(attrs)} /%}}"


def render_code_block(node: HtmlElementNode) -> str:
    language = ""
    for child in node.children:
        if isinstance(child, HtmlElementNode) and child.tag == "code":
            raw_class = child.attrs.get("class") or ""
            language = code_language_from_class(raw_class)
            break
    content = extract_tree_text(node.children).strip("\n")
    return "\n".join([f"```{language}".rstrip(), content, "```"])


def code_language_from_class(raw_class: str) -> str:
    for part in raw_class.split():
        if part.startswith("language-"):
            return part.removeprefix("language-")
    return ""


def blockquote_block(blocks: list[str]) -> str:
    parts: list[str] = []
    for index, block in enumerate(blocks):
        if index > 0:
            parts.append(">")
        parts.extend(f"> {line}" if line else ">" for line in block.splitlines())
    return "\n".join(parts)


def is_list_block(block: str) -> bool:
    return bool(re.match(r"^\s*(?:- |\d+\. )", block))


def indent_block(block: str, prefix: str) -> str:
    return "\n".join(
        f"{prefix}{line}" if line else prefix.rstrip() for line in block.splitlines()
    )


def escape_table_cell(value: str) -> str:
    return value.replace("|", r"\|")


def normalize_text(value: str) -> str:
    return re.sub(r"\s+", " ", value.replace("\xa0", " ")).strip()


def normalize_text_fragment(value: str) -> str:
    return re.sub(r"\s+", " ", value.replace("\xa0", " "))


class PreCodeBlockRewriter(HTMLParser):
    def __init__(self, languages: list[str]) -> None:
        super().__init__(convert_charrefs=False)
        self.languages = languages
        self.language_index = 0
        self.parts: list[str] = []
        self.pre_attrs: list[tuple[str, str | None]] | None = None
        self.pre_depth = 0
        self.pre_parts: list[str] = []

    def _append(self, text: str) -> None:
        if self.pre_depth > 0:
            self.pre_parts.append(text)
        else:
            self.parts.append(text)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self.pre_depth == 0 and tag == "pre":
            self.pre_attrs = attrs
            self.pre_depth = 1
            self.pre_parts = []
            return
        if self.pre_depth > 0 and tag == "pre":
            self.pre_depth += 1
        self._append(render_html_tag(tag, attrs, closing=False))

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._append(render_html_tag(tag, attrs, closing=True))

    def handle_endtag(self, tag: str) -> None:
        if self.pre_depth > 0:
            if tag == "pre":
                self.pre_depth -= 1
                if self.pre_depth == 0:
                    self.parts.append(
                        self._render_code_block(
                            "".join(self.pre_parts),
                            self.pre_attrs or [],
                        )
                    )
                    self.pre_attrs = None
                    self.pre_parts = []
                    return
            self._append(f"</{tag}>")
            return
        self.parts.append(f"</{tag}>")

    def handle_data(self, data: str) -> None:
        self._append(data)

    def handle_entityref(self, name: str) -> None:
        self._append(f"&{name};")

    def handle_charref(self, name: str) -> None:
        self._append(f"&#{name};")

    def _render_code_block(
        self,
        block_html: str,
        pre_attrs: list[tuple[str, str | None]],
    ) -> str:
        if self.language_index < len(self.languages):
            language = self.languages[self.language_index]
            self.language_index += 1
        else:
            language = guess_code_block_language(block_html, pre_attrs)

        code_text = extract_text_content(block_html).strip("\n")
        escaped = html.escape(code_text)
        if language:
            return (
                f'<pre><code class="language-{html.escape(language, quote=True)}">'
                f"{escaped}</code></pre>"
            )
        return f"<pre><code>{escaped}</code></pre>"

    def rendered(self) -> str:
        return "".join(self.parts)


class TextContentExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        self.parts.append(data)

    def handle_entityref(self, name: str) -> None:
        self.parts.append(f"&{name};")

    def handle_charref(self, name: str) -> None:
        self.parts.append(f"&#{name};")

    def rendered(self) -> str:
        return "".join(self.parts)


def extract_text_content(source: str) -> str:
    parser = TextContentExtractor()
    parser.feed(source)
    parser.close()
    return html.unescape(parser.rendered())


def render_html_tag(
    tag: str,
    attrs: list[tuple[str, str | None]],
    *,
    closing: bool,
) -> str:
    rendered_attrs = []
    for key, value in attrs:
        if value is None:
            rendered_attrs.append(key)
            continue
        escaped_value = html.escape(value, quote=True)
        rendered_attrs.append(f'{key}="{escaped_value}"')

    suffix = " /" if closing else ""
    if not rendered_attrs:
        return f"<{tag}{suffix}>"
    return f"<{tag} {' '.join(rendered_attrs)}{suffix}>"


if __name__ == "__main__":
    main()
