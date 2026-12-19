from __future__ import annotations

import copy
import json
import os
import pty
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from msfs_engine import apply as apply_mod
from msfs_engine import approval, journal, staging, validation, views
from msfs_engine.errors import EngineError

from _support import BASELINE_CACHE, REPO_ROOT, load_json, make_config, run_cli, sha256_file


MEDIUM_ID = "019eec22-ec04-5b52-b5b5-10e9ea2c722e"
CAT8_ENTRY_ID = "8cf8364f-9f46-5c46-ab7c-9f8a50da91bf"


class SimulatedCrash(RuntimeError):
    pass


def _fresh_env(tmp: str):
    root = Path(tmp)
    cache = root / "MSFS2024_informations.json"
    shutil.copyfile(BASELINE_CACHE, cache)
    config, config_path = make_config(root, cache=cache)
    return config, config_path, cache


def _view_ref(config) -> str:
    return views.build_cache_view(config.paths.cache, config=config).view_ref


def _entry(title: str) -> dict:
    return {
        "title": title,
        "kind": "entry",
        "claim": "Synthetic recovery claim.",
        "status": "`inferred`",
        "statusValues": ["inferred"],
        "confidence": None,
        "sources": ["synthetic"],
        "user": None,
        "added": "2026-12-19",
        "updated": None,
        "resolved": None,
        "supersedes": [],
        "related": [],
        "tags": ["m4-recovery"],
        "_notes": None,
    }


def _ordinary_insert(config, title: str = "M4 recovery inserted entry") -> dict:
    return {
        "contract": "change-set",
        "draftVersion": 1,
        "sourceContracts": ["C"],
        "viewRef": _view_ref(config),
        "date": "2026-12-19",
        "editionTrail": [{"date": "2026-12-19", "summary": "Recovery synthetic edition."}],
        "operations": [
            {
                "type": "entry.insert",
                "category": "Scenery Objects",
                "insertAfterId": None,
                "entry": _entry(title),
            }
        ],
        "decisions": [{"operation": "entry.insert", "reason": "Synthetic recovery."}],
        "authorityRef": [],
        "approvalRef": [],
    }


def _confidence_correction(config) -> dict:
    return {
        "contract": "change-set",
        "draftVersion": 1,
        "sourceContracts": ["C"],
        "viewRef": _view_ref(config),
        "date": "2026-12-19",
        "editionTrail": [{"date": "2026-12-19", "summary": "Recovery correction edition."}],
        "operations": [
            {
                "type": "entry.update",
                "entryId": MEDIUM_ID,
                "changes": {
                    "confidence": "low",
                    "updated": {"date": "2026-12-19", "note": "Correction for recovery test."},
                },
            }
        ],
        "decisions": [{"operation": "entry.update", "reason": "Correct legacy confidence."}],
        "authorityRef": [],
        "approvalRef": [],
    }


def _structural_add(config, title: str = "Recovery Structural Cat", approval_ref: str = "placeholder") -> dict:
    return {
        "contract": "structural-request",
        "draftVersion": 1,
        "approvalRef": approval_ref,
        "editionTrail": [{"date": "2026-12-19", "summary": "Recovery structural edition."}],
        "operations": [
            {
                "type": "category.add",
                "title": title,
                "afterCategory": "Scenery Objects",
                "reserved": None,
            }
        ],
    }


