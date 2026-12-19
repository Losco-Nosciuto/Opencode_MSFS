from __future__ import annotations

import copy
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from msfs_engine import apply as apply_mod
from msfs_engine import approval, journal, patch, schema, staging, validation, views
from msfs_engine.errors import EngineError
from msfs_engine.ids import canonical_entry_id

from _support import BASELINE_CACHE, REPO_ROOT, load_json, make_config, sha256_bytes, sha256_file


MEDIUM_ID = "019eec22-ec04-5b52-b5b5-10e9ea2c722e"
HOME_XREF_ID = "d20e0905-9d93-56ba-a0af-a8311bf31b89"
LEGACY_UUID_ID = "f4f0310c-1c8f-5465-ab77-d17ad5b085c9"
EMPTY_NOTE_ID = "b9748d81-6a57-538b-9162-2c2a4950de0f"
UNRESOLVED_Q_ID = "22dfbc83-3dd0-5795-8f22-a6e9fd240a68"
CAT1_ENTRY_ID = "9580789a-649e-59d7-821c-17423d1dcfe0"
CAT8_ENTRY_ID = "8cf8364f-9f46-5c46-ab7c-9f8a50da91bf"
CAT9_ENTRY_ID = "d32b62db-e1cb-5b61-9c68-ba0b3e863e00"
MERGE_OLD_ID = "90ca5472-4a58-5a9f-9fef-3d68d3a452d4"
CAT3_XREF_ENTRY = HOME_XREF_ID


def _fresh_env(tmp: str, *, runtime=None, features=None, transform=None):
    root = Path(tmp)
    cache = root / "MSFS2024_informations.json"
    raw = BASELINE_CACHE.read_bytes()
    if transform is not None:
        raw = transform(raw)
    cache.write_bytes(raw)
    config, config_path = make_config(
        root,
        cache=cache,
        runtime=runtime,
        features=features,
    )
    return config, config_path, cache


def _view_ref(config) -> str:
    return views.build_cache_view(config.paths.cache, config=config).view_ref


def _change_set(config, operations, *, trail=None, decisions=None, **overrides):
    payload = {
        "contract": "change-set",
        "draftVersion": 1,
        "sourceContracts": ["C"],
        "viewRef": _view_ref(config),
        "date": "2026-12-19",
        "editionTrail": trail
        if trail is not None
        else [{"date": "2026-12-19", "summary": "Synthetic M4 edition."}],
        "operations": operations,
        "decisions": decisions
        if decisions is not None
        else [{"operation": operations[0]["type"], "reason": "Synthetic M4 decision."}],
        "authorityRef": [],
        "approvalRef": [],
    }
    payload.update(overrides)
    return payload


def _entry(title: str, *, kind: str = "entry", status: str | None = "`inferred`") -> dict:
    status_values = ["inferred"] if status else []
    return {
        "title": title,
        "kind": kind,
        "claim": "Synthetic M4 claim.",
        "status": status,
        "statusValues": status_values,
        "confidence": None,
        "sources": ["synthetic source"] if status else [],
        "user": None,
        "added": "2026-12-19",
        "updated": None,
        "resolved": None,
        "supersedes": [],
        "related": [],
        "tags": ["m4"],
        "_notes": None,
    }


def _structural(operations, *, approval_ref: str = "placeholder"):
    return {
        "contract": "structural-request",
        "draftVersion": 1,
        "approvalRef": approval_ref,
        "editionTrail": [{"date": "2026-12-19", "summary": "Synthetic structural M4 edition."}],
        "operations": operations,
    }


