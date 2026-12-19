"""Interval-preserving JSON patch engine for atomic cache editions (M4).

The cache is edited through minimal text-span replacements on the original
document; untouched regions keep their exact bytes (BOM, whitespace, CRLF/LF,
indentation, key order). A global json.dumps of the cache is never used.
"""

from __future__ import annotations

import copy
import json
import math
import re
from dataclasses import dataclass, field
from typing import Any, Mapping

from .errors import EngineError
from .ids import canonical_entry_id
from .jsonutil import loads_strict

MILESTONE = "M4"
BOM = b"\xef\xbb\xbf"

ENTRY_FIELD_ORDER = (
    "id",
    "title",
    "kind",
    "claim",
    "status",
    "statusValues",
    "confidence",
    "sources",
    "user",
    "added",
    "updated",
    "resolved",
    "supersedes",
    "related",
    "tags",
    "_notes",
)

_JSON_NUMBER_RE = re.compile(r"-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?")


@dataclass
class Edit:
    start: int
    end: int
    replacement: str


@dataclass
class JMember:
    key: str
    key_start: int
    key_end: int
    value: "JNode"


@dataclass
class JNode:
    kind: str
    start: int
    end: int
    value: Any
    members: list[JMember] = field(default_factory=list)
    items: list["JNode"] = field(default_factory=list)

    def member(self, key: str) -> JMember | None:
        for item in self.members:
            if item.key == key:
                return item
        return None


class _TreeParser:
    def __init__(self, text: str) -> None:
        self.text = text
        self.length = len(text)
        self.pos = 0

    def error(self, message: str) -> EngineError:
        return EngineError(
            "E_PATCH_PARSE",
            f"JSON interval parse failed at offset {self.pos}: {message}",
            details={"offset": self.pos, "reason": message},
            exit_code=1,
        )

    def parse(self) -> JNode:
        self._skip_ws()
        node = self._parse_value()
        self._skip_ws()
        if self.pos != self.length:
            raise self.error("trailing characters")
        return node

    def _skip_ws(self) -> None:
        while self.pos < self.length and self.text[self.pos] in " \t\r\n":
            self.pos += 1

    def _parse_value(self) -> JNode:
        if self.pos >= self.length:
            raise self.error("unexpected end of input")
        ch = self.text[self.pos]
        if ch == "{":
            return self._parse_object()
        if ch == "[":
            return self._parse_array()
        if ch == '"':
            return self._parse_string()
        if self.text.startswith("true", self.pos):
            start = self.pos
            self.pos += 4
            return JNode("boolean", start, self.pos, True)
        if self.text.startswith("false", self.pos):
            start = self.pos
            self.pos += 5
            return JNode("boolean", start, self.pos, False)
        if self.text.startswith("null", self.pos):
            start = self.pos
            self.pos += 4
            return JNode("null", start, self.pos, None)
        match = _JSON_NUMBER_RE.match(self.text, self.pos)
        if match:
            start = self.pos
            token = match.group(0)
            self.pos = match.end()
            try:
                value = loads_strict(token)
            except Exception as exc:  # pragma: no cover - parser guard
                raise self.error(f"invalid number: {exc}") from exc
            if isinstance(value, float) and not math.isfinite(value):
                raise self.error("non-finite number")
            return JNode("number", start, self.pos, value)
        raise self.error(f"unexpected character {ch!r}")

    def _parse_string(self) -> JNode:
        start = self.pos
        self.pos += 1
        escaped = False
        while self.pos < self.length:
            ch = self.text[self.pos]
            if escaped:
                escaped = False
                self.pos += 1
                continue
            if ch == "\\":
                escaped = True
                self.pos += 1
                continue
            if ch == '"':
                self.pos += 1
                token = self.text[start:self.pos]
                try:
                    value = json.loads(token)
                except json.JSONDecodeError as exc:
                    raise self.error("invalid string token") from exc
                return JNode("string", start, self.pos, value)
            if ord(ch) < 0x20:
                raise self.error("unescaped control character")
            self.pos += 1
        raise self.error("unterminated string")

    def _parse_object(self) -> JNode:
        start = self.pos
        self.pos += 1
        members: list[JMember] = []
        values: dict[str, Any] = {}
        self._skip_ws()
        if self.pos < self.length and self.text[self.pos] == "}":
            self.pos += 1
            return JNode("object", start, self.pos, values, members=members)
        while True:
            self._skip_ws()
            if self.pos >= self.length or self.text[self.pos] != '"':
                raise self.error("object key must be a string")
            key_node = self._parse_string()
            key = key_node.value
            if key in values:
                raise self.error(f"duplicate object key {key!r}")
            self._skip_ws()
            if self.pos >= self.length or self.text[self.pos] != ":":
                raise self.error("expected ':' after object key")
            self.pos += 1
            self._skip_ws()
            value_node = self._parse_value()
            members.append(JMember(key, key_node.start, key_node.end, value_node))
            values[key] = value_node.value
            self._skip_ws()
            if self.pos >= self.length:
                raise self.error("unterminated object")
            ch = self.text[self.pos]
            if ch == ",":
                self.pos += 1
                continue
            if ch == "}":
                self.pos += 1
                return JNode("object", start, self.pos, values, members=members)
            raise self.error("expected ',' or '}'")

    def _parse_array(self) -> JNode:
        start = self.pos
        self.pos += 1
        items: list[JNode] = []
        values: list[Any] = []
        self._skip_ws()
        if self.pos < self.length and self.text[self.pos] == "]":
            self.pos += 1
            return JNode("array", start, self.pos, values, items=items)
        while True:
            self._skip_ws()
            item = self._parse_value()
            items.append(item)
            values.append(item.value)
            self._skip_ws()
            if self.pos >= self.length:
                raise self.error("unterminated array")
            ch = self.text[self.pos]
            if ch == ",":
                self.pos += 1
                continue
            if ch == "]":
                self.pos += 1
                return JNode("array", start, self.pos, values, items=items)
            raise self.error("expected ',' or ']'")


