from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from msfs_engine.ids import canonical_entry_id

from _support import (
    BASELINE_CACHE,
    BASELINE_MANIFEST,
    OPERATIONAL_CACHE,
    load_json,
    run_python,
    sha256_file,
    write_json,
)


class LegacyUtilityCompatibilityTests(unittest.TestCase):
    def setUp(self) -> None:
        self._operational_before = sha256_file(OPERATIONAL_CACHE)
        self._fixture_before = sha256_file(BASELINE_CACHE)

    def tearDown(self) -> None:
        self.assertEqual(sha256_file(OPERATIONAL_CACHE), self._operational_before)
        self.assertEqual(sha256_file(BASELINE_CACHE), self._fixture_before)

    def test_existing_utilities_help_still_runs(self) -> None:
        for script in (
            "utilities/declog_chat.py",
            "utilities/declogger_FS2020_manualonly.py",
            "utilities/validate_cache.py",
            "utilities/show_ready.py",
            "utilities/split_extracts.py",
        ):
            with self.subTest(script=script):
                result = run_python([script, "--help"])
                self.assertEqual(result.returncode, 0, msg=result.stderr)
                self.assertIn("usage:", result.stdout.lower())

    def test_validate_cache_modes_and_ids_diff(self) -> None:
        baseline = run_python(["utilities/validate_cache.py", "--file", str(BASELINE_CACHE)])
        self.assertEqual(baseline.returncode, 0, msg=baseline.stderr)
        self.assertIn("categories : 18", baseline.stdout)
        self.assertIn("entries    : 65", baseline.stdout)
        self.assertIn("0 unresolved", baseline.stdout)
        self.assertIn("OK", baseline.stdout)

        ids_result = run_python(["utilities/validate_cache.py", "--file", str(BASELINE_CACHE), "--ids"])
        self.assertEqual(ids_result.returncode, 0, msg=ids_result.stderr)
        ids = [line for line in ids_result.stdout.splitlines() if line.strip()]
        self.assertEqual(ids, load_json(BASELINE_MANIFEST)["entry_ids"])

        with tempfile.TemporaryDirectory() as tmp:
            before_file = Path(tmp) / "ids before.txt"
            after_file = Path(tmp) / "ids after.txt"
            write = run_python(
                [
                    "utilities/validate_cache.py",
                    "--file",
                    str(BASELINE_CACHE),
                    "--ids-write",
                    str(before_file),
                ]
            )
            self.assertEqual(write.returncode, 0, msg=write.stderr)
            after_file.write_text(before_file.read_text(encoding="utf-8"), encoding="utf-8")
            diff = run_python(
                ["utilities/validate_cache.py", "--ids-diff", str(before_file), str(after_file)]
            )
            self.assertEqual(diff.returncode, 0, msg=diff.stderr)
            self.assertIn("ids-diff: OK", diff.stdout)

            after_file.write_text(
                "\n".join(before_file.read_text(encoding="utf-8").splitlines()[:-1]) + "\n",
                encoding="utf-8",
            )
            missing = run_python(
                ["utilities/validate_cache.py", "--ids-diff", str(before_file), str(after_file)]
            )
            self.assertEqual(missing.returncode, 1)
            self.assertIn("MISSING", missing.stdout)

    def test_get_entry_id_compatibility(self) -> None:
        title = "Example title for legacy compatibility"
        result = run_python(["utilities/get_entry_id.py", title])
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(result.stdout.strip(), canonical_entry_id(title))

        piped = run_python(["utilities/get_entry_id.py"], input_text=title + "\n")
        self.assertEqual(piped.returncode, 0, msg=piped.stderr)
        self.assertEqual(piped.stdout.strip(), canonical_entry_id(title))

        empty = run_python(["utilities/get_entry_id.py"], input_text="")
        self.assertEqual(empty.returncode, 2)

    def test_show_ready_is_read_only_and_chunks_values(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ready = Path(tmp) / "research_ready_test.json"
            body = {
                "entry": {
                    "claim": "x" * 450,
                    "status": "`unknown`",
                }
            }
            write_json(ready, body)
            before = sha256_file(ready)
            result = run_python(["utilities/show_ready.py", str(ready), "--chunk", "100"])
            self.assertEqual(result.returncode, 0, msg=result.stderr)
            self.assertIn("entry.claim  [JOIN 5 pieces", result.stdout)
            self.assertIn("0000|", result.stdout)
            self.assertEqual(sha256_file(ready), before)

    def test_split_extracts_dry_run_and_real_run_are_scoped(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            digest = Path(tmp) / "digest ü.txt"
            digest.write_text(
                "# Declogged from: synthetic dump — 2 messages\n"
                "\n"
                "[01/08/2024 03:03] alice\n"
                "first message\n"
                "[01/08/2024 03:04] bob\n"
                "second message\n",
                encoding="utf-8",
            )
            digest_before = sha256_file(digest)
            outdir = Path(tmp) / "extracts ü"

            dry = run_python(
                [
                    "utilities/split_extracts.py",
                    str(digest),
                    "-o",
                    str(outdir),
                    "--dry-run",
                ]
            )
            self.assertEqual(dry.returncode, 0, msg=dry.stderr)
            self.assertIn("dry-run, nothing written", dry.stdout)
            self.assertFalse(outdir.exists())

            actual = run_python(
                ["utilities/split_extracts.py", str(digest), "-o", str(outdir), "--lines", "4"]
            )
            self.assertEqual(actual.returncode, 0, msg=actual.stderr)
            self.assertTrue(outdir.is_dir())
            files = sorted(p.name for p in outdir.glob("*.md"))
            self.assertGreaterEqual(len(files), 1)
            self.assertEqual(sha256_file(digest), digest_before)

    def test_operational_cache_and_baseline_fixture_remain_untouched(self) -> None:
        manifest = load_json(BASELINE_MANIFEST)
        self.assertEqual(sha256_file(OPERATIONAL_CACHE), manifest["file"]["sha256"])
        self.assertEqual(sha256_file(BASELINE_CACHE), manifest["file"]["sha256"])
        self.assertEqual(OPERATIONAL_CACHE.read_bytes(), BASELINE_CACHE.read_bytes())


if __name__ == "__main__":
    unittest.main()