class M4ApplyTests(unittest.TestCase):
    def _entry_data(self, cache: Path, entry_id: str) -> dict:
        data = load_json(cache)
        for cat in data["categories"]:
            for entry in cat["entries"]:
                if entry["id"] == entry_id:
                    return entry
        raise AssertionError(entry_id)

    def test_ordinary_multi_operation_apply_is_atomic_and_trail_per_entry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config, _cfg_path, cache = _fresh_env(tmp)
            base_bytes = cache.read_bytes()
            base_data = json.loads(base_bytes)
            base_trail_rows = base_data["editionTrail"]["rows"]
            operations = [
                {
                    "type": "entry.insert",
                    "category": "Scenery Objects",
                    "insertAfterId": None,
                    "entry": _entry("M4 synthetic inserted entry"),
                },
                {
                    "type": "entry.update",
                    "entryId": CAT8_ENTRY_ID,
                    "changes": {
                        "tags": ["m4", "updated"],
                        "updated": {"date": "2026-12-19", "note": "M4 synthetic update."},
                    },
                },
                {
                    "type": "entry.merge",
                    "supersedes": [MERGE_OLD_ID],
                    "newEntry": {
                        **_entry("M4 synthetic merged entry"),
                        "supersedes": [MERGE_OLD_ID],
                    },
                },
                {
                    "type": "crossReference.add",
                    "entryId": CAT8_ENTRY_ID,
                    "category": "Terrain Edition (Satellite and CGL)",
                },
                {
                    "type": "related.add",
                    "entryId": CAT8_ENTRY_ID,
                    "targetEntryId": CAT9_ENTRY_ID,
                    "note": "Synthetic M4 relation.",
                },
                {
                    "type": "openQuestion.resolve",
                    "questionId": UNRESOLVED_Q_ID,
                    "resolution": {
                        "status": "`empirical`",
                        "statusValues": ["empirical"],
                        "sources": ["synthetic resolution source"],
                        "resolved": "2026-12-19",
                        "confidence": "low",
                        "_notes": "Synthetic M4 resolution.",
                    },
                    "owningEntryUpdate": {
                        "entryId": CAT8_ENTRY_ID,
                        "changes": {"_notes": "Synthetic owning entry note."},
                    },
                },
            ]
            trail = [
                {"date": "2026-12-19", "summary": "M4 inserted one synthetic entry."},
                {"date": "2026-12-19", "summary": "M4 updated and extended entry."},
                {"date": "2026-12-19", "summary": "M4 resolved open question."},
            ]
            payload = _change_set(
                config,
                operations,
                trail=trail,
                decisions=[
                    {"operation": op["type"], "reason": "Synthetic M4 batch decision."} for op in operations
                ],
            )
            # One operation per touched target/field; the batch must validate.
            self.assertTrue(schema.validate_draft(payload)["ok"], msg=schema.validate_draft(payload)["errors"])

            engine = apply_mod.CacheApplyEngine(config)
            receipt = engine.apply(payload)
            self.assertEqual(receipt["contract"], "operation-receipt")
            self.assertEqual(receipt["state"], "completed")
            self.assertTrue(receipt["ok"])
            self.assertTrue(schema.validate_payload(receipt)["ok"])
            self.assertEqual(receipt["counts"]["operations"], 6)
            self.assertEqual(receipt["counts"]["entriesInserted"], 1)
            self.assertEqual(receipt["counts"]["entriesUpdated"], 1)
            self.assertEqual(receipt["counts"]["entriesMerged"], 1)
            self.assertEqual(receipt["counts"]["crossReferencesAdded"], 1)
            self.assertEqual(receipt["counts"]["relatedAdded"], 1)
            self.assertEqual(receipt["counts"]["openQuestionsResolved"], 1)
            self.assertEqual(receipt["counts"]["trailRowsInserted"], 3)
            inserted_id = canonical_entry_id("M4 synthetic inserted entry")
            merged_id = canonical_entry_id("M4 synthetic merged entry")
            self.assertEqual(set(receipt["newEntryIds"]), {inserted_id, merged_id})
            self.assertIn(CAT8_ENTRY_ID, receipt["modifiedEntryIds"])

            data = load_json(cache)
            self.assertEqual(receipt["changeSetId"] in json.dumps(data), False)
            # All baseline entries retained; new entries added.
            all_ids = {e["id"] for c in data["categories"] for e in c["entries"]}
            self.assertEqual(len(all_ids), 65 + 2)
            self.assertIn(MERGE_OLD_ID, all_ids)
            self.assertIn(inserted_id, all_ids)
            self.assertIn(merged_id, all_ids)
            new_entry = self._entry_data(cache, inserted_id)
            self.assertEqual(new_entry["title"], "M4 synthetic inserted entry")
            merged = self._entry_data(cache, merged_id)
            self.assertEqual(merged["supersedes"], [MERGE_OLD_ID])
            self.assertIn(
                merged_id,
                [e["id"] for c in data["categories"] if c["title"] == "DevMode - Workarounds" for e in c["entries"]],
            )
            # Crossref derived title and target category.
            cat9 = next(c for c in data["categories"] if c["title"] == "Terrain Edition (Satellite and CGL)")
            xref = next(x for x in cat9["crossReferences"] if x["entryId"] == CAT8_ENTRY_ID)
            self.assertEqual(xref["title"], self._entry_data(cache, CAT8_ENTRY_ID)["title"])
            # Related link added in both directions (coherent symmetric pair).
            cat8_entry = self._entry_data(cache, CAT8_ENTRY_ID)
            cat9_entry = self._entry_data(cache, CAT9_ENTRY_ID)
            self.assertIn({"entryId": CAT9_ENTRY_ID, "note": "Synthetic M4 relation."}, cat8_entry["related"])
            self.assertIn({"entryId": CAT8_ENTRY_ID, "note": "Synthetic M4 relation."}, cat9_entry["related"])
            # Open question resolved, kind and historical entry preserved.
            q = self._entry_data(cache, UNRESOLVED_Q_ID)
            self.assertEqual(q["kind"], "openQuestion")
            self.assertEqual(q["resolved"], "2026-12-19")
            self.assertEqual(q["statusValues"], ["empirical"])
            # Trail rows inserted at head in declared order; history bytes/values unchanged.
            self.assertEqual(data["editionTrail"]["rows"][:3], trail)
            self.assertEqual(data["editionTrail"]["rows"][3:], base_trail_rows)
            self.assertEqual(len(base_trail_rows) + 3, data["editionTrail"]["rows"].__len__())
            # Untouched categories keep their exact original bytes.
            result_bytes = cache.read_bytes()
            start = base_bytes.index(b'    "title": "Scenery SimObjects"')
            end = base_bytes.index(b'    "title": "Aircraft Simobjects"')
            self.assertIn(base_bytes[start:end], result_bytes)
            # Backup is exact base bytes; journal completed.
            backup_dir = Path(config.paths.backup)
            backup = backup_dir / f"{receipt['changeSetId']}.backup.json"
            self.assertTrue(backup.exists())
            self.assertEqual(backup.read_bytes(), base_bytes)
            status = engine.status()
            self.assertEqual(status["journal"]["state"], "completed")
            self.assertEqual(status["legacy"]["retiredCount"], 0)
            # Receipt replay is idempotent with exact same bytes and no duplicates.
            before_replay = cache.read_bytes()
            replay = engine.apply(payload)
            self.assertEqual(replay, receipt)
            self.assertEqual(cache.read_bytes(), before_replay)

    def test_byte_preservation_bom_crlf_unicode_escape_and_minimal_edit(self) -> None:
        def transform(raw: bytes) -> bytes:
            text = raw.decode("utf-8")
            # Keep a raw escaped unicode sequence and add CRLF line endings + BOM.
            text = text.replace(
                '"Synthetic"', '"Synthetic"',
            )
            text = text.replace(
                '"title": "Custom vegetation assets for MSFS 2024',
                '"title": "Custom vegetation assets for MSFS 2024',
            )
            # Insert an escaped unicode sequence into an untouched entry claim.
            target = '"Custom vegetation assets for MSFS 2024'
            idx = text.find(target)
            self.assertGreater(idx, 0)
            text = text.replace(
                '"claim": "',
                '"claim": "\\u00e9 ',
                1,
            )
            return b"\xef\xbb\xbf" + text.replace("\n", "\r\n").encode("utf-8")

        with tempfile.TemporaryDirectory() as tmp:
            config, _cfg_path, cache = _fresh_env(tmp, transform=transform)
            base_bytes = cache.read_bytes()
            self.assertTrue(base_bytes.startswith(b"\xef\xbb\xbf"))
            self.assertIn(b"\r\n", base_bytes)
            old_claim = "\\u00e9 "
            payload = _change_set(
                config,
                [
                    {
                        "type": "entry.update",
                        "entryId": CAT8_ENTRY_ID,
                        "changes": {
                            "tags": ["bom-crlf"],
                            "updated": {"date": "2026-12-19", "note": "Byte test."},
                        },
                    }
                ],
                trail=[{"date": "2026-12-19", "summary": "Byte preservation edition."}],
            )
            receipt = apply_mod.CacheApplyEngine(config).apply(payload)
            self.assertTrue(receipt["ok"])
            out = cache.read_bytes()
            self.assertTrue(out.startswith(b"\xef\xbb\xbf"))
            self.assertIn(b"\r\n", out)
            self.assertEqual(out.count(b"\n"), out.count(b"\r\n"))
            self.assertIn(old_claim.encode("utf-8"), out)
            # The baseline category 2 block before editionTrail is untouched.
            start = base_bytes.index(b'    "title": "Scenery SimObjects"')
            end = base_bytes.index(b'    "title": "Aircraft Simobjects"')
            untouched_block = base_bytes[start:end]
            self.assertIn(untouched_block, out)
            later = out.index(b'    "title": "Scenery SimObjects"')
            self.assertEqual(
                out[later : later + len(untouched_block)],
                untouched_block,
            )

    def test_deterministic_precondition_and_conflict_errors_do_not_mutate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config, _cfg_path, cache = _fresh_env(tmp)
            before = cache.read_bytes()
            engine = apply_mod.CacheApplyEngine(config)
            # Stale view/base.
            stale = _change_set(
                config,
                [{"type": "entry.insert", "category": "Scenery Objects", "entry": _entry("Stale entry")}],
            )
            stale["viewRef"] = "view_000000000000000000000000"
            with self.assertRaises(EngineError) as ctx:
                engine.apply(stale)
            self.assertEqual(ctx.exception.code, "E_BASE_CONFLICT")
            self.assertEqual(cache.read_bytes(), before)

            # Invalid payload (unknown technical field).
            bad = _change_set(
                config,
                [{"type": "entry.insert", "category": "Scenery Objects", "entry": _entry("Bad entry")}],
            )
            bad["changeSetId"] = "cs_forged"
            with self.assertRaises(EngineError) as ctx:
                engine.apply(bad)
            self.assertEqual(ctx.exception.code, "E_PAYLOAD_INVALID")
            self.assertEqual(cache.read_bytes(), before)

            # Missing target / conflicting precondition.
            missing = _change_set(
                config,
                [
                    {
                        "type": "entry.update",
                        "entryId": "00000000-0000-5000-8000-000000000000",
                        "changes": {"tags": ["x"], "updated": {"date": "2026-12-19", "note": "n"}},
                    }
                ],
            )
            with self.assertRaises(EngineError) as ctx:
                engine.apply(missing)
            self.assertEqual(ctx.exception.code, "E_PRECONDITIONS_FAILED")
            self.assertEqual(cache.read_bytes(), before)

            # Duplicate related link precondition.
            dup = _change_set(
                config,
                [
                    {
                        "type": "related.add",
                        "entryId": "d32b62db-e1cb-5b61-9c68-ba0b3e863e00",
                        "targetEntryId": "525bed1c-5cc5-5605-a513-bdc6a76f70c2",
                        "note": "Duplicate relation.",
                    }
                ],
            )
            with self.assertRaises(EngineError) as ctx:
                engine.apply(dup)
            self.assertEqual(ctx.exception.code, "E_PRECONDITIONS_FAILED")
            self.assertEqual(cache.read_bytes(), before)

            # Duplicate field conflict inside one change-set is rejected by schema.
            conflict = _change_set(
                config,
                [
                    {
                        "type": "entry.update",
                        "entryId": CAT8_ENTRY_ID,
                        "changes": {"tags": ["a"], "updated": {"date": "2026-12-19", "note": "a"}},
                    },
                    {
                        "type": "entry.update",
                        "entryId": CAT8_ENTRY_ID,
                        "changes": {"tags": ["b"], "updated": {"date": "2026-12-19", "note": "b"}},
                    },
                ],
                decisions=[
                    {"operation": "entry.update", "reason": "a"},
                    {"operation": "entry.update", "reason": "b"},
                ],
            )
            with self.assertRaises(EngineError) as ctx:
                engine.apply(conflict)
            self.assertEqual(ctx.exception.code, "E_PAYLOAD_INVALID")
            self.assertEqual(cache.read_bytes(), before)

            # Feature flag disables ordinary apply fail-closed.
            root = Path(tmp) / "disabled"
            root.mkdir()
            cache2 = root / "cache.json"
            shutil.copyfile(BASELINE_CACHE, cache2)
            cfg2, _ = make_config(root, cache=cache2, features={"cache_apply_ordinary": False})
            payload2 = _change_set(
                cfg2, [{"type": "entry.insert", "category": "Scenery Objects", "entry": _entry("Disabled entry")}]
            )
            with self.assertRaises(EngineError) as ctx:
                apply_mod.CacheApplyEngine(cfg2).apply(payload2)
            self.assertEqual(ctx.exception.code, "E_FEATURE_DISABLED")
            self.assertEqual(cache2.read_bytes(), BASELINE_CACHE.read_bytes())

            # No-op change rejected with E_NO_OP and no mutation.
            noop_payload = _change_set(
                config,
                [
                    {
                        "type": "entry.update",
                        "entryId": CAT8_ENTRY_ID,
                        "changes": {"tags": ["m4", "updated"], "updated": {"date": "2026-12-19", "note": "x"}},
                    }
                ],
                trail=[],
            )
            # First actually apply a small change so the above values exist.
            first = _change_set(
                config,
                [
                    {
                        "type": "entry.update",
                        "entryId": CAT8_ENTRY_ID,
                        "changes": {"tags": ["m4", "updated"], "updated": {"date": "2026-12-19", "note": "x"}},
                    }
                ],
            )
            engine.apply(first)
            noop_payload["viewRef"] = _view_ref(config)
            with self.assertRaises(EngineError) as ctx:
                engine.apply(noop_payload)
            self.assertEqual(ctx.exception.code, "E_NO_OP")

    def test_empty_array_inserts_and_merge_category_ambiguity(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config, _cfg_path, cache = _fresh_env(tmp)
            # Baseline empty categories carry a reserved note that must not
            # coexist with entries. Create a fresh unreserved category first.
            create_cat = _structural(
                [
                    {
                        "type": "category.add",
                        "title": "M4 Empty Insert Category",
                        "afterCategory": "Scenery Objects",
                        "reserved": None,
                    }
                ]
            )
            engine = apply_mod.CacheApplyEngine(config)
            store = approval.LocalApprovalStore(config)
            with self.assertRaises(EngineError) as ctx:
                engine.apply(create_cat)
            pid = ctx.exception.details["pendingId"]
            store.approve(pid, confirmed=True)
            create_cat["approvalRef"] = pid
            engine.apply(create_cat)
            base_bytes = cache.read_bytes()
            payload = _change_set(
                config,
                [
                    {
                        "type": "entry.insert",
                        "category": "M4 Empty Insert Category",
                        "insertAfterId": None,
                        "entry": _entry("Entry into previously empty category"),
                    },
                    {
                        "type": "entry.insert",
                        "category": "Scenery Objects",
                        "insertAfterId": CAT1_ENTRY_ID,
                        "entry": _entry("Entry inserted after anchor"),
                    },
                    {
                        "type": "crossReference.add",
                        "entryId": CAT8_ENTRY_ID,
                        "category": "Scenery SimObjects",
                    },
                ],
                decisions=[
                    {"operation": "entry.insert", "reason": "Empty array insert."},
                    {"operation": "entry.insert", "reason": "Anchored insert."},
                    {"operation": "crossReference.add", "reason": "Empty crossReferences insert."},
                ],
            )
            receipt = engine.apply(payload)
            self.assertEqual(receipt["counts"]["entriesInserted"], 2)
            self.assertEqual(receipt["counts"]["crossReferencesAdded"], 1)
            data = load_json(cache)
            ext_cat = next(c for c in data["categories"] if c["title"] == "M4 Empty Insert Category")
            self.assertEqual(len(ext_cat["entries"]), 1)
            scenery = next(c for c in data["categories"] if c["title"] == "Scenery Objects")
            self.assertEqual(
                [e["title"] for e in scenery["entries"]],
                [
                    "Custom vegetation assets for MSFS 2024 — addon Vegetation material (Foliage Mask slot); legacy Tree/Vegetation materials + Foliage Mask R/G/B (Mask/Translucency/WindMask) marked 'not currently used'; no wind/seasons for custom trees; community path: Speedtree + plane-atlas foliage; fs-base ships pines",
                    "Entry inserted after anchor",
                ],
            )
            # Empty Scenery SimObjects crossReferences now has one derived link.
            cat2 = next(c for c in data["categories"] if c["title"] == "Scenery SimObjects")
            self.assertEqual(cat2["crossReferences"][0]["entryId"], CAT8_ENTRY_ID)
            self.assertEqual(
                cat2["crossReferences"][0]["title"],
                next(
                    e["title"]
                    for c in data["categories"]
                    for e in c["entries"]
                    if e["id"] == CAT8_ENTRY_ID
                ),
            )
            # Byte check: category 4 block untouched.
            out = cache.read_bytes()
            start = base_bytes.index(b'    "title": "Blender Pipeline for Modeling and Animations"')
            end = base_bytes.index(b'    "title": "Blender Third Parties (Addons / Plugins)"')
            self.assertIn(base_bytes[start:end], out)

        with tempfile.TemporaryDirectory() as tmp:
            config, _cfg_path, cache = _fresh_env(tmp)
            before = cache.read_bytes()
            ambiguous = _change_set(
                config,
                [
                    {
                        "type": "entry.merge",
                        "supersedes": [CAT8_ENTRY_ID, CAT9_ENTRY_ID],
                        "newEntry": {
                            **_entry("Ambiguous cross-category merge"),
                            "supersedes": [CAT8_ENTRY_ID, CAT9_ENTRY_ID],
                        },
                    }
                ],
            )
            with self.assertRaises(EngineError) as ctx:
                apply_mod.CacheApplyEngine(config).apply(ambiguous)
            self.assertEqual(ctx.exception.code, "E_MERGE_CATEGORY_DECISION_REQUIRED")
            self.assertEqual(set(ctx.exception.details["candidateCategories"]), {
                "Adobe 3D Painter Pipeline for Texturing",
                "Terrain Edition (Satellite and CGL)",
            })
            self.assertEqual(cache.read_bytes(), before)

    def test_structural_composition_conflicts_duplicate_titles_and_overlap(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config, _cfg_path, cache = _fresh_env(tmp)
            engine = apply_mod.CacheApplyEngine(config)
            before = cache.read_bytes()

            # Two positional category operations in one request are rejected
            # instead of applying the second against renumbered categories.
            two_removes = _structural(
                [
                    {"type": "category.remove", "categoryNumber": 6},
                    {"type": "category.remove", "categoryNumber": 7},
                ]
            )
            with self.assertRaises(EngineError) as ctx:
                engine.apply(two_removes)
            self.assertEqual(ctx.exception.code, "E_PRECONDITIONS_FAILED")
            self.assertIn(
                "E_OPERATION_CONFLICT",
                {e["code"] for e in ctx.exception.details["report"]["errors"]},
            )
            self.assertEqual(cache.read_bytes(), before)

            add_then_rename = _structural(
                [
                    {"type": "category.add", "title": "Composed Cat", "afterCategory": "Scenery Objects"},
                    {"type": "category.rename", "categoryNumber": 2, "title": "Renamed Base Cat"},
                ]
            )
            with self.assertRaises(EngineError) as ctx:
                engine.apply(add_then_rename)
            self.assertEqual(ctx.exception.code, "E_PRECONDITIONS_FAILED")
            self.assertEqual(cache.read_bytes(), before)

            reorder_then_rename = _structural(
                [
                    {"type": "category.reorder", "order": list(range(18, 0, -1))},
                    {"type": "category.rename", "categoryNumber": 19, "title": "Ambiguous Rename"},
                ]
            )
            with self.assertRaises(EngineError) as ctx:
                engine.apply(reorder_then_rename)
            self.assertEqual(ctx.exception.code, "E_PRECONDITIONS_FAILED")
            self.assertEqual(cache.read_bytes(), before)

            # Two retitles to the same final title are rejected.
            duplicate_retitles = _structural(
                [
                    {
                        "type": "entry.retitle",
                        "entryId": CAT8_ENTRY_ID,
                        "title": "M4 duplicate final title",
                    },
                    {
                        "type": "entry.retitle",
                        "entryId": CAT9_ENTRY_ID,
                        "title": "M4 duplicate final title",
                    },
                ]
            )
            with self.assertRaises(EngineError) as ctx:
                engine.apply(duplicate_retitles)
            self.assertEqual(ctx.exception.code, "E_PRECONDITIONS_FAILED")
            self.assertIn(
                "E_SCHEMA_VALUE",
                {e["code"] for e in ctx.exception.details["report"]["errors"]},
            )
            self.assertEqual(cache.read_bytes(), before)

            # Duplicate entry titles are also an invariant in the validator.
            data = load_json(cache)
            data["categories"][8]["entries"][0]["title"] = data["categories"][7]["entries"][0]["title"]
            report = validation.validate_cache_document(data)
            self.assertFalse(report["ok"])
            self.assertIn("E_SCHEMA_VALUE", {e["code"] for e in report["errors"]})

            # Resolution fields are touch-tracked against entry.update.
            overlap = _change_set(
                config,
                [
                    {
                        "type": "openQuestion.resolve",
                        "questionId": UNRESOLVED_Q_ID,
                        "resolution": {
                            "status": "`empirical`",
                            "statusValues": ["empirical"],
                            "sources": ["synthetic"],
                            "resolved": "2026-12-19",
                            "confidence": None,
                        },
                    },
                    {
                        "type": "entry.update",
                        "entryId": UNRESOLVED_Q_ID,
                        "changes": {
                            "status": "`unknown`",
                            "statusValues": ["unknown"],
                            "updated": {"date": "2026-12-19", "note": "conflicting update"},
                        },
                    },
                ],
                decisions=[
                    {"operation": "openQuestion.resolve", "reason": "a"},
                    {"operation": "entry.update", "reason": "b"},
                ],
            )
            with self.assertRaises(EngineError) as ctx:
                engine.apply(overlap)
            self.assertEqual(ctx.exception.code, "E_PAYLOAD_INVALID")
            self.assertIn(
                "E_OPERATION_CONFLICT",
                {e["code"] for e in ctx.exception.details["report"]["errors"]},
            )
            self.assertEqual(cache.read_bytes(), before)

            # Invalid lone surrogate strings yield structured errors, never tracebacks.
            surrogate_payload = _change_set(
                config,
                [
                    {
                        "type": "entry.insert",
                        "category": "Scenery Objects",
                        "entry": _entry("Surrogate entry") | {"claim": "bad \ud800 scalar"},
                    }
                ],
            )
            with self.assertRaises(EngineError) as ctx:
                engine.apply(surrogate_payload)
            self.assertEqual(ctx.exception.code, "E_CANONICALIZATION")
            self.assertEqual(cache.read_bytes(), before)
            # Object keys with lone surrogates are also rejected while
            # canonicalizing instead of raising a raw UnicodeEncodeError.
            with self.assertRaises(EngineError) as ctx:
                schema.canonical_digest({"bad\ud800key": 1})
            self.assertEqual(ctx.exception.code, "E_CANONICALIZATION")

    def test_approval_cannot_be_denied_after_already_approved(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config, _cfg_path, cache = _fresh_env(tmp)
            engine = apply_mod.CacheApplyEngine(config)
            store = approval.LocalApprovalStore(config)
            req = _structural(
                [{"type": "category.add", "title": "Approved Then Denied Cat"}]
            )
            with self.assertRaises(EngineError) as ctx:
                engine.apply(req)
            pending_id = ctx.exception.details["pendingId"]
            approved = store.approve(pending_id, confirmed=True)
            self.assertEqual(approved["status"], "approved")
            # A stale wrong phrase must not overwrite the approved record.
            with self.assertRaises(EngineError) as ctx:
                store.approve(pending_id, confirmed=False)
            self.assertEqual(ctx.exception.code, "E_APPROVAL_ALREADY_APPROVED")
            self.assertEqual(store.get(pending_id)["status"], "approved")
            req["approvalRef"] = pending_id
            receipt = engine.apply(req)
            self.assertEqual(receipt["state"], "completed")
            self.assertEqual(store.get(pending_id)["status"], "consumed")

    def test_removed_legacy_empty_related_slot_retires_irreversibly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config, _cfg_path, cache = _fresh_env(tmp)
            entry_id = "22dfbc83-3dd0-5795-8f22-a6e9fd240a68"
            target_id = "5c37f0c6-4abc-5164-bb98-2af77ecfcfef"
            remove_slot = _change_set(
                config,
                [
                    {
                        "type": "entry.update",
                        "entryId": entry_id,
                        "changes": {
                            "related": [],
                            "updated": {"date": "2026-12-19", "note": "Remove legacy empty-note slot."},
                        },
                    }
                ],
            )
            receipt = apply_mod.CacheApplyEngine(config).apply(remove_slot)
            self.assertIn("legacy-retired", receipt.get("flags", []))
            active = journal.load_active_legacy_state(config, frozen_registry=validation.load_legacy_registry())
            self.assertTrue(any(k.startswith("legacy_related_empty_note:") for k in active["retired"]))
            # Reintroducing the exact empty note fails closed.
            restore = _change_set(
                config,
                [
                    {
                        "type": "entry.update",
                        "entryId": entry_id,
                        "changes": {
                            "related": [{"entryId": target_id, "note": ""}],
                            "updated": {"date": "2026-12-19", "note": "Attempted restore."},
                        },
                    }
                ],
            )
            with self.assertRaises(EngineError) as ctx:
                apply_mod.CacheApplyEngine(config).apply(restore)
            self.assertEqual(ctx.exception.code, "E_PAYLOAD_INVALID")

    def test_corrupt_approval_record_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config, _cfg_path, cache = _fresh_env(tmp)
            approvals_dir = Path(config.paths.state) / "approvals"
            approvals_dir.mkdir(parents=True, exist_ok=True)
            (approvals_dir / "apr_0123456789abcdef.json").write_bytes(b"{broken")
            req = _structural([{"type": "category.add", "title": "Corrupt Approval Cat"}])
            with self.assertRaises(EngineError) as ctx:
                apply_mod.CacheApplyEngine(config).apply(req)
            self.assertEqual(ctx.exception.code, "E_APPROVAL_STATE_CORRUPT")
            self.assertEqual(cache.read_bytes(), BASELINE_CACHE.read_bytes())

    def test_legacy_confidence_and_related_retirement_are_persistent_and_irreversible(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config, _cfg_path, cache = _fresh_env(tmp)
            frozen_before = sha256_file(validation.DEFAULT_LEGACY_REGISTRY_PATH)
            engine = apply_mod.CacheApplyEngine(config)

            # Updating another field preserves the medium exception.
            other = _change_set(
                config,
                [
                    {
                        "type": "entry.update",
                        "entryId": MEDIUM_ID,
                        "changes": {
                            "tags": ["m4-legacy-untouched"],
                            "updated": {"date": "2026-12-19", "note": "Other field only."},
                        },
                    }
                ],
            )
            receipt = engine.apply(other)
            self.assertNotIn("legacy-retired", receipt.get("flags", []))
            active = journal.load_active_legacy_state(config, frozen_registry=validation.load_legacy_registry())
            self.assertEqual(active["retired"], {})
            self.assertEqual(self._entry_data(cache, MEDIUM_ID)["confidence"], "medium")

            # Correcting confidence retires the exception permanently.
            correction = _change_set(
                config,
                [
                    {
                        "type": "entry.update",
                        "entryId": MEDIUM_ID,
                        "changes": {
                            "confidence": "low",
                            "updated": {"date": "2026-12-19", "note": "Correct legacy confidence."},
                        },
                    }
                ],
            )
            receipt2 = engine.apply(correction)
            self.assertIn("legacy-retired", receipt2.get("flags", []))
            active = journal.load_active_legacy_state(config, frozen_registry=validation.load_legacy_registry())
            self.assertEqual(len(active["retired"]), 1)
            key = next(iter(active["retired"]))
            self.assertTrue(key.startswith("legacy_confidence:"))
            self.assertEqual(active["retired"][key]["retiredBy"], receipt2["changeSetId"])
            self.assertEqual(self._entry_data(cache, MEDIUM_ID)["confidence"], "low")
            # Frozen registry file is untouched; active state is separate.
            self.assertEqual(sha256_file(validation.DEFAULT_LEGACY_REGISTRY_PATH), frozen_before)
            active_path = journal.active_state_path(config)
            self.assertTrue(active_path.exists())
            self.assertNotEqual(active_path, validation.DEFAULT_LEGACY_REGISTRY_PATH)

            # Reintroducing medium after retirement fails closed.
            revert = _change_set(
                config,
                [
                    {
                        "type": "entry.update",
                        "entryId": MEDIUM_ID,
                        "changes": {
                            "confidence": "medium",
                            "updated": {"date": "2026-12-19", "note": "Attempted revert."},
                        },
                    }
                ],
            )
            with self.assertRaises(EngineError) as ctx:
                engine.apply(revert)
            self.assertEqual(ctx.exception.code, "E_PAYLOAD_INVALID")
            self.assertEqual(self._entry_data(cache, MEDIUM_ID)["confidence"], "low")

            # Attempt to write medium into a new entry also fails.
            new_medium = _change_set(
                config,
                [
                    {
                        "type": "entry.insert",
                        "category": "Scenery Objects",
                        "entry": {**_entry("Attempt new medium"), "confidence": "medium"},
                    }
                ],
            )
            with self.assertRaises(EngineError) as ctx:
                engine.apply(new_medium)
            self.assertEqual(ctx.exception.code, "E_PAYLOAD_INVALID")

            # Deleting or corrupting the initialized active state fails closed
            # instead of silently re-enabling the frozen exception.
            active_bytes = active_path.read_bytes()
            active_path.unlink()
            next_update = _change_set(
                config,
                [
                    {
                        "type": "entry.update",
                        "entryId": CAT8_ENTRY_ID,
                        "changes": {
                            "tags": ["after-delete"],
                            "updated": {"date": "2026-12-19", "note": "after delete"},
                        },
                    }
                ],
            )
            with self.assertRaises(EngineError) as ctx:
                engine.apply(next_update)
            self.assertEqual(ctx.exception.code, "E_LEGACY_STATE_NOT_FOUND")
            active_path.write_bytes(b"{broken")
            with self.assertRaises(EngineError) as ctx:
                engine.apply(next_update)
            self.assertEqual(ctx.exception.code, "E_LEGACY_STATE_CORRUPT")
            active_path.write_bytes(active_bytes)

            # Restoring an older cache containing a retired exception is
            # rejected fail-closed rather than silently re-enabling it.
            corrected_bytes = cache.read_bytes()
            cache.write_bytes(BASELINE_CACHE.read_bytes())
            with self.assertRaises(EngineError) as ctx:
                engine.apply(
                    _change_set(
                        config,
                        [
                            {
                                "type": "entry.update",
                                "entryId": CAT8_ENTRY_ID,
                                "changes": {
                                    "tags": ["restored-old"],
                                    "updated": {"date": "2026-12-19", "note": "after old restore"},
                                },
                            }
                        ],
                    )
                )
            self.assertEqual(ctx.exception.code, "E_CACHE_INVALID")
            cache.write_bytes(corrected_bytes)

            # Feature flag disables structural apply fail-closed.
            disabled_root = Path(tmp) / "structural-disabled"
            disabled_root.mkdir()
            disabled_cache = disabled_root / "cache.json"
            shutil.copyfile(BASELINE_CACHE, disabled_cache)
            disabled_cfg, _ = make_config(
                disabled_root,
                cache=disabled_cache,
                features={"cache_apply_structural": False},
            )
            with self.assertRaises(EngineError) as ctx:
                apply_mod.CacheApplyEngine(disabled_cfg).apply(
                    _structural([{"type": "category.add", "title": "Disabled structural"}])
                )
            self.assertEqual(ctx.exception.code, "E_FEATURE_DISABLED")
            self.assertEqual(disabled_cache.read_bytes(), BASELINE_CACHE.read_bytes())

            # Empty related note retirement through filling the baseline slot.
            fill = _change_set(
                config,
                [
                    {
                        "type": "entry.update",
                        "entryId": EMPTY_NOTE_ID,
                        "changes": {
                            "related": [
                                {
                                    "entryId": HOME_XREF_ID,
                                    "note": "Filled synthetic legacy note.",
                                }
                            ],
                            "updated": {"date": "2026-12-19", "note": "Fill legacy note."},
                        },
                    }
                ],
            )
            receipt3 = engine.apply(fill)
            self.assertIn("legacy-retired", receipt3.get("flags", []))
            active = journal.load_active_legacy_state(config, frozen_registry=validation.load_legacy_registry())
            kinds = sorted(key.split(":")[0] for key in active["retired"])
            self.assertIn("legacy_related_empty_note", kinds)
            self.assertIn("legacy_confidence", kinds)
            # Attempting to put the empty note back is rejected.
            back = _change_set(
                config,
                [
                    {
                        "type": "entry.update",
                        "entryId": EMPTY_NOTE_ID,
                        "changes": {
                            "related": [{"entryId": HOME_XREF_ID, "note": ""}],
                            "updated": {"date": "2026-12-19", "note": "Revert note."},
                        },
                    }
                ],
            )
            with self.assertRaises(EngineError) as ctx:
                engine.apply(back)
            self.assertEqual(ctx.exception.code, "E_PAYLOAD_INVALID")

    def test_structural_consent_categories_retitle_reorder_and_legacy_retirement(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config, _cfg_path, cache = _fresh_env(tmp)
            engine = apply_mod.CacheApplyEngine(config)
            store = approval.LocalApprovalStore(config)
            base_bytes = cache.read_bytes()

            # Placeholder request returns pending digest/id and mutates nothing.
            req = _structural(
                [
                    {
                        "type": "category.add",
                        "title": "M4 Synthetic Category",
                        "afterCategory": "Scenery Objects",
                        "reserved": None,
                    }
                ]
            )
            with self.assertRaises(EngineError) as ctx:
                engine.apply(req, auto=True)
            self.assertEqual(ctx.exception.code, "E_APPROVAL_REQUIRED")
            details = ctx.exception.details
            pending_id = details["pendingId"]
            digest = details["approvalDigest"]
            self.assertTrue(pending_id.startswith("apr_"))
            self.assertEqual(len(digest), 64)
            self.assertTrue(details["autoCreatesConsent"] is False)
            self.assertEqual(cache.read_bytes(), base_bytes)
            self.assertFalse(Path(config.paths.journal).exists())
            pending = store.get(pending_id)
            self.assertEqual(pending["status"], "pending")
            self.assertEqual([e["event"] for e in pending["audit"]], ["requested"])

            # Forged/unknown approval id fails closed.
            forged = copy.deepcopy(req)
            forged["approvalRef"] = "apr_deadbeefdeadbeef"
            with self.assertRaises(EngineError) as ctx:
                engine.apply(forged)
            self.assertEqual(ctx.exception.code, "E_APPROVAL_NOT_FOUND")
            self.assertEqual(cache.read_bytes(), base_bytes)

            # Pending but not approved still requires approval.
            unapproved = copy.deepcopy(req)
            unapproved["approvalRef"] = pending_id
            with self.assertRaises(EngineError) as ctx:
                engine.apply(unapproved)
            self.assertEqual(ctx.exception.code, "E_APPROVAL_REQUIRED")
            self.assertEqual(cache.read_bytes(), base_bytes)

            # Approval bound to exact digest/base; a changed operation mismatches.
            store.approve(pending_id, confirmed=True)
            self.assertEqual(store.get(pending_id)["status"], "approved")
            changed = copy.deepcopy(req)
            changed["approvalRef"] = pending_id
            changed["operations"] = [
                {
                    "type": "category.add",
                    "title": "Different Category",
                    "afterCategory": "Scenery Objects",
                    "reserved": None,
                }
            ]
            with self.assertRaises(EngineError) as ctx:
                engine.apply(changed)
            self.assertEqual(ctx.exception.code, "E_APPROVAL_MISMATCH")
            self.assertEqual(cache.read_bytes(), base_bytes)

            # Exact operation + approved record applies once and consumes it.
            approved = copy.deepcopy(req)
            approved["approvalRef"] = pending_id
            receipt = engine.apply(approved)
            self.assertEqual(receipt["state"], "completed")
            self.assertIn("structural", receipt.get("flags", []))
            consumed = store.get(pending_id)
            self.assertEqual(consumed["status"], "consumed")
            self.assertEqual(consumed["consumedBy"], receipt["changeSetId"])
            self.assertEqual([e["event"] for e in consumed["audit"]], ["requested", "approved", "consumed"])
            data = load_json(cache)
            self.assertEqual(data["categories"][1]["title"], "M4 Synthetic Category")
            self.assertEqual(data["categories"][1]["number"], 2)
            self.assertEqual(data["editionTrail"]["number"], len(data["categories"]) + 1)
            # Reuse of the consumed approval for another op fails.
            another = copy.deepcopy(req)
            another["operations"] = [
                {
                    "type": "category.add",
                    "title": "Another Category",
                    "afterCategory": "Scenery Objects",
                    "reserved": None,
                }
            ]
            another["approvalRef"] = pending_id
            with self.assertRaises(EngineError) as ctx:
                engine.apply(another)
            self.assertEqual(ctx.exception.code, "E_APPROVAL_CONSUMED")
            # Replay of the exact completed structural payload returns receipt.
            self.assertEqual(engine.apply(approved), receipt)

            # Category remove refuses non-empty categories before consent is sought.
            remove_nonempty = _structural([{"type": "category.remove", "categoryNumber": 1}])
            with self.assertRaises(EngineError) as ctx:
                engine.apply(remove_nonempty)
            self.assertEqual(ctx.exception.code, "E_PRECONDITIONS_FAILED")
            # Empty category (currently the external-tools category) can be removed and renumbered.
            data_before_remove = load_json(cache)
            empty_number = next(
                c["number"]
                for c in data_before_remove["categories"]
                if c["title"] == "External Tools (Various)"
            )
            remove_empty = _structural([{"type": "category.remove", "categoryNumber": empty_number}])
            with self.assertRaises(EngineError) as ctx:
                engine.apply(remove_empty)
            pid_rm = ctx.exception.details["pendingId"]
            store.approve(pid_rm, confirmed=True)
            remove_empty["approvalRef"] = pid_rm
            rm_receipt = engine.apply(remove_empty)
            self.assertEqual(rm_receipt["counts"]["categoriesRemoved"], 1)
            data = load_json(cache)
            self.assertEqual(len(data["categories"]), 18)
            self.assertEqual([c["number"] for c in data["categories"]], list(range(1, 19)))

            # Reorder categories moving the current category containing the
            # baseline legacy crossref exception to position 2; the exception
            # must remain preserved despite renumbering.
            existing_count = len(data["categories"])
            legacy_cat_number = next(
                c["number"] for c in data["categories"] if c["title"] == "Aircraft Simobjects"
            )
            order = [n for n in range(1, existing_count + 1) if n != legacy_cat_number]
            order.insert(1, legacy_cat_number)
            reorder = _structural([{"type": "category.reorder", "order": order}])
            with self.assertRaises(EngineError) as ctx:
                engine.apply(reorder)
            pid_reorder = ctx.exception.details["pendingId"]
            store.approve(pid_reorder, confirmed=True)
            reorder["approvalRef"] = pid_reorder
            reorder_receipt = engine.apply(reorder)
            self.assertEqual(reorder_receipt["counts"]["categoriesReordered"], 1)
            data = load_json(cache)
            self.assertEqual(data["categories"][1]["title"], "Aircraft Simobjects")
            pu = journal.load_active_legacy_state(config, frozen_registry=validation.load_legacy_registry())
            self.assertFalse(any(k.startswith("legacy_cross_reference_title:") for k in pu["retired"]))

            # Structural retitle of a legacy UUID entry keeps its historic UUID
            # and updates cross-reference titles derived from the home entry.
            legacy_title = self._entry_data(cache, LEGACY_UUID_ID)["title"]
            new_title = legacy_title + " (M4 retitled)"
            retitle = _structural([{"type": "entry.retitle", "entryId": LEGACY_UUID_ID, "title": new_title}])
            with self.assertRaises(EngineError) as ctx:
                engine.apply(retitle)
            pid_retitle = ctx.exception.details["pendingId"]
            store.approve(pid_retitle, confirmed=True)
            retitle["approvalRef"] = pid_retitle
            retitle_receipt = engine.apply(retitle)
            self.assertEqual(retitle_receipt["counts"]["entriesRetitled"], 1)
            self.assertGreaterEqual(retitle_receipt["counts"]["derivedReferencesUpdated"], 1)
            data = load_json(cache)
            self.assertEqual(self._entry_data(cache, LEGACY_UUID_ID)["title"], new_title)
            # Historic UUID unchanged (may not equal canonical for new title).
            self.assertEqual(
                [e for c in data["categories"] for e in c["entries"] if e["id"] == LEGACY_UUID_ID][0]["id"],
                LEGACY_UUID_ID,
            )
            for c in data["categories"]:
                for xref in c["crossReferences"]:
                    if xref["entryId"] == LEGACY_UUID_ID:
                        self.assertEqual(xref["title"], new_title)

            # Retitle the legacy cross-reference home entry: derived title fixes
            # the historic mismatch and retires that frozen exception.
            old_home_title = self._entry_data(cache, HOME_XREF_ID)["title"]
            fixed_title = old_home_title + " (M4 fixed)"
            retitle_home = _structural(
                [{"type": "entry.retitle", "entryId": HOME_XREF_ID, "title": fixed_title}]
            )
            with self.assertRaises(EngineError) as ctx:
                engine.apply(retitle_home)
            pid_home = ctx.exception.details["pendingId"]
            store.approve(pid_home, confirmed=True)
            retitle_home["approvalRef"] = pid_home
            home_receipt = engine.apply(retitle_home)
            self.assertIn("legacy-retired", home_receipt.get("flags", []))
            active = journal.load_active_legacy_state(config, frozen_registry=validation.load_legacy_registry())
            self.assertTrue(
                any(k.startswith("legacy_cross_reference_title:") for k in active["retired"])
            )
            # The cache stays valid under effective active registry.
            data = load_json(cache)
            effective = journal.adapt_registry_for_layout(
                journal.effective_legacy_registry(validation.load_legacy_registry(), active), data
            )
            report = validation.validate_cache_document(data, legacy_registry=effective)
            self.assertTrue(report["ok"], msg=report["errors"])

    def test_approval_expiry_denial_and_auto_cli_matrix(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config, cfg_path, cache = _fresh_env(tmp)
            clock = [1_800_000_000.0]
            engine = apply_mod.CacheApplyEngine(config, clock=lambda: clock[0])
            req = _structural([{"type": "category.add", "title": "Expiring Cat", "afterCategory": None}])
            with self.assertRaises(EngineError) as ctx:
                engine.apply(req)
            pid = ctx.exception.details["pendingId"]
            # Expiry before approval.
            store = approval.LocalApprovalStore(config, clock=lambda: clock[0])
            clock[0] += config.runtime.approval_ttl_seconds + 1
            with self.assertRaises(EngineError) as ctx:
                store.approve(pid, confirmed=True)
            self.assertEqual(ctx.exception.code, "E_APPROVAL_EXPIRED")
            self.assertEqual(cache.read_bytes(), BASELINE_CACHE.read_bytes())

            # Denied record cannot authorize application.
            with self.assertRaises(EngineError) as ctx:
                engine.apply(req)
            pid2 = ctx.exception.details["pendingId"]
            store.deny(pid2)
            req_denied = copy.deepcopy(req)
            req_denied["approvalRef"] = pid2
            with self.assertRaises(EngineError) as ctx:
                engine.apply(req_denied)
            self.assertEqual(ctx.exception.code, "E_APPROVAL_DENIED")
            self.assertEqual(cache.read_bytes(), BASELINE_CACHE.read_bytes())

            # CLI --auto and noninteractive consent fail closed.
            from _support import run_cli

            draft_file = Path(tmp) / "structural.json"
            draft_file.write_text(json.dumps(req), encoding="utf-8")
            auto_apply = run_cli(
                "apply", "--config", str(cfg_path), "--file", str(draft_file), "--auto"
            )
            self.assertEqual(auto_apply.returncode, 1)
            self.assertEqual(json.loads(auto_apply.stderr)["error"]["code"], "E_APPROVAL_REQUIRED")
            with tempfile.TemporaryDirectory() as tmp2:
                config2, cfg2_path, cache2 = _fresh_env(tmp2)
                req2 = _structural([{"type": "category.add", "title": "Auto Cat", "afterCategory": None}])
                draft2 = Path(tmp2) / "structural.json"
                draft2.write_text(json.dumps(req2), encoding="utf-8")
                first = run_cli("apply", "--config", str(cfg2_path), "--file", str(draft2), "--auto")
                self.assertEqual(first.returncode, 1)
                pending_id = json.loads(first.stderr)["error"]["details"]["pendingId"]
                non_tty = run_cli(
                    "consent", "approve", "--config", str(cfg2_path), "--pending-id", pending_id
                )
                self.assertEqual(non_tty.returncode, 1)
                self.assertEqual(
                    json.loads(non_tty.stderr)["error"]["code"], "E_APPROVAL_NONINTERACTIVE"
                )
                auto_consent = run_cli(
                    "consent",
                    "approve",
                    "--config",
                    str(cfg2_path),
                    "--pending-id",
                    pending_id,
                    "--auto",
                )
                self.assertEqual(auto_consent.returncode, 1)
                self.assertEqual(
                    json.loads(auto_consent.stderr)["error"]["code"], "E_APPROVAL_NONINTERACTIVE"
                )
                self.assertEqual(cache2.read_bytes(), BASELINE_CACHE.read_bytes())


if __name__ == "__main__":
    unittest.main()