def _detect_indent_unit(text: str) -> str:
    tabs = False
    lengths: list[int] = []
    for line in text.splitlines():
        match = re.match(r"^[ \t]+", line)
        if not match:
            continue
        ws = match.group(0)
        if "\t" in ws:
            tabs = True
            break
        if ws:
            lengths.append(len(ws))
    if tabs:
        return "\t"
    return " " * (min(lengths) if lengths else 2)


def _current_line_indent(text: str, pos: int) -> str:
    line_start = text.rfind("\n", 0, pos) + 1
    prefix = text[line_start:pos]
    match = re.match(r"^[ \t]*", prefix)
    return match.group(0) if match else ""


def _line_indent_at(text: str, pos: int) -> str:
    line_start = text.rfind("\n", 0, pos) + 1
    prefix = text[line_start:pos]
    return prefix if prefix.strip() == "" else ""


def _array_item_indent(doc: "JsonIntervalDocument", array_node: JNode) -> str:
    if array_node.items:
        indent = _line_indent_at(doc.text, array_node.items[0].start)
        if indent:
            return indent
        if len(array_node.items) > 1:
            indent2 = _line_indent_at(doc.text, array_node.items[1].start)
            if indent2:
                return indent2
    return _current_line_indent(doc.text, array_node.start) + doc.indent_unit


def render_json_value(value: Any, *, base_indent: str, indent_unit: str, newline: str) -> str:
    if value is None or isinstance(value, (bool, int, float, str)):
        try:
            return json.dumps(value, ensure_ascii=False, allow_nan=False)
        except (TypeError, ValueError) as exc:
            raise EngineError("E_PATCH_SERIALIZE", f"cannot serialize value: {exc}", exit_code=1) from exc
    if isinstance(value, list):
        if not value:
            return "[]"
        child_base = base_indent + indent_unit
        lines = [
            child_base + render_json_value(item, base_indent=child_base, indent_unit=indent_unit, newline=newline)
            for item in value
        ]
        return "[" + newline + ("," + newline).join(lines) + newline + base_indent + "]"
    if isinstance(value, Mapping):
        if not value:
            return "{}"
        child_base = base_indent + indent_unit
        lines = []
        for key, child in value.items():
            rendered = render_json_value(
                child, base_indent=child_base, indent_unit=indent_unit, newline=newline
            )
            lines.append(child_base + json.dumps(str(key), ensure_ascii=False) + ": " + rendered)
        return "{" + newline + ("," + newline).join(lines) + newline + base_indent + "}"
    raise EngineError(
        "E_PATCH_SERIALIZE",
        f"unsupported value type: {type(value).__name__}",
        exit_code=1,
    )


