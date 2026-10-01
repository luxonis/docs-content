import json
import os
import re
import sys
import shutil
from inspect import Parameter, Signature
from pathlib import Path
from typing import List

import pydoctor
import docutils
from pydoctor.templatewriter import IWriter, TemplateLookup
from pydoctor.epydoc.markup import Field
from pydoctor.epydoc.markup._pyval_repr import colorize_pyval, colorize_inline_pyval
from pydoctor.epydoc.markup.epytext import parse_docstring
from pydoctor.model import Options, Documentable, DocumentableKind, Class, Function, Attribute

def remove_html_tags(text):
  clean = re.compile('<.*?>')
  return re.sub(clean, '', text)


def flatten(text: str):
  """Collapse the line breaks pydoctor wraps long rendered values with.

  A nested annotation is laid out over several lines -- `list[int]` comes back
  as "list\n\n[\n\n\n\nint\n]" -- and the schema stores one line per value, so
  every consumer would otherwise have to strip them itself.
  """
  return ''.join(text.strip().splitlines())


def serialize_annotation(annotation: str):
  # annotation == <code>{annotation_type}</code>
  return annotation.replace("<code>", "").replace("</code>", "")


def serialize_parameter(parameter: Parameter):
  data = {
    "name": parameter.name,
    "kind": str(parameter.kind),
  }

  if parameter.annotation is not Parameter.empty:
    formatter = parameter.annotation
    node = formatter._colorized.to_node()
    data["type"] = flatten(remove_html_tags(node.astext()))
    data["type_in_parts"] = node_to_nested_refs(node, None, formatter._linker)
  if parameter.default is not Parameter.empty:
    data["default"] = flatten(remove_html_tags(colorize_inline_pyval(parameter.default).to_node().astext()))

  return data


def serialize_attribute(obj, attr: Attribute):
  if (attr.annotation is not None):
    obj["type"] = flatten(colorize_inline_pyval(attr.annotation).to_node().astext())

  if (attr.value is not None):
    doc = colorize_pyval(
      attr.value,
      linelen=attr.system.options.pyvalreprlinelen,
      maxlines=attr.system.options.pyvalreprmaxlines
    )

    obj["value"] = flatten(doc.to_node().astext())


def node_to_nested_refs(node, ref=None, linker=None):
  entries = []
  if isinstance(node, pydoctor.epydoc.docutils.obj_reference):
    ref = linker.obj.expandName(node.attributes['refuri'])

  if len(node.children) > 0:
    for child in node.children:
      entries.extend(node_to_nested_refs(child, ref, linker))
  else:
    if isinstance(node, pydoctor.epydoc.docutils.wbr):
      return []
    text = node.astext().strip()
    if len(text) > 0:
      entry = { "text": text }
      if ref is not None:
        entry["ref"] = ref
      entries.append(entry)
  return entries

def serialize_signature(signature: Signature):
  data = {
    "parameters": list(map(serialize_parameter, signature.parameters.values()))
  }

  if signature.return_annotation is not Signature.empty:
    node = signature.return_annotation._colorized.to_node()
    name = flatten(node.astext())
    data["return_annotation"] = {
      "name": name,
      "kind": "RETURN_TYPE",
      "type": name,
      "type_in_parts": node_to_nested_refs(node, None, signature.return_annotation._linker)
    }

  return data


def serialize_function(obj, func: Function):
  obj["is_async"] = func.is_async

  if func.signature is not None:
    obj["signature"] = serialize_signature(func.signature)

  # pybind11 emits every overloaded method as a set of @overload stubs. pydoctor
  # keeps those out of `signature` -- which stays None -- so without this the
  # method renders with no parameters at all. Publish them all, and use the
  # first as `signature` so a single-signature reader still shows something.
  if func.overloads:
    obj["overloads"] = [serialize_signature(o.signature) for o in func.overloads]
    obj.setdefault("signature", obj["overloads"][0])


def serialize_docstring_field(field: Field):
  obj = {
    "name": field.tag(),
  }

  try:
    obj["body"] = field.body().to_node().astext()
  except NotImplementedError:
    obj["body"] = str(field.body())

  if field.arg() is not None:
    obj["arg"] = field.arg()
  return obj


def build_json(json_arr, documentables: List[Documentable]):
  for doc in documentables:
    obj = {
      "name": doc.fullName(),
      "short_name": doc.name,
      "kind": doc.kind.name,
      "is_visible": doc.isVisible,
      "is_private": doc.isPrivate,
      "children": [],
    }

    # if (doc.parsed_docstring is None) and (doc.docstring is not None):
      # print(doc.docstring)
      # doc.parsed_docstring = parse_docstring(doc.docstring, [])

    
    if doc.parsed_docstring is not None:
      obj["docstring"] = {
        "fields": list(map(serialize_docstring_field, doc.parsed_docstring.fields))
      }
      if doc.parsed_docstring.has_body:
        try:
          obj["docstring"]["summary"] = doc.parsed_docstring.get_summary().to_node().astext()
          obj["docstring"]["all"] = doc.parsed_docstring.to_node().astext()
        except NotImplementedError:
          obj["docstring"]["all"] = str(doc.parsed_docstring)
      
    elif doc.docstring is not None:
      obj["docstring"] = {
        "all": doc.docstring
      }

    if doc.parent is not None:
      obj["parent"] = doc.parent.fullName()

    build_json(obj["children"], doc.contents.values())

    if doc.kind is DocumentableKind.CLASS:
      cls: Class = doc
      obj["bases"] = cls.bases
    elif doc.kind is DocumentableKind.FUNCTION or doc.kind is DocumentableKind.METHOD or doc.kind is DocumentableKind.STATIC_METHOD:
      serialize_function(obj, doc)
    elif doc.kind is DocumentableKind.ATTRIBUTE or doc.kind is DocumentableKind.CONSTANT or doc.kind is DocumentableKind.VARIABLE or doc.kind is DocumentableKind.TYPE_ALIAS or doc.kind is DocumentableKind.TYPE_VARIABLE or doc.kind is DocumentableKind.CLASS_VARIABLE:
      serialize_attribute(obj, doc)

    json_arr.append(obj)

class JsonWriter(IWriter):
  def __init__(self, build_directory: Path, template_lookup: TemplateLookup):
    self.build_directory = build_directory
    pass

  def prepOutputDirectory(self):
    if self.build_directory.exists():
      shutil.rmtree(self.build_directory)
    os.mkdir(self.build_directory)
    pass

  def writeIndividualFiles(self, obs):
    pass

  def writeSummaryPages(self, system):
    json_ready = []
    build_json(json_ready, system.rootobjects)

    jsonified = json.dumps(json_ready)
    with open(str(self.build_directory) + "/output.json", "w") as f:
      f.write(jsonified)
    pass