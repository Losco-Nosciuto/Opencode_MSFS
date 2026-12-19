from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path

from msfs_engine import schema
from msfs_engine.errors import EngineError
from msfs_engine.ids import canonical_entry_id
from msfs_engine.validation import (
    load_legacy_registry,
    validate_cache_document,
    validate_cache_file,
    validate_change_preconditions,
)

from _support import BASELINE_CACHE, BASELINE_MANIFEST, OPERATIONAL_CACHE, load_json, sha256_file


def _codes(result: dict) -> set[str]:
    return {error["code"] for error in result["errors"]}


def _paths(result: dict, code: str) -> set[str]:
    return {error["path"] for error in result["errors"] if error["code"] == code}


def _entry_draft(title: str, *, kind: str = "entry", status: str | None = "`inferred`", status_values=None, added="2026-12-19", sources=None):
    if status_values is None:
        status_values = ["inferred"] if status else []
    if sources is None:
        sources = ["local SDK"] if status else []
    return {
        "title": title,
        "kind": kind,
        "claim": "Synthetic claim.",
        "status": status,
        "statusValues": status_values,
        "confidence": None,
        "sources": sources,
        "user": None,
        "added": added,
        "updated": None,
        "resolved": None,
        "supersedes": [],
        "related": [],
        "tags": [],
        "_notes": None,
    }


def _change_set(cache: dict, operations: list[dict], **overrides) -> dict:
    payload = {
        "contract": "change-set",
        "draftVersion": 1,
        "sourceContracts": ["C"],
        "viewRef": "view_test_001",
        "date": "2026-12-19",
        "editionTrail": [{"date": "2026-12-19", "summary": "Synthetic edition."}],
        "operations": operations,
        "decisions": [{"operation": operations[0]["type"], "reason": "Synthetic."}],
        "authorityRef": [],
        "approvalRef": [],
    }
    payload.update(overrides)
    return payload


def _structural(operations: list[dict], **overrides) -> dict:
    payload = {
        "contract": "structural-request",
        "draftVersion": 1,
        "approvalRef": "approval_local_001",
        "editionTrail": [{"date": "2026-12-19", "summary": "Synthetic structural edition."}],
        "operations": operations,
    }
    payload.update(overrides)
    return payload


class ExtendedValidationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.baseline = load_json(BASELINE_CACHE)
        cls.manifest = load_json(BASELINE_MANIFEST)

    def setUp(self) -> None:
        self._operational_before = sha256_file(OPERATIONAL_CACHE)
        self._fixture_before = sha256_file(BASELINE_CACHE)

    def tearDown(self) -> None:
        self.assertEqual(sha256_file(OPERATIONAL_CACHE), self._operational_before)
        self.assertEqual(sha256_file(BASELINE_CACHE), self._fixture_before)

    def _baseline_copy(self) -> dict:
        return copy.deepcopy(self.baseline)

    def _entry_by_id(self, data: dict, entry_id: str) -> dict:
        for cat in data["categories"]:
            for entry in cat.get("entries", []):
                if entry["id"] == entry_id:
                    return entry
        raise AssertionError(f"entry not found: {entry_id}")

    def _entry_category(self, data: dict, entry_id: str) -> dict:
        for cat in data["categories"]:
            for entry in cat.get("entries", []):
                if entry["id"] == entry_id:
                    return cat
        raise AssertionError(f"entry not found: {entry_id}")

    def test_baseline_passes_extended_validation_and_preserves_legacy(self) -> None:
        data = self._baseline_copy()
        before = copy.deepcopy(data)
        report = validate_cache_document(data)
        self.assertTrue(report["ok"], msg=report["errors"])
        self.assertEqual(report["errors"], [])
        self.assertEqual(report["warnings"], [])
        self.assertEqual(data, before)
        self.assertEqual(
            report["counts"],
            {
                "categories": 18,
                "entries": 65,
                "edition_trail_rows": 47,
                "cross_references": 24,
                "related": 77,
                "supersedes": 0,
                "duplicate_ids": 0,
            },
        )
        preserved = report["legacy"]["preserved"]
        kinds = [item["kind"] for item in preserved]
        self.assertEqual(kinds.count("legacy_uuid"), 10)
        self.assertEqual(kinds.count("legacy_confidence"), 1)
        self.assertEqual(kinds.count("legacy_cross_reference_title"), 1)
        self.assertEqual(kinds.count("legacy_related_empty_note"), 5)
        self.assertEqual(len(preserved), 17)
        self.assertEqual(report["legacy"]["retired"], [])
        # Baseline manifest stays a separate migration check.
        from msfs_engine.baseline import verify_manifest

        actual, differences = verify_manifest(BASELINE_CACHE, BASELINE_MANIFEST)
        self.assertEqual(differences, [])
        self.assertEqual(actual["counts"]["entries"], 65)

    def test_validator_is_generic_not_limited_to_baseline_counts(self) -> None:
        guide = schema.load_guide()
        title = "Single minimal open question"
        data = {
            "formatVersion": guide["formatVersion"],
            "title": "Small synthetic cache",
            "description": "Not the baseline.",
            "created": "2026-12-19",
            "usage": {},
            "categories": [
                {
                    "number": 1,
                    "title": schema.OPEN_QUESTIONS_TITLE,
                    "reserved": None,
                    "entries": [
                        {
                            "id": canonical_entry_id(title),
                            "title": title,
                            "kind": "openQuestion",
                            "claim": "Does this work?",
                            "status": None,
                            "statusValues": [],
                            "confidence": None,
                            "sources": [],
                            "user": None,
                            "added": None,
                            "updated": None,
                            "resolved": None,
                            "supersedes": [],
                            "related": [],
                            "tags": [],
                            "_notes": None,
                        }
                    ],
                    "crossReferences": [],
                }
            ],
            "editionTrail": {"number": 2, "title": "Edition trail", "intro": "", "rows": []},
            "footer": "Synthetic.",
        }
        report = validate_cache_document(data, legacy_registry={})
        self.assertTrue(report["ok"], msg=report["errors"])
        self.assertEqual(report["counts"]["categories"], 1)
        self.assertEqual(report["counts"]["entries"], 1)

    def test_d4_types_nullability_unknown_and_enums(self) -> None:
        mutations = [
            ("editionTrail null", lambda d: d.update({"editionTrail": None}), "E_SCHEMA_TYPE"),
            ("statusValues null", lambda d: d["categories"][0]["entries"][0].update({"statusValues": None}), "E_SCHEMA_TYPE"),
            ("sources string", lambda d: d["categories"][0]["entries"][0].update({"sources": "source"}), "E_SCHEMA_TYPE"),
            ("added null on entry", lambda d: d["categories"][0]["entries"][0].update({"added": None}), "E_SCHEMA_REQUIRED"),
            ("related null", lambda d: d["categories"][0]["entries"][0].update({"related": None}), "E_SCHEMA_TYPE"),
            (
                "new empty related note rejected",
                lambda d: d["categories"][0]["entries"][0]["related"].append(
                    {"entryId": self.manifest["entry_ids"][1], "note": ""}
                ),
                "E_SCHEMA_FORMAT",
            ),
            ("title null", lambda d: d["categories"][0]["entries"][0].update({"title": None}), "E_SCHEMA_TYPE"),
            ("claim int", lambda d: d["categories"][0]["entries"][0].update({"claim": 3}), "E_SCHEMA_TYPE"),
            ("tags string", lambda d: d["categories"][0]["entries"][0].update({"tags": "tag"}), "E_SCHEMA_TYPE"),
            ("sources element int", lambda d: d["categories"][0]["entries"][0].update({"sources": [3]}), "E_SCHEMA_TYPE"),
            ("entry unknown field", lambda d: d["categories"][0]["entries"][0].update({"extra": 1}), "E_SCHEMA_UNKNOWN_FIELD"),
            ("top unknown field", lambda d: d.update({"extraTop": 1}), "E_SCHEMA_UNKNOWN_FIELD"),
            ("format version mismatch", lambda d: d.update({"formatVersion": 3}), "E_FORMAT_VERSION"),
            ("format version type", lambda d: d.update({"formatVersion": "2"}), "E_SCHEMA_TYPE"),
            ("kind enum", lambda d: d["categories"][0]["entries"][0].update({"kind": "bogus"}), "E_ENUM"),
            ("confidence enum", lambda d: d["categories"][0]["entries"][0].update({"confidence": "extreme"}), "E_ENUM"),
            ("openQuestion outside category", lambda d: d["categories"][0]["entries"][0].update({"kind": "openQuestion"}), "E_KIND_LOCATION"),
            ("entry inside Open Questions", lambda d: d["categories"][16]["entries"][0].update({"kind": "entry"}), "E_KIND_LOCATION"),
            ("status mismatch", lambda d: self._entry_by_id(d, self.manifest["entry_ids"][0]).update({"statusValues": ["unknown"]}), "E_STATUS_MISMATCH"),
            ("status null nonempty", lambda d: d["categories"][0]["entries"][0].update({"status": None, "statusValues": ["unknown"]}), "E_STATUS_MISMATCH"),
            ("unknown status value", lambda d: d["categories"][0]["entries"][0].update({"status": "`bogus`", "statusValues": ["bogus"]}), "E_ENUM"),
            ("new status hypothesis rejected", lambda d: d["categories"][0]["entries"][0].update({"status": "`hypothesis`", "statusValues": ["hypothesis"]}), "E_ENUM"),
            ("new cache field flags rejected", lambda d: d["categories"][0]["entries"][0].update({"flags": ["hypothesis"]}), "E_SCHEMA_UNKNOWN_FIELD"),
            ("duplicate statusValues", lambda d: d["categories"][0]["entries"][0].update({"status": "`empirical` + `unknown`", "statusValues": ["empirical", "empirical"]}), "E_STATUS_MISMATCH"),
            ("added invalid date", lambda d: d["categories"][0]["entries"][0].update({"added": "2026-02-30"}), "E_SCHEMA_FORMAT"),
            ("resolved invalid date", lambda d: d["categories"][0]["entries"][0].update({"resolved": "bad"}), "E_SCHEMA_FORMAT"),
            ("updated missing note", lambda d: d["categories"][0]["entries"][0].update({"updated": {"date": "2026-12-19"}}), "E_SCHEMA_REQUIRED"),
            ("updated extra key", lambda d: d["categories"][0]["entries"][0].update({"updated": {"date": "2026-12-19", "note": "n", "x": 1}}), "E_SCHEMA_UNKNOWN_FIELD"),
            ("updated empty note", lambda d: d["categories"][0]["entries"][0].update({"updated": {"date": "2026-12-19", "note": ""}}), "E_SCHEMA_FORMAT"),
            ("edition trail row missing summary", lambda d: d["editionTrail"]["rows"][0].pop("summary"), "E_SCHEMA_REQUIRED"),
            ("edition trail row bad date", lambda d: d["editionTrail"]["rows"][0].update({"date": "nope"}), "E_SCHEMA_FORMAT"),
            ("edition trail number", lambda d: d["editionTrail"].update({"number": 99}), "E_CATEGORY_NUMBER"),
            ("category numbering", lambda d: d["categories"][0].update({"number": 2}), "E_CATEGORY_NUMBER"),
            ("reserved coupling", lambda d: d["categories"][0].update({"reserved": "reserved note"}), "E_RESERVED_COUPLING"),
            ("duplicate category title", lambda d: d["categories"][1].update({"title": d["categories"][0]["title"]}), "E_SCHEMA_VALUE"),
            ("missing open questions category", lambda d: d["categories"][16].update({"title": "Renamed Questions"}), "E_KIND_LOCATION"),
            ("omittedMetaSections type", lambda d: d.update({"omittedMetaSections": "x"}), "E_SCHEMA_TYPE"),
            ("trail row not object", lambda d: d["editionTrail"]["rows"].__setitem__(0, "row"), "E_SCHEMA_TYPE"),
        ]
        for label, mutate, expected in mutations:
            with self.subTest(label=label):
                data = self._baseline_copy()
                mutate(data)
                report = validate_cache_document(data)
                self.assertFalse(report["ok"], msg=label)
                self.assertIn(expected, _codes(report), msg=f"{label}: {report['errors'][:5]}")
                for error in report["errors"]:
                    self.assertEqual(set(error) >= {"code", "path", "message"}, True, msg=error)
                    self.assertTrue(error["path"].startswith("$") or error["path"] == "cache", msg=error)

    def test_reference_and_uuid_regressions(self) -> None:
        entry = self._baseline_copy()["categories"][0]["entries"][0]
        eid = entry["id"]
        mutations = [
            ("related unresolved", lambda d: d["categories"][0]["entries"][0]["related"].append({"entryId": "00000000-0000-5000-8000-000000000000", "note": "x"}), "E_REFERENCE_UNRESOLVED"),
            ("related self", lambda d: d["categories"][0]["entries"][0]["related"].append({"entryId": eid, "note": "x"}), "E_REFERENCE_SELF"),
            ("related duplicate", lambda d: d["categories"][0]["entries"][0]["related"].extend([{"entryId": self.manifest["entry_ids"][1], "note": "x"}, {"entryId": self.manifest["entry_ids"][1], "note": "x"}]), "E_REFERENCE_DUPLICATE"),
            ("supersedes unresolved", lambda d: d["categories"][0]["entries"][0]["supersedes"].append("00000000-0000-5000-8000-000000000000"), "E_REFERENCE_UNRESOLVED"),
            ("supersedes self", lambda d: d["categories"][0]["entries"][0]["supersedes"].append(eid), "E_REFERENCE_SELF"),
            ("crossref title mismatch new", lambda d: d["categories"][0]["crossReferences"][0].update({"title": "Wrong title"}), "E_CROSSREF_TITLE"),
            ("crossref unresolved", lambda d: d["categories"][0]["crossReferences"][0].update({"entryId": "00000000-0000-5000-8000-000000000000"}), "E_REFERENCE_UNRESOLVED"),
            ("crossref own category", lambda d: d["categories"][0]["crossReferences"][0].update({"entryId": eid, "title": entry["title"]}), "E_REFERENCE_SELF"),
            ("crossref duplicate", lambda d: d["categories"][0]["crossReferences"].append(copy.deepcopy(d["categories"][0]["crossReferences"][0])), "E_REFERENCE_DUPLICATE"),
            ("duplicate entry id", lambda d: d["categories"][0]["entries"].append(copy.deepcopy(d["categories"][0]["entries"][0])), "E_UUID_DUPLICATE"),
            ("invalid uuid", lambda d: d["categories"][0]["entries"][0].update({"id": "not-a-uuid"}), "E_SCHEMA_FORMAT"),
            ("non-v5 uuid", lambda d: d["categories"][0]["entries"][0].update({"id": "00000000-0000-4000-8000-000000000000"}), "E_SCHEMA_FORMAT"),
            ("uppercase uuid", lambda d: d["categories"][0]["entries"][0].update({"id": eid.upper()}), "E_SCHEMA_FORMAT"),
            ("crossref missing title", lambda d: d["categories"][0]["crossReferences"][0].pop("title"), "E_SCHEMA_REQUIRED"),
            ("crossref unknown field", lambda d: d["categories"][0]["crossReferences"][0].update({"extra": 1}), "E_SCHEMA_UNKNOWN_FIELD"),
        ]
        for label, mutate, expected in mutations:
            with self.subTest(label=label):
                data = self._baseline_copy()
                mutate(data)
                report = validate_cache_document(data)
                self.assertFalse(report["ok"], msg=label)
                self.assertIn(expected, _codes(report), msg=f"{label}: {report['errors'][:5]}")

    def test_legacy_confidence_grandfathering_and_retirement(self) -> None:
        medium_id = "019eec22-ec04-5b52-b5b5-10e9ea2c722e"
        data = self._baseline_copy()
        self._entry_by_id(data, medium_id)["tags"] = ["synthetic-other-field"]
        report = validate_cache_document(data)
        self.assertTrue(report["ok"], msg=report["errors"])
        self.assertTrue(
            any(item["kind"] == "legacy_confidence" and item["entry_id"] == medium_id for item in report["legacy"]["preserved"])
        )

        # New medium value is rejected even with the frozen registry.
        data = self._baseline_copy()
        self._entry_by_id(data, self.manifest["entry_ids"][0])["confidence"] = "medium"
        report = validate_cache_document(data)
        self.assertIn("E_LEGACY_WRITE", _codes(report))
        empty_report = validate_cache_document(self._baseline_copy(), legacy_registry={})
        self.assertIn("E_LEGACY_WRITE", _codes(empty_report))
        self.assertIn("E_CROSSREF_TITLE", _codes(empty_report))
        self.assertEqual(sum(1 for w in empty_report["warnings"] if w["code"] == "W_NONCANONICAL_UUID"), 10)

        # Authorized correction retires the exception in validation logic.
        data = self._baseline_copy()
        self._entry_by_id(data, medium_id)["confidence"] = "low"
        report = validate_cache_document(data)
        self.assertTrue(report["ok"], msg=report["errors"])
        self.assertFalse(
            any(item["kind"] == "legacy_confidence" for item in report["legacy"]["preserved"])
        )
        self.assertTrue(
            any(
                item["kind"] == "legacy_confidence"
                and item["entry_id"] == medium_id
                and item.get("current_value") == "low"
                for item in report["legacy"]["retired"]
            )
        )
        # If the frozen registry is updated by M4 on retirement, medium cannot
        # be restored. M2 itself never persists this change.
        registry = load_legacy_registry()
        retired_registry = copy.deepcopy(registry)
        retired_registry["legacy_confidence"] = [
            item for item in retired_registry["legacy_confidence"] if item["entry_id"] != medium_id
        ]
        data = self._baseline_copy()
        self._entry_by_id(data, medium_id)["confidence"] = "medium"
        report = validate_cache_document(data, legacy_registry=retired_registry)
        self.assertIn("E_LEGACY_WRITE", _codes(report))
        self.assertEqual(registry, load_legacy_registry())

        # Corrected legacy cross-reference title retires its exception.
        data = self._baseline_copy()
        xref = next(x for x in data["categories"][2]["crossReferences"] if x["entryId"].startswith("d20e0905"))
        home = self._entry_by_id(data, xref["entryId"])
        xref["title"] = home["title"]
        report = validate_cache_document(data)
        self.assertTrue(report["ok"], msg=report["errors"])
        self.assertTrue(
            any(item["kind"] == "legacy_cross_reference_title" for item in report["legacy"]["retired"])
        )

        # The five historical empty related notes are preserved only in place;
        # adding a new empty note or writing blank text is rejected, while
        # filling a historical slot retires that exception.
        data = self._baseline_copy()
        legacy_slot = next(
            (c, e, idx, item)
            for c in data["categories"]
            for e in c.get("entries", [])
            for idx, item in enumerate(e.get("related", []))
            if item.get("note") == ""
        )
        _c, e, idx, item = legacy_slot
        item["note"] = "filled legacy note"
        report = validate_cache_document(data)
        self.assertTrue(report["ok"], msg=report["errors"])
        self.assertTrue(
            any(
                retro["kind"] == "legacy_related_empty_note"
                and retro["entry_id"] == e["id"]
                and retro["related_index"] == idx
                for retro in report["legacy"]["retired"]
            )
        )
        data = self._baseline_copy()
        _c, e, idx, item = next(
            (c, e2, i2, it2)
            for c in data["categories"]
            for e2 in c.get("entries", [])
            for i2, it2 in enumerate(e2.get("related", []))
            if it2.get("note") == ""
        )
        item["note"] = " "
        report = validate_cache_document(data)
        self.assertIn("E_SCHEMA_FORMAT", _codes(report))
        data = self._baseline_copy()
        _c, e, idx, item = next(
            (c, e2, i2, it2)
            for c in data["categories"]
            for e2 in c.get("entries", [])
            for i2, it2 in enumerate(e2.get("related", []))
            if it2.get("note") == ""
        )
        item["entryId"] = self.manifest["entry_ids"][0]
        report = validate_cache_document(data)
        self.assertIn("E_SCHEMA_FORMAT", _codes(report))

    def test_new_canonical_uuid_and_legacy_uuid_warning(self) -> None:
        registry = load_legacy_registry()
        self.assertEqual(
            [item["id"] for item in registry["legacy_uuids"]],
            [item["id"] for item in self.manifest["legacy_uuids"]],
        )
        self.assertEqual(
            [(item["entry_id"], item["field"], item["value"]) for item in registry["legacy_confidence"]],
            [(item["entry_id"], item["field"], item["value"]) for item in self.manifest["legacy_exceptions"]],
        )
        self.assertEqual(len(registry["legacy_related_empty_notes"]), 5)
        self.assertTrue(all(item["note"] == "" for item in registry["legacy_related_empty_notes"]))
        data = self._baseline_copy()
        title = "M2 new canonical entry"
        new_id = canonical_entry_id(title)
        self.assertNotIn(new_id, self.manifest["entry_ids"])
        new_entry = _entry_draft(title)
        new_entry["id"] = new_id
        data["categories"][0]["entries"].append(new_entry)
        report = validate_cache_document(data)
        self.assertTrue(report["ok"], msg=report["errors"])
        self.assertEqual(report["warnings"], [])
        # A non-canonical new UUID is surfaced as a warning, not silently rewritten.
        new_entry["id"] = canonical_entry_id("Different title")
        report = validate_cache_document(data)
        self.assertTrue(report["ok"], msg=report["errors"])
        self.assertTrue(any(w["code"] == "W_NONCANONICAL_UUID" for w in report["warnings"]))

    def test_cache_file_validation_is_read_only_and_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            copy_path = Path(tmp) / "cache copy ü.json"
            copy_path.write_bytes(BASELINE_CACHE.read_bytes())
            before = sha256_file(copy_path)
            report = validate_cache_file(copy_path)
            self.assertTrue(report["ok"], msg=report["errors"])
            self.assertEqual(sha256_file(copy_path), before)
            self.assertEqual(report["file"]["sha256"], self.manifest["file"]["sha256"])

            bad = Path(tmp) / "bad.json"
            bad.write_text("{bad", encoding="utf-8")
            with self.assertRaises(EngineError) as ctx:
                validate_cache_file(bad)
            self.assertEqual(ctx.exception.code, "E_CACHE_INVALID_JSON")
            duplicate = Path(tmp) / "duplicate.json"
            duplicate.write_text('{"formatVersion": 2, "formatVersion": 3}', encoding="utf-8")
            with self.assertRaises(EngineError) as ctx:
                validate_cache_file(duplicate)
            self.assertEqual(ctx.exception.code, "E_CACHE_INVALID_JSON")
            self.assertIn("duplicate", ctx.exception.message)
            nan_file = Path(tmp) / "nan.json"
            nan_file.write_text('{"formatVersion": 2, "x": NaN}', encoding="utf-8")
            with self.assertRaises(EngineError) as ctx:
                validate_cache_file(nan_file)
            self.assertEqual(ctx.exception.code, "E_CACHE_INVALID_JSON")
            with self.assertRaises(EngineError) as ctx:
                validate_cache_file(Path(tmp) / "missing.json")
            self.assertEqual(ctx.exception.code, "E_CACHE_READ")
            with self.assertRaises(EngineError) as ctx:
                validate_cache_file(BASELINE_CACHE, guide_path=Path(tmp) / "missing-guide.json")
            self.assertEqual(ctx.exception.code, "E_SCHEMA_GUIDE_READ")
            with self.assertRaises(EngineError) as ctx:
                validate_cache_file(BASELINE_CACHE, legacy_registry_path=Path(tmp) / "missing-reg.json")
            self.assertEqual(ctx.exception.code, "E_LEGACY_REGISTRY_READ")

    def test_change_preconditions_positive_operations(self) -> None:
        cache = self._baseline_copy()
        before_cache = copy.deepcopy(cache)
        cats = cache["categories"]
        cat1 = cats[0]
        cat2 = cats[1]
        source = cat1["entries"][0]["id"]

        # Insert a new canonical entry.
        insert_op = {
            "type": "entry.insert",
            "category": cat1["title"],
            "insertAfterId": None,
            "entry": _entry_draft("M2 synthetic new entry"),
        }
        payload = _change_set(cache, [insert_op])
        before_payload = copy.deepcopy(payload)
        report = validate_change_preconditions(cache, payload)
        self.assertTrue(report["ok"], msg=report["errors"])
        self.assertEqual(cache, before_cache)
        self.assertEqual(payload, before_payload)
        self.assertEqual(report["operation_digests"][0]["digest"], schema.operation_digest(insert_op))

        # Update an existing entry with updated metadata.
        update_op = {
            "type": "entry.update",
            "entryId": source,
            "changes": {
                "claim": "Clarified synthetic claim.",
                "updated": {"date": "2026-12-19", "note": "clarified"},
            },
        }
        self.assertTrue(validate_change_preconditions(cache, _change_set(cache, [update_op]))["ok"])

        # Cross-reference to a different category not already referenced.
        target_cat = next(
            c
            for c in cats
            if c["title"] != cat1["title"]
            and source not in {x.get("entryId") for x in c.get("crossReferences", [])}
        )
        xref_op = {"type": "crossReference.add", "entryId": source, "category": target_cat["title"]}
        self.assertTrue(validate_change_preconditions(cache, _change_set(cache, [xref_op]))["ok"])

        # Related pair not already present in either direction.
        all_entries = [e for c in cats for e in c.get("entries", [])]
        related_pairs = {
            frozenset({e["id"], r["entryId"]})
            for e in all_entries
            for r in e.get("related", [])
            if isinstance(r, dict)
        }
        left = all_entries[0]["id"]
        right = next(e["id"] for e in all_entries if e["id"] != left and frozenset({left, e["id"]}) not in related_pairs)
        rel_op = {"type": "related.add", "entryId": left, "targetEntryId": right, "note": "same mechanism"}
        self.assertTrue(validate_change_preconditions(cache, _change_set(cache, [rel_op]))["ok"])

        # Resolve an unresolved open question.
        question = next(
            e
            for c in cats
            if c["title"] == schema.OPEN_QUESTIONS_TITLE
            for e in c["entries"]
            if e.get("kind") == "openQuestion" and e.get("resolved") is None
        )
        resolve_op = {
            "type": "openQuestion.resolve",
            "questionId": question["id"],
            "resolution": {
                "status": "`fact (cited)`",
                "statusValues": ["fact (cited)"],
                "sources": ["local SDK"],
                "resolved": "2026-12-19",
                "confidence": None,
            },
        }
        self.assertTrue(validate_change_preconditions(cache, _change_set(cache, [resolve_op]))["ok"])

        # Structural request with category add and retitle.
        add_op = {"type": "category.add", "title": "M2 Synthetic Category", "afterCategory": cat1["title"], "reserved": None}
        self.assertTrue(validate_change_preconditions(cache, _structural([add_op]))["ok"])
        retitle_op = {"type": "entry.retitle", "entryId": source, "title": "Retitled synthetic entry"}
        self.assertTrue(validate_change_preconditions(cache, _structural([retitle_op]))["ok"])

    def test_change_preconditions_negative_cases(self) -> None:
        cache = self._baseline_copy()
        cats = cache["categories"]
        cat1 = cats[0]
        source = cat1["entries"][0]["id"]
        medium_id = "019eec22-ec04-5b52-b5b5-10e9ea2c722e"
        all_entries = [e for c in cats for e in c.get("entries", [])]
        existing_related = {
            frozenset({e["id"], r["entryId"]})
            for e in all_entries
            for r in e.get("related", [])
            if isinstance(r, dict)
        }
        related_pair = next(iter(existing_related))
        left, right = tuple(related_pair)
        unresolved_q = next(
            e
            for c in cats
            if c["title"] == schema.OPEN_QUESTIONS_TITLE
            for e in c["entries"]
            if e.get("kind") == "openQuestion" and e.get("resolved") is None
        )
        resolved_q = next(
            e
            for c in cats
            if c["title"] == schema.OPEN_QUESTIONS_TITLE
            for e in c["entries"]
            if e.get("kind") == "openQuestion" and e.get("resolved") is not None
        )
        existing_crossref = cat1["crossReferences"][0]

        cases: list[tuple[str, dict, str, str | None]] = [
            (
                "insert duplicate title",
                _change_set(cache, [{"type": "entry.insert", "category": cat1["title"], "entry": _entry_draft(cat1["entries"][0]["title"])}]),
                "E_SCHEMA_VALUE",
                None,
            ),
            (
                "insert open question elsewhere",
                _change_set(cache, [{"type": "entry.insert", "category": cat1["title"], "entry": _entry_draft("Q elsewhere", kind="openQuestion", status=None, status_values=[], added=None, sources=[])}]),
                "E_KIND_LOCATION",
                None,
            ),
            (
                "insert anchor missing",
                _change_set(cache, [{"type": "entry.insert", "category": cat1["title"], "insertAfterId": "00000000-0000-5000-8000-000000000000", "entry": _entry_draft("M2 anchor missing")}]),
                "E_REFERENCE_UNRESOLVED",
                None,
            ),
            (
                "insert authority undeclared",
                _change_set(cache, [{"type": "entry.insert", "category": cat1["title"], "authorityRef": "auth-undeclared", "entry": _entry_draft("M2 authority missing")}]),
                "E_REFERENCE",
                None,
            ),
            (
                "update missing entry",
                _change_set(cache, [{"type": "entry.update", "entryId": "00000000-0000-5000-8000-000000000000", "changes": {"claim": "x", "updated": {"date": "2026-12-19", "note": "x"}}}]),
                "E_REFERENCE_UNRESOLVED",
                None,
            ),
            (
                "update medium confidence rejected",
                _change_set(cache, [{"type": "entry.update", "entryId": medium_id, "changes": {"confidence": "medium", "updated": {"date": "2026-12-19", "note": "x"}}}]),
                "E_LEGACY_WRITE",
                None,
            ),
            (
                "merge supersedes missing",
                _change_set(cache, [{"type": "entry.merge", "supersedes": ["00000000-0000-5000-8000-000000000000"], "newEntry": {**_entry_draft("M2 merged missing"), "supersedes": ["00000000-0000-5000-8000-000000000000"]}}]),
                "E_REFERENCE_UNRESOLVED",
                None,
            ),
            (
                "crossref own category",
                _change_set(cache, [{"type": "crossReference.add", "entryId": source, "category": cat1["title"]}]),
                "E_REFERENCE",
                None,
            ),
            (
                "crossref duplicate existing",
                _change_set(cache, [{"type": "crossReference.add", "entryId": existing_crossref["entryId"], "category": cat1["title"]}]),
                "E_REFERENCE_DUPLICATE",
                None,
            ),
            (
                "crossref missing category",
                _change_set(cache, [{"type": "crossReference.add", "entryId": source, "category": "No Such Category"}]),
                "E_REFERENCE_UNRESOLVED",
                None,
            ),
            (
                "related duplicate existing",
                _change_set(cache, [{"type": "related.add", "entryId": left, "targetEntryId": right, "note": "duplicate"}]),
                "E_REFERENCE_DUPLICATE",
                None,
            ),
            (
                "related missing entry",
                _change_set(cache, [{"type": "related.add", "entryId": source, "targetEntryId": "00000000-0000-5000-8000-000000000000", "note": "missing"}]),
                "E_REFERENCE_UNRESOLVED",
                None,
            ),
            (
                "resolve non-openQuestion",
                _change_set(cache, [{"type": "openQuestion.resolve", "questionId": source, "resolution": {"status": "`fact (cited)`", "statusValues": ["fact (cited)"], "sources": ["sdk"], "resolved": "2026-12-19", "confidence": None}}]),
                "E_REFERENCE",
                None,
            ),
            (
                "resolve already resolved",
                _change_set(cache, [{"type": "openQuestion.resolve", "questionId": resolved_q["id"], "resolution": {"status": "`fact (cited)`", "statusValues": ["fact (cited)"], "sources": ["sdk"], "resolved": "2026-12-19", "confidence": None}}]),
                "E_OPERATION_CONFLICT",
                None,
            ),
            (
                "resolve missing question",
                _change_set(cache, [{"type": "openQuestion.resolve", "questionId": "00000000-0000-5000-8000-000000000000", "resolution": {"status": "`fact (cited)`", "statusValues": ["fact (cited)"], "sources": ["sdk"], "resolved": "2026-12-19", "confidence": None}}]),
                "E_REFERENCE_UNRESOLVED",
                None,
            ),
            (
                "structural duplicate category",
                _structural([{"type": "category.add", "title": cat1["title"]}]),
                "E_SCHEMA_VALUE",
                None,
            ),
            (
                "structural rename missing",
                _structural([{"type": "category.rename", "categoryNumber": 999, "title": "X"}]),
                "E_REFERENCE_UNRESOLVED",
                None,
            ),
            (
                "structural rename duplicate",
                _structural([{"type": "category.rename", "categoryNumber": 1, "title": cats[1]["title"]}]),
                "E_SCHEMA_VALUE",
                None,
            ),
            (
                "structural reorder wrong",
                _structural([{"type": "category.reorder", "order": [1, 2]}]),
                "E_REFERENCE",
                None,
            ),
            (
                "structural remove non-empty",
                _structural([{"type": "category.remove", "categoryNumber": 1}]),
                "E_CATEGORY_NOT_EMPTY",
                None,
            ),
            (
                "structural retitle missing",
                _structural([{"type": "entry.retitle", "entryId": "00000000-0000-5000-8000-000000000000", "title": "X"}]),
                "E_REFERENCE_UNRESOLVED",
                None,
            ),
            (
                "structural retitle duplicate",
                _structural([{"type": "entry.retitle", "entryId": source, "title": all_entries[1]["title"]}]),
                "E_SCHEMA_VALUE",
                None,
            ),
        ]
        for label, payload, expected, _tag in cases:
            with self.subTest(label=label):
                before = copy.deepcopy(cache)
                report = validate_change_preconditions(cache, payload)
                self.assertFalse(report["ok"], msg=label)
                self.assertIn(expected, _codes(report), msg=f"{label}: {report['errors'][:5]}")
                self.assertEqual(cache, before)

        # Legacy confidence: updating another field preserves it; correcting
        # it produces a prospective retirement (M4 persists that state).
        preserve = _change_set(
            cache,
            [{"type": "entry.update", "entryId": medium_id, "changes": {"tags": ["m2"], "updated": {"date": "2026-12-19", "note": "tags"}}}],
        )
        report = validate_change_preconditions(cache, preserve)
        self.assertTrue(report["ok"], msg=report["errors"])
        self.assertTrue(any(item.get("entry_id") == medium_id for item in report["legacy"]["preserved"]))

        retire = _change_set(
            cache,
            [{"type": "entry.update", "entryId": medium_id, "changes": {"confidence": "low", "updated": {"date": "2026-12-19", "note": "corrected"}}}],
        )
        report = validate_change_preconditions(cache, retire)
        self.assertTrue(report["ok"], msg=report["errors"])
        self.assertTrue(
            any(
                item.get("kind") == "legacy_confidence"
                and item.get("entry_id") == medium_id
                and item.get("proposed_value") == "low"
                for item in report["legacy"]["would_retire"]
            )
        )

        # Invalid cache snapshot is reported separately and never mutated.
        bad_cache = self._baseline_copy()
        bad_cache["categories"][0]["entries"][0]["statusValues"] = ["bogus"]
        report = validate_change_preconditions(bad_cache, _change_set(cache, [{"type": "entry.insert", "category": cat1["title"], "entry": _entry_draft("M2 bad cache")}]))
        self.assertFalse(report["ok"])
        self.assertTrue(any(path.startswith("cache.") for path in {e["path"] for e in report["errors"]}))

        # Payload failures are prefixed with payload.
        bad_payload = _change_set(cache, [{"type": "entry.update", "entryId": source, "changes": {"claim": "x"}}])
        report = validate_change_preconditions(cache, bad_payload)
        self.assertFalse(report["ok"])
        self.assertIn("E_SCHEMA_REQUIRED", _codes(report))
        self.assertTrue(any(path.startswith("payload.") for path in {e["path"] for e in report["errors"]}))


if __name__ == "__main__":
    unittest.main()
