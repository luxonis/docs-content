"""Manifest helpers for the generated pydoctor API-reference workflow."""

from __future__ import annotations

import argparse
import filecmp
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

try:  # Python 3.11+
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - depends on Python version
    import tomli as tomllib

MANIFEST_VERSION = 1
PACKAGE_ID_RE = re.compile(r"[a-z0-9][a-z0-9-]*\Z")
SHA_RE = re.compile(r"[0-9a-f]{7,64}\Z")
CHILDREN_ORDER_RE = re.compile(r"(?ms)^children_order\s*=\s*\[.*?\]")


@dataclass(frozen=True)
class PackageConfig:
    id: str
    source: str
    release: str
    python_version: str
    package: str
    source_path: PurePosixPath
    project_name: str
    article_root: str
    destination_dir: PurePosixPath
    include_modules: tuple[str, ...]
    page_titles: dict[str, str]

    @property
    def reference_dir(self) -> PurePosixPath:
        return PurePosixPath(f"{self.id}-api-reference")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Manage manifest-driven pydoctor reference exports."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    matrix_parser = subparsers.add_parser(
        "matrix", help="Write the GitHub Actions matrix to stdout."
    )
    matrix_parser.add_argument("--manifest", type=Path, required=True)

    resolve_parser = subparsers.add_parser(
        "resolve-source-ref", help="Resolve a package's configured source ref."
    )
    resolve_parser.add_argument("--manifest", type=Path, required=True)
    resolve_parser.add_argument("--package-id", required=True)
    resolve_parser.add_argument("--github-output", type=Path, required=True)

    export_parser = subparsers.add_parser(
        "export", help="Generate one package reference tree from the manifest."
    )
    export_parser.add_argument("--manifest", type=Path, required=True)
    export_parser.add_argument("--package-id", required=True)
    export_parser.add_argument("--source-root", type=Path, required=True)
    export_parser.add_argument("--output-dir", type=Path, required=True)
    export_parser.add_argument("--source-ref", required=True)
    export_parser.add_argument("--source-sha", required=True)

    apply_parser = subparsers.add_parser(
        "apply", help="Apply one generated reference tree to its destination."
    )
    apply_parser.add_argument("--manifest", type=Path, required=True)
    apply_parser.add_argument("--package-id", required=True)
    apply_parser.add_argument("--reference-dir", type=Path, required=True)
    apply_parser.add_argument("--repository-root", type=Path, required=True)
    apply_parser.add_argument("--source-ref", required=True)
    apply_parser.add_argument("--source-sha", required=True)
    apply_parser.add_argument("--release-notes", type=Path, required=True)
    apply_parser.add_argument("--github-output", type=Path, required=True)

    args = parser.parse_args()
    packages = load_manifest(args.manifest)

    if args.command == "matrix":
        print(
            json.dumps(
                {
                    "include": [
                        {
                            "id": package.id,
                            "source": package.source,
                            "python_version": package.python_version,
                        }
                        for package in packages
                    ]
                }
            )
        )
    elif args.command == "resolve-source-ref":
        package = find_package(packages, args.package_id)
        write_github_output(
            args.github_output, {"source_ref": resolve_source_ref(package)}
        )
    elif args.command == "export":
        package = find_package(packages, args.package_id)
        export_reference(
            package,
            manifest_path=args.manifest,
            source_root=args.source_root,
            output_dir=args.output_dir,
            source_ref=args.source_ref,
            source_sha=args.source_sha,
        )
    elif args.command == "apply":
        package = find_package(packages, args.package_id)
        apply_reference(
            package,
            reference_dir=args.reference_dir,
            repository_root=args.repository_root,
            source_ref=args.source_ref,
            source_sha=args.source_sha,
            release_notes=args.release_notes,
            github_output=args.github_output,
        )


