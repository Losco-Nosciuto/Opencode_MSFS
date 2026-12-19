from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from msfs_engine import schema
from msfs_engine.errors import EngineError
from msfs_engine.registry import ArtifactRegistry, EVIDENCE_STATES

from _support import (
    BASELINE_CACHE,
    BASELINE_MANIFEST,
    OPERATIONAL_CACHE,
    make_config,
    run_cli,
    sha256_file,
)


def _research_draft(claim: str = "Synthetic research finding.") -> dict:
    return {
        "contract": "research-result",
        "draftVersion": 1,
        "requestRef": "request-1",
        "findings": [
            {
                "claimDraft": claim,
                "evidence": [
                    {
                        "rung": "sdk-sources",
                        "source": "local SDK file.py:54",
                        "snippet": "short quote",
                    }
                ],
                "status": "`inferred`",
                "statusValues": ["inferred"],
                "confidence": None,
                "notes": "synthetic",
                "flags": [],
            }
        ],
        "contradictions": [],
        "cacheObservations": [],
        "limitations": ["synthetic limitation"],
    }


def _scout_draft() -> dict:
    return {
        "contract": "scout-result",
        "draftVersion": 1,
        "requestRef": "scout-1",
        "sourceRung": "official-remote",
        "outcome": "findings",
        "findings": [
            {
                "claim": "Synthetic scout finding.",
                "evidence": [{"source": "https://example.invalid/doc", "snippet": "quote"}],
                "status": "`fact (cited)`",
                "statusValues": ["fact (cited)"],
                "confidence": None,
                "notes": "",
            }
        ],
        "contradictionsWithinSource": [],
        "limitations": ["only one source"],
    }


def _evidence_proposal(locator: str = "https://docs.example.invalid/page", snippet: str = "short quote") -> dict:
    return {
        "contract": "source-evidence",
        "draftVersion": 1,
        "locator": locator,
        "rung": "official-remote",
        "snippet": snippet,
    }


