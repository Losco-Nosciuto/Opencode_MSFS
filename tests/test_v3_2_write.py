"""V3-2 write path tests: proposals, administrative approval, atomic apply, backups."""

from __future__ import annotations

import copy
import concurrent.futures
import datetime as dt
import json
import os
import select
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from _support import BASELINE_CACHE, REPO_ROOT, load_json, run_python, write_json
from msfs_engine.errors import EngineError
from msfs_engine.ids import canonical_entry_id
from msfs_engine.v3 import store, write


def _new_entry(title: str, **overrides):
    entry = {
        "title": title,
        "kind": "entry",
        "claim": "Synthetic V3-2 test claim.",
        "status": "`inferred`",
        "statusValues": ["inferred"],
        "confidence": None,
        "sources": ["synthetic V3-2 test source"],
        "user": None,
        "added": "2026-12-21",
        "updated": None,
        "resolved": None,
        "supersedes": [],
        "related": [],
        "tags": ["v3-2-test"],
        "_notes": None,
    }
    entry.update(overrides)
    return entry


def _proposal(key: str, summary: str, operations, *, kind: str = "ordinary"):
    return {
        "proposalVersion": 1,
        "kind": kind,
        "idempotencyKey": key,
        "summary": summary,
        "operations": operations,
    }


def _phrase(proposal):
    return write.APPROVAL_PREFIX + proposal["batchDigest"][:12]


