from tools.analysis.pydoctor_json_writer import flatten


def test_nested_annotation_is_collapsed_to_one_line() -> None:
    assert flatten("list\n\n[\n\n\n\nint\n]") == "list[int]"
    assert flatten("typing.ClassVar\n\n[\n\n\n\nStitching.Mode\n\n]") == "typing.ClassVar[Stitching.Mode]"


def test_union_annotation_is_collapsed_to_one_line() -> None:
    assert (
        flatten("depthai.NNModelDescription\n\n|\n\ndepthai.NNArchive\n\n|\n\nstr")
        == "depthai.NNModelDescription|depthai.NNArchive|str"
    )


def test_surrounding_whitespace_is_dropped() -> None:
    assert flatten("\n\n'\n\n0.0.29\n\n'") == "'0.0.29'"


def test_single_line_value_is_unchanged() -> None:
    assert flatten("int") == "int"
    assert flatten("tuple[int, int]") == "tuple[int, int]"
