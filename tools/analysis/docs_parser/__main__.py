from xml.etree import ElementTree as ET
import json

from complex_node import Root
from utils import load_member_index


def main():
    print("[parser] Parsing XML...")
    root = ET.parse(f"./xml/index.xml")
    load_member_index(root)

    print("[parser] Parsing docs (JSON)...")
    docs = Root(root)

    print("[parser] Writing docs...")
    with open("./api.json", "w", encoding="utf-8") as file:
        json.dump(docs, file, ensure_ascii=False, indent=2)

    print("[parser] DONE (written to ./api.json)")


if __name__ == "__main__":
    main()
