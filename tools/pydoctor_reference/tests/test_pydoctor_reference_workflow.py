from dataclasses import replace
from pathlib import Path, PurePosixPath

import pytest

from tools.pydoctor_reference.workflow import (
    PackageConfig,
    apply_reference,
    load_manifest,
    resolve_source_ref,
)


def package_config() -> PackageConfig:
    return PackageConfig(
        id="example-sdk",
        source="example/example-sdk",
        release="latest",
        python_version="3.11",
        package="example_sdk",
        source_path=PurePosixPath("example_sdk"),
        project_name="Example SDK",
        article_root="cloud.example.example-sdk",
        destination_dir=PurePosixPath("docs/cloud/example/example-sdk"),
        include_modules=("example_sdk.__main__",),
        page_titles={"example_sdk.__main__": "CLI"},
    )


def write_reference(root: Path, content: str) -> None:
    root.mkdir(parents=True)
    (root / "_index.mdoc").write_text(content, encoding="utf-8")


def test_load_manifest_returns_workflow_matrix() -> None:
    manifest = Path(__file__).resolve().parents[1] / "packages.toml"

    packages = load_manifest(manifest)

    assert [item.id for item in packages] == [
        "luxonis-ml",
        "hubai-sdk",
        "modelconverter",
        "depthai-nodes",
        "luxonis-train",
    ]
    assert packages[0].id == "luxonis-ml"
    assert packages[0].source == "luxonis/luxonis-ml"
    assert packages[0].python_version == "3.10"
    assert packages[1].id == "hubai-sdk"
    assert packages[1].source == "luxonis/hubai-sdk"
    assert packages[1].python_version == "3.10"
    assert packages[2].id == "modelconverter"
    assert packages[2].source == "luxonis/modelconverter"
    assert packages[2].release == "latest"
    assert packages[2].python_version == "3.10"
    assert packages[2].package == "modelconverter"
    assert packages[2].source_path == PurePosixPath("modelconverter")
    assert packages[2].destination_dir == PurePosixPath(
        "docs/software-v3/ai-inference/conversion/rvc-conversion/offline/"
        "modelconverter"
    )
    assert packages[2].include_modules == ("modelconverter.__main__",)
    assert packages[3].source == "luxonis/depthai-nodes"
    assert packages[3].release == "latest"
    assert packages[3].python_version == "3.10"
    assert packages[3].package == "depthai_nodes"
    assert packages[3].source_path == PurePosixPath("depthai_nodes")
    assert packages[3].destination_dir == PurePosixPath(
        "docs/software-v3/ai-inference/inference/depthai-nodes"
    )

    assert packages[4].source == "luxonis/luxonis-train"
    assert packages[4].release == "latest"
    assert packages[4].python_version == "3.10"
    assert packages[4].package == "luxonis_train"
    assert packages[4].source_path == PurePosixPath("luxonis_train")
    assert packages[4].destination_dir == PurePosixPath(
        "docs/software-v3/ai-inference/model-source/training/luxonis-train"
    )
    assert packages[4].include_modules == ("luxonis_train.__main__",)
    assert packages[4].page_titles == {"luxonis_train.__main__": "CLI"}


def test_load_manifest_rejects_destination_outside_docs(tmp_path: Path) -> None:
    manifest = tmp_path / "packages.toml"
    manifest.write_text(
        """
version = 1

[[packages]]
id = "example-sdk"
source = "example/example-sdk"
release = "latest"
package = "example_sdk"
source_path = "example_sdk"
project_name = "Example SDK"
article_root = "cloud.example.example-sdk"
destination_dir = "generated/reference"
""",
        encoding="utf-8",
    )

    with pytest.raises(SystemExit, match="below docs"):
        load_manifest(manifest)


def test_load_manifest_defaults_to_python_310(tmp_path: Path) -> None:
    manifest = tmp_path / "packages.toml"
    manifest.write_text(
        """
version = 1

[[packages]]
id = "example-sdk"
source = "example/example-sdk"
release = "latest"
package = "example_sdk"
source_path = "example_sdk"
project_name = "Example SDK"
article_root = "cloud.example.example-sdk"
destination_dir = "docs/cloud/example/example-sdk"
""",
        encoding="utf-8",
    )

    assert load_manifest(manifest)[0].python_version == "3.10"


def test_apply_reference_replaces_changed_destination(tmp_path: Path) -> None:
    package = package_config()
    repository = tmp_path / "repository"
    parent_dir = repository / package.destination_dir
    parent_dir.mkdir(parents=True)
    (parent_dir / "_data.toml").write_text(
        'children_order = ["introduction"]\n', encoding="utf-8"
    )
    destination = parent_dir / package.reference_dir
    destination.mkdir(parents=True)
    (destination / "_index.mdoc").write_text("old", encoding="utf-8")
    reference = tmp_path / "reference"
    write_reference(reference, "new")
    release_notes = tmp_path / "release-notes.md"
    github_output = tmp_path / "github-output.txt"

    apply_reference(
        package,
        reference_dir=reference,
        repository_root=repository,
        source_ref="v1.2.3",
        source_sha="a" * 40,
        release_notes=release_notes,
        github_output=github_output,
    )

    assert (destination / "_index.mdoc").read_text(encoding="utf-8") == "new"
    assert "example-sdk` v1.2.3 (`aaaaaaaaaaaa`)" in release_notes.read_text(
        encoding="utf-8"
    )
    assert "changed=true" in github_output.read_text(encoding="utf-8")
    assert (
        "reference_destination_dir="
        "docs/cloud/example/example-sdk/example-sdk-api-reference"
        in github_output.read_text(encoding="utf-8")
    )
    assert "example-sdk-api-reference" in (parent_dir / "_data.toml").read_text(
        encoding="utf-8"
    )


def test_apply_reference_does_not_replace_matching_destination(
    tmp_path: Path,
) -> None:
    package = package_config()
    repository = tmp_path / "repository"
    parent_dir = repository / package.destination_dir
    parent_dir.mkdir(parents=True)
    (parent_dir / "_data.toml").write_text(
        'children_order = ["example-sdk-api-reference"]\n', encoding="utf-8"
    )
    destination = parent_dir / package.reference_dir
    destination.mkdir(parents=True)
    (destination / "_index.mdoc").write_text("same", encoding="utf-8")
    reference = tmp_path / "reference"
    write_reference(reference, "same")
    release_notes = tmp_path / "release-notes.md"
    github_output = tmp_path / "github-output.txt"

    apply_reference(
        package,
        reference_dir=reference,
        repository_root=repository,
        source_ref="v1.2.3",
        source_sha="a" * 40,
        release_notes=release_notes,
        github_output=github_output,
    )

    assert "example-sdk` v1.2.3" in release_notes.read_text(encoding="utf-8")
    assert "changed=false" in github_output.read_text(encoding="utf-8")


def test_resolve_source_ref_uses_pinned_tag_without_network() -> None:
    package = replace(package_config(), release="v1.2.3")

    assert resolve_source_ref(package) == "v1.2.3"


def test_resolve_source_ref_uses_pinned_commit_without_network() -> None:
    commit = "a" * 40
    package = replace(package_config(), release=commit)

    assert resolve_source_ref(package) == commit