def apply_edits_to_text(text: str, edits: list[Edit]) -> str:
    if not edits:
        return text
    ordered = sorted(edits, key=lambda item: (item.start, item.end))
    previous_end = -1
    for edit in ordered:
        if edit.start < 0 or edit.end < edit.start or edit.end > len(text):
            raise EngineError("E_PATCH_RANGE", "edit is outside document bounds", exit_code=1)
        if edit.start < previous_end:
            raise EngineError("E_PATCH_OVERLAP", "overlapping patch edits", exit_code=1)
        previous_end = max(previous_end, edit.end)
    result = text
    for edit in reversed(ordered):
        result = result[: edit.start] + edit.replacement + result[edit.end :]
    return result


class JsonIntervalDocument:
    """Parsed JSON text with value spans and interval-preserving edit support."""

    def __init__(self, raw_bytes: bytes) -> None:
        if not isinstance(raw_bytes, (bytes, bytearray)):
            raise EngineError("E_PATCH_PARSE", "raw cache must be bytes", exit_code=1)
        raw = bytes(raw_bytes)
        self.bom = raw.startswith(BOM)
        body = raw[len(BOM) :] if self.bom else raw
        try:
            self.text = body.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise EngineError("E_PATCH_ENCODING", f"cache is not valid UTF-8: {exc}", exit_code=1) from exc
        self.root = _TreeParser(self.text).parse()
        self.newline = "\r\n" if "\r\n" in self.text else "\n"
        self.indent_unit = _detect_indent_unit(self.text)

    @property
    def data(self) -> Any:
        return self.root.value

    def to_bytes(self, edits: list[Edit] | None = None) -> bytes:
        text = apply_edits_to_text(self.text, edits or [])
        try:
            body = text.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise EngineError(
                "E_PATCH_ENCODING",
                "patched cache contains a string that cannot be encoded as UTF-8",
                details={"reason": "invalid Unicode scalar value", "offset": exc.start},
                exit_code=1,
            ) from exc
        return (BOM + body) if self.bom else body


def _require_member(node: JNode, key: str, *, where: str = "document") -> JMember:
    if node.kind != "object":
        raise EngineError("E_PATCH_STRUCTURE", f"{where} is not an object", exit_code=1)
    member = node.member(key)
    if member is None:
        raise EngineError(
            "E_PATCH_STRUCTURE",
            f"missing member `{key}` in {where}",
            details={"field": key},
            exit_code=1,
        )
    return member


def _find_entry(doc: JsonIntervalDocument, entry_id: str):
    categories_member = _require_member(doc.root, "categories")
    categories_node = categories_member.value
    for category_node in categories_node.items:
        entries_member = _require_member(category_node, "entries", where="category")
        entries_node = entries_member.value
        for entry_node in entries_node.items:
            id_member = _require_member(entry_node, "id", where="entry")
            if id_member.value.value == entry_id:
                return entry_node, category_node, entries_node
    return None


def _find_category_by_title(doc: JsonIntervalDocument, title: str):
    categories_member = _require_member(doc.root, "categories")
    categories_node = categories_member.value
    for category_node in categories_node.items:
        title_member = _require_member(category_node, "title", where="category")
        if title_member.value.value == title:
            return category_node, categories_node
    return None, categories_node


def _find_category_by_number(doc: JsonIntervalDocument, number: int):
    categories_member = _require_member(doc.root, "categories")
    categories_node = categories_member.value
    for category_node in categories_node.items:
        number_member = _require_member(category_node, "number", where="category")
        if number_member.value.value == number:
            return category_node, categories_node
    return None, categories_node


def _replace_member(
    doc: JsonIntervalDocument,
    parent: JNode,
    key: str,
    value: Any,
    edits: list[Edit],
) -> None:
    member = _require_member(parent, key)
    base_indent = _current_line_indent(doc.text, member.key_start)
    replacement = render_json_value(
        value,
        base_indent=base_indent,
        indent_unit=doc.indent_unit,
        newline=doc.newline,
    )
    edits.append(Edit(member.value.start, member.value.end, replacement))