class V3WriteTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.db = self.root / "knowledge.sqlite"
        self.source = BASELINE_CACHE
        self.baseline = load_json(self.source)
        result = store.import_cache_json(self.source, self.db)
        self.assertTrue(result["ok"])
        self.backups = self.db.with_name(self.db.name + ".backups")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _submit(self, payload, **kwargs):
        return write.submit_proposal(self.db, payload, **kwargs)

    def _approve(self, payload, **kwargs):
        receipt = write.approve_proposal(self.db, payload["proposalId"], confirmation=_phrase(payload), **kwargs)
        return receipt

    def _entries(self, doc=None):
        doc = doc if doc is not None else store.export_db(self.db, kind="all")
        return {e["id"]: e for c in doc["categories"] for e in c["entries"]}

    def _backup_files(self):
        directory = self.db.with_name(self.db.name + ".backups")
        if not directory.is_dir():
            return []
        return sorted(directory.glob("*.sqlite"))

    # ------------------------------------------------------------------
    # Proposal submission / validation

    def test_submit_stages_pending_without_mutating_cache(self) -> None:
        before = store.export_db(self.db, kind="all")
        payload = _proposal("submit-1", "Insert synthetic entry.", [
            {"op": "entry.insert", "category": 1, "entry": _new_entry("V3-2 staged insert")}
        ])
        result = self._submit(payload)
        self.assertTrue(result["ok"])
        self.assertEqual(result["status"], "pending")
        self.assertFalse(result["reused"])
        self.assertEqual(store.export_db(self.db, kind="all"), before)
        self.assertFalse(self._backup_files())
        info = write.get_proposal(self.db, result["proposalId"])
        self.assertEqual(info["status"], "pending")
        self.assertEqual(info["operationCount"], 1)
        self.assertEqual(info["payload"]["summary"], "Insert synthetic entry.")
        pending = write.list_proposals(self.db, status="pending")
        self.assertEqual(pending["count"], 1)
        self.assertEqual(pending["proposals"][0]["proposalId"], result["proposalId"])

    def test_submit_idempotency_and_conflict(self) -> None:
        payload = _proposal("same-key", "Insert one entry.", [
            {"op": "entry.insert", "category": 1, "entry": _new_entry("V3-2 idempotent insert")}
        ])
        first = self._submit(payload)
        second = self._submit(payload)
        self.assertTrue(second["reused"])
        self.assertEqual(second["proposalId"], first["proposalId"])
        self.assertEqual(write.list_proposals(self.db)["count"], 1)

        different = copy.deepcopy(payload)
        different["summary"] = "Different payload with same key."
        with self.assertRaises(EngineError) as ctx:
            self._submit(different)
        self.assertEqual(ctx.exception.code, "E_IDEMPOTENCY_CONFLICT")
        self.assertEqual(write.list_proposals(self.db)["count"], 1)

    def test_submit_rejects_invalid_shapes_and_semantics_without_side_effects(self) -> None:
        before = store.export_db(self.db, kind="all")
        invalid_payloads = [
            {"proposalVersion": 99, "kind": "ordinary", "idempotencyKey": "bad-1", "summary": "x", "operations": []},
            _proposal("bad-2", "x", [{"op": "entry.update", "entryId": "x", "expectedRevision": 1, "changes": {"id": "y"}}]),
            _proposal("bad-3", "x", [{"op": "category.add", "title": "Wrong kind"}]),
            _proposal("bad-4", "x", [{"op": "entry.insert", "category": 1, "entry": {"title": "Missing fields"}}]),
            _proposal("bad-5", "x", [{"op": "entry.insert", "category": 1, "entry": _new_entry("Bad status", status="`bogus`", statusValues=["bogus"])}]),
            _proposal("bad-6", "x", [{"op": "entry.update", "entryId": self.baseline["categories"][0]["entries"][0]["id"], "expectedRevision": 99, "changes": {"claim": "stale"}}]),
        ]
        for payload in invalid_payloads:
            with self.assertRaises(EngineError) as ctx:
                self._submit(payload)
            self.assertIn(ctx.exception.code, {"E_PROPOSAL_INVALID", "E_ENTRY_CONFLICT"})
            self.assertFalse(ctx.exception.to_dict()["ok"])
        self.assertEqual(store.export_db(self.db, kind="all"), before)
        self.assertEqual(write.list_proposals(self.db)["count"], 0)

    # ------------------------------------------------------------------
    # Approval, idempotency, authorization boundary

    def test_approve_insert_applies_atomically_with_trail_receipt_and_backup(self) -> None:
        baseline = self.baseline
        title = "V3-2 approved insert"
        entry_id = canonical_entry_id(title)
        payload = self._submit(_proposal("approve-insert", "Approved insert summary.", [
            {"op": "entry.insert", "category": "Scenery Objects", "entry": _new_entry(title)}
        ]))
        # Wrong phrase is fail-closed and creates no backup.
        with self.assertRaises(EngineError) as ctx:
            write.approve_proposal(self.db, payload["proposalId"], confirmation="APPROVE wrong")
        self.assertEqual(ctx.exception.code, "E_APPROVAL_PHRASE")
        self.assertEqual(store.export_db(self.db, kind="all"), baseline)
        self.assertFalse(self._backup_files())
        self.assertEqual(write.get_proposal(self.db, payload["proposalId"])["status"], "pending")

        receipt = self._approve(payload, backup_dir=self.backups)
        self.assertFalse(receipt["replayed"])
        self.assertEqual(receipt["proposalId"], payload["proposalId"])
        self.assertEqual(receipt["decisionChannel"], "cli-tty")
        self.assertEqual(receipt["operations"][0]["entryId"], entry_id)
        self.assertEqual(receipt["editionNumber"], 48)
        self.assertTrue(Path(receipt["backup"]).is_file())

        doc = store.export_db(self.db, kind="all")
        entries = self._entries(doc)
        self.assertIn(entry_id, entries)
        self.assertEqual(entries[entry_id]["title"], title)
        self.assertEqual(doc["editionTrail"]["rows"][0]["summary"], "Approved insert summary.")
        self.assertEqual(len(doc["editionTrail"]["rows"]), 48)
        self.assertTrue(store.validate_database(self.db)["ok"])
        self.assertEqual(store.search_db(self.db, query="V3-2 approved insert")["total"], 1)
        self.assertTrue(write.get_receipt(self.db, proposal_id=payload["proposalId"])["ok"])
        self.assertEqual(write.get_receipt(self.db, receipt_id=receipt["receiptId"])["receiptId"], receipt["receiptId"])
        self.assertEqual(write.get_proposal(self.db, payload["proposalId"])["status"], "consumed")

        backup_export = store.export_db(receipt["backup"], kind="all")
        self.assertEqual(backup_export, baseline)

    def test_approve_update_preserves_identity_and_increments_revision(self) -> None:
        original = self.baseline["categories"][0]["entries"][0]
        entry_id = original["id"]
        payload = self._submit(_proposal("approve-update", "Update one claim.", [
            {
                "op": "entry.update",
                "entryId": entry_id,
                "expectedRevision": 1,
                "changes": {"claim": "Updated synthetic claim text.", "tags": ["updated-tag"]},
            }
        ]))
        receipt = self._approve(payload, backup_dir=self.backups)
        entry = self._entries()[entry_id]
        self.assertEqual(entry["claim"], "Updated synthetic claim text.")
        self.assertEqual(entry["tags"], ["updated-tag"])
        self.assertEqual(entry["id"], entry_id)
        self.assertEqual(entry["title"], original["title"])
        self.assertEqual(entry["added"], original["added"])
        self.assertEqual(entry["sources"], original["sources"])
        self.assertTrue(store.validate_database(self.db)["ok"])
        self.assertEqual(store.get_db_entry(self.db, entry_id)["revision"], 2)
        self.assertEqual(store.export_db(receipt["backup"], kind="all"), self.baseline)

    def test_repeated_and_concurrent_approval_are_uniform_idempotent_replay(self) -> None:
        payload = self._submit(_proposal("replay-once", "Replay test.", [
            {"op": "entry.insert", "category": 1, "entry": _new_entry("V3-2 replay entry")}
        ]))
        # Submit enough separate proposals to exercise repeated sequential and concurrent calls.
        first = self._approve(payload, backup_dir=self.backups)
        after_first = store.export_db(self.db, kind="all")
        backups_after_first = self._backup_files()
        self.assertEqual(len(backups_after_first), 1)

        for _ in range(3):
            replay = self._approve(payload, backup_dir=self.backups)
            self.assertTrue(replay["replayed"])
            self.assertEqual(replay["receiptId"], first["receiptId"])
            self.assertEqual(replay["editionNumber"], first["editionNumber"])
            self.assertEqual(store.export_db(self.db, kind="all"), after_first)
            self.assertEqual(self._backup_files(), backups_after_first)

        payload2 = self._submit(_proposal("replay-concurrent", "Concurrent replay test.", [
            {"op": "entry.insert", "category": 1, "entry": _new_entry("V3-2 concurrent replay entry")}
        ]))
        phrase = _phrase(payload2)

        def call():
            return write.approve_proposal(self.db, payload2["proposalId"], confirmation=phrase, backup_dir=self.backups)

        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _: call(), range(4)))
        receipt_ids = {r["receiptId"] for r in results}
        self.assertEqual(len(receipt_ids), 1)
        self.assertEqual(sum(1 for r in results if not r["replayed"]), 1)
        self.assertEqual(sum(1 for r in results if r["replayed"]), 3)
        doc = store.export_db(self.db, kind="all")
        self.assertEqual(sum(1 for row in doc["editionTrail"]["rows"] if row["summary"] == "Concurrent replay test."), 1)
        self.assertEqual(len(self._backup_files()), 2)
        self.assertTrue(store.validate_database(self.db)["ok"])

    def test_approval_cli_rejects_non_tty_and_piped_confirmation(self) -> None:
        payload = self._submit(_proposal("tty-test", "TTY boundary test.", [
            {"op": "entry.insert", "category": 1, "entry": _new_entry("V3-2 tty entry")}
        ]))
        phrase = _phrase(payload)
        res = run_python(
            ["-m", "msfs_engine.v3", "knowledge", "approve", "--db", str(self.db), "--id", payload["proposalId"]],
            input_text=phrase + "\n",
        )
        self.assertNotEqual(res.returncode, 0)
        err = json.loads(res.stderr)
        self.assertEqual(err["error"]["code"], "E_APPROVAL_TTY_REQUIRED")
        self.assertEqual(store.export_db(self.db, kind="all"), self.baseline)
        self.assertFalse(self._backup_files())

        res = run_python(
            ["-m", "msfs_engine.v3", "knowledge", "deny", "--db", str(self.db), "--id", payload["proposalId"]],
            input_text="DENY\n",
        )
        self.assertNotEqual(res.returncode, 0)
        self.assertEqual(json.loads(res.stderr)["error"]["code"], "E_APPROVAL_TTY_REQUIRED")

    def test_approval_cli_positive_with_pty_confirmation(self) -> None:
        try:
            import pty
        except ImportError:
            self.skipTest("pty unavailable")
        payload = self._submit(_proposal("pty-ok", "PTY approved insert.", [
            {"op": "entry.insert", "category": 1, "entry": _new_entry("V3-2 pty entry")}
        ]))
        phrase = _phrase(payload)
        env = os.environ.copy()
        env.pop("MSFS_ENGINE_CONFIG", None)
        env["PYTHONPATH"] = str(REPO_ROOT)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        master, slave = pty.openpty()
        proc = subprocess.Popen(
            [sys.executable, "-B", "-m", "msfs_engine.v3", "knowledge", "approve", "--db", str(self.db), "--id", payload["proposalId"]],
            stdin=slave, stdout=slave, stderr=slave, close_fds=True, env=env, cwd=str(REPO_ROOT),
        )
        os.close(slave)
        output = b""
        sent = False
        deadline = time.time() + 15
        try:
            while time.time() < deadline:
                ready, _, _ = select.select([master], [], [], 0.1)
                if ready:
                    try:
                        chunk = os.read(master, 4096)
                    except OSError:
                        break
                    if not chunk:
                        break
                    output += chunk
                    if not sent and b"to approve:" in output:
                        os.write(master, (phrase + "\n").encode())
                        sent = True
                if proc.poll() is not None:
                    break
            rc = proc.wait(timeout=5)
        finally:
            os.close(master)
        text = output.decode("utf-8", errors="replace")
        self.assertEqual(rc, 0, text)
        self.assertIn('"ok":true', text.replace(" ", ""))
        self.assertIn('"replayed":false', text.replace(" ", ""))
        self.assertEqual(write.get_proposal(self.db, payload["proposalId"])["status"], "consumed")
        self.assertTrue(store.validate_database(self.db)["ok"])

    def test_deny_expiry_tamper_and_revoked_approval_fail_closed(self) -> None:
        payload = self._submit(_proposal("deny-me", "Denied proposal.", [
            {"op": "entry.insert", "category": 1, "entry": _new_entry("V3-2 denied entry")}
        ]))
        denied = write.deny_proposal(self.db, payload["proposalId"], note="not needed")
        self.assertEqual(denied["status"], "revoked")
        self.assertFalse(denied["replayed"])
        replay_deny = write.deny_proposal(self.db, payload["proposalId"])
        self.assertTrue(replay_deny["replayed"])
        with self.assertRaises(EngineError) as ctx:
            self._approve(payload)
        self.assertEqual(ctx.exception.code, "E_PROPOSAL_NOT_PENDING")
        self.assertEqual(store.export_db(self.db, kind="all"), self.baseline)
        self.assertFalse(self._backup_files())

        now = dt.datetime(2026, 12, 21, 10, 0, tzinfo=dt.timezone.utc)
        exp = self._submit(
            _proposal("expire-me", "Expiring proposal.", [
                {"op": "entry.insert", "category": 1, "entry": _new_entry("V3-2 expired entry")}
            ]),
            now=now,
            ttl_seconds=60,
        )
        with self.assertRaises(EngineError) as ctx:
            write.approve_proposal(
                self.db,
                exp["proposalId"],
                confirmation=_phrase(exp),
                now=now + dt.timedelta(seconds=120),
            )
        self.assertEqual(ctx.exception.code, "E_PROPOSAL_EXPIRED")
        self.assertEqual(store.export_db(self.db, kind="all"), self.baseline)
        self.assertFalse(self._backup_files())
        self.assertEqual(write.get_proposal(self.db, exp["proposalId"], now=now + dt.timedelta(seconds=120))["status"], "expired")

        tampered = self._submit(_proposal("tamper-me", "Tamper proposal.", [
            {"op": "entry.insert", "category": 1, "entry": _new_entry("V3-2 tampered entry")}
        ]))
        conn = store.connect(self.db)
        try:
            row = conn.execute("SELECT payload_json FROM write_grants WHERE grant_id=?", (tampered["proposalId"],)).fetchone()
            changed = json.loads(row["payload_json"])
            changed["summary"] = "Tampered summary"
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("UPDATE write_grants SET payload_json=? WHERE grant_id=?", (json.dumps(changed), tampered["proposalId"]))
            conn.execute("COMMIT")
        finally:
            conn.close()
        with self.assertRaises(EngineError) as ctx:
            self._approve(tampered)
        self.assertEqual(ctx.exception.code, "E_PROPOSAL_TAMPERED")
        self.assertEqual(store.export_db(self.db, kind="all"), self.baseline)

    # ------------------------------------------------------------------
    # Entry-level conflicts and batch atomicity

    def test_entry_level_conflicts_do_not_invalidate_independent_entries(self) -> None:
        doc = store.export_db(self.db, kind="all")
        entry_ids = [entry["id"] for category in doc["categories"] for entry in category["entries"]]
        e1, e2 = entry_ids[0], entry_ids[1]
        p1 = self._submit(_proposal("entry-a", "Update entry A.", [
            {"op": "entry.update", "entryId": e1, "expectedRevision": 1, "changes": {"claim": "A updated"}}
        ]))
        p2 = self._submit(_proposal("entry-b", "Update entry B.", [
            {"op": "entry.update", "entryId": e2, "expectedRevision": 1, "changes": {"claim": "B updated"}}
        ]))
        self._approve(p1, backup_dir=self.backups)
        p2r = self._approve(p2, backup_dir=self.backups)
        self.assertFalse(p2r["replayed"])
        entries = self._entries()
        self.assertEqual(entries[e1]["claim"], "A updated")
        self.assertEqual(entries[e2]["claim"], "B updated")
        self.assertEqual(store.get_db_entry(self.db, e1)["revision"], 2)
        self.assertEqual(store.get_db_entry(self.db, e2)["revision"], 2)

        # Two proposals against the same entry from the same base revision:
        # the first commits, the second conflicts without backup/mutation.
        before = store.export_db(self.db, kind="all")
        backups_before = len(self._backup_files())
        q1 = self._submit(_proposal("same-entry-1", "Same entry first.", [
            {"op": "entry.update", "entryId": e1, "expectedRevision": 2, "changes": {"claim": "first winner"}}
        ]))
        q2 = self._submit(_proposal("same-entry-2", "Same entry second.", [
            {"op": "entry.update", "entryId": e1, "expectedRevision": 2, "changes": {"claim": "second loser"}}
        ]))
        self._approve(q1, backup_dir=self.backups)
        with self.assertRaises(EngineError) as ctx:
            self._approve(q2, backup_dir=self.backups)
        self.assertEqual(ctx.exception.code, "E_ENTRY_CONFLICT")
        self.assertEqual(store.get_db_entry(self.db, e1)["revision"], 3)
        self.assertEqual(self._entries()[e1]["claim"], "first winner")
        self.assertEqual(len(self._backup_files()), backups_before + 1)
        self.assertTrue(store.validate_database(self.db)["ok"])

    def test_batch_is_atomic_on_one_entry_conflict(self) -> None:
        doc = store.export_db(self.db, kind="all")
        entry_ids = [entry["id"] for category in doc["categories"] for entry in category["entries"]]
        e1, e2 = entry_ids[0], entry_ids[1]
        winner = self._submit(_proposal("atomic-winner", "Update A first.", [
            {"op": "entry.update", "entryId": e1, "expectedRevision": 1, "changes": {"claim": "A first"}}
        ]))
        batch = self._submit(_proposal("atomic-batch", "Update A and B together.", [
            {"op": "entry.update", "entryId": e1, "expectedRevision": 1, "changes": {"claim": "A batch"}},
            {"op": "entry.update", "entryId": e2, "expectedRevision": 1, "changes": {"claim": "B batch"}},
        ]))
        self._approve(winner, backup_dir=self.backups)
        before = store.export_db(self.db, kind="all")
        backups_before = len(self._backup_files())
        with self.assertRaises(EngineError) as ctx:
            self._approve(batch, backup_dir=self.backups)
        self.assertEqual(ctx.exception.code, "E_ENTRY_CONFLICT")
        self.assertEqual(store.export_db(self.db, kind="all"), before)
        self.assertEqual(len(self._backup_files()), backups_before)
        self.assertEqual(self._entries()[e2]["claim"], self._entries()[e2]["claim"])
        self.assertEqual(store.get_db_entry(self.db, e2)["revision"], 1)

    def test_concurrent_different_proposals_serialize_with_exact_backups(self) -> None:
        p1 = self._submit(_proposal("conc-a", "Concurrent insert A.", [
            {"op": "entry.insert", "category": 1, "entry": _new_entry("V3-2 concurrent A")}
        ]))
        p2 = self._submit(_proposal("conc-b", "Concurrent insert B.", [
            {"op": "entry.insert", "category": 1, "entry": _new_entry("V3-2 concurrent B")}
        ]))
        f1, f2 = _phrase(p1), _phrase(p2)

        def run(pid: str, phrase: str):
            return write.approve_proposal(self.db, pid, confirmation=phrase, backup_dir=self.backups)

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            futs = [pool.submit(run, p1["proposalId"], f1), pool.submit(run, p2["proposalId"], f2)]
            results = [f.result(timeout=20) for f in futs]
        self.assertEqual(len({r["receiptId"] for r in results}), 2)
        doc = store.export_db(self.db, kind="all")
        entries = self._entries(doc)
        self.assertIn(canonical_entry_id("V3-2 concurrent A"), entries)
        self.assertIn(canonical_entry_id("V3-2 concurrent B"), entries)
        self.assertEqual(len(self._backup_files()), 2)
        backup_exports = [store.export_db(p, kind="all") for p in self._backup_files()]
        # One backup is the initial state; the other is the state after the
        # first serialized commit and therefore contains exactly one new entry.
        self.assertIn(self.baseline, backup_exports)
        counts = sorted(len(self._entries(b)) for b in backup_exports)
        self.assertEqual(counts, [65, 66])
        self.assertTrue(store.validate_database(self.db)["ok"])

    def test_backup_is_exact_predecessor_under_serialized_writes(self) -> None:
        base_entry_id = self.baseline["categories"][0]["entries"][0]["id"]
        p1 = self._submit(_proposal("backup-a", "First backup test.", [
            {"op": "entry.insert", "category": 1, "entry": _new_entry("V3-2 backup first")}
        ]))
        p2 = self._submit(_proposal("backup-b", "Second backup test.", [
            {"op": "entry.insert", "category": 1, "entry": _new_entry("V3-2 backup second")}
        ]))
        r1 = self._approve(p1, backup_dir=self.backups)
        r2 = self._approve(p2, backup_dir=self.backups)
        b1 = store.export_db(r1["backup"], kind="all")
        b2 = store.export_db(r2["backup"], kind="all")
        self.assertEqual(b1, self.baseline)
        ids_b2 = set(self._entries(b2))
        self.assertIn(canonical_entry_id("V3-2 backup first"), ids_b2)
        self.assertNotIn(canonical_entry_id("V3-2 backup second"), ids_b2)
        # Unrelated entry update remains independent after inserts.
        before_r3 = store.export_db(self.db, kind="all")
        p3 = self._submit(_proposal("backup-c", "Update base entry.", [
            {"op": "entry.update", "entryId": base_entry_id, "expectedRevision": 1, "changes": {"claim": "still independent"}}
        ]))
        r3 = self._approve(p3, backup_dir=self.backups)
        self.assertEqual(store.export_db(r3["backup"], kind="all"), before_r3)

    def test_backup_failure_aborts_without_mutation(self) -> None:
        payload = self._submit(_proposal("backup-fail", "Backup failure test.", [
            {"op": "entry.insert", "category": 1, "entry": _new_entry("V3-2 backup failure entry")}
        ]))
        blocker = self.root / "not-a-directory"
        blocker.write_text("x", encoding="utf-8")
        with self.assertRaises(EngineError) as ctx:
            self._approve(payload, backup_dir=blocker)
        self.assertIn(ctx.exception.code, {"E_KNOWLEDGE_BACKUP", "E_APPROVAL"})
        self.assertEqual(store.export_db(self.db, kind="all"), self.baseline)
        self.assertEqual(write.get_proposal(self.db, payload["proposalId"])["status"], "pending")
        # The same pending proposal can still be approved once the path is usable.
        receipt = self._approve(payload, backup_dir=self.backups)
        self.assertFalse(receipt["replayed"])
        self.assertTrue(store.validate_database(self.db)["ok"])

    # ------------------------------------------------------------------
    # Structural CLI operations

    def test_structural_category_and_entry_operations(self) -> None:
        # category.add
        p_add = self._submit(_proposal("cat-add", "Add category.", [
            {"op": "category.add", "title": "V3-2 Test Category", "reserved": "Reserved for tests."}
        ], kind="structural"))
        r_add = self._approve(p_add, backup_dir=self.backups)
        doc = store.export_db(self.db, kind="all")
        self.assertEqual(len(doc["categories"]), 19)
        added = doc["categories"][-1]
        self.assertEqual(added["number"], 19)
        self.assertEqual(added["title"], "V3-2 Test Category")
        self.assertEqual(added["reserved"], "Reserved for tests.")
        self.assertEqual(doc["editionTrail"]["number"], 20)
        self.assertTrue(store.validate_database(self.db)["ok"])

        # category.rename
        p_rename = self._submit(_proposal("cat-rename", "Rename category.", [
            {"op": "category.rename", "category": 1, "title": "Scenery Objects Renamed"}
        ], kind="structural"))
        self._approve(p_rename, backup_dir=self.backups)
        doc = store.export_db(self.db, kind="all")
        self.assertEqual(doc["categories"][0]["title"], "Scenery Objects Renamed")
        self.assertTrue(store.validate_database(self.db)["ok"])

        # entry.retitle updates derived cross-reference titles and keeps UUID.
        target = None
        for cat in doc["categories"]:
            for xref in cat.get("crossReferences", []):
                target = xref["entryId"]
                break
            if target:
                break
        self.assertIsNotNone(target)
        old_title = self._entries(doc)[target]["title"]
        p_retitle = self._submit(_proposal("retitle", "Retitle entry.", [
            {"op": "entry.retitle", "entryId": target, "expectedRevision": 1, "newTitle": old_title + " (v3-2 retitled)"}
        ], kind="structural"))
        self._approve(p_retitle, backup_dir=self.backups)
        doc = store.export_db(self.db, kind="all")
        new_title = old_title + " (v3-2 retitled)"
        self.assertEqual(self._entries(doc)[target]["title"], new_title)
        self.assertEqual(store.get_db_entry(self.db, target)["revision"], 2)
        self.assertTrue(any(x.get("title") == new_title for c in doc["categories"] for x in c.get("crossReferences", [])))
        self.assertTrue(store.validate_database(self.db)["ok"])

        # entry.merge inserts the consolidated entry and keeps old entries.
        source_id = target
        supersedes = [source_id]
        merged_title = "V3-2 merged synthetic entry"
        merged_entry = _new_entry(merged_title, supersedes=supersedes)
        p_merge = self._submit(_proposal("merge", "Merge synthetic entry.", [
            {"op": "entry.merge", "category": 1, "newEntry": merged_entry, "supersedes": supersedes}
        ], kind="structural"))
        self._approve(p_merge, backup_dir=self.backups)
        doc = store.export_db(self.db, kind="all")
        merged_id = canonical_entry_id(merged_title)
        entries = self._entries(doc)
        self.assertIn(merged_id, entries)
        self.assertIn(source_id, entries)
        self.assertEqual(entries[merged_id]["supersedes"], supersedes)
        self.assertTrue(store.validate_database(self.db)["ok"])

        # category.reorder reorders and renumbers categories.
        before_titles = [c["title"] for c in doc["categories"]]
        order = list(reversed([c["number"] for c in doc["categories"]]))
        p_reorder = self._submit(_proposal("reorder", "Reverse category order.", [
            {"op": "category.reorder", "order": order}
        ], kind="structural"))
        self._approve(p_reorder, backup_dir=self.backups)
        doc2 = store.export_db(self.db, kind="all")
        titles = [c["title"] for c in doc2["categories"]]
        self.assertEqual(titles, list(reversed(before_titles)))
        self.assertEqual([c["number"] for c in doc2["categories"]], list(range(1, 20)))
        self.assertEqual(len(self._entries(doc2)), 66)
        self.assertTrue(store.validate_database(self.db)["ok"])
        self.assertTrue(store.search_db(self.db, query="V3-2 merged synthetic entry")["total"] >= 1)

    # ------------------------------------------------------------------
    # CLI surface

    def test_cli_submit_review_proposals_receipt_and_backup_restore_guard(self) -> None:
        proposal = _proposal("cli-flow", "CLI flow summary.", [
            {"op": "entry.insert", "category": 1, "entry": _new_entry("V3-2 cli entry")}
        ])
        proposal_file = self.root / "proposal.json"
        write_json(proposal_file, proposal)
        res = run_python(
            ["-m", "msfs_engine.v3", "knowledge", "submit", "--db", str(self.db), "--file", str(proposal_file)]
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        submitted = json.loads(res.stdout)
        self.assertEqual(submitted["status"], "pending")
        pid = submitted["proposalId"]

        res = run_python(["-m", "msfs_engine.v3", "knowledge", "proposals", "--db", str(self.db), "--status", "pending"])
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(json.loads(res.stdout)["count"], 1)

        res = run_python(["-m", "msfs_engine.v3", "knowledge", "review", "--db", str(self.db), "--id", pid])
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(json.loads(res.stdout)["batchDigest"], submitted["batchDigest"])

        # Backup command is read/backup only and works non-interactively.
        out_backup = self.root / "cli-backup.sqlite"
        res = run_python(
            ["-m", "msfs_engine.v3", "knowledge", "backup", "--db", str(self.db), "--output", str(out_backup)]
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertTrue(out_backup.is_file())
        self.assertTrue(store.validate_database(out_backup)["ok"])

        # Restore requires interactive confirmation and rejects non-TTY input.
        res = run_python(
            ["-m", "msfs_engine.v3", "knowledge", "restore", "--db", str(self.db), "--backup", str(out_backup)],
            input_text="RESTORE " + out_backup.name + "\n",
        )
        self.assertNotEqual(res.returncode, 0)
        self.assertEqual(json.loads(res.stderr)["error"]["code"], "E_APPROVAL_TTY_REQUIRED")

        # Receipt is unavailable before approval and no entry changed.
        res = run_python(["-m", "msfs_engine.v3", "knowledge", "receipt", "--db", str(self.db), "--proposal", pid])
        self.assertNotEqual(res.returncode, 0)
        self.assertEqual(json.loads(res.stderr)["error"]["code"], "E_RECEIPT_NOT_FOUND")
        self.assertEqual(store.export_db(self.db, kind="all"), self.baseline)


if __name__ == "__main__":
    unittest.main()