class RegistryTests(unittest.TestCase):
    def setUp(self) -> None:
        self._operational_before = sha256_file(OPERATIONAL_CACHE)
        self._fixture_before = sha256_file(BASELINE_CACHE)

    def tearDown(self) -> None:
        self.assertEqual(sha256_file(OPERATIONAL_CACHE), self._operational_before)
        self.assertEqual(sha256_file(BASELINE_CACHE), self._fixture_before)

    def test_result_registration_immutability_integrity_and_direct_access(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config, _ = make_config(tmp)
            clock = {"now": 1_766_145_600.0}
            store = ArtifactRegistry(config, clock=lambda: clock["now"])
            draft = _research_draft()
            payload_sha = schema.draft_payload_sha256(draft)
            registered = store.register_result(
                draft,
                metadata={"requestId": "req-1", "workItemId": "work-1", "versionGateRef": "vg_0123456789abcdef01234567"},
            )
            result_id = registered["resultId"]
            self.assertTrue(result_id.startswith("res_"))
            self.assertEqual(registered["resultRef"], result_id)
            self.assertEqual(registered["payloadSha256"], payload_sha)
            self.assertTrue(registered["created"])
            self.assertFalse(registered["alreadyKnownRef"])
            self.assertEqual(registered["contract"], "research-result")
            path = Path(config.paths.artifact) / "results" / f"{result_id}.json"
            self.assertTrue(path.is_file())
            bytes_before = path.read_bytes()

            # Same content returns the existing immutable artifact.
            clock["now"] += 5
            again = store.register_result(draft, metadata={"requestId": "ignored-on-reuse"})
            self.assertEqual(again["resultId"], result_id)
            self.assertTrue(again["alreadyKnownRef"])
            self.assertFalse(again["created"])
            self.assertEqual(path.read_bytes(), bytes_before)

            # Direct persistent access from a fresh registry instance.
            fresh = ArtifactRegistry(config)
            envelope = fresh.get_result(result_id)
            self.assertEqual(envelope["contract"], "research-result")
            self.assertEqual(envelope["payloadSha256"], payload_sha)
            self.assertEqual(envelope["resultId"], result_id)
            self.assertEqual(envelope["requestId"], "req-1")
            self.assertEqual(envelope["workItemId"], "work-1")
            self.assertEqual(envelope["sealedAt"], "2025-12-19T12:00:00Z")
            self.assertEqual(envelope["findings"][0]["claimDraft"], "Synthetic research finding.")
            summary = fresh.get_result(result_id, summary=True)
            self.assertEqual(summary["resultId"], result_id)
            self.assertEqual(summary["contract"], "research-result")
            self.assertNotIn("findings", summary)

            # A different draft gets a distinct id; the old result persists.
            changed = _research_draft("Different claim.")
            changed_id = fresh.register_result(changed)["resultId"]
            self.assertNotEqual(changed_id, result_id)
            self.assertEqual(fresh.get_result(result_id)["findings"][0]["claimDraft"], "Synthetic research finding.")

            # Scout-result envelope includes resultId and scoutResultId.
            scout = fresh.register_result(_scout_draft())
            self.assertTrue(scout["resultId"].startswith("scout_"))
            scout_env = fresh.get_result(scout["resultId"])
            self.assertEqual(scout_env["resultId"], scout["resultId"])
            self.assertEqual(scout_env["scoutResultId"], scout["resultId"])
            self.assertEqual(scout_env["contract"], "scout-result")

            # Utility-reserved metadata is rejected.
            with self.assertRaises(EngineError) as ctx:
                fresh.register_result(draft, metadata={"resultId": "res_override"})
            self.assertEqual(ctx.exception.code, "E_TECHNICAL_METADATA")
            with self.assertRaises(EngineError) as ctx:
                fresh.register_result(draft, metadata={"bogusMetadata": "x"})
            self.assertEqual(ctx.exception.code, "E_TECHNICAL_METADATA")
            with self.assertRaises(EngineError) as ctx:
                fresh.register_result({"contract": "research-result", "draftVersion": 1})
            self.assertEqual(ctx.exception.code, "E_CONTRACT_INVALID")

            # Integrity checks detect tampering instead of returning corrupt data.
            wrapper = json.loads(path.read_text(encoding="utf-8"))
            wrapper["envelope"]["findings"][0]["claimDraft"] = "Tampered"
            path.write_text(json.dumps(wrapper), encoding="utf-8")
            with self.assertRaises(EngineError) as ctx:
                fresh.get_result(result_id)
            self.assertEqual(ctx.exception.code, "E_ARTIFACT_INTEGRITY")
            with self.assertRaises(EngineError) as ctx:
                fresh.get_result("bad-id")
            self.assertEqual(ctx.exception.code, "E_ARTIFACT_ID")
            with self.assertRaises(EngineError) as ctx:
                fresh.get_result("res_" + "0" * 24)
            self.assertEqual(ctx.exception.code, "E_ARTIFACT_NOT_FOUND")

    def test_evidence_registration_states_dedup_and_integrity(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config, _ = make_config(tmp)
            clock = {"now": 1_766_145_600.0}
            store = ArtifactRegistry(config, clock=lambda: clock["now"])
            original_locator = "  https://Docs.Example.INVALID/Path?X=1  "
            context = {"sourceVersion": "1.7.3", "guideVersion": 2, "note": "synthetic"}
            registered = store.register_source_evidence(
                _evidence_proposal(original_locator, "quoted evidence"),
                context=context,
            )
            evidence_id = registered["evidenceId"]
            self.assertTrue(evidence_id.startswith("ev_"))
            self.assertEqual(registered["locator"], original_locator)
            self.assertEqual(registered["locatorNormalized"], "https://docs.example.invalid/Path?X=1")
            self.assertEqual(registered["state"], "source-acquired")
            self.assertTrue(registered["deterministicDedupOnly"])
            self.assertTrue(registered["created"])
            self.assertFalse(registered["alreadyKnownRef"])
            self.assertIsNone(registered["contentSha256"])
            path = Path(config.paths.artifact) / "evidence" / f"{evidence_id}.json"
            bytes_before = path.read_bytes()

            # Same locator/rung/snippet reuses the artifact; changed content
            # produces a different deterministic artifact, not semantic merge.
            again = store.register_source_evidence(_evidence_proposal(original_locator, "quoted evidence"))
            self.assertEqual(again["evidenceId"], evidence_id)
            self.assertTrue(again["alreadyKnownRef"])
            self.assertFalse(again["created"])
            self.assertEqual(path.read_bytes(), bytes_before)
            changed = store.register_source_evidence(_evidence_proposal(original_locator, "different snippet"))
            self.assertNotEqual(changed["evidenceId"], evidence_id)
            moved = store.register_source_evidence(
                _evidence_proposal("https://other.example.invalid/page", "quoted evidence")
            )
            self.assertNotEqual(moved["evidenceId"], evidence_id)

            full = ArtifactRegistry(config).get_evidence(evidence_id)
            self.assertEqual(full["locator"], original_locator)
            self.assertEqual(full["locatorNormalized"], "https://docs.example.invalid/Path?X=1")
            self.assertEqual(full["rung"], "official-remote")
            self.assertEqual(full["snippet"], "quoted evidence")
            self.assertEqual(full["acquisition"], context)
            self.assertEqual(full["state"], "source-acquired")
            self.assertEqual(full["stateHistory"][0]["state"], "source-acquired")

            # Forward-only state transitions preserve immutable fields.
            immutables = {k: full[k] for k in ("locator", "snippet", "snippetSha256", "acquisition", "acquiredAt")}
            consulted = store.record_evidence_state(evidence_id, "source-consulted")
            self.assertTrue(consulted["updated"])
            self.assertEqual(consulted["state"], "source-consulted")
            verified = store.record_evidence_state(evidence_id, "evidence-verified", note="checked against source")
            self.assertTrue(verified["updated"])
            self.assertEqual(
                [entry["state"] for entry in verified["stateHistory"]],
                list(EVIDENCE_STATES),
            )
            self.assertEqual(verified["stateHistory"][-1]["note"], "checked against source")
            full_after = store.get_evidence(evidence_id)
            for key, value in immutables.items():
                self.assertEqual(full_after[key], value)
            self.assertEqual(full_after["immutableSha256"], full["immutableSha256"])
            self.assertEqual(len(full_after["immutableSha256"]), 64)

            same = store.record_evidence_state(evidence_id, "evidence-verified")
            self.assertFalse(same["updated"])
            with self.assertRaises(EngineError) as ctx:
                store.record_evidence_state(evidence_id, "source-consulted")
            self.assertEqual(ctx.exception.code, "E_EVIDENCE_STATE")
            with self.assertRaises(EngineError) as ctx:
                store.record_evidence_state(evidence_id, "invalid-state")
            self.assertEqual(ctx.exception.code, "E_EVIDENCE_STATE")

            found = store.find_evidence_by_locator("https://docs.example.invalid/Path?X=1")
            ids = {item["evidenceId"] for item in found["results"]}
            self.assertIn(evidence_id, ids)
            self.assertIn(changed["evidenceId"], ids)
            self.assertNotIn(moved["evidenceId"], ids)
            filtered = store.find_evidence_by_locator("https://docs.example.invalid/Path?X=1", rung="community")
            self.assertEqual(filtered["total"], 0)

            # Tampering with an immutable field is detected.
            record = json.loads(path.read_text(encoding="utf-8"))
            record["snippet"] = "tampered"
            path.write_text(json.dumps(record), encoding="utf-8")
            with self.assertRaises(EngineError) as ctx:
                store.get_evidence(evidence_id)
            self.assertEqual(ctx.exception.code, "E_ARTIFACT_INTEGRITY")

    def test_acquire_source_reuse_refresh_ttl_and_fetch_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config, _ = make_config(tmp, runtime={"lookup_snippet_chars": 20})
            clock = {"now": 1000.0}
            store = ArtifactRegistry(config, clock=lambda: clock["now"])
            calls: list[str] = []
            payloads = ["first source body content", "second source body content"]

            def fetcher(locator: str) -> str:
                calls.append(locator)
                return payloads[min(len(calls) - 1, len(payloads) - 1)]

            locator = "  https://Docs.Example.INVALID/page  "
            first = store.acquire_source(locator, "official-remote", fetcher, context={"configuration": "synthetic"})
            self.assertTrue(first["downloaded"])
            self.assertFalse(first["alreadyKnownRef"])
            self.assertEqual(first["state"], "source-acquired")
            self.assertEqual(len(calls), 1)
            self.assertEqual(first["locator"], locator)
            self.assertEqual(len(first["snippetSha256"]), 64)
            content_sha = hashlib.sha256(payloads[0].encode("utf-8")).hexdigest()
            self.assertEqual(first["contentSha256"], content_sha)
            record = store.get_evidence(first["evidenceId"])
            self.assertEqual(record["snippet"], payloads[0][:20])
            self.assertEqual(record["acquisition"]["configuration"], "synthetic")
            self.assertEqual(record["acquisition"]["contentSha256"], content_sha)
            self.assertEqual(record["acquisition"]["contentLength"], len(payloads[0]))

            # Reuse without another fetch when a valid artifact exists.
            second = store.acquire_source(locator, "official-remote", fetcher)
            self.assertFalse(second["downloaded"])
            self.assertTrue(second["alreadyKnownRef"])
            self.assertEqual(second["evidenceId"], first["evidenceId"])
            self.assertEqual(len(calls), 1)

            # Controlled refresh fetches again; changed content creates a new id.
            refreshed = store.acquire_source(locator, "official-remote", fetcher, refresh=True)
            self.assertTrue(refreshed["downloaded"])
            self.assertEqual(len(calls), 2)
            self.assertNotEqual(refreshed["evidenceId"], first["evidenceId"])
            self.assertEqual(store.get_evidence(first["evidenceId"])["snippet"], payloads[0][:20])
            self.assertEqual(store.get_evidence(refreshed["evidenceId"])["snippet"], payloads[1][:20])

            # max_age_seconds reuses until expiry and then fetches again.
            clock["now"] = 1005.0
            age_reuse = store.acquire_source(
                locator, "official-remote", fetcher, max_age_seconds=10
            )
            self.assertFalse(age_reuse["downloaded"])
            self.assertEqual(len(calls), 2)
            clock["now"] = 1020.0
            age_expired = store.acquire_source(
                locator, "official-remote", fetcher, max_age_seconds=10
            )
            self.assertTrue(age_expired["downloaded"])
            self.assertEqual(len(calls), 3)

            # Fetch errors are structured and do not create artifacts.
            def failing_fetcher(_locator: str) -> str:
                raise RuntimeError("simulated network failure")

            with self.assertRaises(EngineError) as ctx:
                store.acquire_source("https://fail.example.invalid/", "official-remote", failing_fetcher)
            self.assertEqual(ctx.exception.code, "E_SOURCE_FETCH")
            self.assertEqual(store.find_evidence_by_locator("https://fail.example.invalid/")["total"], 0)
            with self.assertRaises(EngineError) as ctx:
                store.acquire_source("https://empty.example.invalid/", "official-remote", lambda _l: "")
            self.assertEqual(ctx.exception.code, "E_SOURCE_FETCH")

    def test_result_evidence_references_and_cli_commands(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config, config_path = make_config(tmp)
            store = ArtifactRegistry(config)
            evidence = store.register_source_evidence(_evidence_proposal())
            evidence_id = evidence["evidenceId"]
            draft = _research_draft()
            result = store.register_result(draft, metadata={"evidenceRef": [evidence_id]})
            envelope = store.get_result(result["resultId"])
            self.assertEqual(envelope["evidenceRef"], [evidence_id])
            with self.assertRaises(EngineError) as ctx:
                store.register_result(draft, metadata={"evidenceRef": "ev_" + "0" * 24})
            self.assertEqual(ctx.exception.code, "E_ARTIFACT_NOT_FOUND")

            # CLI end-to-end on an isolated config/artifact directory.
            cli_ev = run_cli(
                "registry",
                "register-evidence",
                "--file",
                "-",
                "--context-json",
                json.dumps({"sourceVersion": "1.7.3"}),
                "--config",
                str(config_path),
                input_text=json.dumps(_evidence_proposal("file:///synthetic/doc.txt", "cli quote")),
            )
            self.assertEqual(cli_ev.returncode, 0, msg=cli_ev.stderr)
            ev_payload = json.loads(cli_ev.stdout)
            cli_evidence_id = ev_payload["result"]["evidenceId"]
            self.assertTrue(ev_payload["ok"])

            cli_mark = run_cli(
                "registry",
                "mark-evidence",
                "--id",
                cli_evidence_id,
                "--state",
                "source-consulted",
                "--config",
                str(config_path),
            )
            self.assertEqual(cli_mark.returncode, 0, msg=cli_mark.stderr)
            self.assertEqual(json.loads(cli_mark.stdout)["result"]["state"], "source-consulted")

            cli_find = run_cli(
                "registry",
                "find-evidence",
                "--locator",
                "file:///synthetic/doc.txt",
                "--config",
                str(config_path),
            )
            self.assertEqual(cli_find.returncode, 0, msg=cli_find.stderr)
            self.assertEqual(json.loads(cli_find.stdout)["result"]["total"], 1)

            cli_result = run_cli(
                "registry",
                "register-result",
                "--file",
                "-",
                "--metadata-json",
                json.dumps({"requestId": "req-cli"}),
                "--config",
                str(config_path),
                input_text=json.dumps(_research_draft("CLI result claim.")),
            )
            self.assertEqual(cli_result.returncode, 0, msg=cli_result.stderr)
            result_id = json.loads(cli_result.stdout)["result"]["resultId"]
            cli_get = run_cli(
                "registry",
                "get-result",
                "--id",
                result_id,
                "--config",
                str(config_path),
            )
            self.assertEqual(cli_get.returncode, 0, msg=cli_get.stderr)
            get_payload = json.loads(cli_get.stdout)
            self.assertEqual(get_payload["result"]["resultId"], result_id)
            self.assertEqual(get_payload["result"]["findings"][0]["claimDraft"], "CLI result claim.")
            self.assertEqual(get_payload["result"]["requestId"], "req-cli")


if __name__ == "__main__":
    unittest.main()