def load_manifest(path: Path) -> tuple[PackageConfig, ...]:
    try:
        with path.open("rb") as file:
            raw_manifest = tomllib.load(file)
    except FileNotFoundError as exc:
        raise SystemExit(f"Manifest does not exist: {path}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise SystemExit(f"Invalid TOML manifest {path}: {exc}") from exc

    if raw_manifest.get("version") != MANIFEST_VERSION:
        raise SystemExit(f"Manifest version must be {MANIFEST_VERSION}: {path}")
    raw_packages = raw_manifest.get("packages")
    if not isinstance(raw_packages, list) or not raw_packages:
        raise SystemExit("Manifest must contain at least one [[packages]] entry.")

    packages = tuple(parse_package(item) for item in raw_packages)
    ids = [item.id for item in packages]
    if len(set(ids)) != len(ids):
        raise SystemExit("Package ids must be unique.")
    destinations = [item.destination_dir for item in packages]
    if len(set(destinations)) != len(destinations):
        raise SystemExit("Package destination_dir values must be unique.")
    return packages


def parse_package(raw: object) -> PackageConfig:
    if not isinstance(raw, dict):
        raise SystemExit("Each [[packages]] entry must be a TOML table.")

    try:
        package_id = raw["id"]
        source = raw["source"]
        release = raw["release"]
        package_name = raw["package"]
        source_path = raw["source_path"]
        project_name = raw["project_name"]
        article_root = raw["article_root"]
        destination_dir = raw["destination_dir"]
    except KeyError as exc:
        raise SystemExit(
            f"Package entry is missing required key: {exc.args[0]}"
        ) from exc

    values = (
        package_id,
        source,
        release,
        package_name,
        source_path,
        project_name,
        article_root,
        destination_dir,
    )
    if not all(isinstance(value, str) and value.strip() for value in values):
        raise SystemExit("Package entry values must be non-empty strings.")

    package_id = package_id.strip()
    if not PACKAGE_ID_RE.fullmatch(package_id):
        raise SystemExit(f"Invalid package id: {package_id}")
    source = source.strip()
    release = release.strip()
    source_path = safe_relative_path(source_path, "source_path", package_id)
    destination_dir = safe_relative_path(destination_dir, "destination_dir", package_id)
    if destination_dir.parts[0] != "docs" or len(destination_dir.parts) < 2:
        raise SystemExit(
            f"destination_dir for {package_id} must be a directory below docs/: "
            f"{destination_dir}"
        )

    return PackageConfig(
        id=package_id,
        source=source,
        release=release,
        python_version=str(raw.get("python_version", "3.10")),
        package=package_name.strip(),
        source_path=source_path,
        project_name=project_name.strip(),
        article_root=article_root.strip(),
        destination_dir=destination_dir,
        include_modules=tuple(raw.get("include_modules", [])),
        page_titles=dict(raw.get("page_titles", {})),
    )


def safe_relative_path(value: str, key: str, package_id: str) -> PurePosixPath:
    path = PurePosixPath(value)
    if path.is_absolute() or ".." in path.parts or "." in path.parts:
        raise SystemExit(
            f"{key} for {package_id} must be a clean relative path: {value}"
        )
    return path


def find_package(packages: tuple[PackageConfig, ...], package_id: str) -> PackageConfig:
    for package in packages:
        if package.id == package_id:
            return package
    raise SystemExit(f"Package id is not configured: {package_id}")


def resolve_source_ref(package: PackageConfig) -> str:
    if package.release != "latest":
        return package.release

    url = f"https://api.github.com/repos/{package.source}/releases/latest"
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "luxonis-docs-content-reference-exporter",
            **github_auth_header(),
        },
    )
    try:
        with urllib.request.urlopen(request) as response:
            release = json.load(response)
    except urllib.error.HTTPError as exc:
        raise SystemExit(
            f"Could not resolve latest release for {package.source}: "
            f"GitHub returned HTTP {exc.code}."
        ) from exc
    except urllib.error.URLError as exc:
        raise SystemExit(
            f"Could not resolve latest release for {package.source}: {exc.reason}"
        ) from exc

    tag = release.get("tag_name")
    if not isinstance(tag, str) or not tag:
        raise SystemExit(f"Latest release for {package.source} has no tag name.")
    return tag


def github_auth_header() -> dict[str, str]:
    token = os.environ.get("GITHUB_TOKEN")
    return {"Authorization": f"Bearer {token}"} if token else {}


def export_reference(
    package: PackageConfig,
    *,
    manifest_path: Path,
    source_root: Path,
    output_dir: Path,
    source_ref: str,
    source_sha: str,
) -> None:
    source_root = source_root.resolve()
    source_path = (source_root / package.source_path).resolve()
    if not source_root.is_dir() or not source_path.exists():
        raise SystemExit(
            f"Configured source path does not exist for {package.id}: {source_path}"
        )
    if not source_path.is_relative_to(source_root):
        raise SystemExit(f"Configured source path escapes source root: {source_path}")
    if not SHA_RE.fullmatch(source_sha):
        raise SystemExit(f"Source SHA is not a Git commit SHA: {source_sha}")

    exporter = manifest_path.resolve().parent / "export_pydoctor_reference.py"
    command = [
        sys.executable,
        str(exporter),
        "--package",
        package.package,
        "--source-root",
        str(source_root),
        "--source-path",
        str(source_path),
        "--project-name",
        package.project_name,
        "--article-root",
        f"{package.article_root}.{package.reference_dir}",
        "--output-dir",
        str(output_dir.resolve()),
        "--source-ref",
        source_ref,
        "--source-sha",
        source_sha,
        "--strict",
    ]
    for module in package.include_modules:
        command.extend(("--include-module", module))
    for module, title in package.page_titles.items():
        command.extend(("--page-title", f"{module}={title}"))
    subprocess.run(command, check=True)


