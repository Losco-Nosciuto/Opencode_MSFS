from __future__ import annotations

import copy
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from msfs_engine import apply as apply_mod
from msfs_engine import authority, schema, validation, views
from msfs_engine.errors import EngineError

from _support import BASELINE_CACHE, load_json, make_config

AUTH_TARGET_ID = "b2e0c233-2e22-50f3-a59e-998a9af58963"
AUTH_OTHER_ID = "d6de0337-a89f-53e9-9179-b55246a96f6f"
ORDINARY_TARGET_ID = "8cf8364f-9f46-5c46-ab7c-9f8a50da91bf"
QUESTION_ID = "22dfbc83-3dd0-5795-8f22-a6e9fd240a68"


def _view_ref(config) -> str:
    return views.build_cache_view(config.paths.cache, config=config).view_ref


def _entry_map(cache: Path) -> dict[str, dict]:
    data = load_json(cache)
    return {entry["id"]: entry for category in data["categories"] for entry in category["entries"]}


def _authority_request(ref: str, exact_claim: str, *, flagged=None) -> dict:
    authority_obj = {"authorityRef": ref, "exactClaim": exact_claim}
    if flagged is not None:
        authority_obj["flaggedConflicts"] = list(flagged)
    return {
        "contract": "update-request",
        "draftVersion": 1,
        "requestedContract": "A",
        "scope": "M6.01 maintainer authoritative correction",
        "authority": authority_obj,
    }


def _update_changes(
    *,
    claim=None,
    status: str | None = "`user-typed (authoritative)`",
    status_values=None,
    updated_note: str = "Maintainer authoritative correction.",
    **extra,
) -> dict:
    changes: dict = {"updated": {"date": "2026-12-19", "note": updated_note}}
    if claim is not None:
        changes["claim"] = copy.deepcopy(claim)
    if status is not None:
        changes["status"] = status
        changes["statusValues"] = list(
            status_values if status_values is not None else ["user-typed (authoritative)"]
        )
    changes.update(extra)
    return changes


def _change_set(
    config,
    operations: list[dict],
    *,
    source_contracts=("A", "C"),
    authority_refs=None,
    trail=None,
    decisions=None,
) -> dict:
    return {
        "contract": "change-set",
        "draftVersion": 1,
        "sourceContracts": list(source_contracts),
        "viewRef": _view_ref(config),
        "date": "2026-12-19",
        "editionTrail": trail
        if trail is not None
        else [
            {
                "date": "2026-12-19",
                "summary": "M6.01 maintainer authoritative correction; research conflict flagged without altering the claim.",
            }
        ],
        "operations": operations,
        "decisions": decisions
        if decisions is not None
        else [{"operation": operations[0]["type"], "reason": "M6.01 maintainer correction."}],
        "authorityRef": list(authority_refs or []),
        "approvalRef": [],
    }


def _update_op(
    entry_id: str,
    changes: dict,
    *,
    authority_ref: str | None = None,
) -> dict:
    op = {"type": "entry.update", "entryId": entry_id, "changes": changes}
    if authority_ref is not None:
        op["authorityRef"] = authority_ref
    return op


