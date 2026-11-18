import pytest

from tools.snippet_check import explain
from tools.snippet_check.common import Finding, Result


def _f(message, lang="python", check="types", file="docs/a/page.mdoc", line=10, code="", hint=""):
    return Finding(file=file, line=line, lang=lang, check=check, message=message, code_line=code, hint=hint)


@pytest.mark.parametrize("finding,kind,title", [
    (_f("`dai` has no attribute `RawStereoDepthConfig`", check="symbol"),
     explain.MISSING, "`dai.RawStereoDepthConfig` doesn't exist"),
    (_f('Cannot access attribute "getRgbFrame" for class "RGBDData" Attribute "getRgbFrame" is unknown'),
     explain.MISSING, "`RGBDData.getRgbFrame` doesn't exist"),
    (_f('Argument missing for parameter "nnArchive"', code="nn = dai.node.NeuralNetwork.build(a, b)"),
     explain.WRONG_CALL, "`dai.node.NeuralNetwork.build(...)` is called on the class, not on a node"),
    (_f('Argument of type "type[ResizeMode]" cannot be assigned to parameter "mode"'),
     explain.WRONG_CALL, "Passes the enum type `ResizeMode` instead of one of its values"),
    (_f("SyntaxError: invalid non-printable character U+202F", check="syntax"),
     explain.SYNTAX, "Invisible character U+202F in the code"),
    (_f("'XLinkOut' is not a member of 'dai::node'; did you mean 'dai::node::internal::XLinkOut'?",
        lang="cpp", check="compile"),
     explain.MISSING, "`dai::node::XLinkOut` doesn't exist"),
    (_f("'using std::__shared_ptr_access<dai::node::Sync, __gnu_cxx::_S_atomic, false, false>::element_type = "
        "class dai::node::Sync' {aka 'class dai::node::Sync'} has no member named 'input'; did you mean 'Input'?",
        lang="cpp", check="compile"),
     explain.MISSING, "`dai::node::Sync::input` doesn't exist"),
    (_f("expected primary-expression before '.' token", lang="cpp", check="compile",
        code="device.setLogLevel(dai::LogLevel.WARN);"),
     explain.SYNTAX, "Python syntax in a C++ snippet (`dai.` instead of `dai::`)"),
    (_f("no matching function for call to 'dai::NNModelDescription::NNModelDescription(const char [12])'",
        lang="cpp", check="compile"),
     explain.WRONG_CALL, "`dai::NNModelDescription::NNModelDescription(...)` is called with arguments it doesn't accept"),
    (_f("request for member 'link' in 'videoStream', which is of pointer type 'dai::Node::Output*'",
        lang="cpp", check="compile"),
     explain.WRONG_CALL, "`.link` used on a pointer"),
])
def test_classify(finding, kind, title):
    _, got_kind, got_title, _ = explain.classify(finding)
    assert (got_kind, got_title) == (kind, title)


def test_compiler_suggestion_becomes_hint():
    f = _f("'XLinkOut' is not a member of 'dai::node'; did you mean 'dai::node::internal::XLinkOut'?",
           lang="cpp", check="compile")
    assert "dai::node::internal::XLinkOut" in explain.classify(f)[3]


def test_group_merges_repeats_languages_and_checks():
    findings = [
        # Same missing API on three lines in two files, in Python (symbol + pyright on one line) and C++.
        _f("`dai.ImgResizeMode` has no attribute `RESIZE`", check="symbol", line=5,
           hint="Valid values: `CROP`."),
        _f('Cannot access attribute "RESIZE" for class "type[ImgResizeMode]"', line=5),
        _f("`dai.ImgResizeMode` has no attribute `RESIZE`", check="symbol", file="docs/b.mdoc", line=7),
        _f("'RESIZE' is not a member of 'dai::ImgResizeMode'", lang="cpp", check="compile", line=30),
        # `.setResize` on a shared_ptr joins the missing `setResize` reported for Python.
        _f('Cannot access attribute "setResize" for class "ImageManipConfig"', line=50),
        _f("'class std::shared_ptr<dai::ImageManipConfig>' has no member named 'setResize'",
           lang="cpp", check="compile", line=60),
        # ... but stays a usage problem when nothing says the member is gone.
        _f("'class std::shared_ptr<dai::BenchmarkReport>' has no member named 'fps'",
           lang="cpp", check="compile", line=70),
    ]
    problems = explain.group(findings)
    titles = [p.title for p in problems]
    assert titles[0] == "`dai.ImgResizeMode.RESIZE` doesn't exist"
    resize = problems[0]
    assert resize.langs == ["python", "cpp"]
    assert resize.lines == [("docs/a/page.mdoc", 5), ("docs/a/page.mdoc", 30), ("docs/b.mdoc", 7)]
    assert resize.hint == "Valid values: `CROP`."
    set_resize = next(p for p in problems if "setResize" in p.title)
    assert set_resize.kind == explain.MISSING and set_resize.langs == ["python", "cpp"]
    fps = next(p for p in problems if "fps" in p.title)
    assert fps.kind == explain.WRONG_CALL


