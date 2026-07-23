from typing import List
from xml.etree import ElementTree as ET

def Text(text: str):
    return {"kind": "text", "content": text}


def Link(text: str, url: str):
    return {"kind": "link", "content": text, "url": url}


def ItemList(items: List[dict]):
    return {"kind": "list", "content": items}


def PairListItem(key, value):
    return {"key": key, "value": value}


def PairList(items: List[dict]):
    return {"kind": "pair_list", "content": items}


def Section(kind: str, content: List[dict]):
    return {"kind": "section", "type": kind, "content": content}
