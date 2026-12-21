from __future__ import annotations

import copy
import hashlib
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from msfs_engine import apply as apply_mod, ingest, registry, schema, tooling, validation
from msfs_engine.errors import EngineError

from _support import (
    BASELINE_CACHE,
    OPERATIONAL_CACHE,
    REPO_ROOT,
    load_json,
    make_config,
    write_json,
)

TRIAGE_SHA256 = "eaac2d064b4ba643e6cf98ba84bfdfe1f5b02b99da9ec6c4bd44b332fded92b5"
FAILED_SUBMITS_FIXTURE = REPO_ROOT / "tests" / "fixtures" / "m9_16_02_failed_result_submits.json"
UPDATER_CHAIN = ["msfs-cache-updater", "OpenCode MSFS"]
RESEARCH_CHAIN = ["MSFS-Research-SubAgent"]
WRITER_CHAIN = ["MSFS-Cache-Writer-Subagent", "msfs-cache-updater", "OpenCode MSFS"]


def _runtime(agent: str, chain: list[str] | None = None) -> dict:
    return {
        "sessionID": f"ses_m91603_{agent}",
        "agent": agent,
        "messageID": "msg_m91603",
        "toolID": "tool_m91603",
        "chainAgents": chain or [agent],
    }


def _call(
    tool: str,
    arguments: dict,
    config,
    *,
    agent: str = "msfs-cache-updater",
    chain: list[str] | None = None,
):
    return tooling.call_tool(
        tool,
        arguments,
        config=config,
        runtime=_runtime(agent, chain),
    )


def _register_sealed(store: registry.ArtifactRegistry, draft: dict) -> dict:
    """Direct registry API expects canonical status; the tool input path normalizes it."""
    return store.register_result(schema.normalize_result_submit_draft(draft))


def _research_draft(
    request_ref: str,
    *,
    status_values: tuple[str, ...] = ("inferred",),
    include_status: bool = True,
    status: str | None = None,
    notes: str = "Synthetic M9.16.03 finding notes.",
) -> dict:
    finding = {
        "claimDraft": "Synthetic M9.16.03 research claim.",
        "evidence": [
            {
                "rung": "sdk-docs-samples",
                "source": "synthetic local fixture:1",
                "snippet": "Synthetic M9.16.03 snippet.",
            }
        ],
        "statusValues": list(status_values),
        "confidence": None,
        "notes": notes,
    }
    if include_status:
        finding["status"] = status if status is not None else f"`{status_values[0]}`"
    return {
        "contract": "research-result",
        "draftVersion": 1,
        "requestRef": request_ref,
        "findings": [finding],
        "contradictions": [],
        "cacheObservations": [],
        "limitations": ["Synthetic M9.16.03 limitation."],
    }


def _scout_draft(
    request_ref: str,
    *,
    outcome: str = "findings",
    include_status: bool = False,
    status_values: tuple[str, ...] = ("inferred",),
) -> dict:
    finding = {
        "claim": "Synthetic M9.16.03 scout claim.",
        "evidence": [
            {
                "rung": "sdk-sources",
                "source": "synthetic local source:2",
                "snippet": "Synthetic M9.16.03 scout snippet.",
            }
        ],
        "statusValues": list(status_values),
        "confidence": None,
        "notes": "Synthetic M9.16.03 scout notes.",
    }
    if include_status:
        finding["status"] = f"`{status_values[0]}`"
    return {
        "contract": "scout-result",
        "draftVersion": 1,
        "requestRef": request_ref,
        "sourceRung": "sdk-sources",
        "outcome": outcome,
        "findings": [finding],
        "contradictionsWithinSource": [],
        "limitations": ["Synthetic M9.16.03 scout limitation."],
    }


def _entry(title: str) -> dict:
    return {
        "title": title,
        "kind": "entry",
        "claim": "Synthetic M9.16.03 applied claim.",
        "status": "`inferred`",
        "statusValues": ["inferred"],
        "confidence": None,
        "sources": ["synthetic source"],
        "user": None,
        "added": "2026-12-20",
        "updated": None,
        "resolved": None,
        "supersedes": [],
        "related": [],
        "tags": ["m91603"],
        "_notes": None,
    }


def _change_set(view_ref: str, title: str) -> dict:
    return {
        "contract": "change-set",
        "draftVersion": 1,
        "sourceContracts": ["C"],
        "viewRef": view_ref,
        "date": "2026-12-20",
        "editionTrail": [{"date": "2026-12-20", "summary": "Synthetic M9.16.03 apply."}],
        "operations": [
            {
                "type": "entry.insert",
                "category": "Scenery Objects",
                "insertAfterId": None,
                "entry": _entry(title),
            }
        ],
        "decisions": [{"operation": "entry.insert", "reason": "Synthetic M9.16.03 apply."}],
        "authorityRef": [],
        "approvalRef": [],
    }