def test_ranges():
    assert explain.ranges([3, 4, 5, 9, 11, 12]) == [(3, 5), (9, 9), (11, 12)]


def test_page_url():
    assert explain.page_url("docs/software-v3/nodes/camera.mdoc") == "https://docs.luxonis.com/software-v3/nodes/camera/"
    assert explain.page_url("docs/software-v3/inference/_index.mdoc", "Inputs & Outputs") == \
        "https://docs.luxonis.com/software-v3/inference/#Inputs%20%26%20Outputs"


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setattr(explain, "REPO_ROOT", tmp_path)
    for fn in (explain._lines, explain._includers):
        fn.cache_clear()
    yield tmp_path
    for fn in (explain._lines, explain._includers):
        fn.cache_clear()


def _write(root, path, text):
    p = root / path
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)


def test_locate_page_section_ignores_comments_in_code(repo):
    _write(repo, "docs/sw/nodes/camera.mdoc",
           '---\ntitle = "Camera"\n---\n# Camera\n## Usage\n```python\n# not a heading\nx = 1\n```\n')
    [loc] = explain.locate("docs/sw/nodes/camera.mdoc", 8)
    assert (loc.page_title, loc.section) == ("Camera", "Usage")
    assert loc.url.endswith("/sw/nodes/camera/#Usage")


def test_locate_partial_on_including_pages(repo):
    _write(repo, "partials/sw/stereo_rvc4.mdoc", "```python\nx = dai.Foo\n```\n")
    _write(repo, "partials/sw/wrapper.mdoc", '{% partial file="sw/stereo_rvc4" /%}\n')
    _write(repo, "docs/sw/stereo.mdoc", '# Stereo\n## RVC4 filters\n{% partial file="sw/stereo_rvc4" /%}\n')
    _write(repo, "docs/sw/other.mdoc", '# Other\n## Via wrapper\n{% partial file="sw/wrapper" /%}\n')
    locs = explain.locate("partials/sw/stereo_rvc4.mdoc", 2)
    assert sorted((loc.page, loc.section) for loc in locs) == [
        ("docs/sw/other.mdoc", "Via wrapper"), ("docs/sw/stereo.mdoc", "RVC4 filters")]


def test_report_section_is_grouped_and_linked(repo):
    from tools.snippet_check.report import build_report

    _write(repo, "docs/sw/nodes/camera.mdoc", '# Camera\n## Usage\n```python\n' + "x = 1\n" * 10 + "```\n")
    rel = Result("release", "python", "3.12.1", snippets_checked=5, findings=[
        _f("`dai` has no attribute `Gone`", check="symbol", file="docs/sw/nodes/camera.mdoc", line=line,
           code="x = dai.Gone", hint="Did you mean `dai.Here`?") for line in (4, 5, 6)
    ])
    dev = Result("develop", "python", "3.13.0.dev", core_sha="abc", snippets_checked=5, findings=list(rel.findings))
    body, _ = build_report({("release", "python"): rel, ("develop", "python"): dev},
                           "https://github.com/o/r/blob/main", "", "", "", "")
    assert "1 problem on 3 lines across 1 page" in body
    assert "#### 1. `dai.Gone` doesn't exist" in body
    assert "**repeats on 3 lines** on 1 page" in body
    assert "**Fix:** Did you mean `dai.Here`?" in body
    assert "[Camera › Usage](https://docs.luxonis.com/sw/nodes/camera/#Usage)" in body
    assert "(https://github.com/o/r/blob/main/docs/sw/nodes/camera.mdoc#L4-L6)" in body