def apply_reference(
    package: PackageConfig,
    *,
    reference_dir: Path,
    repository_root: Path,
    source_ref: str,
    source_sha: str,
    release_notes: Path,
    github_output: Path,
) -> None:
    if not SHA_RE.fullmatch(source_sha):
        raise SystemExit(f"Source SHA is not a Git commit SHA: {source_sha}")
    repository_root = repository_root.resolve()
    reference_dir = reference_dir.resolve()
    if not reference_dir.is_dir():
        raise SystemExit(
            f"Generated reference directory does not exist: {reference_dir}"
        )
    parent_dir = repository_root / package.destination_dir
    destination = parent_dir / package.reference_dir
    changed = not trees_equal(destination, reference_dir)
    if changed:
        if destination.exists():
            shutil.rmtree(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(reference_dir, destination)

    parent_data_path = parent_dir / "_data.toml"
    changed = (
        ensure_navigation_child(parent_data_path, package.reference_dir.name) or changed
    )

    release_notes.parent.mkdir(parents=True, exist_ok=True)
    release_notes.write_text(
        render_release_notes(package, source_ref, source_sha), encoding="utf-8"
    )
    write_github_output(
        github_output,
        {
            "changed": str(changed).lower(),
            "reference_destination_dir": (
                package.destination_dir / package.reference_dir
            ).as_posix(),
            "parent_data_path": (package.destination_dir / "_data.toml").as_posix(),
            "pr_title": (
                f"chore(docs): update {package.id} API reference ({source_ref})"
            ),
        },
    )


def ensure_navigation_child(parent_data_path: Path, child_name: str) -> bool:
    if parent_data_path.exists():
        content = parent_data_path.read_text(encoding="utf-8")
        try:
            data = tomllib.loads(content)
        except tomllib.TOMLDecodeError as exc:
            raise SystemExit(
                f"Invalid parent navigation file: {parent_data_path}"
            ) from exc
        children = data.get("children_order", [])
        if not isinstance(children, list) or not all(
            isinstance(child, str) for child in children
        ):
            raise SystemExit(
                f"children_order must be a list of strings: {parent_data_path}"
            )
        if child_name in children:
            return False
        children.append(child_name)
        replacement = (
            "children_order = ["
            + ", ".join(json.dumps(child) for child in children)
            + "]"
        )
        if not CHILDREN_ORDER_RE.search(content):
            replacement = f"{replacement}\n{content}"
        else:
            replacement = CHILDREN_ORDER_RE.sub(replacement, content, count=1)
        parent_data_path.write_text(replacement, encoding="utf-8")
        return True

    parent_data_path.parent.mkdir(parents=True, exist_ok=True)
    parent_data_path.write_text(
        f"children_order = [{json.dumps(child_name)}]\n", encoding="utf-8"
    )
    return True


def trees_equal(destination: Path, reference: Path) -> bool:
    if not destination.is_dir():
        return False
    comparison = filecmp.dircmp(destination, reference)
    if comparison.left_only or comparison.right_only or comparison.common_funny:
        return False
    if any(
        not filecmp.cmp(destination / name, reference / name, shallow=False)
        for name in comparison.common_files
    ):
        return False
    return all(
        trees_equal(destination / name, reference / name)
        for name in comparison.common_dirs
    )


def render_release_notes(
    package: PackageConfig, source_ref: str, source_sha: str
) -> str:
    return (
        "## Generated Python API reference update\n\n"
        f"- `{package.id}` {source_ref} (`{source_sha[:12]}`)\n\n"
        "This pull request was created by the manifest-driven "
        "pydoctor reference export workflow.\n"
    )


def write_github_output(path: Path, values: dict[str, str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as file:
        for name, value in values.items():
            file.write(f"{name}={value}\n")


if __name__ == "__main__":
    main()