def _snapshot(root: Path) -> dict[str, str]:
    if not root.is_dir():
        return {}
    return {
        str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


class M91603StatusReconciliationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._operational_before = hashlib.sha256(OPERATIONAL_CACHE.read_bytes()).hexdigest()
        self._fixture_before = hashlib.sha256(BASELINE_CACHE.read_bytes()).hexdigest()
        self._triage_before = hashlib.sha256(
            (REPO_ROOT / "custom agent" / "triage-dump.md").read_bytes()
        ).hexdigest()

    def tearDown(self) -> None:
        self.assertEqual(hashlib.sha256(OPERATIONAL_CACHE.read_bytes()).hexdigest(), self._operational_before)
        self.assertEqual(hashlib.sha256(BASELINE_CACHE.read_bytes()).hexdigest(), self._fixture_before)
        self.assertEqual(
            hashlib.sha256((REPO_ROOT / "custom agent" / "triage-dump.md").read_bytes()).hexdigest(),
            self._triage_before,
        )
        self.assertEqual(self._triage_before, TRIAGE_SHA256)

    def _config(self, tmp: str):
        root = Path(tmp)
        cache = root / "MSFS2024_informations.json"
        shutil.copyfile(BASELINE_CACHE, cache)
        config, config_path = make_config(root, cache=cache)
        return root, config, config_path, cache

    def _dump_file(self, root: Path) -> Path:
        dump = root / "project" / "dump.txt"
        dump.parent.mkdir(parents=True, exist_ok=True)
        dump.write_text(
            "[05/12/2026 10:00] dev_fixture\n"
            "MSFS 2024 dev note: synthetic claim for M9.16.03.\n\n"
            "[05/12/2026 10:02] off_topic_fixture\n"
            "I love flying at sunset.\n",
            encoding="utf-8",
        )
        return dump

    def _prepared(self, config, root: Path, items: list[dict]):
        dump = self._dump_file(root)
        prepared = _call("ingest_recover", {"operation": "prepare", "dumpPath": str(dump)}, config)
        inventory_path = Path(prepared["inventoryPath"])
        consolidated = _call(
            "ingest_recover",
            {"operation": "consolidate", "inventoryPath": str(inventory_path), "items": items},
            config,
        )
        return dump, inventory_path, consolidated

    # ---- status serialization -------------------------------------------------

    def test_structured_status_serialization_single_multiple_scout_and_legacy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            _root, config, _config_path, _cache = self._config(tmp)
            store = registry.ArtifactRegistry(config)
            submit = tooling.TOOL_BY_NAME["result_submit"]["inputSchema"]
            research_variant = next(
                variant
                for variant in submit["properties"]["draft"]["anyOf"]
                if variant["properties"]["contract"]["const"] == "research-result"
            )
            finding_schema = research_variant["properties"]["findings"]["items"]
            self.assertNotIn("status", finding_schema["required"])
            self.assertIn("statusValues", finding_schema["required"])
            self.assertIn("status", finding_schema["properties"])
            self.assertIn("Preferred structured ordered status enum", finding_schema["properties"]["statusValues"]["description"])
            self.assertIn("Optional legacy explicit Markdown status", finding_schema["properties"]["status"]["description"])

            # Structured single status: model omits legacy Markdown status; engine derives canonical status.
            single = _research_draft(
                "m91603-single",
                status_values=("unknown",),
                include_status=False,
                notes="Explanatory context stays in notes.",
            )
            self.assertEqual(tooling.validate_tool_input("result_submit", {"draft": single}), [])
            submitted = _call("result_submit", {"draft": single}, config, agent="MSFS-Research-SubAgent", chain=RESEARCH_CHAIN)
            self.assertTrue(submitted["ok"])
            self.assertTrue(submitted["created"])
            envelope = store.get_result(submitted["resultId"], summary=False)
            self.assertEqual(envelope["findings"][0]["status"], "`unknown`")
            self.assertEqual(envelope["findings"][0]["statusValues"], ["unknown"])
            self.assertEqual(envelope["findings"][0]["notes"], "Explanatory context stays in notes.")
            canonical = schema.normalize_result_submit_draft(single)
            self.assertEqual(envelope["payloadSha256"], schema.draft_payload_sha256(canonical))
            # Repeating the same structured payload is idempotent.
            repeated = _call("result_submit", {"draft": single}, config, agent="MSFS-Research-SubAgent", chain=RESEARCH_CHAIN)
            self.assertTrue(repeated["ok"])
            self.assertEqual(repeated["resultId"], submitted["resultId"])
            self.assertTrue(repeated["alreadyKnownRef"])
            self.assertFalse(repeated["created"])

            # Multiple statuses preserve exact order in canonical rendering and statusValues.
            multi_values = ("fact (cited)", "empirical", "inferred")
            multi = _research_draft("m91603-multi", status_values=multi_values, include_status=False)
            multi_res = _call("result_submit", {"draft": multi}, config, agent="MSFS-Research-SubAgent", chain=RESEARCH_CHAIN)
            multi_env = store.get_result(multi_res["resultId"], summary=False)
            self.assertEqual(multi_env["findings"][0]["status"], "`fact (cited)` + `empirical` + `inferred`")
            self.assertEqual(multi_env["findings"][0]["statusValues"], list(multi_values))

            reverse_values = ("inferred", "empirical", "fact (cited)")
            reverse = _research_draft("m91603-reverse", status_values=reverse_values, include_status=False)
            reverse_res = _call("result_submit", {"draft": reverse}, config, agent="MSFS-Research-SubAgent", chain=RESEARCH_CHAIN)
            reverse_env = store.get_result(reverse_res["resultId"], summary=False)
            self.assertEqual(reverse_env["findings"][0]["status"], "`inferred` + `empirical` + `fact (cited)`")
            self.assertEqual(reverse_env["findings"][0]["statusValues"], list(reverse_values))
            self.assertNotEqual(reverse_res["resultId"], multi_res["resultId"])

            # Scout structured input uses the same deterministic rendering.
            scout = _scout_draft("m91603-scout", include_status=False, status_values=("inferred",))
            scout_res = _call("result_submit", {"draft": scout}, config, agent="MSFS-Source-Scout", chain=["MSFS-Source-Scout"])
            self.assertTrue(scout_res["ok"])
            scout_env = store.get_result(scout_res["resultId"], summary=False)
            self.assertEqual(scout_env["findings"][0]["status"], "`inferred`")
            self.assertEqual(scout_env["findings"][0]["statusValues"], ["inferred"])

            # Legacy explicit status remains accepted unchanged (qualifiers/explanatory text preserved).
            legacy_status = "`unknown` — local docs silent; see notes"
            legacy = _research_draft(
                "m91603-legacy",
                status_values=("unknown",),
                include_status=True,
                status=legacy_status,
                notes="Legacy notes preserved.",
            )
            legacy_res = _call("result_submit", {"draft": legacy}, config, agent="MSFS-Research-SubAgent", chain=RESEARCH_CHAIN)
            legacy_env = store.get_result(legacy_res["resultId"], summary=False)
            self.assertEqual(legacy_env["findings"][0]["status"], legacy_status)
            self.assertEqual(legacy_env["findings"][0]["statusValues"], ["unknown"])
            self.assertEqual(legacy_env["findings"][0]["notes"], "Legacy notes preserved.")

    def test_structured_status_malformed_and_incompatible_are_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            _root, config, _config_path, _cache = self._config(tmp)
            base = _research_draft("m91603-bad", status_values=("unknown",), include_status=False)

            def with_finding(**changes):
                draft = copy.deepcopy(base)
                finding = draft["findings"][0]
                for key, value in changes.items():
                    if value is _MISSING:
                        finding.pop(key, None)
                    else:
                        finding[key] = value
                return draft

            # Direct contract validation (CLI/admin path) must fail closed rather than crash on unhashable values.
            unhashable = with_finding(statusValues=[{}])
            direct = schema.validate_draft(unhashable, "research-result")
            self.assertFalse(direct["ok"])
            self.assertIn("E_SCHEMA_TYPE", {err.get("code") for err in direct["errors"]})
            self.assertTrue(any(err.get("path") == "$.findings[0].statusValues[0]" for err in direct["errors"]))
            with self.assertRaises(EngineError) as raised:
                _call("result_submit", {"draft": unhashable}, config, agent="MSFS-Research-SubAgent", chain=RESEARCH_CHAIN)
            self.assertEqual(raised.exception.code, "E_TOOL_ARGUMENT")

            cases = [
                ("empty statusValues", with_finding(statusValues=[]), "E_TOOL_ARGUMENT"),
                ("duplicate legacy allowed token", with_finding(status="`unknown` + `unknown`"), "E_CONTRACT_INVALID"),
                ("duplicate statusValues", with_finding(statusValues=["unknown", "unknown"]), "E_CONTRACT_INVALID"),
                ("unknown statusValues enum", with_finding(statusValues=["bogus"]), "E_TOOL_ARGUMENT"),
                ("non-string statusValues", with_finding(statusValues=[1]), "E_TOOL_ARGUMENT"),
                ("provided bare backtick legacy", with_finding(status="`"), "E_CONTRACT_INVALID"),
                ("provided mismatched legacy", with_finding(status="`fact (cited)`"), "E_CONTRACT_INVALID"),
                ("provided null legacy", with_finding(status=None), "E_TOOL_ARGUMENT"),
                ("provided empty legacy", with_finding(status=""), "E_TOOL_ARGUMENT"),
            ]
            for label, draft, expected_code in cases:
                with self.subTest(label=label):
                    with self.assertRaises(EngineError) as raised:
                        _call("result_submit", {"draft": draft}, config, agent="MSFS-Research-SubAgent", chain=RESEARCH_CHAIN)
                    self.assertEqual(raised.exception.code, expected_code, raised.exception.message)
            # Malformed legacy status is never repaired by normalization.
            repaired = schema.normalize_result_submit_draft(with_finding(status="`"))
            self.assertEqual(repaired["findings"][0]["status"], "`")
            # Missing statusValues is rejected by the tool schema (required field).
            missing_values = with_finding(status="`unknown`")
            missing_values["findings"][0].pop("statusValues")
            self.assertTrue(tooling.validate_tool_input("result_submit", {"draft": missing_values}))
            with self.assertRaises(EngineError) as raised:
                _call("result_submit", {"draft": missing_values}, config, agent="MSFS-Research-SubAgent", chain=RESEARCH_CHAIN)
            self.assertEqual(raised.exception.code, "E_TOOL_ARGUMENT")
            results_dir = registry.ArtifactRegistry(config).results_dir
            self.assertEqual(list(results_dir.glob("*.json")) if results_dir.exists() else [], [])

    def test_m91602_35_failed_payloads_still_fail_closed_without_repair(self) -> None:
        payloads = load_json(FAILED_SUBMITS_FIXTURE)
        self.assertEqual(len(payloads), 35)
        with tempfile.TemporaryDirectory() as tmp:
            _root, config, _config_path, _cache = self._config(tmp)
            for index, payload in enumerate(payloads):
                with self.subTest(index=index):
                    before = copy.deepcopy(payload)
                    # Legacy malformed status remains schema-shaped but semantically rejected.
                    self.assertEqual(tooling.validate_tool_input("result_submit", payload), [])
                    normalized = schema.normalize_result_submit_draft(payload["draft"])
                    self.assertEqual(normalized["findings"][0]["status"], "`")
                    with self.assertRaises(EngineError) as raised:
                        _call("result_submit", payload, config, agent="MSFS-Research-SubAgent", chain=RESEARCH_CHAIN)
                    self.assertEqual(raised.exception.code, "E_CONTRACT_INVALID")
                    errors = raised.exception.details.get("errors", [])
                    self.assertTrue(
                        any(
                            err.get("code") == "E_STATUS_MISMATCH"
                            and err.get("path") == "$.findings[0].status"
                            for err in errors
                        ),
                        errors,
                    )
                    self.assertEqual(payload, before)
            results_dir = registry.ArtifactRegistry(config).results_dir
            self.assertEqual(list(results_dir.glob("*.json")) if results_dir.exists() else [], [])

    # ---- Research reconciliation and cleanup ----------------------------------

    def test_pre_research_no_mutation_allowed_but_research_required_blocks_resolve(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root, config, _config_path, _cache = self._config(tmp)
            dump, inventory_path, consolidated = self._prepared(
                config,
                root,
                [
                    {"label": "Explicit pre-research no-mutation", "researchRequired": False},
                    {"label": "Research-required claim"},
                    {"label": "Explicit pre-research dropped", "researchRequired": False},
                ],
            )
            self.assertEqual([item["researchRequired"] for item in consolidated["items"]], [False, True, False])
            dump_before = dump.read_bytes()
            inventory_data = load_json(inventory_path)
            refs = {item["id"]: item["requestRef"] for item in inventory_data["items"]}

            pre_resolved = _call(
                "ingest_recover",
                {
                    "operation": "resolve",
                    "inventoryPath": str(inventory_path),
                    "itemId": "m1",
                    "disposition": "no-mutation",
                    "reason": "Explicit pre-research duplicate exclusion; no Research required.",
                },
                config,
            )
            self.assertEqual(pre_resolved["statuses"]["m1"], "done")
            self.assertEqual(pre_resolved["recordedDisposition"]["researchRequired"], False)
            state = ingest.recover_state(config, inventory_path=inventory_path)
            m1 = next(item for item in state["items"] if item["id"] == "m1")
            self.assertEqual(m1["category"], "terminalNoMutation")
            self.assertTrue(m1["noMutationProof"])
            self.assertTrue(m1["dispositionAccepted"])
            self.assertFalse(m1["researchRequired"])
            self.assertEqual(m1["verifiedResultRefs"], [])

            dropped = _call(
                "ingest_recover",
                {
                    "operation": "resolve",
                    "inventoryPath": str(inventory_path),
                    "itemId": "m3",
                    "disposition": "dropped",
                    "reason": "Explicit pre-research drop excluded before any verification.",
                },
                config,
            )
            self.assertEqual(dropped["statuses"]["m3"], "dropped")

            # Research-required m2 has no sealed artifact: neither no-mutation nor dropped can make it terminal.
            before_inventory = inventory_path.read_bytes()
            for disposition in ("no-mutation", "dropped"):
                with self.assertRaises(EngineError) as raised:
                    _call(
                        "ingest_recover",
                        {
                            "operation": "resolve",
                            "inventoryPath": str(inventory_path),
                            "itemId": "m2",
                            "disposition": disposition,
                            "reason": "Attempt to resolve without result.",
                        },
                        config,
                    )
                self.assertEqual(raised.exception.code, "E_INGEST_RESEARCH_RESULT_REQUIRED")
            self.assertEqual(inventory_path.read_bytes(), before_inventory)
            # Retroactive researchRequired override in resolve input is rejected by the tool schema.
            with self.assertRaises(EngineError) as raised:
                _call(
                    "ingest_recover",
                    {
                        "operation": "resolve",
                        "inventoryPath": str(inventory_path),
                        "itemId": "m2",
                        "disposition": "no-mutation",
                        "reason": "Retroactive mask attempt.",
                        "researchRequired": False,
                    },
                    config,
                )
            self.assertEqual(raised.exception.code, "E_TOOL_ARGUMENT")
            m2 = next(item for item in ingest.recover_state(config, inventory_path=inventory_path)["items"] if item["id"] == "m2")
            self.assertFalse(m2["noMutationProof"])
            self.assertFalse(m2["dispositionAccepted"])
            self.assertTrue(m2["researchRequired"])
            self.assertEqual(m2["requestRef"], refs["m2"])
            # Cleanup remains blocked with staging preserved until m2 is reconciled.
            staging_before = _snapshot(Path(config.paths.staging))
            not_clean = _call(
                "ingest_recover",
                {"operation": "recover", "inventoryPath": str(inventory_path), "cleanup": True},
                config,
            )
            self.assertFalse(not_clean["cleanup"]["safe"])
            self.assertFalse(not_clean["cleanup"]["cleaned"])
            self.assertEqual(_snapshot(Path(config.paths.staging)), staging_before)

            # A verified sealed result for exact requestRef lets m2 resolve explicitly and safely clean up.
            sealed = _register_sealed(
                registry.ArtifactRegistry(config),
                _research_draft(refs["m2"], status_values=("unknown",), include_status=False),
            )
            resolved = _call(
                "ingest_recover",
                {
                    "operation": "resolve",
                    "inventoryPath": str(inventory_path),
                    "itemId": "m2",
                    "disposition": "no-mutation",
                    "reason": "Research result sealed with insufficient evidence; explicit no-mutation.",
                },
                config,
            )
            self.assertEqual(resolved["statuses"]["m2"], "done")
            self.assertEqual(resolved["recordedDisposition"]["resultRefs"], [sealed["resultRef"]])
            m2_after = next(item for item in ingest.recover_state(config, inventory_path=inventory_path)["items"] if item["id"] == "m2")
            self.assertEqual(m2_after["category"], "completed")
            self.assertTrue(m2_after["noMutationProof"])
            self.assertTrue(m2_after["dispositionAccepted"])
            self.assertEqual(m2_after["dispositionResultRefs"], [sealed["resultRef"]])
            self.assertIn(sealed["resultRef"], m2_after["verifiedResultRefs"])
            cleaned = _call(
                "ingest_recover",
                {"operation": "recover", "inventoryPath": str(inventory_path), "cleanup": True},
                config,
            )
            self.assertTrue(cleaned["cleanup"]["safe"], cleaned["cleanup"]["reasons"])
            self.assertTrue(cleaned["cleanup"]["cleaned"])
            self.assertFalse(inventory_path.exists())
            self.assertEqual(dump.read_bytes(), dump_before)
            self.assertTrue(validation.validate_cache_file(config.paths.cache)["ok"])

    def test_artifact_identity_integrity_contract_requestref_and_partial_refs_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root, config, _config_path, cache = self._config(tmp)
            _dump, inventory_path, _consolidated = self._prepared(
                config, root, [{"label": "Research-required artifact validation"}]
            )
            inventory_data = load_json(inventory_path)
            request_ref = inventory_data["items"][0]["requestRef"]
            store = registry.ArtifactRegistry(config)
            before_inventory = inventory_path.read_bytes()
            before_cache = cache.read_bytes()

            def assert_resolve_rejected(result_refs, expected_code):
                with self.assertRaises(EngineError) as raised:
                    _call(
                        "ingest_recover",
                        {
                            "operation": "resolve",
                            "inventoryPath": str(inventory_path),
                            "itemId": "m1",
                            "disposition": "no-mutation",
                            "reason": "Validation reference test.",
                            "resultRefs": result_refs,
                        },
                        config,
                    )
                self.assertEqual(raised.exception.code, expected_code)
                self.assertEqual(inventory_path.read_bytes(), before_inventory)

            # Foreign artifact (wrong requestRef)
            foreign = _register_sealed(store, _research_draft("other-request", include_status=False))
            assert_resolve_rejected([foreign["resultRef"]], "E_INGEST_ARTIFACT_INVALID")
            # Missing artifact reference
            assert_resolve_rejected(["res_000000000000000000000000"], "E_INGEST_ARTIFACT_INVALID")
            # Partial/incomplete scout artifact cannot prove a terminal disposition
            partial = _register_sealed(store, _scout_draft(request_ref, outcome="incomplete", include_status=False))
            assert_resolve_rejected([partial["resultRef"]], "E_INGEST_ARTIFACT_INVALID")
            with self.assertRaises(EngineError) as raised:
                _call(
                    "ingest_recover",
                    {
                        "operation": "resolve",
                        "inventoryPath": str(inventory_path),
                        "itemId": "m1",
                        "disposition": "no-mutation",
                        "reason": "No explicit ref, partial only.",
                    },
                    config,
                )
            self.assertEqual(raised.exception.code, "E_INGEST_RESEARCH_RESULT_REQUIRED")
            # Tampered sealed artifact fails integrity verification.
            tampered = _register_sealed(store, _research_draft(request_ref, include_status=False))
            artifact_file = store.results_dir / f"{tampered['resultRef']}.json"
            wrapper = load_json(artifact_file)
            wrapper["envelope"]["findings"][0]["claimDraft"] = "Tampered claim."
            write_json(artifact_file, wrapper)
            assert_resolve_rejected([tampered["resultRef"]], "E_INGEST_ARTIFACT_INVALID")
            self.assertEqual(cache.read_bytes(), before_cache)
            self.assertTrue(validation.validate_cache_file(cache)["ok"])
            state = ingest.recover_state(config, inventory_path=inventory_path)
            item = state["items"][0]
            self.assertFalse(item["noMutationProof"])
            self.assertFalse(item["dispositionAccepted"])
            self.assertFalse(state["cleanup"]["safe"])

    def test_failed_research_blocks_cleanup_and_resume_preserves_applied_transaction(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root, config, _config_path, cache = self._config(tmp)
            dump, inventory_path, _consolidated = self._prepared(
                config, root, [{"label": "Apply item"}, {"label": "Research-failed item"}]
            )
            inventory_data = load_json(inventory_path)
            refs = {item["id"]: item["requestRef"] for item in inventory_data["items"]}
            store = registry.ArtifactRegistry(config)
            _register_sealed(store, _research_draft(refs["m1"], include_status=False))
            synced = _call("ingest_recover", {"operation": "sync", "inventoryPath": str(inventory_path)}, config)
            self.assertEqual(synced["batch"]["itemIds"], ["m1"])
            receipt = _call(
                "cache_apply_ordinary",
                _change_set(synced["batch"]["cacheViewRef"], "M9.16.03 preserved applied entry"),
                config,
                agent="MSFS-Cache-Writer-Subagent",
                chain=WRITER_CHAIN,
            )
            self.assertTrue(receipt["ok"])
            self.assertEqual(receipt["state"], "completed")
            entries_after_apply = int(validation.validate_cache_file(cache)["counts"]["entries"])
            self.assertEqual(entries_after_apply, 66)

            # Interrupted before record_receipt: recovery preserves staging and reports pending receipt link.
            interrupted = _call(
                "ingest_recover",
                {"operation": "recover", "inventoryPath": str(inventory_path), "cleanup": True},
                config,
            )
            self.assertFalse(interrupted["cleanup"]["safe"])
            self.assertFalse(interrupted["cleanup"]["cleaned"])
            self.assertIn(receipt["changeSetId"], {entry["changeSetId"] for entry in interrupted["appliedChanges"]})
            self.assertTrue(inventory_path.exists())

            # Resume: link completed receipt without reapplying.
            resumed = _call("ingest_recover", {"operation": "sync", "inventoryPath": str(inventory_path)}, config)
            batch = resumed["batch"]
            self.assertEqual(batch["itemIds"], ["m1"])
            linked = _call(
                "ingest_recover",
                {
                    "operation": "record_receipt",
                    "inventoryPath": str(inventory_path),
                    "batchId": batch["batchId"],
                    "changeSetId": receipt["changeSetId"],
                    "receiptId": receipt["receiptId"],
                    "itemIds": ["m1"],
                },
                config,
            )
            self.assertEqual(linked["statuses"]["m1"], "done")
            # m2 failed Research persistence: no artifact; both dispositions fail and cleanup remains blocked.
            staging_before = _snapshot(Path(config.paths.staging))
            for disposition in ("no-mutation", "dropped"):
                with self.assertRaises(EngineError) as raised:
                    _call(
                        "ingest_recover",
                        {
                            "operation": "resolve",
                            "inventoryPath": str(inventory_path),
                            "itemId": "m2",
                            "disposition": disposition,
                            "reason": "Would mask failed Research artifact.",
                        },
                        config,
                    )
                self.assertEqual(raised.exception.code, "E_INGEST_RESEARCH_RESULT_REQUIRED")
            blocked = _call(
                "ingest_recover",
                {"operation": "recover", "inventoryPath": str(inventory_path), "cleanup": True},
                config,
            )
            self.assertFalse(blocked["cleanup"]["safe"])
            self.assertFalse(blocked["cleanup"]["cleaned"])
            self.assertEqual(_snapshot(Path(config.paths.staging)), staging_before)
            # Applied transaction remains valid and not duplicated.
            self.assertEqual(int(validation.validate_cache_file(cache)["counts"]["entries"]), 66)
            self.assertEqual(
                {entry["changeSetId"] for entry in blocked["appliedChanges"]},
                {receipt["changeSetId"]},
            )

            # Seal the missing Research artifact later and resolve; cleanup succeeds without a second apply.
            failed_artifact_ref = _register_sealed(
                store,
                _research_draft(refs["m2"], status_values=("unknown",), include_status=False),
            )["resultRef"]
            resolved = _call(
                "ingest_recover",
                {
                    "operation": "resolve",
                    "inventoryPath": str(inventory_path),
                    "itemId": "m2",
                    "disposition": "no-mutation",
                    "reason": "Recovered sealed Research artifact proves insufficient evidence; no mutation.",
                },
                config,
            )
            self.assertEqual(resolved["statuses"]["m2"], "done")
            self.assertEqual(resolved["recordedDisposition"]["resultRefs"], [failed_artifact_ref])
            cleaned = _call(
                "ingest_recover",
                {"operation": "recover", "inventoryPath": str(inventory_path), "cleanup": True},
                config,
            )
            self.assertTrue(cleaned["cleanup"]["safe"], cleaned["cleanup"]["reasons"])
            self.assertTrue(cleaned["cleanup"]["cleaned"])
            self.assertFalse(inventory_path.exists())
            self.assertEqual(_snapshot(Path(config.paths.staging)), {})
            self.assertEqual(int(validation.validate_cache_file(cache)["counts"]["entries"]), 66)
            self.assertTrue((store.results_dir / f"{failed_artifact_ref}.json").is_file())
            self.assertTrue(dump.is_file())
            self.assertTrue(validation.validate_cache_file(cache)["ok"])

            # Cache stays at 66 entries and journal/receipt remain completed (no duplicate apply).
            cache_data = load_json(cache)
            titles = [
                entry["title"]
                for category in cache_data["categories"]
                for entry in category.get("entries", [])
            ]
            self.assertEqual(titles.count("M9.16.03 preserved applied entry"), 1)
            journal_path = Path(config.paths.journal) / "completed" / f"{receipt['changeSetId']}.json"
            self.assertTrue(journal_path.is_file())
            journal_record = load_json(journal_path)
            self.assertEqual(journal_record["receipt"]["state"], "completed")
            self.assertEqual(journal_record["receipt"]["receiptId"], receipt["receiptId"])
            self.assertTrue(journal_record.get("completedAt"))

    def test_legacy_inconsistent_inventories_are_conservative_but_legacy_exclusions_stay_terminal(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root, config, _config_path, cache = self._config(tmp)
            dump, inventory_path, _prepared_payload = self._prepared(
                config, root, [{"label": "Seed prepared inventory"}]
            )
            inventory_data = load_json(inventory_path)
            # Legacy records lacking researchRequired/artifact proof must not be treated terminal.
            inventory_data["items"] = [
                {
                    "id": "m1",
                    "requestRef": "dump-m1",
                    "status": "done",
                    "disposition": "no-mutation",
                    "dispositionReason": "Legacy no-mutation without sealed artifact.",
                    "dispositionResultRefs": [],
                },
                {
                    "id": "m2",
                    "requestRef": "dump-m2",
                    "status": "done",
                    "disposition": "dropped",
                    "dispositionReason": "Legacy dropped without sealed artifact.",
                    "dispositionResultRefs": [],
                },
                {
                    "id": "m3",
                    "requestRef": "dump-m3",
                    "status": "done",
                    "disposition": "no-mutation",
                    "dispositionReason": "Legacy foreign/missing reference.",
                    "dispositionResultRefs": ["res_000000000000000000000000"],
                    "researchRequired": False,
                },
                {
                    "id": "m4",
                    "requestRef": "dump-m4",
                    "status": "cancelled",
                },
                {
                    "id": "m5",
                    "requestRef": "dump-m5",
                    "status": "no-mutation",
                },
                {
                    "id": "m6",
                    "requestRef": "dump-m6",
                    "status": "cancelled",
                    "researchRequired": True,
                },
            ]
            write_json(inventory_path, inventory_data)
            staging_before = _snapshot(Path(config.paths.staging))
            cache_before = cache.read_bytes()
            state = ingest.recover_state(config, inventory_path=inventory_path)
            by_id = {item["id"]: item for item in state["items"]}
            for item_id in ("m1", "m2", "m3", "m5", "m6"):
                self.assertEqual(by_id[item_id]["category"], "partial", item_id)
                self.assertFalse(by_id[item_id]["noMutationProof"], item_id)
                self.assertFalse(by_id[item_id]["dispositionAccepted"], item_id)
            self.assertIn("research-result-missing", {entry["kind"] for entry in state["pendingReconciliation"]})
            self.assertIn("disposition-result-ref-invalid", {entry["kind"] for entry in state["pendingReconciliation"]})
            self.assertEqual(by_id["m4"]["category"], "terminalNoMutation")
            self.assertTrue(by_id["m4"]["noMutationProof"])
            self.assertFalse(state["cleanup"]["safe"])
            attempted = ingest.recover_ingest(config, inventory_path=inventory_path, cleanup=True)
            self.assertFalse(attempted["cleanup"]["cleaned"])
            self.assertEqual(_snapshot(Path(config.paths.staging)), staging_before)
            self.assertEqual(cache.read_bytes(), cache_before)
            self.assertTrue(dump.is_file())


    def test_foreign_explicit_result_refs_are_not_final_ready_or_reused_by_recover_and_sync(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root, config, _config_path, cache = self._config(tmp)
            dump, inventory_path, _prepared_payload = self._prepared(
                config, root, [{"label": "Seed prepared inventory"}]
            )
            store = registry.ArtifactRegistry(config)
            foreign = _register_sealed(store, _research_draft("other-request", include_status=False))
            partial = _register_sealed(
                store, _scout_draft("dump-m2", outcome="incomplete", include_status=False)
            )
            unrequested = _register_sealed(store, _research_draft("dump-m3", include_status=False))
            tampered = _register_sealed(store, _research_draft("dump-m4", include_status=False))
            tampered_file = store.results_dir / f"{tampered['resultRef']}.json"
            wrapper = load_json(tampered_file)
            wrapper["envelope"]["findings"][0]["claimDraft"] = "Tampered."
            write_json(tampered_file, wrapper)

            inventory_data = load_json(inventory_path)
            inventory_data["items"] = [
                {"id": "m1", "requestRef": "dump-m1", "status": "pending", "resultRefs": [foreign["resultRef"]]},
                {"id": "m2", "requestRef": "dump-m2", "status": "pending", "resultRefs": [partial["resultRef"]]},
                {"id": "m3", "status": "pending", "resultRefs": [unrequested["resultRef"]]},
                {"id": "m4", "requestRef": "dump-m4", "status": "pending", "resultRefs": [tampered["resultRef"]]},
            ]
            write_json(inventory_path, inventory_data)
            staging_before = _snapshot(Path(config.paths.staging))
            cache_before = cache.read_bytes()

            state = ingest.recover_state(config, inventory_path=inventory_path)
            by_id = {item["id"]: item for item in state["items"]}
            for item_id in ("m1", "m3", "m4"):
                self.assertEqual(by_id[item_id]["category"], "notStarted", item_id)
                self.assertEqual(by_id[item_id]["resultRefs"], [], item_id)
                self.assertEqual(by_id[item_id]["verifiedResultRefs"], [], item_id)
                self.assertFalse(by_id[item_id]["applied"], item_id)
                self.assertFalse(by_id[item_id]["noMutationProof"], item_id)
            self.assertEqual(by_id["m2"]["category"], "partial")
            self.assertEqual(by_id["m2"]["resultRefs"], [])
            self.assertEqual(by_id["m2"]["partialResultRefs"], [partial["resultRef"]])
            pending_kinds = {entry["kind"] for entry in state["pendingReconciliation"]}
            self.assertIn("artifact-request-mismatch", pending_kinds)
            self.assertIn("artifact-missing", pending_kinds)
            self.assertFalse(state["cleanup"]["safe"])
            self.assertEqual(state["resume"]["reuseResultRefs"], [])

            synced = _call(
                "ingest_recover",
                {"operation": "sync", "inventoryPath": str(inventory_path)},
                config,
            )
            self.assertEqual(synced["readyItemIds"], [])
            self.assertEqual(synced["readyItems"], [])
            self.assertFalse(synced["flushReady"])
            self.assertIsNone(synced["batch"])
            self.assertEqual(synced["resume"]["reuseResultRefs"], [])
            self.assertFalse(synced["cleanup"]["safe"])
            for item in synced["items"]:
                self.assertEqual(item["resultRefs"], [], item["id"])
            for item in synced["items"]:
                self.assertFalse(item["applied"], item["id"])
                self.assertFalse(item["noMutationProof"], item["id"])
                self.assertNotEqual(item["category"], "completed", item["id"])
            # Explicit resolve with the foreign ref also fails, and cleanup stays blocked without deleting staging.
            before_inventory = inventory_path.read_bytes()
            staging_before_cleanup = _snapshot(Path(config.paths.staging))
            with self.assertRaises(EngineError) as raised:
                _call(
                    "ingest_recover",
                    {
                        "operation": "resolve",
                        "inventoryPath": str(inventory_path),
                        "itemId": "m1",
                        "disposition": "no-mutation",
                        "reason": "Foreign ref attempt.",
                        "resultRefs": [foreign["resultRef"]],
                    },
                    config,
                )
            self.assertEqual(raised.exception.code, "E_INGEST_ARTIFACT_INVALID")
            self.assertEqual(inventory_path.read_bytes(), before_inventory)
            blocked = _call(
                "ingest_recover",
                {"operation": "recover", "inventoryPath": str(inventory_path), "cleanup": True},
                config,
            )
            self.assertFalse(blocked["cleanup"]["safe"])
            self.assertFalse(blocked["cleanup"]["cleaned"])
            self.assertTrue(inventory_path.exists())
            self.assertEqual(_snapshot(Path(config.paths.staging)), staging_before_cleanup)
            self.assertEqual(cache.read_bytes(), cache_before)
            self.assertTrue(dump.is_file())
            self.assertTrue(validation.validate_cache_file(cache)["ok"])


_MISSING = object()


if __name__ == "__main__":
    unittest.main()