def _insert_array_items(
    doc: JsonIntervalDocument,
    array_node: JNode,
    index: int,
    values: list[Any],
    edits: list[Edit],
) -> None:
    if not values:
        return
    if array_node.kind != "array":
        raise EngineError("E_PATCH_STRUCTURE", "target is not an array", exit_code=1)
    if index < 0 or index > len(array_node.items):
        raise EngineError("E_PATCH_STRUCTURE", "array insertion index out of range", exit_code=1)
    item_indent = _array_item_indent(doc, array_node)
    rendered = [
        render_json_value(
            value,
            base_indent=item_indent,
            indent_unit=doc.indent_unit,
            newline=doc.newline,
        )
        for value in values
    ]
    items = array_node.items
    if not items:
        parent_indent = _current_line_indent(doc.text, array_node.start)
        lines = [item_indent + rendered_value for rendered_value in rendered]
        new_text = (
            "[" + doc.newline + ("," + doc.newline).join(lines) + doc.newline + parent_indent + "]"
        )
        edits.append(Edit(array_node.start, array_node.end, new_text))
        return
    if index <= 0:
        insertion = "".join(rendered_value + "," + doc.newline + item_indent for rendered_value in rendered)
        edits.append(Edit(items[0].start, items[0].start, insertion))
    elif index >= len(items):
        last = items[-1]
        insertion = "".join(
            "," + doc.newline + item_indent + rendered_value for rendered_value in rendered
        )
        edits.append(Edit(last.end, last.end, insertion))
    else:
        previous = items[index - 1]
        insertion = (
            ","
            + doc.newline
            + item_indent
            + ("," + doc.newline + item_indent).join(rendered)
        )
        edits.append(Edit(previous.end, previous.end, insertion))


def _local_slice_with_edits(doc: JsonIntervalDocument, node: JNode, local_edits: list[Edit]) -> str:
    slice_text = doc.text[node.start : node.end]
    return apply_edits_to_text(slice_text, local_edits)


def _rebuild_array_from_slices(doc: JsonIntervalDocument, array_node: JNode, slices: list[str]) -> str:
    if not slices:
        return "[]"
    items = array_node.items
    item_indent = _array_item_indent(doc, array_node)
    parent_indent = _current_line_indent(doc.text, array_node.start)
    if items:
        prefix = doc.text[array_node.start : items[0].start]
        suffix = doc.text[items[-1].end : array_node.end]
        if len(items) >= 2:
            separator = doc.text[items[0].end : items[1].start]
        else:
            separator = "," + doc.newline + item_indent
    else:
        prefix = "[" + doc.newline + item_indent
        suffix = doc.newline + parent_indent + "]"
        separator = "," + doc.newline + item_indent
    return prefix + separator.join(slices) + suffix


def _ordered_entry(entry: Mapping[str, Any], new_id: str) -> dict[str, Any]:
    ordered: dict[str, Any] = {"id": new_id}
    for field_name in ENTRY_FIELD_ORDER[1:]:
        if field_name in entry:
            ordered[field_name] = copy.deepcopy(entry[field_name])
    for key, value in entry.items():
        if key not in ordered:
            ordered[key] = copy.deepcopy(value)
    return ordered


def _update_entry_fields(
    doc: JsonIntervalDocument,
    entry_node: JNode,
    changes: Mapping[str, Any],
    edits: list[Edit],
) -> None:
    for key, value in changes.items():
        _replace_member(doc, entry_node, key, value, edits)


def _related_array_append(
    doc: JsonIntervalDocument,
    entry_node: JNode,
    value: Mapping[str, Any],
    edits: list[Edit],
) -> None:
    related_member = _require_member(entry_node, "related", where="entry")
    related_node = related_member.value
    _insert_array_items(doc, related_node, len(related_node.items), [dict(value)], edits)


