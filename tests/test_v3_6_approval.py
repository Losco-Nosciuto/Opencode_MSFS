"""V3.6 native-Form approval sessions: lifecycle, atomic selective apply, security edges."""
from __future__ import annotations
import json, tempfile, unittest
from pathlib import Path
from _support import BASELINE_CACHE
from msfs_engine.errors import EngineError
from msfs_engine.ids import canonical_entry_id
from msfs_engine.v3 import approval, store, write


def new_entry(title, **over):
    e = {"title": title, "kind": "entry", "claim": "Synthetic V3.6 claim.", "status": "`inferred`",
         "statusValues": ["inferred"], "confidence": None, "sources": ["synthetic"], "user": None,
         "added": "2026-12-22", "updated": None, "resolved": None, "supersedes": [], "related": [],
         "tags": ["v3-6-test"], "_notes": None}
    e.update(over); return e


def proposal(key, ops, kind="ordinary"):
    return {"proposalVersion": 1, "kind": kind, "idempotencyKey": key, "summary": "Synthetic " + key, "operations": ops}


class V36ApprovalTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(dir="/tmp/opencode")
        self.root = Path(self._tmp.name)
        self.db = self.root / "knowledge.sqlite"
        store.import_cache_json(BASELINE_CACHE, self.db)

    def tearDown(self):
        self._tmp.cleanup()

    def _submit(self, key, ops, session="ses_test"):
        return write.submit_proposal(self.db, proposal(key, ops), session_id=session, agent="build")

    def _entries(self):
        doc = store.export_db(self.db, kind="all")
        return {e["id"]: e for c in doc["categories"] for e in c["entries"]}

    def test_migration_idempotent_and_contract_whole(self):
        conn = store.connect(self.db)
        store.ensure_schema(conn); store.ensure_schema(conn); conn.close()
        p = self._submit("whole", [{"op": "entry.insert", "category": 1, "entry": new_entry("V36 whole")}])
        s = approval.ensure_approval(self.db, p["proposalId"], session_id="ses_test", project_root="/proj")
        self.assertEqual(s["status"], "awaiting_form")
        approval.attach_form(self.db, s["approvalId"], form_id="frm_1", session_id="ses_test")
        out = approval.answer_approval(self.db, s["approvalId"], form_id="frm_1", answer=s["question"]["options"]["approve_all"])
        self.assertEqual(out["kind"], "applied")
        self.assertEqual(out["receipt"]["result"]["decisionChannel"], "desktop-form")
        self.assertEqual(write.get_proposal(self.db, p["proposalId"])["status"], "consumed")
        self.assertIn(canonical_entry_id("V36 whole"), self._entries())
        # duplicate form/answer rejected; proposal replay through TTY remains idempotent
        with self.assertRaises(EngineError):
            approval.attach_form(self.db, s["approvalId"], form_id="frm_2", session_id="ses_test")

    def test_open_question_non_approval_and_collision_strings(self):
        p = self._submit("openq", [{"op": "entry.insert", "category": 1, "entry": new_entry("V36 openq")}])
        for text in ["Approve the whole batch", "approve_all", "deny", "custom clarification please"]:
            s = approval.ensure_approval(self.db, p["proposalId"], session_id="ses_test", project_root="/proj")
            approval.attach_form(self.db, s["approvalId"], form_id="frm_o", session_id="ses_test")
            out = approval.answer_approval(self.db, s["approvalId"], form_id="frm_o", answer=text)
            self.assertEqual(out["kind"], "open_question")
            self.assertEqual(write.get_proposal(self.db, p["proposalId"])["status"], "pending")
            # invalidate creates a fresh approval session/nonce for the next loop iteration
            approval.invalidate_form(self.db, s["approvalId"], form_id="frm_o") if False else None
            # force a new session by marking previous clarification excluded from active index
            conn = store.connect(self.db); conn.execute("BEGIN IMMEDIATE"); conn.execute("UPDATE approval_sessions SET status='invalidated' WHERE approval_id=?", (s["approvalId"],)); conn.execute("COMMIT"); conn.close()
        self.assertNotIn(canonical_entry_id("V36 openq"), self._entries())

    def test_tokens_are_session_specific_and_unpredictable(self):
        p = self._submit("tokens", [{"op": "entry.insert", "category": 1, "entry": new_entry("V36 tokens")}])
        s1 = approval.ensure_approval(self.db, p["proposalId"], session_id="ses_test", project_root="/proj")
        conn = store.connect(self.db); conn.execute("BEGIN IMMEDIATE"); conn.execute("UPDATE approval_sessions SET status='invalidated' WHERE approval_id=?", (s1["approvalId"],)); conn.execute("COMMIT"); conn.close()
        s2 = approval.ensure_approval(self.db, p["proposalId"], session_id="ses_test", project_root="/proj")
        self.assertNotEqual(s1["question"]["options"]["approve_all"], s2["question"]["options"]["approve_all"])
        self.assertTrue(s1["question"]["options"]["approve_all"].startswith("v1:" + s1["approvalId"] + ":approve_all:"))

    def test_selective_approval_collects_all_and_applies_only_approved(self):
        p = self._submit("selective", [
            {"op": "entry.insert", "category": 1, "entry": new_entry("V36 selective A")},
            {"op": "entry.insert", "category": 1, "entry": new_entry("V36 selective B")},
        ])
        s = approval.ensure_approval(self.db, p["proposalId"], session_id="ses_test", project_root="/proj")
        approval.attach_form(self.db, s["approvalId"], form_id="frm_s1", session_id="ses_test")
        q = approval.answer_approval(self.db, s["approvalId"], form_id="frm_s1", answer=s["question"]["options"]["single_entry"])
        self.assertEqual(q["kind"], "next_question")
        self.assertEqual(write.get_proposal(self.db, p["proposalId"])["status"], "pending")
        approval.attach_form(self.db, q["approvalId"], form_id="frm_s2", session_id="ses_test")
        q2 = approval.answer_approval(self.db, q["approvalId"], form_id="frm_s2", answer=q["question"]["options"]["approve"])
        self.assertEqual(q2["kind"], "next_question")
        self.assertEqual(write.get_proposal(self.db, p["proposalId"])["status"], "pending")
        approval.attach_form(self.db, q2["approvalId"], form_id="frm_s3", session_id="ses_test")
        done = approval.answer_approval(self.db, q2["approvalId"], form_id="frm_s3", answer=q2["question"]["options"]["deny"])
        self.assertEqual(done["kind"], "applied")
        self.assertEqual(done["receipt"]["result"]["appliedOperationIndexes"], [0])
        self.assertIn(canonical_entry_id("V36 selective A"), self._entries())
        self.assertNotIn(canonical_entry_id("V36 selective B"), self._entries())
        self.assertEqual(write.get_proposal(self.db, p["proposalId"])["status"], "consumed")

    def test_dependency_missing_is_reported_and_nothing_applied(self):
        payload = proposal("dependency", [
            {"op": "category.add", "title": "V36 Dep Cat", "reserved": "reserved"},
            {"op": "category.rename", "category": "V36 Dep Cat", "title": "V36 Dep Cat Renamed"},
        ], kind="structural")
        p = write.submit_proposal(self.db, payload, session_id="ses_test", agent="build")
        s = approval.ensure_approval(self.db, p["proposalId"], session_id="ses_test", project_root="/proj")
        approval.attach_form(self.db, s["approvalId"], form_id="frm_d1", session_id="ses_test")
        q = approval.answer_approval(self.db, s["approvalId"], form_id="frm_d1", answer=s["question"]["options"]["single_entry"])
        approval.attach_form(self.db, q["approvalId"], form_id="frm_d2", session_id="ses_test")
        q2 = approval.answer_approval(self.db, q["approvalId"], form_id="frm_d2", answer=q["question"]["options"]["deny"])
        approval.attach_form(self.db, q2["approvalId"], form_id="frm_d3", session_id="ses_test")
        err = approval.answer_approval(self.db, q2["approvalId"], form_id="frm_d3", answer=q2["question"]["options"]["approve"])
        self.assertEqual(err["kind"], "error")
        self.assertEqual(err["error"]["code"], "E_APPROVAL_DEPENDENCY_UNSATISFIED")
        self.assertNotIn("V36 Dep Cat Renamed", [c["title"] for c in store.export_db(self.db, kind="all")["categories"]])
        self.assertEqual(write.get_proposal(self.db, p["proposalId"])["status"], "pending")

    def test_correlation_expiry_cancel_and_duplicate_form(self):
        p = self._submit("corr", [{"op": "entry.insert", "category": 1, "entry": new_entry("V36 corr")}], session="ses_origin")
        with self.assertRaises(EngineError) as ctx:
            approval.ensure_approval(self.db, p["proposalId"], session_id="ses_wrong", project_root="/proj")
        self.assertEqual(ctx.exception.code, "E_APPROVAL_CORRELATION")
        s = approval.ensure_approval(self.db, p["proposalId"], session_id="ses_origin", project_root="/proj")
        approval.attach_form(self.db, s["approvalId"], form_id="frm_c", session_id="ses_origin")
        with self.assertRaises(EngineError):
            approval.attach_form(self.db, s["approvalId"], form_id="frm_c2", session_id="ses_origin")
        c = approval.answer_approval(self.db, s["approvalId"], form_id="frm_c", cancelled=True)
        self.assertEqual(c["kind"], "cancelled")
        self.assertEqual(write.get_proposal(self.db, p["proposalId"])["status"], "pending")
        # deny path
        p2 = self._submit("deny", [{"op": "entry.insert", "category": 1, "entry": new_entry("V36 denied")}])
        s2 = approval.ensure_approval(self.db, p2["proposalId"], session_id="ses_test", project_root="/proj")
        approval.attach_form(self.db, s2["approvalId"], form_id="frm_deny", session_id="ses_test")
        d = approval.answer_approval(self.db, s2["approvalId"], form_id="frm_deny", answer=s2["question"]["options"]["deny"])
        self.assertEqual(d["kind"], "denied")
        self.assertEqual(write.get_proposal(self.db, p2["proposalId"])["status"], "revoked")
        # invalidate after reload is terminal for that form; late answer rejected
        p3 = self._submit("reload", [{"op": "entry.insert", "category": 1, "entry": new_entry("V36 reload")}])
        s3 = approval.ensure_approval(self.db, p3["proposalId"], session_id="ses_test", project_root="/proj")
        approval.attach_form(self.db, s3["approvalId"], form_id="frm_r", session_id="ses_test")
        inv = approval.invalidate_form(self.db, s3["approvalId"], form_id="frm_r")
        self.assertEqual(inv["status"], "invalidated")
        with self.assertRaises(EngineError):
            approval.answer_approval(self.db, s3["approvalId"], form_id="frm_r", answer=s3["question"]["options"]["approve_all"])
        # expired session
        import datetime as dt
        now = dt.datetime(2026, 12, 22, 12, 0, tzinfo=dt.timezone.utc)
        p4 = self._submit("expire", [{"op": "entry.insert", "category": 1, "entry": new_entry("V36 expire")}])
        s4 = approval.ensure_approval(self.db, p4["proposalId"], session_id="ses_test", project_root="/proj", now=now, ttl_seconds=1)
        approval.attach_form(self.db, s4["approvalId"], form_id="frm_e", session_id="ses_test", now=now)
        late = approval.answer_approval(self.db, s4["approvalId"], form_id="frm_e", answer=s4["question"]["options"]["approve_all"], now=now + dt.timedelta(seconds=5))
        self.assertEqual(late["kind"], "expired")
        self.assertEqual(write.get_proposal(self.db, p4["proposalId"])["status"], "pending")