class M4RecoveryTests(unittest.TestCase):
    def test_crash_before_swap_rolls_back_and_cleans_temp_without_touching_legacy_or_approval(self) -> None:
        stages = [
            "after_journal_ready",
            "after_backup",
            "after_temp_write",
            "after_journal_applying",
            "before_swap",
        ]
        for stage in stages:
            with self.subTest(stage=stage), tempfile.TemporaryDirectory() as tmp:
                config, _cfg_path, cache = _fresh_env(tmp)
                base_bytes = cache.read_bytes()
                payload = _confidence_correction(config)

                def hook(current_stage, _record, target=stage):
                    if current_stage == target:
                        raise SimulatedCrash(f"crash at {target}")

                engine = apply_mod.CacheApplyEngine(config, fault_hook=hook)
                with self.assertRaises(SimulatedCrash):
                    engine.apply(payload)
                # Before recovery: base cache untouched, journal non-terminal.
                self.assertEqual(cache.read_bytes(), base_bytes)
                journal_record = journal.JournalStore(config).load_current()
                self.assertIsNotNone(journal_record)
                self.assertIn(journal_record["state"], ("ready", "applying"))

                recovered = apply_mod.CacheApplyEngine(config).recover()
                self.assertTrue(recovered["recovered"])
                self.assertEqual(recovered["state"], "rolled_back")
                self.assertEqual(cache.read_bytes(), base_bytes)
                # No legacy retirement or approval mutation occurred.
                active = journal.load_active_legacy_state(
                    config, frozen_registry=validation.load_legacy_registry(), missing_ok=False
                )
                self.assertEqual(active["retired"], {})
                self.assertFalse((Path(config.paths.journal) / "completed").exists() and any(
                    (Path(config.paths.journal) / "completed").glob("cs_*.json")
                ))
                # Own temp is cleaned.
                cs_id = journal_record["changeSetId"]
                temp = cache.parent / f".{cache.name}.tmp-{cs_id}"
                self.assertFalse(temp.exists())

                # Retry succeeds after recovery.
                receipt = apply_mod.CacheApplyEngine(config).apply(payload)
                self.assertEqual(receipt["state"], "completed")
                retried = load_json(cache)
                medium = next(
                    e
                    for c in retried["categories"]
                    for e in c["entries"]
                    if e["id"] == MEDIUM_ID
                )
                self.assertEqual(medium["confidence"], "low")
                active = journal.load_active_legacy_state(
                    config, frozen_registry=validation.load_legacy_registry(), missing_ok=False
                )
                self.assertTrue(any(k.startswith("legacy_confidence:") for k in active["retired"]))

    def test_crash_after_swap_between_cache_legacy_and_receipt_phases_completes_idempotently(self) -> None:
        stages = [
            "after_swap",
            "after_journal_applied",
            "after_post_validate",
            "after_legacy_write",
            "after_journal_validated",
            "after_completed_receipt",
            "after_journal_completed",
        ]
        for stage in stages:
            with self.subTest(stage=stage), tempfile.TemporaryDirectory() as tmp:
                config, _cfg_path, cache = _fresh_env(tmp)
                payload = _confidence_correction(config)

                def hook(current_stage, _record, target=stage):
                    if current_stage == target:
                        raise SimulatedCrash(f"crash at {target}")

                engine = apply_mod.CacheApplyEngine(config, fault_hook=hook)
                with self.assertRaises(SimulatedCrash):
                    engine.apply(payload)
                # Swap happened for every post-swap crash point.
                swapped_bytes = cache.read_bytes()
                self.assertNotEqual(swapped_bytes, BASELINE_CACHE.read_bytes())
                self.assertEqual(
                    next(
                        e
                        for c in load_json(cache)["categories"]
                        for e in c["entries"]
                        if e["id"] == MEDIUM_ID
                    )["confidence"],
                    "low",
                )

                fresh = apply_mod.CacheApplyEngine(config)
                recovered = fresh.recover()
                self.assertTrue(recovered["recovered"])
                self.assertEqual(recovered["state"], "completed")
                self.assertEqual(recovered["receipt"]["state"], "completed")
                self.assertEqual(cache.read_bytes(), swapped_bytes)
                active = journal.load_active_legacy_state(
                    config, frozen_registry=validation.load_legacy_registry(), missing_ok=False
                )
                self.assertTrue(any(k.startswith("legacy_confidence:") for k in active["retired"]))
                self.assertFalse(
                    (cache.parent / f".{cache.name}.tmp-{recovered['receipt']['changeSetId']}").exists()
                )
                # Repeated recovery is idempotent.
                second = fresh.recover()
                self.assertEqual(second["state"], "completed")
                self.assertEqual(second["receipt"], recovered["receipt"])
                self.assertEqual(cache.read_bytes(), swapped_bytes)
                # Replay returns the exact receipt and mutates nothing.
                replayed = fresh.apply(payload)
                self.assertEqual(replayed, recovered["receipt"])
                self.assertEqual(cache.read_bytes(), swapped_bytes)
                # Completed index durable.
                completed_file = Path(config.paths.journal) / "completed" / f"{replayed['changeSetId']}.json"
                self.assertTrue(completed_file.exists())

    def test_crash_after_approval_consumption_completes_structural_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config, _cfg_path, cache = _fresh_env(tmp)
            payload = _structural_add(config)
            engine = apply_mod.CacheApplyEngine(config)
            with self.assertRaises(EngineError) as ctx:
                engine.apply(payload)
            pending_id = ctx.exception.details["pendingId"]
            store = approval.LocalApprovalStore(config)
            store.approve(pending_id, confirmed=True)
            payload["approvalRef"] = pending_id

            def hook(stage, _record):
                if stage == "after_approval_consume":
                    raise SimulatedCrash("crash after approval consume")

            crashing = apply_mod.CacheApplyEngine(config, fault_hook=hook)
            with self.assertRaises(SimulatedCrash):
                crashing.apply(payload)
            self.assertEqual(store.get(pending_id)["status"], "consumed")
            swapped = cache.read_bytes()
            recovered = apply_mod.CacheApplyEngine(config).recover()
            self.assertEqual(recovered["state"], "completed")
            self.assertEqual(cache.read_bytes(), swapped)
            consumed = store.get(pending_id)
            self.assertEqual(consumed["status"], "consumed")
            self.assertEqual(consumed["consumedBy"], recovered["receipt"]["changeSetId"])
            # Audit trail contains one consumed event, not duplicates.
            events = [e["event"] for e in consumed["audit"]]
            self.assertEqual(events, ["requested", "approved", "consumed"])
            # Replay exact structural payload returns receipt despite consumed approval.
            replayed = apply_mod.CacheApplyEngine(config).apply(payload)
            self.assertEqual(replayed, recovered["receipt"])
            self.assertEqual(cache.read_bytes(), swapped)

    def test_post_validation_failure_restores_verified_base_backup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config, _cfg_path, cache = _fresh_env(tmp)
            base_bytes = cache.read_bytes()
            payload = _confidence_correction(config)
            original_validate = validation.validate_cache_document
            state = {"fail": False}

            def fake_validate(data, **kwargs):
                if state["fail"]:
                    return {
                        "ok": False,
                        "kind": "cache",
                        "errors": [{"code": "E_TEST_POST_INVALID", "path": "$", "message": "injected"}],
                        "warnings": [],
                        "legacy": {"preserved": [], "retired": [], "would_retire": []},
                    }
                return original_validate(data, **kwargs)

            def hook(stage, _record):
                if stage == "before_swap":
                    state["fail"] = True

            engine = apply_mod.CacheApplyEngine(config, fault_hook=hook)
            with mock.patch.object(apply_mod.validation, "validate_cache_document", side_effect=fake_validate):
                with self.assertRaises(EngineError) as ctx:
                    engine.apply(payload)
            self.assertEqual(ctx.exception.code, "E_POST_VALIDATION_FAILED")
            self.assertEqual(cache.read_bytes(), base_bytes)
            record = journal.JournalStore(config).load_current()
            self.assertEqual(record["state"], "rolled_back")
            self.assertEqual(record["reason"], "post-validation-failed")
            # Legacy state and approval were not committed.
            active = journal.load_active_legacy_state(
                config, frozen_registry=validation.load_legacy_registry(), missing_ok=False
            )
            self.assertEqual(active["retired"], {})
            # Backup exists and equals base.
            backup = Path(config.paths.backup) / f"{record['changeSetId']}.backup.json"
            self.assertEqual(backup.read_bytes(), base_bytes)
            self.assertFalse((cache.parent / f".{cache.name}.tmp-{record['changeSetId']}").exists())
            # Retrying the operation succeeds afterwards.
            receipt = apply_mod.CacheApplyEngine(config).apply(payload)
            self.assertEqual(receipt["state"], "completed")
            self.assertNotEqual(cache.read_bytes(), base_bytes)

    def test_restore_failure_escalates_and_blocks_new_writes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config, _cfg_path, cache = _fresh_env(tmp)
            payload = _confidence_correction(config)
            original_validate = validation.validate_cache_document
            state = {"fail": False}

            def fake_validate(data, **kwargs):
                if state["fail"]:
                    return {
                        "ok": False,
                        "kind": "cache",
                        "errors": [{"code": "E_TEST_POST_INVALID", "path": "$", "message": "injected"}],
                        "warnings": [],
                        "legacy": {"preserved": [], "retired": [], "would_retire": []},
                    }
                return original_validate(data, **kwargs)

            def hook(stage, record):
                if stage == "before_swap":
                    state["fail"] = True
                    Path(record["backupPath"]).unlink(missing_ok=True)

            engine = apply_mod.CacheApplyEngine(config, fault_hook=hook)
            with mock.patch.object(apply_mod.validation, "validate_cache_document", side_effect=fake_validate):
                with self.assertRaises(EngineError) as ctx:
                    engine.apply(payload)
            self.assertEqual(ctx.exception.code, "E_TRANSACTION_ESCALATED")
            record = journal.JournalStore(config).load_current()
            self.assertEqual(record["state"], "escalated")
            self.assertEqual(record["reason"], "post-validation-failed-restore-failed")
            mutated = cache.read_bytes()
            self.assertNotEqual(mutated, BASELINE_CACHE.read_bytes())
            # Unknown live state is never overwritten; new writes and recovery block.
            with self.assertRaises(EngineError) as ctx:
                apply_mod.CacheApplyEngine(config).apply(payload)
            self.assertEqual(ctx.exception.code, "E_TRANSACTION_ESCALATED")
            with self.assertRaises(EngineError) as ctx:
                apply_mod.CacheApplyEngine(config).recover()
            self.assertEqual(ctx.exception.code, "E_TRANSACTION_ESCALATED")
            self.assertEqual(cache.read_bytes(), mutated)

    def test_externally_modified_live_cache_escalates_without_overwrite(self) -> None:
        for crash_stage, external_mode in (
            ("after_journal_applying", "replace"),
            ("after_journal_applied", "replace"),
        ):
            with self.subTest(stage=crash_stage), tempfile.TemporaryDirectory() as tmp:
                config, _cfg_path, cache = _fresh_env(tmp)
                payload = _ordinary_insert(config)

                def hook(stage, _record, target=crash_stage):
                    if stage == target:
                        raise SimulatedCrash("stop")

                with self.assertRaises(SimulatedCrash):
                    apply_mod.CacheApplyEngine(config, fault_hook=hook).apply(payload)
                foreign = BASELINE_CACHE.read_bytes() + b"\n"
                cache.write_bytes(foreign)
                with self.assertRaises(EngineError) as ctx:
                    apply_mod.CacheApplyEngine(config).recover()
                self.assertEqual(ctx.exception.code, "E_TRANSACTION_ESCALATED")
                record = journal.JournalStore(config).load_current()
                self.assertEqual(record["state"], "escalated")
                self.assertEqual(record["reason"], "cache-state-unknown")
                self.assertEqual(cache.read_bytes(), foreign)
                with self.assertRaises(EngineError) as ctx:
                    apply_mod.CacheApplyEngine(config).apply(payload)
                self.assertEqual(ctx.exception.code, "E_TRANSACTION_ESCALATED")
                self.assertEqual(cache.read_bytes(), foreign)

    def test_external_live_change_before_swap_aborts_without_overwrite(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config, _cfg_path, cache = _fresh_env(tmp)
            payload = _ordinary_insert(config)
            foreign_box = {}

            def hook(stage, _record):
                if stage == "before_swap":
                    foreign = BASELINE_CACHE.read_bytes() + b"\n"
                    foreign_box["bytes"] = foreign
                    cache.write_bytes(foreign)

            with self.assertRaises(EngineError) as ctx:
                apply_mod.CacheApplyEngine(config, fault_hook=hook).apply(payload)
            self.assertEqual(ctx.exception.code, "E_BASE_CONFLICT")
            self.assertEqual(cache.read_bytes(), foreign_box["bytes"])
            record = journal.JournalStore(config).load_current()
            self.assertEqual(record["state"], "rolled_back")
            self.assertEqual(record["reason"], "live-cache-changed-before-swap")
            # No completed receipt exists and no temp remains.
            self.assertFalse((Path(config.paths.journal) / "completed").exists())
            self.assertFalse((cache.parent / f".{cache.name}.tmp-{record['changeSetId']}").exists())

    def test_external_legacy_state_modification_escalates_without_overwrite(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config, _cfg_path, cache = _fresh_env(tmp)
            payload = _confidence_correction(config)

            def hook(stage, _record):
                if stage == "after_swap":
                    raise SimulatedCrash("stop after swap")

            with self.assertRaises(SimulatedCrash):
                apply_mod.CacheApplyEngine(config, fault_hook=hook).apply(payload)
            # Externally replace the active legacy state with a valid but
            # different retirement set.
            frozen = validation.load_legacy_registry()
            keys = journal.frozen_exception_items(frozen)
            other_key, other_kind, other_item = next(
                (k, kind, item) for k, kind, item in keys if not k.startswith("legacy_confidence:")
            )
            external = {
                "stateVersion": 1,
                "retired": {
                    other_key: {
                        "kind": other_kind,
                        "fingerprint": other_item,
                        "retiredBy": "external-writer",
                        "retiredAt": "2026-12-19T00:00:00Z",
                    }
                },
            }
            journal.write_active_legacy_state(config, external)
            with self.assertRaises(EngineError) as ctx:
                apply_mod.CacheApplyEngine(config).recover()
            self.assertEqual(ctx.exception.code, "E_TRANSACTION_ESCALATED")
            record = journal.JournalStore(config).load_current()
            self.assertEqual(record["state"], "escalated")
            self.assertEqual(record["reason"], "legacy-state-unknown")
            active = journal.load_active_legacy_state(
                config, frozen_registry=frozen, missing_ok=False
            )
            self.assertEqual(set(active["retired"]), {other_key})
            self.assertNotEqual(active["retired"][other_key].get("retiredBy"), "external-writer-fixed")

    def test_backup_io_failure_does_not_mutate_cache_and_recovers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config, _cfg_path, cache = _fresh_env(tmp)
            base_bytes = cache.read_bytes()
            payload = _ordinary_insert(config)
            backup_dir = Path(config.paths.backup)
            backup_dir.parent.mkdir(parents=True, exist_ok=True)
            backup_dir.write_text("not a directory", encoding="utf-8")
            with self.assertRaises(EngineError) as ctx:
                apply_mod.CacheApplyEngine(config).apply(payload)
            self.assertEqual(ctx.exception.code, "E_BACKUP_FAILED")
            self.assertEqual(cache.read_bytes(), base_bytes)
            record = journal.JournalStore(config).load_current()
            self.assertEqual(record["state"], "ready")
            backup_dir.unlink()
            recovered = apply_mod.CacheApplyEngine(config).recover()
            self.assertEqual(recovered["state"], "rolled_back")
            self.assertEqual(cache.read_bytes(), base_bytes)
            receipt = apply_mod.CacheApplyEngine(config).apply(payload)
            self.assertEqual(receipt["state"], "completed")

    def test_corrupt_journal_fails_closed_without_cache_mutation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config, _cfg_path, cache = _fresh_env(tmp)
            payload = _ordinary_insert(config)
            journal_dir = Path(config.paths.journal)
            journal_dir.mkdir(parents=True, exist_ok=True)
            (journal_dir / "current.json").write_bytes(b"{corrupt")
            with self.assertRaises(EngineError) as ctx:
                apply_mod.CacheApplyEngine(config).apply(payload)
            self.assertEqual(ctx.exception.code, "E_JOURNAL_CORRUPT")
            self.assertEqual(cache.read_bytes(), BASELINE_CACHE.read_bytes())
            with self.assertRaises(EngineError) as ctx:
                apply_mod.CacheApplyEngine(config).recover()
            self.assertEqual(ctx.exception.code, "E_JOURNAL_CORRUPT")
            self.assertEqual(cache.read_bytes(), BASELINE_CACHE.read_bytes())

    def test_replay_after_later_committed_edition_returns_original_receipt(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config, _cfg_path, cache = _fresh_env(tmp)
            engine = apply_mod.CacheApplyEngine(config)
            first = _ordinary_insert(config, "First replay entry")
            receipt_first = engine.apply(first)
            after_first = cache.read_bytes()
            second = {
                "contract": "change-set",
                "draftVersion": 1,
                "sourceContracts": ["C"],
                "viewRef": _view_ref(config),
                "date": "2026-12-19",
                "editionTrail": [{"date": "2026-12-19", "summary": "Second edition."}],
                "operations": [
                    {
                        "type": "entry.update",
                        "entryId": CAT8_ENTRY_ID,
                        "changes": {
                            "tags": ["m4-replay-second"],
                            "updated": {"date": "2026-12-19", "note": "Second edition update."},
                        },
                    }
                ],
                "decisions": [{"operation": "entry.update", "reason": "Second edition."}],
                "authorityRef": [],
                "approvalRef": [],
            }
            receipt_second = engine.apply(second)
            self.assertNotEqual(receipt_second["changeSetId"], receipt_first["changeSetId"])
            after_second = cache.read_bytes()
            self.assertNotEqual(after_second, after_first)
            # Replay the first payload after a later commit: same receipt, no mutation.
            replayed = engine.apply(first)
            self.assertEqual(replayed, receipt_first)
            self.assertEqual(cache.read_bytes(), after_second)

    def test_interactive_pty_approval_exact_phrase_and_wrong_phrase(self) -> None:
        if not hasattr(pty, "openpty"):
            self.skipTest("pty unavailable on this platform")

        def run_tty(args, phrase: str):
            master_fd, slave_fd = pty.openpty()
            env = os.environ.copy()
            env.pop("MSFS_ENGINE_CONFIG", None)
            env["PYTHONPATH"] = str(REPO_ROOT)
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            proc = subprocess.Popen(
                [sys.executable, "-B", "-m", "msfs_engine", *args],
                cwd=str(REPO_ROOT),
                stdin=slave_fd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                env=env,
            )
            os.close(slave_fd)
            try:
                if phrase:
                    os.write(master_fd, (phrase + "\n").encode("utf-8"))
                out, err = proc.communicate(timeout=30)
            finally:
                try:
                    os.close(master_fd)
                except OSError:
                    pass
            return proc.returncode, out, err

        with tempfile.TemporaryDirectory() as tmp:
            config, cfg_path, cache = _fresh_env(tmp)
            payload = _structural_add(config, "PTY Approved Cat")
            draft_file = Path(tmp) / "struct.json"
            draft_file.write_text(json.dumps(payload), encoding="utf-8")
            first = run_cli("apply", "--config", str(cfg_path), "--file", str(draft_file))
            self.assertEqual(first.returncode, 1)
            details = json.loads(first.stderr)["error"]["details"]
            pending_id = details["pendingId"]
            digest = details["approvalDigest"]

            # Wrong phrase denies the pending record.
            code, out, err = run_tty(
                ["consent", "approve", "--config", str(cfg_path), "--pending-id", pending_id],
                f"APPROVE {digest[:12]} extra",
            )
            self.assertEqual(code, 1)
            json_line = next(
                line for line in reversed(err.splitlines()) if line.strip().startswith("{")
            )
            self.assertEqual(json.loads(json_line)["error"]["code"], "E_APPROVAL_DENIED")
            self.assertEqual(out, "")
            store = approval.LocalApprovalStore(config)
            self.assertEqual(store.get(pending_id)["status"], "denied")
            self.assertEqual(cache.read_bytes(), BASELINE_CACHE.read_bytes())

            # New pending request then exact interactive phrase confirms.
            first2 = run_cli("apply", "--config", str(cfg_path), "--file", str(draft_file))
            self.assertEqual(first2.returncode, 1)
            details2 = json.loads(first2.stderr)["error"]["details"]
            pending2 = details2["pendingId"]
            digest2 = details2["approvalDigest"]
            code, out, err = run_tty(
                ["consent", "approve", "--config", str(cfg_path), "--pending-id", pending2],
                f"APPROVE {digest2[:12]}",
            )
            self.assertEqual(code, 0, msg=err)
            approved_payload = json.loads(out)
            self.assertTrue(approved_payload["ok"])
            self.assertEqual(approved_payload["result"]["status"], "approved")
            # Apply with the approved pending id succeeds over CLI.
            payload["approvalRef"] = pending2
            draft_file.write_text(json.dumps(payload), encoding="utf-8")
            applied = run_cli("apply", "--config", str(cfg_path), "--file", str(draft_file))
            self.assertEqual(applied.returncode, 0, msg=applied.stderr)
            receipt = json.loads(applied.stdout)
            self.assertEqual(receipt["contract"], "operation-receipt")
            self.assertEqual(receipt["state"], "completed")
            self.assertTrue(receipt["ok"])
            self.assertEqual(store.get(pending2)["status"], "consumed")

    def test_interprocess_concurrency_same_and_different_payloads(self) -> None:
        def spawn_apply(cfg_path: Path, draft_path: Path):
            env = os.environ.copy()
            env.pop("MSFS_ENGINE_CONFIG", None)
            env["PYTHONPATH"] = str(REPO_ROOT)
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            return subprocess.Popen(
                [
                    sys.executable,
                    "-B",
                    "-m",
                    "msfs_engine",
                    "apply",
                    "--config",
                    str(cfg_path),
                    "--file",
                    str(draft_path),
                ],
                cwd=str(REPO_ROOT),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                env=env,
            )

        with tempfile.TemporaryDirectory() as tmp:
            config, cfg_path, cache = _fresh_env(tmp)
            payload = _ordinary_insert(config, "Concurrent same payload entry")
            draft = Path(tmp) / "same.json"
            draft.write_text(json.dumps(payload), encoding="utf-8")
            p1 = spawn_apply(cfg_path, draft)
            p2 = spawn_apply(cfg_path, draft)
            out1, err1 = p1.communicate(timeout=60)
            out2, err2 = p2.communicate(timeout=60)
            self.assertEqual(p1.returncode, 0, msg=err1)
            self.assertEqual(p2.returncode, 0, msg=err2)
            r1 = json.loads(out1)
            r2 = json.loads(out2)
            self.assertEqual(r1, r2)
            data = load_json(cache)
            titles = [e["title"] for c in data["categories"] for e in c["entries"]]
            self.assertEqual(titles.count("Concurrent same payload entry"), 1)
            self.assertEqual(len(titles), 66)

        with tempfile.TemporaryDirectory() as tmp:
            config, cfg_path, cache = _fresh_env(tmp)
            payload_a = _ordinary_insert(config, "Concurrent different A")
            payload_b = _ordinary_insert(config, "Concurrent different B")
            draft_a = Path(tmp) / "a.json"
            draft_b = Path(tmp) / "b.json"
            draft_a.write_text(json.dumps(payload_a), encoding="utf-8")
            draft_b.write_text(json.dumps(payload_b), encoding="utf-8")
            p1 = spawn_apply(cfg_path, draft_a)
            p2 = spawn_apply(cfg_path, draft_b)
            out1, err1 = p1.communicate(timeout=60)
            out2, err2 = p2.communicate(timeout=60)
            results = [
                (p1.returncode, out1, err1),
                (p2.returncode, out2, err2),
            ]
            successes = [r for r in results if r[0] == 0]
            failures = [r for r in results if r[0] != 0]
            self.assertEqual(len(successes), 1, msg=str(results))
            self.assertEqual(len(failures), 1, msg=str(results))
            self.assertEqual(
                json.loads(failures[0][2])["error"]["code"],
                "E_BASE_CONFLICT",
            )
            data = load_json(cache)
            titles = [e["title"] for c in data["categories"] for e in c["entries"]]
            self.assertEqual(len(titles), 66)
            self.assertTrue(
                ("Concurrent different A" in titles) ^ ("Concurrent different B" in titles)
            )

    def test_crash_during_post_validation_rollback_recovers_deterministically(self) -> None:
        for target_stage in ("after_rollback_intent", "before_restore", "after_restore"):
            with self.subTest(stage=target_stage), tempfile.TemporaryDirectory() as tmp:
                config, _cfg_path, cache = _fresh_env(tmp)
                base_bytes = cache.read_bytes()
                payload = _confidence_correction(config)
                original_validate = validation.validate_cache_document
                state = {"fail": False}

                def fake_validate(data, **kwargs):
                    if state["fail"]:
                        return {
                            "ok": False,
                            "kind": "cache",
                            "errors": [{"code": "E_TEST_POST_INVALID", "path": "$", "message": "injected"}],
                            "warnings": [],
                            "legacy": {"preserved": [], "retired": [], "would_retire": []},
                        }
                    return original_validate(data, **kwargs)

                def hook(stage, _record, target=target_stage):
                    if stage == "before_swap":
                        state["fail"] = True
                    if stage == target:
                        raise SimulatedCrash(f"crash at {target}")

                with mock.patch.object(apply_mod.validation, "validate_cache_document", side_effect=fake_validate):
                    engine = apply_mod.CacheApplyEngine(config, fault_hook=hook)
                    with self.assertRaises(SimulatedCrash):
                        engine.apply(payload)
                    record_before = journal.JournalStore(config).load_current()
                    self.assertEqual(record_before["state"], "applied")
                    self.assertEqual(record_before.get("rollbackTarget"), "base")
                    recovered = apply_mod.CacheApplyEngine(config).recover()
                self.assertEqual(recovered["state"], "rolled_back")
                self.assertEqual(cache.read_bytes(), base_bytes)
                record = journal.JournalStore(config).load_current()
                self.assertEqual(record["state"], "rolled_back")
                self.assertEqual(record["reason"], "post-validation-failed")
                cs_id = record["changeSetId"]
                self.assertFalse((cache.parent / f".{cache.name}.tmp-{cs_id}").exists())
                self.assertFalse((cache.parent / f".{cache.name}.rollback-{cs_id}").exists())
                completed_dir = Path(config.paths.journal) / "completed"
                self.assertFalse(completed_dir.exists() and any(completed_dir.glob("cs_*.json")))

    def test_apply_auto_recovers_incomplete_transaction_before_new_write(self) -> None:
        for crash_stage in ("before_swap", "after_swap"):
            with self.subTest(stage=crash_stage), tempfile.TemporaryDirectory() as tmp:
                config, _cfg_path, cache = _fresh_env(tmp)
                base_bytes = cache.read_bytes()
                payload = _ordinary_insert(config, "Auto recovery inserted entry")

                def hook(stage, _record, target=crash_stage):
                    if stage == target:
                        raise SimulatedCrash("stop")

                with self.assertRaises(SimulatedCrash):
                    apply_mod.CacheApplyEngine(config, fault_hook=hook).apply(payload)
                # No explicit recover call: the next apply reconciles the prior
                # transaction first under the same lock.
                receipt = apply_mod.CacheApplyEngine(config).apply(payload)
                self.assertEqual(receipt["state"], "completed")
                data = load_json(cache)
                titles = [e["title"] for c in data["categories"] for e in c["entries"]]
                self.assertEqual(titles.count("Auto recovery inserted entry"), 1)
                self.assertEqual(len(titles), 66)
                if crash_stage == "before_swap":
                    self.assertEqual(receipt["counts"]["entriesInserted"], 1)
                self.assertNotEqual(cache.read_bytes(), base_bytes)
                self.assertEqual(journal.JournalStore(config).load_current()["state"], "completed")

    def test_approval_expiry_after_swap_does_not_block_verified_recovery(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config, _cfg_path, cache = _fresh_env(tmp)
            clock = [1_800_000_000.0]
            payload = _structural_add(config, "Expiry Recovery Cat")
            engine = apply_mod.CacheApplyEngine(config, clock=lambda: clock[0])
            with self.assertRaises(EngineError) as ctx:
                engine.apply(payload)
            pending_id = ctx.exception.details["pendingId"]
            store = approval.LocalApprovalStore(config, clock=lambda: clock[0])
            store.approve(pending_id, confirmed=True)
            payload["approvalRef"] = pending_id

            def hook(stage, _record):
                if stage == "after_swap":
                    raise SimulatedCrash("stop after swap")

            crashing = apply_mod.CacheApplyEngine(config, clock=lambda: clock[0], fault_hook=hook)
            with self.assertRaises(SimulatedCrash):
                crashing.apply(payload)
            swapped = cache.read_bytes()
            # Advance well past the approval TTL after the swap happened.
            clock[0] += config.runtime.approval_ttl_seconds + 3600
            recovered = apply_mod.CacheApplyEngine(config, clock=lambda: clock[0]).recover()
            self.assertEqual(recovered["state"], "completed")
            self.assertEqual(cache.read_bytes(), swapped)
            consumed = store.get(pending_id)
            self.assertEqual(consumed["status"], "consumed")
            self.assertEqual(consumed["consumedBy"], recovered["receipt"]["changeSetId"])

    def test_path_traversal_ids_and_keys_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config, _cfg_path, cache = _fresh_env(tmp)
            store = approval.LocalApprovalStore(config)
            for bad_id in ("../../escape", "apr_../../escape", "apr_nothex"):
                with self.assertRaises(EngineError) as ctx:
                    store.get(bad_id)
                self.assertEqual(ctx.exception.code, "E_APPROVAL_NOT_FOUND")
            journal_store = journal.JournalStore(config)
            with self.assertRaises(EngineError) as ctx:
                journal_store.load_completed("cs_/../../escape")
            self.assertEqual(ctx.exception.code, "E_JOURNAL_CORRUPT")
            with self.assertRaises(EngineError) as ctx:
                journal_store.write_completed("cs_/../../escape", "0" * 64, {"ok": True}, "2026-12-19T00:00:00Z")
            self.assertEqual(ctx.exception.code, "E_JOURNAL_CORRUPT")
            # Tampered completed journal record with traversal id is corrupt.
            journal_dir = Path(config.paths.journal)
            journal_dir.mkdir(parents=True, exist_ok=True)
            (journal_dir / "current.json").write_text(
                json.dumps(
                    {
                        "journalVersion": 1,
                        "state": "completed",
                        "changeSetId": "cs_/../../escape",
                        "payloadDigest": "0" * 64,
                        "receipt": {},
                    }
                ),
                encoding="utf-8",
            )
            with self.assertRaises(EngineError) as ctx:
                apply_mod.CacheApplyEngine(config).recover()
            self.assertEqual(ctx.exception.code, "E_JOURNAL_CORRUPT")
            with self.assertRaises(EngineError) as ctx:
                apply_mod.CacheApplyEngine(config).apply(_ordinary_insert(config))
            self.assertEqual(ctx.exception.code, "E_JOURNAL_CORRUPT")
            self.assertEqual(cache.read_bytes(), BASELINE_CACHE.read_bytes())
            self.assertFalse((Path(tmp).parent / "escape.json").exists())

    def test_batch_helpers_plan_and_fail_closed_reconciliation(self) -> None:
        from msfs_engine import batch

        with tempfile.TemporaryDirectory() as tmp:
            config, _cfg_path, cache = _fresh_env(tmp)
            payload = _ordinary_insert(config)
            plan = batch.plan_batch([payload])
            self.assertEqual(plan["items"], 1)
            self.assertEqual(plan["operations"], 1)
            recon = batch.reconcile_batch(config, plan=plan)
            self.assertFalse(recon["blocked"])
            self.assertEqual(recon["completedCount"], 0)
            self.assertIsNone(recon["currentJournalState"])

            engine = apply_mod.CacheApplyEngine(config)
            receipt = engine.apply(payload)
            recon = batch.reconcile_batch(config, plan=plan)
            self.assertFalse(recon["blocked"])
            self.assertEqual(recon["completedCount"], 1)
            self.assertEqual(recon["completedChangeSetIds"], [receipt["changeSetId"]])
            self.assertEqual(recon["currentJournalState"], "completed")

            # Incomplete journal blocks.
            def hook(stage, _record):
                if stage == "after_journal_applying":
                    raise SimulatedCrash("stop")

            payload2 = {
                "contract": "change-set",
                "draftVersion": 1,
                "sourceContracts": ["C"],
                "viewRef": _view_ref(config),
                "date": "2026-12-19",
                "editionTrail": [{"date": "2026-12-19", "summary": "Batch block edition."}],
                "operations": [
                    {
                        "type": "entry.update",
                        "entryId": CAT8_ENTRY_ID,
                        "changes": {
                            "tags": ["batch-block"],
                            "updated": {"date": "2026-12-19", "note": "batch block"},
                        },
                    }
                ],
                "decisions": [{"operation": "entry.update", "reason": "batch block."}],
                "authorityRef": [],
                "approvalRef": [],
            }
            plan2 = batch.plan_batch([payload, payload2])
            self.assertEqual(plan2["items"], 2)
            # Different base views are not the same-base conflict case; two
            # independent payloads on one base are flagged as conflicting.
            self.assertFalse(plan2["independentChangeSetsOnSameBaseConflict"])
            self.assertTrue(batch.plan_batch([payload, payload])["independentChangeSetsOnSameBaseConflict"])
            with self.assertRaises(SimulatedCrash):
                apply_mod.CacheApplyEngine(config, fault_hook=hook).apply(payload2)
            recon = batch.reconcile_batch(config, plan=plan2)
            self.assertTrue(recon["blocked"])
            self.assertEqual(recon["currentJournalState"], "applying")

            # Corrupt journal also blocks and reports structured code.
            (Path(config.paths.journal) / "current.json").write_bytes(b"{broken")
            recon = batch.reconcile_batch(config)
            self.assertTrue(recon["blocked"])
            self.assertEqual(recon["currentJournalState"], "corrupt")
            self.assertEqual(recon["currentErrorCode"], "E_JOURNAL_CORRUPT")

    def test_lock_timeout_is_structured_and_leaves_cache_untouched(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config, _cfg_path, cache = _fresh_env(tmp)
            payload = _ordinary_insert(config)
            lock_path = apply_mod.CacheApplyEngine(config).lock_path
            code = (
                "import sys,time\n"
                "from msfs_engine.journal import CacheFileLock\n"
                f"lock=CacheFileLock({str(lock_path)!r}, timeout_seconds=5)\n"
                "lock.acquire()\n"
                "print('LOCKED', flush=True)\n"
                "try:\n"
                "    time.sleep(5)\n"
                "finally:\n"
                "    lock.release()\n"
            )
            env = os.environ.copy()
            env["PYTHONPATH"] = str(REPO_ROOT)
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            holder = subprocess.Popen(
                [sys.executable, "-B", "-c", code],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=env,
            )
            try:
                line = holder.stdout.readline().strip()
                self.assertEqual(line, "LOCKED")
                fast_cfg = Path(tmp) / "fast.json"
                # Reuse config but short lock timeout via a new config file.
                raw = json.loads(_cfg_path.read_text(encoding="utf-8"))
                raw["runtime"] = {"lock_timeout_seconds": 0.2}
                fast_cfg.write_text(json.dumps(raw), encoding="utf-8")
                draft = Path(tmp) / "draft.json"
                draft.write_text(json.dumps(payload), encoding="utf-8")
                result = run_cli(
                    "apply", "--config", str(fast_cfg), "--file", str(draft)
                )
                self.assertEqual(result.returncode, 1)
                self.assertEqual(
                    json.loads(result.stderr)["error"]["code"], "E_CACHE_LOCK_TIMEOUT"
                )
                self.assertEqual(cache.read_bytes(), BASELINE_CACHE.read_bytes())
            finally:
                holder.terminate()
                try:
                    holder.communicate(timeout=10)
                except subprocess.TimeoutExpired:
                    holder.kill()
                    holder.communicate()


if __name__ == "__main__":
    unittest.main()
