from xml.etree import ElementTree as ET

from basic_node import ItemList, PairList, PairListItem, Section, Text, Link
from utils import get_nullable_field, get_or_parse_xml


def get_tail(element: ET.Element):
    return Text(element.tail) if element.tail and element.tail.strip() else None


def TextArray(element: ET.Element, raw: bool = False, without_tail: bool = False):
    array = []

    if element is None:
        return array

    if element.text and element.text.strip():
        array.append(Text(element.text))

    for child in element:
        match child.tag:
            case "para":
                array.extend(TextArray(child, raw=True))
            case "ref":
                url = "#" + child.get("refid")
                array.append(Link(child.text, url))
                if child.tail and child.tail.strip():
                    array.append(Text(child.tail))
            case "parameterlist":
                array.append(ParamList(child))
            case "itemizedlist":
                items = [TextArray(item) for item in child.findall("listitem")]
                array.append(ItemList(items))
            case "simplesect":
                kind = child.get("kind")
                array.append(Section(kind, TextArray(child, without_tail=True)))

    tail = get_tail(element)
    if not without_tail and tail:
        array.append(tail)

    if raw:
        return array

    return {"kind": "text_array", "children": array}


def Class(element: ET.Element):
    refid = element.get("refid")
    element = get_or_parse_xml(f"{refid}.xml")

    node_id = element.get("id")
    name = element.find("compoundname").text
    kind = element.get("kind")
    is_abstract = element.get("abstract") == "yes"
    derived_classes = [
        {"id": node.get("refid"), "name": node.text}
        for node in element.findall("derivedcompoundref")
    ]
    include = get_nullable_field(element, "includes", None)
    short_description = TextArray(element.find("briefdescription"))
    full_description = TextArray(element.find("detaileddescription"))
    classes = [
        Class(node)
        for node in element.findall("innerclass")
        if node.get("prot") == "public"
    ]
    functions = []
    variables = []
    enums = []

    sections = element.findall("sectiondef")
    for section in sections:
        members = section.findall("memberdef")
        match section.get("kind"):
            case "public-func":
                functions = [Function(node) for node in members]
            case "public-attrib":
                variables = [Variable(node) for node in members]
            case "public-type":
                enums = [Enum(node) for node in members]

    return {
        "id": node_id,
        "name": name,
        "kind": kind,
        "isAbstract": is_abstract,
        "derivedClasses": derived_classes,
        "include": include,
        "functions": functions,
        "variables": variables,
        "classes": classes,
        "enums": enums,
        "shortDescription": short_description,
        "fullDescription": full_description,
    }


def EnumValue(element: ET.Element):
    return {
        "kind": "enum_value",
        "name": element.find("name").text,
        "shortDescription": TextArray(element.find("briefdescription")),
        "fullDescription": TextArray(element.find("detaileddescription")),
    }


def Enum(element: ET.Element):
    values = [EnumValue(node) for node in element.findall("enumvalue")]
    return BaseNode(
        "enum",
        element,
        {
            "values": values,
        },
    )


def BaseNode(kind: str, element: ET.Element, rest: dict = dict()):
    node_id = element.get("id")
    name = element.find("name").text
    is_static = element.get("static") == "yes"
    node_type = TextArray(element.find("type"))
    short_description = TextArray(element.find("briefdescription"))
    full_description = TextArray(element.find("detaileddescription"))
    return {
        "kind": kind,
        "id": node_id,
        "name": name,
        "isStatic": is_static,
        "type": node_type,
        "shortDescription": short_description,
        "fullDescription": full_description,
        **rest,
    }


def Typedef(element: ET.Element):
    return BaseNode("typedef", element)


def Variable(element: ET.Element):
    definition = get_nullable_field(element, "definition", "")
    is_const = element.get("constexpr") == "yes"
    is_mutable = element.get("mutable") == "yes"
    return BaseNode(
        "variable",
        element,
        {
            "definition": definition,
            "isConst": is_const,
            "isMutable": is_mutable,
        },
    )


def ParamList(element: ET.Element):
    children = []
    items = element.findall("parameteritem")
    for item in items:
        name = item.find("parameternamelist").find("parametername").text
        description = TextArray(item.find("parameterdescription"))
        children.append(PairListItem(name, description))

    return Section("parameters", PairList(children))


def FunctionParam(element: ET.Element):
    node_type = TextArray(element.find("type"))
    name = get_nullable_field(element, "declname")

    return {
        "kind": "function_param",
        "type": node_type if name else None,
        "name": name if name else node_type,
        "value": get_nullable_field(element, "declval"),
    }


def Function(element: ET.Element):
    is_const = element.get("constexpr") == "yes"
    is_mutable = element.get("mutable") == "yes"
    is_explicit = element.get("explicit") == "yes"
    is_inline = element.get("inline") == "yes"
    arguments = [FunctionParam(node) for node in element.findall("param")]
    return BaseNode(
        "function",
        element,
        {
            "arguments": arguments,
            "isConst": is_const,
            "isMutable": is_mutable,
            "isExplicit": is_explicit,
            "isInline": is_inline,
        },
    )


def Namespace(element: ET.Element):
    refid = element.get("refid")
    xml = get_or_parse_xml(f"{refid}.xml")

    node_id = xml.get("id")
    name = xml.find("compoundname").text
    classes = xml.findall("innerclass")
    namespaces = xml.findall("innernamespace")
    enums = []
    typedefs = []
    variables = []
    functions = []

    sections = xml.findall("sectiondef")
    for section in sections:
        members = section.findall("memberdef")
        match section.get("kind"):
            case "enum":
                enums = members
            case "typedef":
                typedefs = members
            case "var":
                variables = members
            case "func":
                functions = members

    return {
        "kind": "namespace",
        "id": node_id,
        "name": name,
        "classes": [Class(node) for node in classes if node.get("prot") == "public"],
        "namespaces": [Namespace(node) for node in namespaces],
        "enums": [Enum(node) for node in enums],
        "typedefs": [Typedef(node) for node in typedefs],
        "variables": [Variable(node) for node in variables],
        "functions": [
            Function(node) for node in functions if node.get("prot") == "public"
        ],
    }


def Root(element: ET.Element):
    nodes = element.findall("compound")

    namespaces = []

    for node in nodes:
        match node.get("kind"):
            case "namespace":
                name = node.find("name").text
                if (
                    "::" not in name
                ):  # Note: skip nested namespaces becase it will be parsed within parent ones
                    namespaces.append(Namespace(node))

    return {
        "kind": "root",
        "namespaces": namespaces,
    }


# TODO: Add members array (only names & refs)
