from __future__ import annotations

import copy
import json
import re
import shutil
import tempfile
import unittest
from pathlib import Path

from msfs_engine import views
from msfs_engine.errors import EngineError
from msfs_engine.ids import canonical_entry_id

from _support import (
    BASELINE_CACHE,
    BASELINE_MANIFEST,
    OPERATIONAL_CACHE,
    load_json,
    make_config,
    run_cli,
    sha256_file,
    write_json,
)


class LookupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.baseline = load_json(BASELINE_CACHE)
        cls.manifest = load_json(BASELINE_MANIFEST)
        cls.entries = [
            (cat, entry)
            for cat in cls.baseline["categories"]
            for entry in cat.get("entries", [])
        ]

    def setUp(self) -> None:
        self._operational_before = sha256_file(OPERATIONAL_CACHE)
        self._fixture_before = sha256_file(BASELINE_CACHE)

    def tearDown(self) -> None:
        self.assertEqual(sha256_file(OPERATIONAL_CACHE), self._operational_before)
        self.assertEqual(sha256_file(BASELINE_CACHE), self._fixture_before)

    def test_exact_textual_filters_citations_and_full_access(self) -> None:
        view = views.build_cache_view(BASELINE_CACHE)
        self.assertTrue(view.view_ref.startswith("view_"))
        self.assertEqual(len(view.view_ref), len("view_") + 24)
        self.assertEqual(view.cache_hash, self.manifest["file"]["sha256"])
        self.assertEqual(view.summary()["entries"], 65)
        self.assertEqual(view.summary()["categories"], 18)

        category, entry = next((c, e) for c, e in self.entries if c.get("entries") and e.get("id"))
        result = view.lookup(entry_id=entry["id"])
        self.assertTrue(result["candidateOnly"])
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["returned"], 1)
        candidate = result["results"][0]
        self.assertEqual(candidate["entryId"], entry["id"])
        self.assertEqual(candidate["category"], {"number": category["number"], "title": category["title"]})
        self.assertEqual(candidate["citation"], f"category {category['number']} — {entry['title']}")
        self.assertEqual(candidate["matchReason"], ["entryId"])
        self.assertIn("snippet", candidate)
        self.assertNotIn("entry", candidate)
        self.assertLessEqual(len(candidate["snippet"]), 240)

        # Textual query matches content/title/category/tags deterministically.
        term = "scenery"
        parsed = view.lookup(term)
        self.assertGreater(parsed["total"], 0)
        self.assertLessEqual(parsed["returned"], 20)
        self.assertEqual(parsed["viewRef"], view.view_ref)
        for item in parsed["results"]:
            self.assertTrue(item["matchReason"])
            self.assertNotIn("entry", item)

        # A term present only in an entry claim is found through content.
        content_entry = None
        content_term = None
        for cat, candidate_entry in self.entries:
            excluded = " ".join(
                [
                    cat["title"],
                    candidate_entry["title"],
                    " ".join(candidate_entry.get("tags", [])),
                    candidate_entry["id"],
                ]
            ).casefold()
            for token in re.findall(r"[A-Za-z][A-Za-z0-9]{5,}", candidate_entry["claim"]):
                if token.casefold() not in excluded:
                    content_entry = candidate_entry
                    content_term = token
                    break
            if content_entry is not None:
                break
        self.assertIsNotNone(content_entry)
        self.assertIsNotNone(content_term)
        content_results = view.lookup(content_term, limit=100)
        matching = [item for item in content_results["results"] if item["entryId"] == content_entry["id"]]
        self.assertEqual(len(matching), 1)
        self.assertIn("content", matching[0]["matchReason"])

        title_results = view.lookup(title=entry["title"])
        self.assertIn(entry["id"], {item["entryId"] for item in title_results["results"]})
        self.assertTrue(
            all("title" in item["matchReason"] for item in title_results["results"])
        )
        id_query = view.lookup(entry["id"])
        self.assertEqual(id_query["results"][0]["entryId"], entry["id"])
        self.assertIn("entryId", id_query["results"][0]["matchReason"])

        # Tag, category, status and kind filters.
        tagged_cat, tagged = next((c, e) for c, e in self.entries if e.get("tags"))
        tag = tagged["tags"][0]
        by_tag = view.lookup(tag=tag, limit=100)
        self.assertGreaterEqual(by_tag["total"], 1)
        self.assertIn(tagged["id"], {item["entryId"] for item in by_tag["results"]})
        for item in by_tag["results"]:
            full = view.get_entry(item["entryId"])["entry"]
            self.assertIn(tag, full["tags"])

        nonempty_category = next(c for c in self.baseline["categories"] if c.get("entries"))
        by_cat = view.lookup(category=nonempty_category["title"], limit=100)
        self.assertEqual(by_cat["total"], len(nonempty_category["entries"]))
        self.assertTrue(all(item["category"]["number"] == nonempty_category["number"] for item in by_cat["results"]))
        by_cat_number = view.lookup(category=str(nonempty_category["number"]), limit=100)
        self.assertEqual(by_cat_number["total"], by_cat["total"])

        by_kind = view.lookup(kind="openQuestion", limit=100)
        self.assertEqual(by_kind["total"], 7)
        self.assertTrue(all(item["kind"] == "openQuestion" for item in by_kind["results"]))
        open_question_entries = [e for _c, e in self.entries if e.get("kind") == "openQuestion"]
        self.assertEqual(len(open_question_entries), 7)
        self.assertEqual(by_kind["results"][0]["statusValues"], [])

        entry_with_status = next(e for _c, e in self.entries if e.get("statusValues"))
        status_value = entry_with_status["statusValues"][0]
        by_status = view.lookup(status=status_value, limit=100)
        self.assertGreaterEqual(by_status["total"], 1)
        self.assertTrue(
            all(status_value in item["statusValues"] for item in by_status["results"])
        )

        # Full entry access returns the complete original entry.
        full = view.get_entry(entry["id"])
        self.assertEqual(full["entryId"], entry["id"])
        self.assertEqual(full["entry"], entry)
        self.assertEqual(full["viewRef"], view.view_ref)

    def test_miss_pagination_limits_full_and_invalid_args(self) -> None:
        miss = views.cache_lookup("zzzz-definitely-no-such-token", cache_path=BASELINE_CACHE)
        self.assertEqual(miss["total"], 0)
        self.assertEqual(miss["results"], [])
        self.assertEqual(miss["returned"], 0)
        self.assertFalse(miss["hasMore"])
        self.assertIsNone(miss["nextOffset"])

        with tempfile.TemporaryDirectory() as tmp:
            config, _cfg_path = make_config(
                tmp,
                runtime={
                    "lookup_default_limit": 3,
                    "lookup_max_limit": 4,
                    "lookup_snippet_chars": 20,
                },
            )
            page1 = views.cache_lookup("", cache_path=BASELINE_CACHE, config=config)
            self.assertEqual(page1["total"], 65)
            self.assertEqual(page1["limit"], 3)
            self.assertEqual(page1["returned"], 3)
            self.assertTrue(page1["hasMore"])
            self.assertEqual(page1["nextOffset"], 3)
            for item in page1["results"]:
                self.assertLessEqual(len(item["snippet"]), 20)
                self.assertNotIn("entry", item)

            page2 = views.cache_lookup(
                "", cache_path=BASELINE_CACHE, config=config, offset=3, limit=2
            )
            self.assertEqual(page2["offset"], 3)
            self.assertEqual(page2["returned"], 2)
            self.assertEqual(
                {item["entryId"] for item in page1["results"]} & {item["entryId"] for item in page2["results"]},
                set(),
            )
            clamped = views.cache_lookup("", cache_path=BASELINE_CACHE, config=config, limit=99)
            self.assertEqual(clamped["limit"], 4)
            self.assertEqual(clamped["returned"], 4)
            self.assertTrue(clamped["limitClamped"])

            full = views.cache_lookup(
                "", cache_path=BASELINE_CACHE, config=config, entry_id=self.manifest["entry_ids"][0], include_full=True
            )
            self.assertEqual(full["total"], 1)
            self.assertIn("entry", full["results"][0])
            self.assertEqual(full["results"][0]["entryId"], self.manifest["entry_ids"][0])

            with self.assertRaises(EngineError) as ctx:
                views.cache_lookup("", cache_path=BASELINE_CACHE, config=config, limit=0)
            self.assertEqual(ctx.exception.code, "E_LOOKUP_ARGUMENT")
            with self.assertRaises(EngineError) as ctx:
                views.cache_lookup("", cache_path=BASELINE_CACHE, config=config, offset=-1)
            self.assertEqual(ctx.exception.code, "E_LOOKUP_ARGUMENT")
            with self.assertRaises(EngineError) as ctx:
                views.get_entry("00000000-0000-5000-8000-000000000000", cache_path=BASELINE_CACHE, config=config)
            self.assertEqual(ctx.exception.code, "E_ENTRY_NOT_FOUND")

    def test_view_ref_generation_stale_detection_and_verification(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_path = Path(tmp) / "cache copy ü.json"
            cache_path.write_bytes(BASELINE_CACHE.read_bytes())
            first = views.cache_lookup("", cache_path=cache_path, limit=1)
            ref1 = first["viewRef"]
            self.assertEqual(views.verify_view_ref(ref1, cache_path=cache_path)["viewRef"], ref1)
            same = views.cache_lookup("", cache_path=cache_path, limit=1, view_ref=ref1)
            self.assertEqual(same["viewRef"], ref1)

            data = json.loads(cache_path.read_text(encoding="utf-8"))
            data["categories"][0]["entries"][0]["claim"] += " changed"
            cache_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            with self.assertRaises(EngineError) as ctx:
                views.cache_lookup("", cache_path=cache_path, limit=1, view_ref=ref1)
            self.assertEqual(ctx.exception.code, "E_CACHE_VIEW_STALE")
            self.assertEqual(ctx.exception.details["providedViewRef"], ref1)
            self.assertNotEqual(ctx.exception.details["currentViewRef"], ref1)
            with self.assertRaises(EngineError) as ctx:
                views.get_entry(self.manifest["entry_ids"][0], cache_path=cache_path, view_ref=ref1)
            self.assertEqual(ctx.exception.code, "E_CACHE_VIEW_STALE")
            with self.assertRaises(EngineError) as ctx:
                views.verify_view_ref(ref1, cache_path=cache_path)
            self.assertEqual(ctx.exception.code, "E_CACHE_VIEW_STALE")

            second = views.cache_lookup("", cache_path=cache_path, limit=1)
            ref2 = second["viewRef"]
            self.assertNotEqual(ref1, ref2)
            self.assertTrue(views.verify_view_ref(ref2, cache_path=cache_path)["ok"])

            # Reverting to identical bytes restores the deterministic viewRef.
            cache_path.write_bytes(BASELINE_CACHE.read_bytes())
            self.assertEqual(views.cache_lookup("", cache_path=cache_path, limit=1)["viewRef"], ref1)

    def test_lookup_is_not_capped_to_baseline_count(self) -> None:
        entries = []
        for index in range(70):
            title = f"Synthetic question {index:03d}"
            entries.append(
                {
                    "id": canonical_entry_id(title),
                    "title": title,
                    "kind": "openQuestion",
                    "claim": f"What about synthetic case {index}?",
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
                    "tags": ["synthetic"],
                    "_notes": None,
                }
            )
        synthetic = {
            "formatVersion": 2,
            "title": "Synthetic 70 entries",
            "description": "Not the baseline",
            "created": "2026-12-19",
            "usage": {},
            "categories": [
                {
                    "number": 1,
                    "title": "Open Questions (Unknowns)",
                    "reserved": None,
                    "entries": entries,
                    "crossReferences": [],
                }
            ],
            "editionTrail": {"number": 2, "title": "Edition trail", "intro": "", "rows": []},
            "footer": "Synthetic.",
        }
        with tempfile.TemporaryDirectory() as tmp:
            config, _ = make_config(tmp, runtime={"lookup_max_limit": 100, "lookup_default_limit": 100})
            view = views.build_cache_view(data=synthetic, config=config)
            result = view.lookup("", limit=100)
            self.assertEqual(result["total"], 70)
            self.assertEqual(result["returned"], 70)
            self.assertEqual(len({item["entryId"] for item in result["results"]}), 70)

    def test_invalid_cache_and_cli_commands(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            invalid = copy.deepcopy(self.baseline)
            invalid["categories"][0]["entries"][0]["statusValues"] = None
            with self.assertRaises(EngineError) as ctx:
                views.build_cache_view(data=invalid)
            self.assertEqual(ctx.exception.code, "E_CACHE_INVALID")

            config, config_path = make_config(tmp)
            lookup = run_cli(
                "lookup",
                "--query",
                "scenery",
                "--limit",
                "2",
                "--config",
                str(config_path),
            )
            self.assertEqual(lookup.returncode, 0, msg=lookup.stderr)
            payload = json.loads(lookup.stdout)
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["result"]["returned"], 2)
            self.assertIn("viewRef", payload["result"])

            ref = payload["result"]["viewRef"]
            entry_id = self.manifest["entry_ids"][0]
            entry = run_cli(
                "entry",
                "--id",
                entry_id,
                "--view-ref",
                ref,
                "--config",
                str(config_path),
            )
            self.assertEqual(entry.returncode, 0, msg=entry.stderr)
            entry_payload = json.loads(entry.stdout)
            self.assertEqual(entry_payload["result"]["entryId"], entry_id)
            self.assertEqual(entry_payload["result"]["entry"]["id"], entry_id)

            missing = run_cli(
                "entry",
                "--id",
                "00000000-0000-5000-8000-000000000000",
                "--config",
                str(config_path),
            )
            self.assertEqual(missing.returncode, 1)
            self.assertEqual(json.loads(missing.stderr)["error"]["code"], "E_ENTRY_NOT_FOUND")

            bad_limit = run_cli("lookup", "--limit", "0", "--config", str(config_path))
            self.assertEqual(bad_limit.returncode, 2)
            self.assertEqual(json.loads(bad_limit.stderr)["error"]["code"], "E_LOOKUP_ARGUMENT")


if __name__ == "__main__":
    unittest.main()
