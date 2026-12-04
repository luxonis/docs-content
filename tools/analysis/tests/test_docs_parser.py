import json
import subprocess
import sys
from pathlib import Path


PARSER = Path(__file__).resolve().parents[1] / "docs_parser"


def test_class_keeps_public_static_and_instance_members(tmp_path: Path) -> None:
    xml = tmp_path / "xml"
    xml.mkdir()
    (xml / "index.xml").write_text(
        """
        <doxygenindex>
          <compound refid="namespaceexample" kind="namespace">
            <name>example</name>
          </compound>
        </doxygenindex>
        """,
        encoding="utf-8",
    )
    (xml / "namespaceexample.xml").write_text(
        """
        <doxygen>
          <compounddef id="namespaceexample" kind="namespace">
            <compoundname>example</compoundname>
            <innerclass refid="classWidget" prot="public">example::Widget</innerclass>
          </compounddef>
        </doxygen>
        """,
        encoding="utf-8",
    )
    (xml / "classWidget.xml").write_text(
        """
        <doxygen>
          <compounddef id="classWidget" kind="class" prot="public">
            <compoundname>example::Widget</compoundname>
            <sectiondef kind="public-func">
              <memberdef kind="function" id="widget_reset" prot="public" static="no">
                <type>void</type>
                <name>reset</name>
              </memberdef>
            </sectiondef>
            <sectiondef kind="public-static-func">
              <memberdef kind="function" id="widget_create" prot="public" static="yes">
                <type>Widget</type>
                <name>create</name>
              </memberdef>
            </sectiondef>
            <sectiondef kind="public-attrib">
              <memberdef kind="variable" id="widget_size" prot="public" static="no">
                <type>int</type>
                <name>size</name>
              </memberdef>
            </sectiondef>
            <sectiondef kind="public-static-attrib">
              <memberdef kind="variable" id="widget_limit" prot="public" static="yes">
                <type>int</type>
                <name>limit</name>
              </memberdef>
            </sectiondef>
            <sectiondef kind="protected-static-func">
              <memberdef kind="function" id="widget_validate" prot="protected" static="yes">
                <type>bool</type>
                <name>validate</name>
              </memberdef>
            </sectiondef>
          </compounddef>
        </doxygen>
        """,
        encoding="utf-8",
    )

    subprocess.run([sys.executable, str(PARSER)], cwd=tmp_path, check=True)

    schema = json.loads((tmp_path / "api.json").read_text(encoding="utf-8"))
    widget = schema["namespaces"][0]["classes"][0]
    assert [(member["name"], member["isStatic"]) for member in widget["functions"]] == [
        ("reset", False),
        ("create", True),
    ]
    assert [(member["name"], member["isStatic"]) for member in widget["variables"]] == [
        ("size", False),
        ("limit", True),
    ]
