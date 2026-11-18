import ast
import types

from tools.snippet_check.check_cpp import split_snippet, wrap
from tools.snippet_check.check_python import check_symbols, prelude_for, prepare
from tools.snippet_check.common import Snippet, extract_from_text, load_config

DOC = """\
Intro

```python
import depthai as dai
pipeline = dai.Pipeline()
```

1. A list item

   ```cpp
   auto cam = pipeline.create<dai::node::Camera>();
   ```

```python {% src-url="https://raw.githubusercontent.com/luxonis/depthai-core/main/x.py" %}
```

````bash
```python
not a python fence
```
````
"""


def test_extract_skips_src_url_and_nested_fences():
    snippets = extract_from_text(DOC, "page.mdoc")
    assert [(s.lang, s.line) for s in snippets] == [("python", 4), ("cpp", 11)]
    assert snippets[1].code.startswith("auto cam")  # list indentation removed


def test_prepare_adds_body_to_signatures():
    code = "def build(self, x: dai.Node.Output) -> 'X':\n\ndef run(self):\n"
    fixed, line_map, error = prepare(code)
    assert error is None
    ast.parse(fixed)
    assert len(line_map) == len(fixed.splitlines())


def test_prepare_reports_real_syntax_errors():
    _, _, error = prepare("cam.requestOutput(size=(640, 480))\n")
    assert error is not None


def _fake_dai():
    dai = types.ModuleType("depthai")
    dai.node = types.ModuleType("depthai.node")

    class IMU:
        def build(self):
            pass

    class Type:
        NV12 = 1

    class ImgFrame:
        pass

    ImgFrame.Type = Type
    dai.node.IMU = IMU
    dai.ImgFrame = ImgFrame
    return dai


def test_check_symbols():
    tree = ast.parse(
        "x = pipeline.create(dai.node.IMU)\n"
        "t = dai.ImgFrame.Type.NV12\n"
        "y = dai.node.ColorCamera\n"
        "z = dai.ImgFrame.Type.RGB888\n"
        "w = dai.node.IMU.build\n"
    )
    problems = check_symbols(tree, _fake_dai())
    assert problems == [
        (3, "`dai.node` has no attribute `ColorCamera`", ""),
        (4, "`dai.ImgFrame.Type` has no attribute `RGB888`", ""),
    ]


def test_suggest():
    import enum

    from tools.snippet_check.check_python import suggest

    dai = _fake_dai()

    class RGBDData:
        def getRGBFrame(self):
            pass

    class ResizeMode(enum.Enum):
        CROP = 0
        STRETCH = 1

    class StereoDepth:
        pass

    class StereoDepthConfig:
        pass

    dai.node.StereoDepth = StereoDepth
    dai.StereoDepthConfig = StereoDepthConfig
    assert suggest("getRgbFrame", RGBDData) == "Did you mean `getRGBFrame`?"
    assert suggest("RESIZE", ResizeMode, owner_path="dai.ImgResizeMode") == "Valid values: `CROP`, `STRETCH`."
    assert suggest("StereoDepth", dai, dai, "dai") == "Did you mean `dai.node.StereoDepth`?"
    assert suggest("RawStereoDepthConfig", dai, dai, "dai") == "Did you mean `dai.StereoDepthConfig`?"
    assert suggest("somethingElse", RGBDData) == ""


def test_prelude_only_for_unassigned_names():
    config = load_config()
    assert any(l.startswith("pipeline:") for l in prelude_for(ast.parse("pipeline.start()"), config))
    assert not any(l.startswith("pipeline:") for l in prelude_for(ast.parse("pipeline = dai.Pipeline()"), config))


def test_split_snippet_globals_and_body():
    code = """\
#include <iostream>
class HostDisplay : public dai::node::HostNode {
  public:
    void run() {}
};
void helper(int x) {
    std::cout << x;
}
auto cam = pipeline.create<dai::node::Camera>();
if (cam) {
    helper(1);
}
while(true) {
}
"""
    glob_lines, body_lines = split_snippet(code)
    glob_text = "\n".join(l for _, l in glob_lines)
    body_text = "\n".join(l for _, l in body_lines)
    assert "class HostDisplay" in glob_text and "void helper" in glob_text and "#include" in glob_text
    assert "auto cam" in body_text and "if (cam)" in body_text and "while(true)" in body_text
    assert "auto cam" not in glob_text


def test_wrap_maps_lines_back_to_snippet():
    snippet = Snippet(file="a.mdoc", line=10, lang="cpp", code="auto x = 1;\nauto y = 2;\n")
    source, line_map = wrap(snippet, load_config())
    lines = source.splitlines()
    for tu_line, snippet_line in line_map.items():
        assert lines[tu_line - 1] == snippet.code.splitlines()[snippet_line - 1]