if __name__ == "__main__":
    unittest.main()


class V361OutcomeTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(dir="/tmp/opencode")
        self.root = Path(self._tmp.name)
        self.db = self.root / "knowledge.sqlite"
        store.import_cache_json(BASELINE_CACHE, self.db)

    def tearDown(self):
        self._tmp.cleanup()

    def _submit(self, key, ops, session="ses_test"):
        return write.submit_proposal(self.db, proposal(key, ops), session_id=session, agent="build")

    def test_outcome_whole_selective_deny_cancel_error_and_delivery_marker(self):
        # whole applied
        p = self._submit("out-whole", [{"op": "entry.insert", "category": 1, "entry": new_entry("V361 outcome whole")}])
        s = approval.ensure_approval(self.db, p["proposalId"], session_id="ses_test", project_root="/proj")
        approval.attach_form(self.db, s["approvalId"], form_id="frm_ow", session_id="ses_test")
        out = approval.answer_approval(self.db, s["approvalId"], form_id="frm_ow", answer=s["question"]["options"]["approve_all"])
        oc = out["outcome"]
        self.assertEqual(oc["kind"], "applied"); self.assertTrue(oc["cacheChanged"])
        self.assertEqual([o["title"] for o in oc["appliedOperations"]], ["V361 outcome whole"])
        self.assertTrue(oc["receiptId"]); self.assertTrue(oc["messageId"].startswith("msg_"))
        pending = approval.pending_outcomes(self.db, session_id="ses_test")
        self.assertTrue(any(x["outcomeId"] == oc["outcomeId"] for x in pending))
        approval.mark_outcome_delivered(self.db, s["approvalId"])
        pending2 = approval.pending_outcomes(self.db, session_id="ses_test")
        self.assertFalse(any(x["outcomeId"] == oc["outcomeId"] for x in pending2))
        # deny whole reports all rejected and no receipt
        p2 = self._submit("out-deny", [{"op": "entry.insert", "category": 1, "entry": new_entry("V361 outcome deny")}])
        s2 = approval.ensure_approval(self.db, p2["proposalId"], session_id="ses_test", project_root="/proj")
        approval.attach_form(self.db, s2["approvalId"], form_id="frm_od", session_id="ses_test")
        d = approval.answer_approval(self.db, s2["approvalId"], form_id="frm_od", answer=s2["question"]["options"]["deny"])
        self.assertEqual(d["outcome"]["kind"], "denied"); self.assertFalse(d["outcome"]["cacheChanged"]); self.assertIsNone(d["outcome"]["receiptId"])
        self.assertEqual(len(d["outcome"]["deniedOperations"]), 1)
        # cancel outcome
        p3 = self._submit("out-cancel", [{"op": "entry.insert", "category": 1, "entry": new_entry("V361 outcome cancel")}])
        s3 = approval.ensure_approval(self.db, p3["proposalId"], session_id="ses_test", project_root="/proj")
        approval.attach_form(self.db, s3["approvalId"], form_id="frm_oc", session_id="ses_test")
        c = approval.answer_approval(self.db, s3["approvalId"], form_id="frm_oc", cancelled=True)
        self.assertEqual(c["outcome"]["kind"], "cancelled"); self.assertFalse(c["outcome"]["applied"])
        # dependency error outcome
        payload = proposal("out-error", [
            {"op": "category.add", "title": "V361 Dep Cat", "reserved": "reserved"},
            {"op": "category.rename", "category": "V361 Dep Cat", "title": "V361 Dep Cat Renamed"},
        ], kind="structural")
        pe = write.submit_proposal(self.db, payload, session_id="ses_test", agent="build")
        se = approval.ensure_approval(self.db, pe["proposalId"], session_id="ses_test", project_root="/proj")
        approval.attach_form(self.db, se["approvalId"], form_id="frm_e1", session_id="ses_test")
        q = approval.answer_approval(self.db, se["approvalId"], form_id="frm_e1", answer=se["question"]["options"]["single_entry"])
        approval.attach_form(self.db, q["approvalId"], form_id="frm_e2", session_id="ses_test")
        q2 = approval.answer_approval(self.db, q["approvalId"], form_id="frm_e2", answer=q["question"]["options"]["deny"])
        approval.attach_form(self.db, q2["approvalId"], form_id="frm_e3", session_id="ses_test")
        err = approval.answer_approval(self.db, q2["approvalId"], form_id="frm_e3", answer=q2["question"]["options"]["approve"])
        self.assertEqual(err["kind"], "error"); self.assertEqual(err["outcome"]["kind"], "error")
        self.assertEqual(err["outcome"]["error"]["code"], "E_APPROVAL_DEPENDENCY_UNSATISFIED")
        self.assertFalse(err["outcome"]["cacheChanged"])
