from xml.etree import ElementTree as ET

parsed_files = {}

def get_or_parse_xml(path: str):
    if path not in parsed_files:
        parsed_files[path] = (
            ET.parse(f"./xml/{path}").getroot().find("compounddef")
        )
        if parsed_files[path] is None:
            raise Exception("File " + path + " has no <compounddef>")
    return parsed_files[path]


member_compounds = {}

def load_member_index(index: ET.ElementTree):
    for compound in index.getroot().findall("compound"):
        for member in compound.findall("member"):
            member_compounds.setdefault(member.get("refid"), []).append(compound.get("refid"))


def find_memberdef(refid: str):
    for compound in member_compounds.get(refid, []):
        memberdef = get_or_parse_xml(f"{compound}.xml").find(f".//memberdef[@id='{refid}']")
        if memberdef is not None:
            return memberdef
    return None


def get_nullable_field(
    element: ET.Element, tag: str, default=None, get_text: bool = True
):
    value = element.find(tag)
    if value is None or value.text is None:
        return default
    return value if not get_text else value.text