def build_proposed_cache(
    raw_bytes: bytes,
    change_set: Mapping[str, Any],
    *,
    guide: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Apply a validated change-set draft to raw cache bytes in memory.

    Returns proposed bytes plus deterministic operation summary used by the
    transaction engine. Never writes to disk.
    """
    contract = change_set.get("contract")
    if contract not in ("change-set", "structural-request"):
        raise EngineError("E_CONTRACT_UNKNOWN", "apply supports change-set and structural-request", exit_code=1)
    current_raw = bytes(raw_bytes)
    new_entry_ids: list[str] = []
    modified_entry_ids: list[str] = []
    counts: dict[str, int] = {
        "operations": 0,
        "entriesInserted": 0,
        "entriesUpdated": 0,
        "entriesMerged": 0,
        "crossReferencesAdded": 0,
        "relatedAdded": 0,
        "openQuestionsResolved": 0,
        "entriesRetitled": 0,
        "derivedReferencesUpdated": 0,
        "categoriesAdded": 0,
        "categoriesRenamed": 0,
        "categoriesReordered": 0,
        "categoriesRemoved": 0,
        "trailRowsInserted": 0,
    }

    def add_new(entry_id: str) -> None:
        if entry_id not in new_entry_ids:
            new_entry_ids.append(entry_id)

    def add_modified(entry_id: str) -> None:
        if entry_id not in modified_entry_ids:
            modified_entry_ids.append(entry_id)

    operations = change_set.get("operations", [])
    for op in operations:
        counts["operations"] += 1
        doc = JsonIntervalDocument(current_raw)
        edits: list[Edit] = []
        op_type = op.get("type")

        if op_type == "entry.insert":
            category_node, categories_node = _find_category_by_title(doc, op["category"])
            if category_node is None:
                raise EngineError("E_PATCH_STRUCTURE", f"category not found: {op['category']}", exit_code=1)
            entries_member = _require_member(category_node, "entries", where="category")
            entries_node = entries_member.value
            entry = _ordered_entry(op["entry"], canonical_entry_id(op["entry"]["title"]))
            new_id = entry["id"]
            if op.get("insertAfterId") is not None:
                anchor_index = None
                for index, item in enumerate(entries_node.items):
                    if _require_member(item, "id", where="entry").value.value == op["insertAfterId"]:
                        anchor_index = index + 1
                        break
                if anchor_index is None:
                    raise EngineError("E_PATCH_STRUCTURE", "insertAfterId not found in target category", exit_code=1)
                insert_index = anchor_index
            else:
                insert_index = len(entries_node.items)
            _insert_array_items(doc, entries_node, insert_index, [entry], edits)
            add_new(new_id)
            counts["entriesInserted"] += 1
        elif op_type == "entry.update":
            found = _find_entry(doc, op["entryId"])
            if found is None:
                raise EngineError("E_PATCH_STRUCTURE", f"entry not found: {op['entryId']}", exit_code=1)
            entry_node, _category_node, _entries_node = found
            _update_entry_fields(doc, entry_node, op["changes"], edits)
            add_modified(op["entryId"])
            counts["entriesUpdated"] += 1
        elif op_type == "entry.merge":
            superseded = op["supersedes"]
            matches = []
            for old_id in superseded:
                found = _find_entry(doc, old_id)
                if found is None:
                    raise EngineError("E_PATCH_STRUCTURE", f"superseded entry not found: {old_id}", exit_code=1)
                matches.append(found)
            category_titles = {
                _require_member(category_node, "title", where="category").value.value
                for _entry_node, category_node, _entries_node in matches
            }
            if len(category_titles) != 1:
                raise EngineError(
                    "E_MERGE_CATEGORY_DECISION_REQUIRED",
                    "entry.merge destination category is ambiguous; Writer must choose one",
                    details={"supersededIds": list(superseded), "candidateCategories": sorted(category_titles)},
                    exit_code=1,
                )
            destination_title = next(iter(category_titles))
            category_node, _categories_node = _find_category_by_title(doc, destination_title)
            assert category_node is not None
            entries_node = _require_member(category_node, "entries", where="category").value
            entry = _ordered_entry(op["newEntry"], canonical_entry_id(op["newEntry"]["title"]))
            new_id = entry["id"]
            _insert_array_items(doc, entries_node, len(entries_node.items), [entry], edits)
            add_new(new_id)
            counts["entriesMerged"] += 1
        elif op_type == "crossReference.add":
            found = _find_entry(doc, op["entryId"])
            if found is None:
                raise EngineError("E_PATCH_STRUCTURE", f"entry not found: {op['entryId']}", exit_code=1)
            _entry_node, _home_category, _entries_node = found
            entry_value = _entry_node.value
            target_category_node, _ = _find_category_by_title(doc, op["category"])
            if target_category_node is None:
                raise EngineError("E_PATCH_STRUCTURE", f"category not found: {op['category']}", exit_code=1)
            xrefs_node = _require_member(target_category_node, "crossReferences", where="category").value
            _insert_array_items(
                doc,
                xrefs_node,
                len(xrefs_node.items),
                [{"title": entry_value["title"], "entryId": op["entryId"]}],
                edits,
            )
            counts["crossReferencesAdded"] += 1
        elif op_type == "related.add":
            left = _find_entry(doc, op["entryId"])
            right = _find_entry(doc, op["targetEntryId"])
            if left is None or right is None:
                raise EngineError("E_PATCH_STRUCTURE", "related.add references a missing entry", exit_code=1)
            left_node = left[0]
            right_node = right[0]
            _related_array_append(doc, left_node, {"entryId": op["targetEntryId"], "note": op["note"]}, edits)
            _related_array_append(doc, right_node, {"entryId": op["entryId"], "note": op["note"]}, edits)
            add_modified(op["entryId"])
            add_modified(op["targetEntryId"])
            counts["relatedAdded"] += 1
        elif op_type == "openQuestion.resolve":
            found = _find_entry(doc, op["questionId"])
            if found is None:
                raise EngineError("E_PATCH_STRUCTURE", f"question not found: {op['questionId']}", exit_code=1)
            question_node = found[0]
            resolution = op["resolution"]
            for key in ("status", "statusValues", "sources", "resolved", "confidence", "_notes"):
                if key in resolution:
                    _replace_member(doc, question_node, key, resolution[key], edits)
            add_modified(op["questionId"])
            if "owningEntryUpdate" in op:
                update = op["owningEntryUpdate"]
                owner_found = _find_entry(doc, update["entryId"])
                if owner_found is None:
                    raise EngineError("E_PATCH_STRUCTURE", "owning entry not found", exit_code=1)
                _update_entry_fields(doc, owner_found[0], update["changes"], edits)
                add_modified(update["entryId"])
            counts["openQuestionsResolved"] += 1
        elif op_type == "entry.retitle":
            found = _find_entry(doc, op["entryId"])
            if found is None:
                raise EngineError("E_PATCH_STRUCTURE", f"entry not found: {op['entryId']}", exit_code=1)
            entry_node, _category_node, _entries_node = found
            _replace_member(doc, entry_node, "title", op["title"], edits)
            add_modified(op["entryId"])
            counts["entriesRetitled"] += 1
            categories_node = _require_member(doc.root, "categories").value
            for category_node in categories_node.items:
                xrefs_node = _require_member(category_node, "crossReferences", where="category").value
                for xref_node in xrefs_node.items:
                    ref_member = _require_member(xref_node, "entryId", where="crossReference")
                    if ref_member.value.value == op["entryId"]:
                        _replace_member(doc, xref_node, "title", op["title"], edits)
                        counts["derivedReferencesUpdated"] += 1
        elif op_type == "category.add":
            categories_node = _require_member(doc.root, "categories").value
            existing_nodes = list(categories_node.items)
            existing_titles = [
                _require_member(node, "title", where="category").value.value for node in existing_nodes
            ]
            if op.get("afterCategory") is not None:
                if op["afterCategory"] not in existing_titles:
                    raise EngineError("E_PATCH_STRUCTURE", "afterCategory not found", exit_code=1)
                insert_index = existing_titles.index(op["afterCategory"]) + 1
            else:
                insert_index = len(existing_nodes)
            item_indent = _array_item_indent(doc, categories_node)
            new_category = {
                "number": insert_index + 1,
                "title": op["title"],
                "reserved": op.get("reserved"),
                "entries": [],
                "crossReferences": [],
            }
            item_nodes = existing_nodes[:insert_index] + [None] + existing_nodes[insert_index:]
            slices: list[str] = []
            new_number = 1
            new_slice_rendered = render_json_value(
                new_category,
                base_indent=item_indent,
                indent_unit=doc.indent_unit,
                newline=doc.newline,
            )
            for node in item_nodes:
                if node is None:
                    slices.append(new_slice_rendered)
                else:
                    number_member = _require_member(node, "number", where="category")
                    if number_member.value.value == new_number:
                        slices.append(doc.text[node.start : node.end])
                    else:
                        local = Edit(
                            number_member.value.start - node.start,
                            number_member.value.end - node.start,
                            str(new_number),
                        )
                        slices.append(_local_slice_with_edits(doc, node, [local]))
                new_number += 1
            replacement = _rebuild_array_from_slices(doc, categories_node, slices)
            edits.append(Edit(categories_node.start, categories_node.end, replacement))
            trail_node = _require_member(doc.root, "editionTrail").value
            _replace_member(doc, trail_node, "number", len(item_nodes) + 1, edits)
            counts["categoriesAdded"] += 1
        elif op_type == "category.rename":
            category_node, _ = _find_category_by_number(doc, op["categoryNumber"])
            if category_node is None:
                raise EngineError("E_PATCH_STRUCTURE", "category not found", exit_code=1)
            _replace_member(doc, category_node, "title", op["title"], edits)
            counts["categoriesRenamed"] += 1
        elif op_type == "category.reorder":
            categories_node = _require_member(doc.root, "categories").value
            by_number = {}
            for node in categories_node.items:
                number = _require_member(node, "number", where="category").value.value
                by_number[number] = node
            if sorted(op["order"]) != sorted(by_number):
                raise EngineError("E_PATCH_STRUCTURE", "category.reorder order is not a permutation", exit_code=1)
            slices = []
            for new_number, old_number in enumerate(op["order"], start=1):
                node = by_number[old_number]
                number_member = _require_member(node, "number", where="category")
                if number_member.value.value == new_number:
                    slices.append(doc.text[node.start : node.end])
                else:
                    local = Edit(
                        number_member.value.start - node.start,
                        number_member.value.end - node.start,
                        str(new_number),
                    )
                    slices.append(_local_slice_with_edits(doc, node, [local]))
            replacement = _rebuild_array_from_slices(doc, categories_node, slices)
            edits.append(Edit(categories_node.start, categories_node.end, replacement))
            counts["categoriesReordered"] += 1
        elif op_type == "category.remove":
            category_node, categories_node = _find_category_by_number(doc, op["categoryNumber"])
            if category_node is None:
                raise EngineError("E_PATCH_STRUCTURE", "category not found", exit_code=1)
            remaining = [node for node in categories_node.items if node is not category_node]
            slices = []
            for new_number, node in enumerate(remaining, start=1):
                number_member = _require_member(node, "number", where="category")
                if number_member.value.value == new_number:
                    slices.append(doc.text[node.start : node.end])
                else:
                    local = Edit(
                        number_member.value.start - node.start,
                        number_member.value.end - node.start,
                        str(new_number),
                    )
                    slices.append(_local_slice_with_edits(doc, node, [local]))
            replacement = _rebuild_array_from_slices(doc, categories_node, slices)
            edits.append(Edit(categories_node.start, categories_node.end, replacement))
            trail_node = _require_member(doc.root, "editionTrail").value
            _replace_member(doc, trail_node, "number", len(remaining) + 1, edits)
            counts["categoriesRemoved"] += 1
        else:
            raise EngineError("E_OPERATION_UNKNOWN", f"unsupported operation type: {op_type}", exit_code=1)

        current_raw = doc.to_bytes(edits)

    trail_rows = change_set.get("editionTrail", [])
    if trail_rows:
        doc = JsonIntervalDocument(current_raw)
        trail_node = _require_member(doc.root, "editionTrail").value
        rows_member = _require_member(trail_node, "rows", where="editionTrail")
        rows_node = rows_member.value
        edits = []
        _insert_array_items(doc, rows_node, 0, list(trail_rows), edits)
        current_raw = doc.to_bytes(edits)
        counts["trailRowsInserted"] = len(trail_rows)

    return {
        "bytes": current_raw,
        "newEntryIds": new_entry_ids,
        "modifiedEntryIds": modified_entry_ids,
        "counts": counts,
        "document": JsonIntervalDocument(current_raw),
    }