class M601ContractAUpdateTests(unittest.TestCase):
    def _env(self, tmp: str):
        root = Path(tmp)
        cache = root / "MSFS2024_informations.json"
        shutil.copyfile(BASELINE_CACHE, cache)
        config, config_path = make_config(root, cache=cache)
        return config, config_path, cache

    def test_authoritative_update_materializes_exact_claim_and_preserves_entry_and_trail(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config, _config_path, cache = self._env(tmp)
            exact = " Maintainer correction — exact: \"quotes\", unicode ù, spacing and line\nbreak. "
            ref = "auth-m601-update-1"
            authority.AuthorityStore(config).register(
                _authority_request(ref, exact, flagged=["research contradiction"])
            )
            before_data = load_json(cache)
            before_entry = copy.deepcopy(_entry_map(cache)[AUTH_TARGET_ID])
            before_trail = copy.deepcopy(before_data["editionTrail"]["rows"])
            before_crossrefs = [
                copy.deepcopy(category["crossReferences"]) for category in before_data["categories"]
            ]
            trail_rows = [
                {
                    "date": "2026-12-19",
                    "summary": "Maintainer authoritative correction; research conflict flagged in report without altering the exact claim.",
                }
            ]
            payload = _change_set(
                config,
                [
                    _update_op(
                        AUTH_TARGET_ID,
                        _update_changes(claim={"fromAuthority": ref}),
                        authority_ref=ref,
                    )
                ],
                source_contracts=["A", "C"],
                authority_refs=[ref],
                trail=trail_rows,
            )
            receipt = apply_mod.CacheApplyEngine(config).apply(payload)
            self.assertEqual(receipt["state"], "completed")
            self.assertIn("authority-a", receipt.get("flags", []))
            self.assertEqual(receipt["counts"]["entriesUpdated"], 1)
            self.assertEqual(receipt["counts"]["entriesInserted"], 0)
            self.assertEqual(receipt["newEntryIds"], [])
            self.assertEqual(receipt["modifiedEntryIds"], [AUTH_TARGET_ID])

            after_data = load_json(cache)
            after_entry = _entry_map(cache)[AUTH_TARGET_ID]
            self.assertEqual(after_entry["claim"], exact)
            self.assertEqual(after_entry["status"], "`user-typed (authoritative)`")
            self.assertEqual(after_entry["statusValues"], ["user-typed (authoritative)"])
            self.assertEqual(
                after_entry["updated"],
                {"date": "2026-12-19", "note": "Maintainer authoritative correction."},
            )
            # Identity, existing relations, references and unspecified fields stay intact.
            for field in (
                "id",
                "title",
                "kind",
                "confidence",
                "sources",
                "user",
                "added",
                "resolved",
                "supersedes",
                "related",
                "tags",
                "_notes",
            ):
                self.assertEqual(after_entry[field], before_entry[field], field)
            self.assertEqual(after_data["editionTrail"]["rows"], trail_rows + before_trail)
            self.assertEqual(
                [category["crossReferences"] for category in after_data["categories"]],
                before_crossrefs,
            )
            self.assertEqual(
                authority.AuthorityStore(config).get(ref)["flaggedConflicts"],
                ["research contradiction"],
            )
            self.assertTrue(validation.validate_cache_file(cache)["ok"])
            report = validation.validate_cache_document(after_data)
            self.assertTrue(report["ok"], msg=report["errors"])

    def test_authoritative_update_accepts_exact_claim_string_and_explicit_provenance(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config, _config_path, cache = self._env(tmp)
            exact = "Exact maintainer wording preserved verbatim — 2026-12-19."
            ref = "auth-m601-exact"
            authority.AuthorityStore(config).register(_authority_request(ref, exact))
            before_entry = copy.deepcopy(_entry_map(cache)[AUTH_OTHER_ID])
            sources = ["maintainer (user-typed), 2026-12-19", "retained cited corroboration"]
            payload = _change_set(
                config,
                [
                    _update_op(
                        AUTH_OTHER_ID,
                        _update_changes(
                            claim=exact,
                            sources=sources,
                            updated_note="Replaced the earlier wording with the maintainer's exact correction.",
                        ),
                        authority_ref=ref,
                    )
                ],
                source_contracts=["A"],
                authority_refs=[ref],
            )
            receipt = apply_mod.CacheApplyEngine(config).apply(payload)
            self.assertEqual(receipt["state"], "completed")
            after_entry = _entry_map(cache)[AUTH_OTHER_ID]
            self.assertEqual(after_entry["claim"], exact)
            self.assertEqual(after_entry["sources"], sources)
            self.assertEqual(after_entry["related"], before_entry["related"])
            self.assertEqual(after_entry["title"], before_entry["title"])
            self.assertEqual(after_entry["id"], before_entry["id"])
            self.assertTrue(validation.validate_cache_file(cache)["ok"])

    def test_contract_a_update_fail_closed_matrix_leaves_cache_unchanged(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config, _config_path, cache = self._env(tmp)
            engine = apply_mod.CacheApplyEngine(config)
            exact = "Exact registered maintainer claim."
            ref = "auth-m601-matrix"
            authority.AuthorityStore(config).register(_authority_request(ref, exact))
            initial = cache.read_bytes()

            def assert_rejected(payload: dict, code: str) -> None:
                before = cache.read_bytes()
                with self.assertRaises(EngineError) as ctx:
                    engine.apply(payload)
                self.assertEqual(ctx.exception.code, code)
                self.assertEqual(cache.read_bytes(), before)

            # Claim altered or placeholder mismatch versus the immutable registered record.
            altered = _change_set(
                config,
                [
                    _update_op(
                        AUTH_TARGET_ID,
                        _update_changes(claim=exact + " altered"),
                        authority_ref=ref,
                    )
                ],
                authority_refs=[ref],
            )
            assert_rejected(altered, "E_AUTHORITY_CLAIM_MISMATCH")

            mismatched_placeholder = _change_set(
                config,
                [
                    _update_op(
                        AUTH_TARGET_ID,
                        _update_changes(claim={"fromAuthority": "auth-other"}),
                        authority_ref=ref,
                    )
                ],
                authority_refs=[ref],
            )
            assert_rejected(mismatched_placeholder, "E_PAYLOAD_INVALID")

            # Batch-level authorityRef cannot authorize an operation without its own ref.
            no_op_ref = _change_set(
                config,
                [_update_op(AUTH_TARGET_ID, _update_changes(claim={"fromAuthority": ref}))],
                authority_refs=[ref],
            )
            assert_rejected(no_op_ref, "E_PAYLOAD_INVALID")
            no_op_ref_exact = _change_set(
                config,
                [_update_op(AUTH_TARGET_ID, _update_changes(claim=exact))],
                authority_refs=[ref],
            )
            assert_rejected(no_op_ref_exact, "E_AUTHORITY_REQUIRED")

            missing_registration = _change_set(
                config,
                [
                    _update_op(
                        AUTH_TARGET_ID,
                        _update_changes(claim={"fromAuthority": "auth-unregistered"}),
                        authority_ref="auth-unregistered",
                    )
                ],
                authority_refs=["auth-unregistered"],
            )
            assert_rejected(missing_registration, "E_AUTHORITY_NOT_REGISTERED")

            # Operation ref must be declared at change-set level.
            undeclared_ref = _change_set(
                config,
                [
                    _update_op(
                        AUTH_TARGET_ID,
                        _update_changes(claim={"fromAuthority": ref}),
                        authority_ref=ref,
                    )
                ],
                authority_refs=[],
            )
            assert_rejected(undeclared_ref, "E_PRECONDITIONS_FAILED")

            # Contract-A source contract must be declared.
            no_a_contract = _change_set(
                config,
                [
                    _update_op(
                        AUTH_TARGET_ID,
                        _update_changes(claim={"fromAuthority": ref}),
                        authority_ref=ref,
                    )
                ],
                source_contracts=["C"],
                authority_refs=[ref],
            )
            assert_rejected(no_a_contract, "E_AUTHORITY_CONTRACT")

            # Wrong or missing authoritative status, or missing materialized claim.
            wrong_status = _change_set(
                config,
                [
                    _update_op(
                        AUTH_TARGET_ID,
                        _update_changes(
                            claim={"fromAuthority": ref},
                            status="`fact (cited)`",
                            status_values=["fact (cited)"],
                        ),
                        authority_ref=ref,
                    )
                ],
                authority_refs=[ref],
            )
            assert_rejected(wrong_status, "E_AUTHORITY_STATUS")

            missing_status = _change_set(
                config,
                [
                    _update_op(
                        AUTH_TARGET_ID,
                        _update_changes(claim={"fromAuthority": ref}, status=None),
                        authority_ref=ref,
                    )
                ],
                authority_refs=[ref],
            )
            assert_rejected(missing_status, "E_AUTHORITY_STATUS")

            missing_claim = _change_set(
                config,
                [_update_op(AUTH_TARGET_ID, _update_changes(), authority_ref=ref)],
                authority_refs=[ref],
            )
            assert_rejected(missing_claim, "E_AUTHORITY_CLAIM_MISMATCH")

            # Missing update metadata and immutable identity/fields remain rejected.
            no_updated = _change_set(
                config,
                [
                    _update_op(
                        AUTH_TARGET_ID,
                        {
                            "claim": {"fromAuthority": ref},
                            "status": "`user-typed (authoritative)`",
                            "statusValues": ["user-typed (authoritative)"],
                        },
                        authority_ref=ref,
                    )
                ],
                authority_refs=[ref],
            )
            assert_rejected(no_updated, "E_PAYLOAD_INVALID")
            immutable_title = _change_set(
                config,
                [
                    _update_op(
                        AUTH_TARGET_ID,
                        _update_changes(
                            claim={"fromAuthority": ref},
                            title="M6.01 forbidden retitle",
                        ),
                        authority_ref=ref,
                    )
                ],
                authority_refs=[ref],
            )
            assert_rejected(immutable_title, "E_PAYLOAD_INVALID")

            # Ordinary contracts cannot alter an existing authoritative claim/status.
            for label, changes in (
                ("claim", {"claim": "Ordinary forged claim.", "updated": {"date": "2026-12-19", "note": "forged"}}),
                (
                    "status",
                    {
                        "status": "`fact (cited)`",
                        "statusValues": ["fact (cited)"],
                        "updated": {"date": "2026-12-19", "note": "downgrade"},
                    },
                ),
                (
                    "statusValues",
                    {
                        "status": "`empirical`",
                        "statusValues": ["empirical"],
                        "updated": {"date": "2026-12-19", "note": "replace status"},
                    },
                ),
            ):
                with self.subTest(ordinary_touch=label):
                    ordinary = _change_set(
                        config,
                        [_update_op(AUTH_TARGET_ID, changes)],
                        source_contracts=["C"],
                        authority_refs=[],
                    )
                    assert_rejected(ordinary, "E_AUTHORITY_REQUIRED")

            # openQuestion.resolve owningEntryUpdate cannot bypass authority protection.
            resolution = {
                "status": "`empirical`",
                "statusValues": ["empirical"],
                "sources": ["M6.01 fixture"],
                "resolved": "2026-12-19",
                "confidence": None,
            }
            bypass = _change_set(
                config,
                [
                    {
                        "type": "openQuestion.resolve",
                        "questionId": QUESTION_ID,
                        "resolution": resolution,
                        "owningEntryUpdate": {
                            "entryId": AUTH_TARGET_ID,
                            "changes": {
                                "claim": "Forged claim via owningEntryUpdate.",
                                "updated": {"date": "2026-12-19", "note": "bypass"},
                            },
                        },
                    }
                ],
                source_contracts=["C"],
                authority_refs=[],
            )
            assert_rejected(bypass, "E_AUTHORITY_REQUIRED")

            # Authoritative entry.merge is outside the current contract: no authorityRef
            # field on the op and authoritative newEntry is rejected fail-closed.
            merge_draft = {
                "title": "M6.01 unauthorized authoritative merge",
                "kind": "entry",
                "claim": "Merged authoritative claim.",
                "status": "`user-typed (authoritative)`",
                "statusValues": ["user-typed (authoritative)"],
                "confidence": None,
                "sources": ["maintainer statement"],
                "user": None,
                "added": "2026-12-19",
                "updated": None,
                "resolved": None,
                "supersedes": [AUTH_TARGET_ID],
                "related": [],
                "tags": ["m601"],
                "_notes": None,
            }
            merge_payload = _change_set(
                config,
                [
                    {
                        "type": "entry.merge",
                        "supersedes": [AUTH_TARGET_ID],
                        "newEntry": merge_draft,
                    }
                ],
                source_contracts=["C"],
                authority_refs=[],
            )
            assert_rejected(merge_payload, "E_AUTHORITY_REQUIRED")
            merge_with_ref = copy.deepcopy(merge_payload)
            merge_with_ref["operations"][0]["authorityRef"] = ref
            merge_with_ref["sourceContracts"] = ["A", "C"]
            merge_with_ref["authorityRef"] = [ref]
            assert_rejected(merge_with_ref, "E_PAYLOAD_INVALID")

            # A later failure rejects the whole batch atomically.
            atomic_batch = _change_set(
                config,
                [
                    _update_op(
                        AUTH_TARGET_ID,
                        _update_changes(claim={"fromAuthority": ref}),
                        authority_ref=ref,
                    ),
                    _update_op(
                        AUTH_OTHER_ID,
                        _update_changes(claim=exact + " wrong"),
                        authority_ref=ref,
                    ),
                ],
                authority_refs=[ref],
                decisions=[
                    {"operation": "entry.update", "reason": "first"},
                    {"operation": "entry.update", "reason": "second"},
                ],
            )
            assert_rejected(atomic_batch, "E_AUTHORITY_CLAIM_MISMATCH")
            self.assertEqual(cache.read_bytes(), initial)

    def test_authority_is_per_operation_and_not_batch_wide(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config, _config_path, cache = self._env(tmp)
            ref1 = "auth-m601-batch-1"
            ref2 = "auth-m601-batch-2"
            exact1 = "First maintainer correction."
            exact2 = "Second maintainer correction."
            store = authority.AuthorityStore(config)
            store.register(_authority_request(ref1, exact1))
            store.register(_authority_request(ref2, exact2))

            before_entries = copy.deepcopy(_entry_map(cache))
            ordinary_entry = before_entries[ORDINARY_TARGET_ID]
            other_entry = before_entries[AUTH_OTHER_ID]
            payload = _change_set(
                config,
                [
                    _update_op(
                        AUTH_TARGET_ID,
                        _update_changes(claim={"fromAuthority": ref1}),
                        authority_ref=ref1,
                    ),
                    _update_op(
                        ORDINARY_TARGET_ID,
                        _update_changes(
                            claim=None,
                            status=None,
                            tags=["m601-ordinary"],
                            updated_note="Unrelated ordinary semantic update.",
                        ),
                    ),
                    _update_op(
                        AUTH_OTHER_ID,
                        _update_changes(claim={"fromAuthority": ref2}),
                        authority_ref=ref2,
                    ),
                ],
                source_contracts=["A", "C"],
                authority_refs=[ref1, ref2],
                decisions=[
                    {"operation": "entry.update", "reason": "first authority"},
                    {"operation": "entry.update", "reason": "ordinary"},
                    {"operation": "entry.update", "reason": "second authority"},
                ],
            )
            receipt = apply_mod.CacheApplyEngine(config).apply(payload)
            self.assertEqual(receipt["state"], "completed")
            self.assertIn("authority-a", receipt.get("flags", []))
            self.assertEqual(receipt["counts"]["entriesUpdated"], 3)
            entries = _entry_map(cache)
            self.assertEqual(entries[AUTH_TARGET_ID]["claim"], exact1)
            self.assertEqual(entries[AUTH_OTHER_ID]["claim"], exact2)
            self.assertEqual(entries[ORDINARY_TARGET_ID]["claim"], ordinary_entry["claim"])
            self.assertEqual(entries[ORDINARY_TARGET_ID]["statusValues"], ordinary_entry["statusValues"])
            self.assertEqual(entries[ORDINARY_TARGET_ID]["tags"], ["m601-ordinary"])
            self.assertEqual(entries[AUTH_TARGET_ID]["related"], before_entries[AUTH_TARGET_ID]["related"])
            self.assertEqual(entries[AUTH_OTHER_ID]["related"], other_entry["related"])
            self.assertTrue(validation.validate_cache_file(cache)["ok"])

    def test_schema_contract_for_authoritative_update_claim_placeholder(self) -> None:
        valid = {
            "contract": "change-set",
            "draftVersion": 1,
            "sourceContracts": ["A"],
            "viewRef": "view_schema_fixture",
            "date": "2026-12-19",
            "editionTrail": [{"date": "2026-12-19", "summary": "Schema fixture."}],
            "operations": [
                _update_op(
                    AUTH_TARGET_ID,
                    _update_changes(claim={"fromAuthority": "auth-schema"}),
                    authority_ref="auth-schema",
                )
            ],
            "decisions": [{"operation": "entry.update", "reason": "Schema fixture."}],
            "authorityRef": ["auth-schema"],
            "approvalRef": [],
        }
        report = schema.validate_draft(valid, "change-set")
        self.assertTrue(report["ok"], msg=report["errors"])

        missing_op_ref = copy.deepcopy(valid)
        del missing_op_ref["operations"][0]["authorityRef"]
        report_missing = schema.validate_draft(missing_op_ref, "change-set")
        self.assertFalse(report_missing["ok"])
        self.assertIn("E_SCHEMA_TYPE", {error["code"] for error in report_missing["errors"]})

        mismatched_ref = copy.deepcopy(valid)
        mismatched_ref["operations"][0]["changes"]["claim"] = {"fromAuthority": "auth-other"}
        report_mismatch = schema.validate_draft(mismatched_ref, "change-set")
        self.assertFalse(report_mismatch["ok"])
        self.assertIn("E_AUTHORITY_REF", {error["code"] for error in report_mismatch["errors"]})


if __name__ == "__main__":
    unittest.main()
