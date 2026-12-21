from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path

from msfs_engine import schema
from msfs_engine.errors import EngineError
from msfs_engine.schema import ContractError

from _support import BASELINE_CACHE, BASELINE_MANIFEST, load_json


def _codes(result: dict) -> set[str]:
    return {error["code"] for error in result["errors"]}


def _paths(result: dict, code: str) -> set[str]:
    return {error["path"] for error in result["errors"] if error["code"] == code}


def _entry_draft(
    title: str = "M2 synthetic entry",
    *,
    kind: str = "entry",
    status: str | None = "`inferred`",
    status_values: list[str] | None = None,
    confidence: str | None = None,
    added: str | None = "2026-12-19",
    sources: list[str] | None = None,
) -> dict:
    if status_values is None:
        status_values = ["inferred"] if status else []
    if sources is None:
        sources = ["local SDK file.py:54"] if status else []
    return {
        "title": title,
        "kind": kind,
        "claim": "Synthetic draft claim for contract testing.",
        "status": status,
        "statusValues": status_values,
        "confidence": confidence,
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


def _evidence(source: str = "local SDK file.py:54", rung: str = "sdk-sources") -> dict:
    return {"rung": rung, "source": source, "snippet": "short quote"}


def _finding(
    claim_field: str = "claimDraft",
    *,
    status: str = "`inferred`",
    status_values: list[str] | None = None,
    flags: list[str] | None = None,
) -> dict:
    if status_values is None:
        status_values = ["inferred"]
    finding = {
        claim_field: "Synthetic finding.",
        "evidence": [_evidence()],
        "status": status,
        "statusValues": status_values,
        "confidence": None,
        "notes": "synthetic note",
    }
    if flags is not None:
        finding["flags"] = flags
    return finding


def _change_set(operations: list[dict] | None = None, **overrides) -> dict:
    payload = {
        "contract": "change-set",
        "draftVersion": 1,
        "sourceContracts": ["C"],
        "viewRef": "view_test_001",
        "date": "2026-12-19",
        "editionTrail": [{"date": "2026-12-19", "summary": "Synthetic edition."}],
        "operations": operations
        if operations is not None
        else [
            {
                "type": "entry.insert",
                "category": "Scenery Objects",
                "insertAfterId": None,
                "entry": _entry_draft(),
            }
        ],
        "decisions": [{"operation": "entry.insert", "reason": "Synthetic decision."}],
        "authorityRef": [],
        "approvalRef": [],
    }
    payload.update(overrides)
    return payload


def _structural_request(operations: list[dict] | None = None, **overrides) -> dict:
    payload = {
        "contract": "structural-request",
        "draftVersion": 1,
        "approvalRef": "approval_test_001",
        "editionTrail": [{"date": "2026-12-19", "summary": "Synthetic structural edition."}],
        "operations": operations
        if operations is not None
        else [{"type": "category.add", "title": "Synthetic Category", "afterCategory": "Scenery Objects", "reserved": None}],
    }
    payload.update(overrides)
    return payload


class SchemaContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.manifest = load_json(BASELINE_MANIFEST)
        cls.entry_id = cls.manifest["entry_ids"][0]

    def test_guide_is_normative_and_summary_is_complete(self) -> None:
        guide = schema.load_guide()
        self.assertEqual(guide["formatVersion"], 2)
        self.assertEqual(len(guide["fields"]), 16)
        self.assertEqual(len(schema.guide_kinds(guide)), 2)
        statuses = set(schema.guide_status_values(guide))
        self.assertEqual(
            statuses,
            {
                "fact (cited)",
                "fact (memory)",
                "empirical",
                "inferred",
                "unknown",
                "user-typed (authoritative)",
            },
        )
        summary = schema.schema_summary(guide)
        self.assertEqual(summary["guide"]["format_version"], 2)
        self.assertEqual(len(summary["guide"]["fields"]), 16)
        self.assertEqual(set(summary["contracts"]), set(schema.DRAFT_CONTRACTS))
        self.assertIn("change-set", summary["contracts"])
        self.assertIn("source-evidence", summary["contracts"])
        self.assertEqual(summary["contract_version"], 1)
        self.assertEqual(summary["draft_version"], 1)
        self.assertIn("id", summary["technical_metadata_forbidden"])

        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad-guide.json"
            bad.write_text("{bad", encoding="utf-8")
            with self.assertRaises(EngineError) as ctx:
                schema.load_guide(bad)
            self.assertEqual(ctx.exception.code, "E_SCHEMA_GUIDE_INVALID")
            missing = Path(tmp) / "missing-guide.json"
            with self.assertRaises(EngineError) as ctx:
                schema.load_guide(missing)
            self.assertEqual(ctx.exception.code, "E_SCHEMA_GUIDE_READ")

    def test_canonical_json_and_operation_digests(self) -> None:
        op_a = {"type": "entry.update", "entryId": self.entry_id, "changes": {"claim": "ü", "updated": {"date": "2026-12-19", "note": "n"}}}
        op_b = {"changes": {"updated": {"note": "n", "date": "2026-12-19"}, "claim": "ü"}, "entryId": self.entry_id, "type": "entry.update"}
        self.assertEqual(schema.canonical_json(op_a), schema.canonical_json(op_b))
        self.assertEqual(schema.operation_digest(op_a), schema.operation_digest(op_b))
        self.assertEqual(len(schema.operation_digest(op_a)), 64)
        op_changed = copy.deepcopy(op_a)
        op_changed["changes"]["claim"] = "ü!"
        self.assertNotEqual(schema.operation_digest(op_a), schema.operation_digest(op_changed))
        for bad_value in (float("nan"), float("inf"), float("-inf")):
            with self.subTest(bad_value=bad_value):
                with self.assertRaises(EngineError) as ctx:
                    schema.canonical_json({"bad": bad_value})
                self.assertEqual(ctx.exception.code, "E_CANONICALIZATION")
        with self.assertRaises(EngineError) as ctx:
            schema.canonical_json({1: "non-string key"})
        self.assertEqual(ctx.exception.code, "E_CANONICALIZATION")
        with self.assertRaises(EngineError) as ctx:
            schema.canonical_json({"tuple": (1, 2)})
        self.assertEqual(ctx.exception.code, "E_CANONICALIZATION")

        from msfs_engine.jsonutil import StrictJSONError, loads_strict

        for bad_json in ('{"a": 1, "a": 2}', '{"x": NaN}', '{"x": Infinity}', '{"x": 1e400}'):
            with self.subTest(bad_json=bad_json):
                with self.assertRaises((StrictJSONError, json.JSONDecodeError)):
                    loads_strict(bad_json)

    def test_draft_contracts_positive(self) -> None:
        cases = [
            (
                "update-request",
                {
                    "contract": "update-request",
                    "draftVersion": 1,
                    "requestedContract": "A",
                    "scope": "Maintainer clarification",
                    "authority": {
                        "authorityRef": "auth-1",
                        "exactClaim": "Exact wording.",
                        "flaggedConflicts": ["conflict"],
                    },
                },
            ),
            (
                "research-request",
                {
                    "contract": "research-request",
                    "draftVersion": 1,
                    "question": "Does the SDK support this?",
                    "scope": "cache",
                    "requestContract": "C",
                    "itemRef": "item-1",
                    "constraints": {"cacheOnly": True, "requiredSources": ["local SDK"]},
                    "path": "standard",
                },
            ),
            (
                "scout-request",
                {
                    "contract": "scout-request",
                    "draftVersion": 1,
                    "question": "Check official docs",
                    "sourceRung": "official-remote",
                    "parentRef": "research-1",
                    "scope": "single API page",
                    "escalationReason": "high impact",
                },
            ),
            (
                "research-result",
                {
                    "contract": "research-result",
                    "draftVersion": 1,
                    "requestRef": "item-1",
                    "findings": [
                        _finding(),
                        _finding(flags=["hypothesis"], status="`unknown`", status_values=["unknown"]),
                    ],
                    "contradictions": [
                        {"description": "Sources disagree.", "evidence": [_evidence()], "notes": "check again"}
                    ],
                    "cacheObservations": [
                        {"entryId": self.entry_id, "title": "Example", "relation": "candidate-update"}
                    ],
                    "limitations": ["Only one SDK build tested."],
                    "openQuestionCandidates": [{"question": "What about 2020?", "notes": "needs test"}],
                    "scoutRefs": ["scout_001"],
                },
            ),
            (
                "scout-result",
                {
                    "contract": "scout-result",
                    "draftVersion": 1,
                    "requestRef": "scout_001",
                    "sourceRung": "official-remote",
                    "outcome": "findings",
                    "findings": [
                        {
                            "claim": "Official docs state X.",
                            "evidence": [{"source": "https://example.invalid/docs", "snippet": "quote"}],
                            "status": "`fact (cited)`",
                            "statusValues": ["fact (cited)"],
                            "confidence": None,
                            "notes": "",
                        }
                    ],
                    "contradictionsWithinSource": [],
                    "limitations": ["Only assigned source consulted."],
                },
            ),
            (
                "scout-result",
                {
                    "contract": "scout-result",
                    "draftVersion": 1,
                    "requestRef": "scout_002",
                    "sourceRung": "sdk-docs-samples",
                    "outcome": "experiment-failed",
                    "findings": [],
                    "contradictionsWithinSource": [],
                    "limitations": ["Synthetic experiment failed under test config."],
                },
            ),
            (
                "source-evidence",
                {
                    "contract": "source-evidence",
                    "draftVersion": 1,
                    "locator": "local SDK file.py:54",
                    "rung": "sdk-sources",
                    "snippet": "short quote",
                    "notes": "proposal only",
                },
            ),
            (
                "semantic-exception",
                {
                    "contract": "semantic-exception",
                    "draftVersion": 1,
                    "code": "E_CONFLICT",
                    "question": "Which entry should be updated?",
                    "context": "Two candidates.",
                    "options": [
                        {"key": "a", "label": "Update A", "effect": "updates A"},
                        {"key": "b", "effect": "updates B"},
                    ],
                },
            ),
            ("change-set", _change_set()),
            ("structural-request", _structural_request()),
        ]
        for contract, payload in cases:
            with self.subTest(contract=contract, payload=json.dumps(payload)[:80]):
                result = schema.validate_draft(payload, contract)
                self.assertTrue(result["ok"], msg=result["errors"])
                self.assertEqual(result["mode"], "draft")
                self.assertEqual(result["contract"], contract)

    def test_technical_metadata_forbidden_in_drafts(self) -> None:
        cs = _change_set()
        cs["payloadSha256"] = "0" * 64
        cs["changeSetId"] = "cs_001"
        cs["contractVersion"] = 1
        cs["operations"][0]["entry"]["id"] = self.entry_id
        result = schema.validate_draft(cs, "change-set")
        self.assertFalse(result["ok"])
        self.assertIn("E_TECHNICAL_METADATA", _codes(result))
        paths = _paths(result, "E_TECHNICAL_METADATA")
        self.assertIn("$.payloadSha256", paths)
        self.assertIn("$.changeSetId", paths)
        self.assertIn("$.contractVersion", paths)
        self.assertIn("$.operations[0].entry.id", paths)

        result_draft = schema.validate_draft(
            {
                "contract": "research-result",
                "draftVersion": 1,
                "requestRef": "r",
                "findings": [],
                "contradictions": [],
                "cacheObservations": [],
                "limitations": [],
                "resultId": "res_001",
            },
            "research-result",
        )
        self.assertIn("E_TECHNICAL_METADATA", _codes(result_draft))
        self.assertIn("$.resultId", _paths(result_draft, "E_TECHNICAL_METADATA"))

    def test_draft_version_contract_and_unknown_errors(self) -> None:
        cs = _change_set()
        cs["draftVersion"] = 2
        result = schema.validate_draft(cs, "change-set")
        self.assertIn("E_DRAFT_VERSION", _codes(result))
        wrong = _change_set()
        wrong["contract"] = "structural-request"
        result = schema.validate_draft(wrong, "change-set")
        self.assertIn("E_CONTRACT_MISMATCH", _codes(result))
        result = schema.validate_draft(_change_set(), "no-such-contract")
        self.assertIn("E_CONTRACT_UNKNOWN", _codes(result))
        missing = _change_set()
        del missing["sourceContracts"]
        result = schema.validate_draft(missing, "change-set")
        self.assertIn("E_SCHEMA_REQUIRED", _codes(result))
        unknown = _change_set()
        unknown["extraField"] = True
        result = schema.validate_draft(unknown, "change-set")
        self.assertIn("E_SCHEMA_UNKNOWN_FIELD", _codes(result))
        self.assertIn("$.extraField", _paths(result, "E_SCHEMA_UNKNOWN_FIELD"))

    def test_change_set_type_nullability_enum_and_status_regressions(self) -> None:
        mutations = [
            ("editionTrail null", lambda p: p.update({"editionTrail": None}), "E_SCHEMA_TYPE"),
            ("decisions null", lambda p: p.update({"decisions": None}), "E_SCHEMA_TYPE"),
            ("sourceContracts invalid", lambda p: p.update({"sourceContracts": ["Z"]}), "E_ENUM"),
            ("sourceContracts empty", lambda p: p.update({"sourceContracts": []}), "E_SCHEMA_TYPE"),
            ("approvalRef non-list", lambda p: p.update({"approvalRef": "approval"}), "E_SCHEMA_TYPE"),
            ("approvalRef non-empty ordinary", lambda p: p.update({"approvalRef": ["approval-1"]}), "E_OP_NOT_ALLOWED"),
            ("statusValues null", lambda p: p["operations"][0]["entry"].update({"statusValues": None}), "E_SCHEMA_TYPE"),
            ("sources string", lambda p: p["operations"][0]["entry"].update({"sources": "source"}), "E_SCHEMA_TYPE"),
            ("added null", lambda p: p["operations"][0]["entry"].update({"added": None}), "E_SCHEMA_REQUIRED"),
            ("related null", lambda p: p["operations"][0]["entry"].update({"related": None}), "E_SCHEMA_TYPE"),
            (
                "new empty related note",
                lambda p: p["operations"][0]["entry"].update(
                    {"related": [{"entryId": self.entry_id, "note": ""}]}
                ),
                "E_SCHEMA_FORMAT",
            ),
            ("title null", lambda p: p["operations"][0]["entry"].update({"title": None}), "E_SCHEMA_TYPE"),
            ("entry unknown field", lambda p: p["operations"][0]["entry"].update({"bogus": 1}), "E_SCHEMA_UNKNOWN_FIELD"),
            ("kind invalid", lambda p: p["operations"][0]["entry"].update({"kind": "other"}), "E_ENUM"),
            ("confidence invalid", lambda p: p["operations"][0]["entry"].update({"confidence": "extreme"}), "E_ENUM"),
            ("confidence medium", lambda p: p["operations"][0]["entry"].update({"confidence": "medium"}), "E_LEGACY_WRITE"),
            ("status mismatch", lambda p: p["operations"][0]["entry"].update({"statusValues": ["unknown"]}), "E_STATUS_MISMATCH"),
            ("statusValues unknown", lambda p: p["operations"][0]["entry"].update({"status": "`bogus`", "statusValues": ["bogus"]}), "E_ENUM"),
            ("updated incomplete", lambda p: p["operations"][0]["entry"].update({"updated": {"date": "2026-12-19"}}), "E_SCHEMA_REQUIRED"),
            ("added invalid date", lambda p: p["operations"][0]["entry"].update({"added": "2026-13-40"}), "E_SCHEMA_FORMAT"),
            (
                "evidence rung enum",
                lambda p: p.update(
                    {
                        "operations": [
                            {
                                "type": "entry.insert",
                                "category": "Scenery Objects",
                                "entry": _entry_draft(),
                            }
                        ]
                    }
                ),
                None,
            ),
        ]
        for label, mutate, expected in mutations:
            if expected is None:
                continue
            with self.subTest(label=label):
                cs = _change_set()
                mutate(cs)
                result = schema.validate_draft(cs, "change-set")
                self.assertFalse(result["ok"], msg=label)
                self.assertIn(expected, _codes(result), msg=f"{label}: {result['errors']}")

    def test_update_merge_and_operation_conflicts(self) -> None:
        update = {
            "type": "entry.update",
            "entryId": self.entry_id,
            "changes": {
                "claim": "Updated claim.",
                "updated": {"date": "2026-12-19", "note": "clarified"},
            },
        }
        result = schema.validate_draft(_change_set([update]), "change-set")
        self.assertTrue(result["ok"], msg=result["errors"])

        immutable = copy.deepcopy(update)
        immutable["changes"]["title"] = "New title"
        result = schema.validate_draft(_change_set([immutable]), "change-set")
        self.assertIn("E_IMMUTABLE_FIELD", _codes(result))

        status_half = copy.deepcopy(update)
        status_half["changes"]["status"] = "`inferred`"
        result = schema.validate_draft(_change_set([status_half]), "change-set")
        self.assertIn("E_STATUS_MISMATCH", _codes(result))

        no_updated = copy.deepcopy(update)
        del no_updated["changes"]["updated"]
        result = schema.validate_draft(_change_set([no_updated]), "change-set")
        self.assertIn("E_SCHEMA_REQUIRED", _codes(result))

        result = schema.validate_draft(_change_set([update, copy.deepcopy(update)]), "change-set")
        self.assertIn("E_OPERATION_CONFLICT", _codes(result))

        merge = {
            "type": "entry.merge",
            "supersedes": [self.entry_id],
            "newEntry": {
                **_entry_draft("Merged synthetic entry"),
                "supersedes": [],
            },
        }
        result = schema.validate_draft(_change_set([merge]), "change-set")
        self.assertIn("E_REFERENCE", _codes(result))
        merge["newEntry"]["supersedes"] = [self.entry_id]
        result = schema.validate_draft(_change_set([merge]), "change-set")
        self.assertTrue(result["ok"], msg=result["errors"])

    def test_structural_and_ordinary_operation_boundaries(self) -> None:
        structural = {"type": "category.add", "title": "New Category", "afterCategory": "Scenery Objects"}
        result = schema.validate_draft(_change_set([structural]), "change-set")
        self.assertIn("E_OP_NOT_ALLOWED", _codes(result))
        ordinary = {"type": "entry.insert", "category": "Scenery Objects", "entry": _entry_draft()}
        result = schema.validate_draft(_structural_request([ordinary]), "structural-request")
        self.assertIn("E_OP_NOT_ALLOWED", _codes(result))
        sr = _structural_request()
        del sr["approvalRef"]
        result = schema.validate_draft(sr, "structural-request")
        self.assertIn("E_SCHEMA_REQUIRED", _codes(result))

    def test_hypotheses_and_experimental_outcomes(self) -> None:
        base = {
            "contract": "research-result",
            "draftVersion": 1,
            "requestRef": "r",
            "findings": [_finding(flags=["hypothesis"], status="`unknown`", status_values=["unknown"])],
            "contradictions": [],
            "cacheObservations": [],
            "limitations": [],
        }
        for flag in schema.FINDING_FLAGS:
            with self.subTest(flag=flag):
                accepted = copy.deepcopy(base)
                accepted["findings"][0]["flags"] = [flag]
                accepted["findings"][0]["status"] = "`inferred`"
                accepted["findings"][0]["statusValues"] = ["inferred"]
                result = schema.validate_draft(accepted, "research-result")
                self.assertTrue(result["ok"], msg=result["errors"])
                if flag == "workaround":
                    # A workaround may later acquire a validated status once
                    # evidence is recorded.
                    validated = copy.deepcopy(accepted)
                    validated["findings"][0]["status"] = "`empirical`"
                    validated["findings"][0]["statusValues"] = ["empirical"]
                    result = schema.validate_draft(validated, "research-result")
                    self.assertTrue(result["ok"], msg=result["errors"])
                    without_evidence = copy.deepcopy(validated)
                    without_evidence["findings"][0]["evidence"] = []
                    result = schema.validate_draft(without_evidence, "research-result")
                    self.assertIn("E_FLAG_STATUS_CONFLICT", _codes(result))
                else:
                    bad = copy.deepcopy(accepted)
                    bad["findings"][0]["status"] = "`fact (cited)`"
                    bad["findings"][0]["statusValues"] = ["fact (cited)"]
                    result = schema.validate_draft(bad, "research-result")
                    self.assertIn("E_FLAG_STATUS_CONFLICT", _codes(result))
        result = schema.validate_draft(base, "research-result")
        self.assertTrue(result["ok"], msg=result["errors"])
        bad_flag = copy.deepcopy(base)
        bad_flag["findings"][0]["flags"] = ["bogus"]
        result = schema.validate_draft(bad_flag, "research-result")
        self.assertIn("E_ENUM", _codes(result))

        scout_failed = {
            "contract": "scout-result",
            "draftVersion": 1,
            "requestRef": "s",
            "sourceRung": "community",
            "outcome": "experiment-failed",
            "findings": [],
            "contradictionsWithinSource": [],
            "limitations": ["failed on config X"],
        }
        self.assertTrue(schema.validate_draft(scout_failed, "scout-result")["ok"])
        scout_bad = copy.deepcopy(scout_failed)
        scout_bad["findings"] = [_finding(claim_field="claim")]
        result = schema.validate_draft(scout_bad, "scout-result")
        self.assertIn("E_SCHEMA_VALUE", _codes(result))
        # M9.03: an explicitly incomplete scout-result may preserve verified
        # partial findings together with limitations; it is never complete.
        scout_partial = copy.deepcopy(scout_bad)
        scout_partial["outcome"] = "incomplete"
        scout_partial["limitations"] = ["Partial findings only; assigned rung not finished."]
        result = schema.validate_draft(scout_partial, "scout-result")
        self.assertTrue(result["ok"], msg=result["errors"])
        scout_empty = copy.deepcopy(scout_failed)
        scout_empty["outcome"] = "findings"
        result = schema.validate_draft(scout_empty, "scout-result")
        self.assertIn("E_SCHEMA_REQUIRED", _codes(result))
        scout_outcome = copy.deepcopy(scout_failed)
        scout_outcome["outcome"] = "impossible"
        result = schema.validate_draft(scout_outcome, "scout-result")
        self.assertIn("E_ENUM", _codes(result))

    def test_envelope_and_receipt_contracts(self) -> None:
        draft = {
            "contract": "research-result",
            "draftVersion": 1,
            "requestRef": "r-1",
            "findings": [_finding()],
            "contradictions": [],
            "cacheObservations": [],
            "limitations": [],
        }
        envelope = schema.build_envelope(
            draft,
            "research-result",
            metadata={
                "resultId": "res-001",
                "requestId": "req-001",
                "workItemId": "work-001",
                "versionGateRef": "vg-001",
                "evidenceRef": ["ev-001"],
                "sealedAt": "2026-12-19T10:00:00Z",
            },
        )
        self.assertEqual(envelope["payloadSha256"], schema.draft_payload_sha256(draft))
        result = schema.validate_envelope(envelope, "research-result")
        self.assertTrue(result["ok"], msg=result["errors"])
        self.assertTrue(schema.validate_payload(envelope)["ok"])

        tampered = copy.deepcopy(envelope)
        tampered["findings"][0]["claimDraft"] = "Tampered"
        result = schema.validate_envelope(tampered, "research-result")
        self.assertIn("E_DIGEST_MISMATCH", _codes(result))

        missing = copy.deepcopy(envelope)
        del missing["contractVersion"]
        result = schema.validate_envelope(missing, "research-result")
        self.assertIn("E_SCHEMA_REQUIRED", _codes(result))

        wrong_version = copy.deepcopy(envelope)
        wrong_version["contractVersion"] = 2
        result = schema.validate_envelope(wrong_version, "research-result")
        self.assertIn("E_CONTRACT_VERSION", _codes(result))

        extra = copy.deepcopy(envelope)
        extra["changeSetId"] = "cs-1"
        result = schema.validate_envelope(extra, "research-result")
        self.assertIn("E_TECHNICAL_METADATA", _codes(result))

        with self.assertRaises(ContractError) as ctx:
            schema.build_envelope({"contract": "research-result", "draftVersion": 1}, "research-result")
        self.assertEqual(ctx.exception.code, "E_CONTRACT_INVALID")
        with self.assertRaises(ContractError) as ctx:
            schema.build_envelope(draft, "research-result", metadata={"changeSetId": "cs-1"})
        self.assertEqual(ctx.exception.code, "E_TECHNICAL_METADATA")

        receipt = {
            "contract": "operation-receipt",
            "ok": False,
            "state": "escalated",
            "code": "E_BASE_CONFLICT",
            "message": "Cache changed since the selected view; nothing was applied.",
            "action": "Re-integrate on a fresh view.",
            "detailsRef": "diag_01",
            "next": "semantic-decision",
        }
        result = schema.validate_payload(receipt)
        self.assertTrue(result["ok"], msg=result["errors"])
        self.assertEqual(result["mode"], "receipt")
        bad_receipt = copy.deepcopy(receipt)
        bad_receipt["state"] = "unknown-state"
        result = schema.validate_payload(bad_receipt)
        self.assertIn("E_ENUM", _codes(result))
        bad_receipt = copy.deepcopy(receipt)
        bad_receipt["counts"] = {"applied": -1}
        result = schema.validate_payload(bad_receipt)
        self.assertIn("E_SCHEMA_TYPE", _codes(result))

    def test_source_evidence_rejects_utility_fields(self) -> None:
        payload = {
            "contract": "source-evidence",
            "draftVersion": 1,
            "locator": "file:1",
            "rung": "sdk-sources",
            "snippet": "quote",
            "evidenceId": "ev-1",
            "acquiredAt": "2026-12-19T10:00:00Z",
        }
        result = schema.validate_draft(payload, "source-evidence")
        self.assertIn("E_TECHNICAL_METADATA", _codes(result))
        paths = _paths(result, "E_TECHNICAL_METADATA")
        self.assertIn("$.evidenceId", paths)
        self.assertIn("$.acquiredAt", paths)


if __name__ == "__main__":
    unittest.main()