def test_wrap_keeps_snippets_with_main_as_is():
    snippet = Snippet(file="a.mdoc", line=1, lang="cpp", code="int main() {\n  return 0;\n}\n")
    source, _ = wrap(snippet, load_config())
    assert source.count("int main") == 1


def test_prepare_multiline_signature():
    code = "def build(\n    self,\n    cam: int,\n) -> None:\n\nclass A:\n    def x(self):\n"
    fixed, line_map, error = prepare(code)
    assert error is None
    ast.parse(fixed)
    assert len(line_map) == len(fixed.splitlines())


def test_fail_on_findings_exits_and_annotates(capsys, monkeypatch):
    import pytest

    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    from tools.snippet_check.common import Finding, Result
    from tools.snippet_check.report import fail_on_findings

    f = Finding("a.mdoc", 3, "python", "types", 'Cannot access attribute "x"')
    results = {
        (t, l): Result(target=t, lang=l, depthai_version="v", findings=[f] if l == "python" else [])
        for t in ("release", "develop") for l in ("python", "cpp")
    }
    with pytest.raises(SystemExit):
        fail_on_findings(results)
    out = capsys.readouterr().out
    assert out.count("::error file=a.mdoc,line=3") == 1 and "develop + release" in out

    clean = {k: Result(target=r.target, lang=r.lang, depthai_version="v") for k, r in results.items()}
    fail_on_findings(clean)  # no exit
    del clean[("release", "cpp")]
    with pytest.raises(SystemExit):
        fail_on_findings(clean)


def test_stub_gaps_filter_by_receiver_class():
    from tools.snippet_check.check_python import StubGaps

    gaps = object.__new__(StubGaps)
    gaps.incomplete = {("NeuralNetwork", "build")}
    gaps.classes = {}
    code = (
        "cam = pipeline.create(dai.node.Camera).build()\n"
        "nn = pipeline.create(dai.node.NeuralNetwork)\n"
    )
    assert gaps.calls_incomplete_method("nn.build(cam, model)", code)
    assert gaps.calls_incomplete_method("x = pipeline.create(dai.node.NeuralNetwork).build(cam, m)", code)
    assert not gaps.calls_incomplete_method("cam.build(1, 2)", code)  # Camera.build is complete here
    assert not gaps.calls_incomplete_method("dai.node.NeuralNetwork.build(a, b)", code)  # called on the class
    assert gaps.calls_incomplete_method("unknown.build(a)", code)  # unknown receiver: by method name


def test_stub_gaps_bound_vector_params():
    from tools.snippet_check.check_python import _LIST_ARGUMENT, StubGaps

    class Warp:
        def setWarpMesh(self):
            """setWarpMesh(*args, **kwargs)
Overloaded function.

1. setWarpMesh(self: depthai.node.Warp, arg0: depthai.VectorPoint2f, arg1: int, arg2: int) -> None

2. setWarpMesh(self: depthai.node.Warp, arg0: list[tuple[float, float]], arg1: int, arg2: int) -> None
"""

        def setOutputSize(self):
            """setOutputSize(self: depthai.node.Warp, arg0: tuple[int, int]) -> depthai.node.Warp"""

        def getMesh(self):
            """getMesh(self: depthai.node.Warp) -> depthai.VectorPoint2f"""

    module = types.ModuleType("depthai")
    module.__file__ = "/nonexistent/depthai/__init__.py"
    module.Warp = Warp
    gaps = StubGaps(module)
    assert gaps.vector_params == {("Warp", "setWarpMesh")}  # a returned vector doesn't count

    code = "warp = pipeline.create(dai.node.Warp)\n"
    assert gaps.calls_vector_method("warp.setWarpMesh([p1, p2, p3, p4], 2, 2)", code)
    assert not gaps.calls_vector_method("warp.setOutputSize((512, 512))", code)
    assert _LIST_ARGUMENT.match('Argument of type "list[Point2f]" cannot be assigned to parameter "arg0"')
    assert not _LIST_ARGUMENT.match('Argument of type "type[ResizeMode]" cannot be assigned')


def test_tainted_names_follow_undeclared_context():
    from tools.snippet_check.check_cpp import _tainted_names

    lines = [
        "auto* outB = camB->requestOutput(size);",       # 1: camB undeclared (context line)
        "auto* outC = outB;",                             # 2: derived from outB
        "auto stitching = pipeline.create<X>()->build({outB, outC});",  # 3: uses tainted vars
        "auto other = pipeline.create<Y>();",             # 4: unrelated
    ]
    tainted = _tainted_names(lines, context_lines={1})
    assert {"outB", "outC", "stitching"} <= tainted
    assert "other" not in tainted
