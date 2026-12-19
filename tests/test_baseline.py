from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from msfs_engine.baseline import compute_manifest, load_manifest, verify_manifest
from msfs_engine.errors import EngineError

from _support import BASELINE_CACHE, BASELINE_MANIFEST, OPERATIONAL_CACHE, sha256_file, run_python


class BaselineTests(unittest.TestCase):
    def test_frozen_manifest_matches_fixture_and_operational_cache(self) -> None:
        manifest = load_manifest(BASELINE_MANIFEST)
        computed = compute_manifest(BASELINE_CACHE)
        self.assertEqual(computed, manifest)
        self.assertEqual(computed["format_version"], 2)
        self.assertEqual(computed["file"]["size_bytes"], 337447)
        self.assertEqual(
            computed["file"]["sha256"],
            "9e86abc10f8d8a3b6a0d4ab3120eb3d73b1884bf46bc3071f557756abccf05eb",
        )
        self.assertEqual(
            computed["file"]["git_blob_sha1"],
            "55455c412cfa002043d90a4f2066cb74325402df",
        )
        counts = computed["counts"]
        self.assertEqual(counts["categories"], 18)
        self.assertEqual(counts["entries"], 65)
        self.assertEqual(counts["edition_trail_rows"], 47)
        self.assertEqual(counts["cross_references"], 24)
        self.assertEqual(counts["related"], 77)
        self.assertEqual(counts["supersedes"], 0)
        self.assertEqual(counts["legacy_uuids"], 10)
        self.assertEqual(counts["legacy_exceptions"], 1)
        self.assertEqual(len(computed["entry_ids"]), 65)
        self.assertEqual(len(set(computed["entry_ids"])), 65)
        self.assertEqual(
            computed["legacy_exceptions"][0]["value"],
            "medium",
        )
        self.assertEqual(
            computed["legacy_exceptions"][0]["field"],
            "confidence",
        )
        self.assertEqual(len(computed["legacy_uuids"]), 10)

        # Operational cache and frozen fixture must remain byte-identical.
        self.assertEqual(BASELINE_CACHE.read_bytes(), OPERATIONAL_CACHE.read_bytes())
        self.assertEqual(OPERATIONAL_CACHE.stat().st_size, 337447)
        self.assertEqual(
            sha256_file(OPERATIONAL_CACHE),
            "9e86abc10f8d8a3b6a0d4ab3120eb3d73b1884bf46bc3071f557756abccf05eb",
        )

    def test_verify_manifest_success_and_mutation_detection(self) -> None:
        before = sha256_file(BASELINE_CACHE)
        actual, differences = verify_manifest(BASELINE_CACHE, BASELINE_MANIFEST)
        self.assertEqual(actual, load_manifest(BASELINE_MANIFEST))
        self.assertEqual(differences, [])
        self.assertEqual(sha256_file(BASELINE_CACHE), before)

        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp) / "MSFS2024_informations.json"
            shutil.copyfile(BASELINE_CACHE, copy)
            raw = copy.read_bytes()
            copy.write_bytes(raw.replace(b'"formatVersion": 2', b'"formatVersion": 3', 1))
            mutated_bytes = copy.read_bytes()
            actual2, diffs = verify_manifest(copy, BASELINE_MANIFEST)
            self.assertNotEqual(actual2["file"]["sha256"], actual["file"]["sha256"])
            paths = {d["path"] for d in diffs}
            self.assertIn("file.sha256", paths)
            self.assertIn("format_version", paths)
            self.assertTrue(diffs)
            # Verification is read-only.
            self.assertEqual(copy.read_bytes(), mutated_bytes)

    def test_manifest_deterministic_across_mtime_and_location(self) -> None:
        first = compute_manifest(BASELINE_CACHE)
        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp) / BASELINE_CACHE.name
            shutil.copyfile(BASELINE_CACHE, copy)
            second = compute_manifest(copy)
            self.assertEqual(first, second)
            copy.touch()
            third = compute_manifest(copy)
            self.assertEqual(first, third)

    def test_manifest_errors_are_structured(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "missing.json"
            with self.assertRaises(EngineError) as ctx:
                compute_manifest(missing)
            self.assertEqual(ctx.exception.code, "E_BASELINE_READ")

            bad_json = Path(tmp) / "bad.json"
            bad_json.write_text("{not valid json", encoding="utf-8")
            with self.assertRaises(EngineError) as ctx:
                compute_manifest(bad_json)
            self.assertEqual(ctx.exception.code, "E_BASELINE_INVALID_JSON")

            not_object = Path(tmp) / "array.json"
            not_object.write_text("[]", encoding="utf-8")
            with self.assertRaises(EngineError) as ctx:
                compute_manifest(not_object)
            self.assertEqual(ctx.exception.code, "E_BASELINE_INVALID_CACHE")

            no_categories = Path(tmp) / "empty.json"
            no_categories.write_text('{"formatVersion": 2}', encoding="utf-8")
            with self.assertRaises(EngineError) as ctx:
                compute_manifest(no_categories)
            self.assertEqual(ctx.exception.code, "E_BASELINE_INVALID_CACHE")

    def test_manifest_is_generic_and_counts_are_not_a_cap(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            synthetic = Path(tmp) / "synthetic.json"
            synthetic.write_text(
                json.dumps(
                    {
                        "formatVersion": 2,
                        "categories": [
                            {
                                "number": 1,
                                "title": "Synthetic",
                                "reserved": None,
                                "crossReferences": [],
                                "entries": [
                                    {
                                        "id": "00000000-0000-5000-8000-000000000000",
                                        "title": "Synthetic entry",
                                        "confidence": "low",
                                        "statusValues": ["unknown"],
                                        "related": [],
                                        "supersedes": [],
                                    }
                                ],
                            }
                        ],
                        "editionTrail": {"number": 2, "rows": []},
                    }
                ),
                encoding="utf-8",
            )
            manifest = compute_manifest(synthetic)
            self.assertEqual(manifest["counts"]["categories"], 1)
            self.assertEqual(manifest["counts"]["entries"], 1)
            self.assertEqual(manifest["counts"]["edition_trail_rows"], 0)
            self.assertEqual(len(manifest["legacy_uuids"]), 1)
            # The frozen baseline is compared, not used as an implicit limit.
            _, differences = verify_manifest(synthetic, BASELINE_MANIFEST)
            self.assertTrue(differences)

    def test_noop_validation_is_byte_identical(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp) / "cache copy ü.json"
            shutil.copyfile(BASELINE_CACHE, copy)
            before = copy.read_bytes()
            result = run_python(["utilities/validate_cache.py", "--file", str(copy)])
            self.assertEqual(result.returncode, 0, msg=result.stderr)
            self.assertIn("entries    : 65", result.stdout)
            self.assertIn("OK", result.stdout)
            self.assertEqual(copy.read_bytes(), before)
            self.assertEqual(sha256_file(copy), sha256_file(BASELINE_CACHE))


if __name__ == "__main__":
    unittest.main()
