"""Shared evidence and artifact registry (M3).

Storage is a small file-per-artifact directory tree under the configured
``paths.artifact`` directory (no database or daemon):

* ``results/<resultId>.json`` — immutable sealed result envelopes for
  ``research-result`` and ``scout-result``;
* ``evidence/<evidenceId>.json`` — source-evidence records with an immutable
  content core and an append-only state history.

References are deterministic IDs derived from canonical content digests,
independent of OpenCode session IDs. Deterministic deduplication is not
semantic equivalence; the utility never decides that two claims are equivalent.
"""

from __future__ import annotations

import copy
import datetime as _dt
import hashlib
import json
import os
import re
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Mapping
from urllib.parse import urlsplit, urlunsplit

from . import schema
from .config import EngineConfig, load_config
from .errors import EngineError
from .jsonutil import StrictJSONError, loads_strict

MILESTONE = "M3"
ARTIFACT_VERSION = 1
RECORD_VERSION = 1
RESULT_CONTRACTS = ("research-result", "scout-result")
EVIDENCE_STATES = ("source-acquired", "source-consulted", "evidence-verified")
_EVIDENCE_STATE_INDEX = {state: index for index, state in enumerate(EVIDENCE_STATES)}
_RESULT_ID_RE = re.compile(r"^(?:res|scout)_[0-9a-f]{24}$")
_EVIDENCE_ID_RE = re.compile(r"^ev_[0-9a-f]{24}$")


def _now_epoch(clock: Callable[[], Any] | None) -> float:
    value: Any
    if clock is None:
        value = time.time()
    elif callable(clock):
        value = clock()
    else:
        value = clock
    if isinstance(value, _dt.datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=_dt.timezone.utc)
        return value.timestamp()
    return float(value)


def _iso_from_epoch(epoch: float) -> str:
    return _dt.datetime.fromtimestamp(epoch, tz=_dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _normalize_locator(locator: str) -> str:
    value = locator.strip()
    parsed = urlsplit(value)
    if parsed.scheme and parsed.netloc:
        return urlunsplit((parsed.scheme.lower(), parsed.netloc.lower(), parsed.path, parsed.query, parsed.fragment))
    return value


def _short_hash(text: str, domain: str) -> str:
    return hashlib.sha256((domain + "|" + text).encode("utf-8")).hexdigest()[:24]


def _result_id(contract: str, payload_sha256: str) -> str:
    prefix = "res_" if contract == "research-result" else "scout_"
    digest = hashlib.sha256(
        ("msfs_engine.result.v1|" + contract + "|" + payload_sha256).encode("utf-8")
    ).hexdigest()[:24]
    return prefix + digest


def _evidence_id(normalized_locator: str, rung: str, fingerprint: str) -> str:
    digest = hashlib.sha256(
        ("msfs_engine.evidence.v1|" + normalized_locator + "|" + rung + "|" + fingerprint).encode("utf-8")
    ).hexdigest()[:24]
    return "ev_" + digest


class ArtifactRegistry:
    """File-backed persistent registry for results and source evidence."""

    def __init__(
        self,
        config: EngineConfig | None = None,
        *,
        artifact_dir: str | Path | None = None,
        clock: Callable[[], Any] | None = None,
        guide: Mapping[str, Any] | str | Path | None = None,
    ) -> None:
        self.config = config if config is not None else load_config()
        base = Path(artifact_dir) if artifact_dir is not None else self.config.paths.artifact
        self.artifact_dir = Path(base).expanduser().resolve(strict=False)
        self.results_dir = self.artifact_dir / "results"
        self.evidence_dir = self.artifact_dir / "evidence"
        self.clock = clock
        self.guide = guide

    # ---- low-level file helpers -------------------------------------------------
    def _ensure_dir(self, path: Path) -> None:
        try:
            path.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise EngineError(
                "E_ARTIFACT_WRITE",
                f"cannot create artifact directory: {exc}",
                details={"path": str(path), "reason": str(exc)},
                exit_code=1,
            ) from exc

    @staticmethod
    def _json_bytes(payload: Mapping[str, Any]) -> bytes:
        return (json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")

    def _write_new(self, path: Path, payload: Mapping[str, Any]) -> bool:
        self._ensure_dir(path.parent)
        data = self._json_bytes(payload)
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            return False
        except OSError as exc:
            raise EngineError(
                "E_ARTIFACT_WRITE",
                f"cannot create artifact file: {exc}",
                details={"path": str(path), "reason": str(exc)},
                exit_code=1,
            ) from exc
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
        except OSError as exc:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
            raise EngineError(
                "E_ARTIFACT_WRITE",
                f"cannot write artifact file: {exc}",
                details={"path": str(path), "reason": str(exc)},
                exit_code=1,
            ) from exc
        return True

    def _replace_atomic(self, path: Path, payload: Mapping[str, Any]) -> None:
        self._ensure_dir(path.parent)
        temp = path.with_name(f".{path.name}.tmp-{os.getpid()}-{uuid.uuid4().hex}")
        data = self._json_bytes(payload)
        try:
            fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp, path)
        except OSError as exc:
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                pass
            raise EngineError(
                "E_ARTIFACT_WRITE",
                f"cannot replace artifact file: {exc}",
                details={"path": str(path), "reason": str(exc)},
                exit_code=1,
            ) from exc

    def _read_json_file(self, path: Path, *, missing_code: str = "E_ARTIFACT_NOT_FOUND") -> dict[str, Any]:
        try:
            raw = path.read_text(encoding="utf-8-sig")
        except FileNotFoundError as exc:
            raise EngineError(
                missing_code,
                f"artifact not found: {path}",
                details={"path": str(path)},
                exit_code=1,
            ) from exc
        except OSError as exc:
            raise EngineError(
                "E_ARTIFACT_READ",
                f"cannot read artifact: {exc}",
                details={"path": str(path), "reason": str(exc)},
                exit_code=1,
            ) from exc
        try:
            data = loads_strict(raw)
        except json.JSONDecodeError as exc:
            raise EngineError(
                "E_ARTIFACT_INTEGRITY",
                f"artifact is not valid JSON: {exc.msg}",
                details={"path": str(path), "line": exc.lineno, "column": exc.colno},
                exit_code=1,
            ) from exc
        except StrictJSONError as exc:
            raise EngineError(
                "E_ARTIFACT_INTEGRITY",
                f"artifact is not valid JSON: {exc}",
                details={"path": str(path), "reason": str(exc)},
                exit_code=1,
            ) from exc
        if not isinstance(data, dict):
            raise EngineError(
                "E_ARTIFACT_INTEGRITY",
                "artifact root must be an object",
                details={"path": str(path)},
                exit_code=1,
            )
        return data

    # ---- result artifacts -------------------------------------------------------
    def _result_path(self, result_id: str) -> Path:
        if not isinstance(result_id, str) or not _RESULT_ID_RE.match(result_id):
            raise EngineError(
                "E_ARTIFACT_ID",
                f"invalid result id: {result_id!r}",
                details={"resultId": result_id},
                exit_code=2,
            )
        return self.results_dir / f"{result_id}.json"

    def _verify_result_wrapper(self, wrapper: Mapping[str, Any], *, path: Path, expected_id: str | None = None) -> dict[str, Any]:
        def fail(reason: str) -> EngineError:
            return EngineError(
                "E_ARTIFACT_INTEGRITY",
                f"result artifact integrity check failed: {reason}",
                details={"path": str(path), "reason": reason},
                exit_code=1,
            )

        if wrapper.get("artifactVersion") != ARTIFACT_VERSION or wrapper.get("kind") != "result":
            raise fail("invalid wrapper metadata")
        result_id = wrapper.get("resultId")
        contract = wrapper.get("contract")
        envelope = wrapper.get("envelope")
        envelope_sha = wrapper.get("envelopeSha256")
        if not isinstance(result_id, str) or not _RESULT_ID_RE.match(result_id):
            raise fail("invalid resultId")
        if expected_id is not None and result_id != expected_id:
            raise fail("resultId does not match requested id")
        if contract not in RESULT_CONTRACTS:
            raise fail("invalid result contract")
        if not isinstance(envelope, dict) or not isinstance(envelope_sha, str):
            raise fail("missing envelope")
        if schema.canonical_digest(envelope) != envelope_sha:
            raise fail("envelopeSha256 mismatch")
        validation_result = schema.validate_envelope(envelope, contract, guide=self.guide)
        if not validation_result["ok"]:
            raise fail("sealed envelope fails contract validation")
        payload_sha = envelope.get("payloadSha256")
        if not isinstance(payload_sha, str):
            raise fail("missing payloadSha256")
        if _result_id(contract, payload_sha) != result_id:
            raise fail("deterministic resultId mismatch")
        if envelope.get("resultId") != result_id:
            raise fail("envelope resultId mismatch")
        if contract == "scout-result" and envelope.get("scoutResultId") not in (None, result_id):
            raise fail("envelope scoutResultId mismatch")
        return envelope

    def register_result(
        self,
        draft: Mapping[str, Any],
        *,
        metadata: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        if not isinstance(draft, Mapping):
            raise EngineError("E_CONTRACT_INVALID", "result draft must be an object", exit_code=2)
        contract = draft.get("contract")
        if contract not in RESULT_CONTRACTS:
            raise EngineError(
                "E_CONTRACT_UNKNOWN",
                "registry results support research-result and scout-result",
                details={"contract": contract},
                exit_code=2,
            )
        validation_result = schema.validate_draft(dict(draft), contract, guide=self.guide)
        if not validation_result["ok"]:
            raise EngineError(
                "E_CONTRACT_INVALID",
                "result draft validation failed",
                details={"errors": validation_result["errors"]},
                exit_code=1,
            )
        payload_sha = schema.draft_payload_sha256(dict(draft))
        result_id = _result_id(contract, payload_sha)
        meta = dict(metadata or {})
        reserved = {
            "contractVersion",
            "payloadSha256",
            "resultId",
            "scoutResultId",
            "resultRef",
            "sealedAt",
            "acquiredAt",
        }
        allowed_meta = set(schema.ENVELOPE_METADATA_KEYS) - reserved
        for key in meta:
            if key in reserved:
                raise EngineError(
                    "E_TECHNICAL_METADATA",
                    f"metadata key `{key}` is utility-generated",
                    details={"field": key},
                    exit_code=2,
                )
            if key not in allowed_meta:
                raise EngineError(
                    "E_TECHNICAL_METADATA",
                    f"unsupported envelope metadata key `{key}`",
                    details={"field": key},
                    exit_code=2,
                )
        if "evidenceRef" in meta:
            refs = meta["evidenceRef"]
            if isinstance(refs, str):
                refs = [refs]
            if not isinstance(refs, list) or not all(isinstance(ref, str) and ref for ref in refs):
                raise EngineError("E_REFERENCE", "evidenceRef must be a string or non-empty string list", exit_code=2)
            for ref in refs:
                if not _EVIDENCE_ID_RE.match(ref):
                    raise EngineError(
                        "E_REFERENCE_UNRESOLVED",
                        f"evidenceRef is not a valid evidence id: {ref!r}",
                        details={"evidenceRef": ref},
                        exit_code=1,
                    )
                self.get_evidence(ref)
        meta["resultId"] = result_id
        if contract == "scout-result":
            meta["scoutResultId"] = result_id
        sealed_epoch = _now_epoch(self.clock)
        meta["sealedAt"] = _iso_from_epoch(sealed_epoch)
        envelope = schema.build_envelope(dict(draft), contract, metadata=meta, guide=self.guide)
        envelope_validation = schema.validate_envelope(envelope, contract, guide=self.guide)
        if not envelope_validation["ok"]:
            raise EngineError(
                "E_CONTRACT_INVALID",
                "sealed result envelope validation failed",
                details={"errors": envelope_validation["errors"]},
                exit_code=1,
            )
        wrapper = {
            "artifactVersion": ARTIFACT_VERSION,
            "kind": "result",
            "contract": contract,
            "resultId": result_id,
            "envelope": envelope,
            "envelopeSha256": schema.canonical_digest(envelope),
        }
        path = self._result_path(result_id)
        created = self._write_new(path, wrapper)
        if not created:
            existing = self._read_json_file(path)
            existing_envelope = self._verify_result_wrapper(existing, path=path, expected_id=result_id)
            payload_summary = existing_envelope.get("payloadSha256")
        else:
            payload_summary = payload_sha
        return {
            "ok": True,
            "resultId": result_id,
            "resultRef": result_id,
            "contract": contract,
            "payloadSha256": payload_summary,
            "alreadyKnownRef": not created,
            "created": created,
        }

    def get_result(self, result_id: str, *, summary: bool = False) -> dict[str, Any]:
        path = self._result_path(result_id)
        wrapper = self._read_json_file(path)
        envelope = self._verify_result_wrapper(wrapper, path=path, expected_id=result_id)
        if summary:
            return {
                "resultId": result_id,
                "resultRef": result_id,
                "contract": wrapper.get("contract"),
                "payloadSha256": envelope.get("payloadSha256"),
                "sealedAt": envelope.get("sealedAt"),
                "resultIdEnvelope": envelope.get("resultId"),
            }
        return copy.deepcopy(envelope)

    def find_results_by_request_ref(
        self,
        request_ref: str,
        *,
        contract: str | None = None,
    ) -> dict[str, Any]:
        """Return concise summaries of immutable results for one requestRef.

        Read-only and deterministic; used to recover persisted partial results
        after a child session was interrupted before returning a final ref.
        Envelope integrity is verified for every matching artifact.
        """
        if not isinstance(request_ref, str) or not request_ref.strip():
            raise EngineError(
                "E_ARTIFACT_ARGUMENT",
                "requestRef must be a non-empty string",
                details={"requestRef": request_ref},
                exit_code=2,
            )
        if contract is not None and contract not in RESULT_CONTRACTS:
            raise EngineError(
                "E_ARTIFACT_ARGUMENT",
                f"unknown result contract: {contract!r}",
                details={"contract": contract, "allowed": list(RESULT_CONTRACTS)},
                exit_code=2,
            )
        summaries: list[dict[str, Any]] = []
        if self.results_dir.is_dir():
            for path in sorted(self.results_dir.glob("*.json")):
                wrapper = self._read_json_file(path)
                envelope = self._verify_result_wrapper(
                    wrapper, path=path, expected_id=wrapper.get("resultId")
                )
                result_contract = wrapper.get("contract")
                if contract is not None and result_contract != contract:
                    continue
                if envelope.get("requestRef") != request_ref:
                    continue
                findings = envelope.get("findings")
                findings_list = findings if isinstance(findings, list) else []
                limitations = envelope.get("limitations")
                summaries.append(
                    {
                        "resultId": wrapper.get("resultId"),
                        "resultRef": wrapper.get("resultId"),
                        "contract": result_contract,
                        "requestRef": request_ref,
                        "outcome": envelope.get("outcome"),
                        "findingCount": len(findings_list),
                        "limitations": list(limitations) if isinstance(limitations, list) else [],
                        "sealedAt": envelope.get("sealedAt"),
                        "payloadSha256": envelope.get("payloadSha256"),
                    }
                )
        summaries.sort(key=lambda item: (str(item.get("sealedAt") or ""), str(item.get("resultId") or "")))
        return {
            "ok": True,
            "requestRef": request_ref,
            "contract": contract,
            "count": len(summaries),
            "results": summaries,
        }

    # ---- evidence artifacts -----------------------------------------------------
    def _evidence_path(self, evidence_id: str) -> Path:
        if not isinstance(evidence_id, str) or not _EVIDENCE_ID_RE.match(evidence_id):
            raise EngineError(
                "E_ARTIFACT_ID",
                f"invalid evidence id: {evidence_id!r}",
                details={"evidenceId": evidence_id},
                exit_code=2,
            )
        return self.evidence_dir / f"{evidence_id}.json"

    @staticmethod
    def _immutable_evidence_view(record: Mapping[str, Any]) -> dict[str, Any]:
        return {
            "evidenceId": record.get("evidenceId"),
            "locator": record.get("locator"),
            "locatorNormalized": record.get("locatorNormalized"),
            "rung": record.get("rung"),
            "snippet": record.get("snippet"),
            "snippetSha256": record.get("snippetSha256"),
            "contentSha256": record.get("contentSha256"),
            "acquisition": record.get("acquisition"),
            "acquiredAt": record.get("acquiredAt"),
            "acquiredAtEpoch": record.get("acquiredAtEpoch"),
        }

    def _verify_evidence_record(self, record: Mapping[str, Any], *, path: Path, expected_id: str | None = None) -> dict[str, Any]:
        def fail(reason: str) -> EngineError:
            return EngineError(
                "E_ARTIFACT_INTEGRITY",
                f"evidence artifact integrity check failed: {reason}",
                details={"path": str(path), "reason": reason},
                exit_code=1,
            )

        if record.get("recordVersion") != RECORD_VERSION or record.get("recordType") != "source-evidence":
            raise fail("invalid record header")
        evidence_id = record.get("evidenceId")
        if not isinstance(evidence_id, str) or not _EVIDENCE_ID_RE.match(evidence_id):
            raise fail("invalid evidenceId")
        if expected_id is not None and evidence_id != expected_id:
            raise fail("evidenceId does not match requested id")
        immutable = self._immutable_evidence_view(record)
        immutable_sha = schema.canonical_digest(immutable)
        if record.get("immutableSha256") != immutable_sha:
            raise fail("immutableSha256 mismatch")
        state = record.get("state")
        history = record.get("stateHistory")
        if state not in _EVIDENCE_STATE_INDEX or not isinstance(history, list) or not history:
            raise fail("invalid state history")
        indices: list[int] = []
        for item in history:
            if not isinstance(item, dict) or item.get("state") not in _EVIDENCE_STATE_INDEX:
                raise fail("invalid state history entry")
            indices.append(_EVIDENCE_STATE_INDEX[item["state"]])
        if history[0].get("state") != "source-acquired" or history[-1].get("state") != state:
            raise fail("state history does not match current state")
        if indices != sorted(indices) or len(set(indices)) != len(indices):
            raise fail("state history transitions are not monotonic")
        return copy.deepcopy(dict(record))

    def _create_evidence_record(
        self,
        *,
        locator: str,
        rung: str,
        snippet: str,
        context: Mapping[str, Any] | None,
        content_sha256: str | None,
    ) -> tuple[dict[str, Any], bool]:
        if not isinstance(locator, str) or not locator.strip():
            raise EngineError("E_CONTRACT_INVALID", "locator must be a non-empty string", exit_code=2)
        if rung not in schema.ALLOWED_RUNGS:
            raise EngineError("E_CONTRACT_INVALID", f"unknown source rung: {rung!r}", exit_code=2)
        if not isinstance(snippet, str) or not snippet.strip():
            raise EngineError("E_CONTRACT_INVALID", "evidence snippet must be non-empty", exit_code=2)
        if context is not None and not isinstance(context, Mapping):
            raise EngineError("E_CONTRACT_INVALID", "acquisition context must be an object", exit_code=2)
        context_copy = copy.deepcopy(dict(context or {}))
        schema.canonical_json(context_copy)  # reject non-JSON/non-finite context
        normalized = _normalize_locator(locator)
        snippet_sha = hashlib.sha256(snippet.encode("utf-8")).hexdigest()
        fingerprint = content_sha256 if content_sha256 is not None else snippet_sha
        evidence_id = _evidence_id(normalized, rung, fingerprint)
        epoch = _now_epoch(self.clock)
        acquired_at = _iso_from_epoch(epoch)
        immutable = {
            "evidenceId": evidence_id,
            "locator": locator,
            "locatorNormalized": normalized,
            "rung": rung,
            "snippet": snippet,
            "snippetSha256": snippet_sha,
            "contentSha256": content_sha256,
            "acquisition": context_copy,
            "acquiredAt": acquired_at,
            "acquiredAtEpoch": epoch,
        }
        record = {
            "recordVersion": RECORD_VERSION,
            "recordType": "source-evidence",
            **immutable,
            "state": "source-acquired",
            "stateHistory": [{"state": "source-acquired", "at": acquired_at}],
            "immutableSha256": schema.canonical_digest(immutable),
        }
        path = self._evidence_path(evidence_id)
        created = self._write_new(path, record)
        if not created:
            existing = self._read_json_file(path)
            record = self._verify_evidence_record(existing, path=path, expected_id=evidence_id)
        else:
            self._verify_evidence_record(record, path=path, expected_id=evidence_id)
        return record, created

    @staticmethod
    def _evidence_summary(record: Mapping[str, Any], *, already_known: bool, created: bool | None = None) -> dict[str, Any]:
        summary: dict[str, Any] = {
            "ok": True,
            "evidenceId": record["evidenceId"],
            "evidenceRef": record["evidenceId"],
            "locator": record["locator"],
            "locatorNormalized": record["locatorNormalized"],
            "rung": record["rung"],
            "snippetSha256": record["snippetSha256"],
            "contentSha256": record.get("contentSha256"),
            "state": record["state"],
            "acquiredAt": record["acquiredAt"],
            "alreadyKnownRef": already_known,
            "deterministicDedupOnly": True,
        }
        if created is not None:
            summary["created"] = created
        return summary

    def register_source_evidence(
        self,
        proposal: Mapping[str, Any],
        *,
        context: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        if not isinstance(proposal, Mapping):
            raise EngineError("E_CONTRACT_INVALID", "evidence proposal must be an object", exit_code=2)
        validation_result = schema.validate_draft(dict(proposal), "source-evidence", guide=self.guide)
        if not validation_result["ok"]:
            raise EngineError(
                "E_CONTRACT_INVALID",
                "source-evidence proposal validation failed",
                details={"errors": validation_result["errors"]},
                exit_code=1,
            )
        record, created = self._create_evidence_record(
            locator=proposal["locator"],
            rung=proposal["rung"],
            snippet=proposal["snippet"],
            context=context,
            content_sha256=None,
        )
        return self._evidence_summary(record, already_known=not created, created=created)

    def get_evidence(self, evidence_id: str) -> dict[str, Any]:
        path = self._evidence_path(evidence_id)
        record = self._read_json_file(path)
        return self._verify_evidence_record(record, path=path, expected_id=evidence_id)

    def get_evidence_summary(self, evidence_id: str) -> dict[str, Any]:
        record = self.get_evidence(evidence_id)
        summary = self._evidence_summary(record, already_known=True)
        summary.pop("ok", None)
        return summary

    def _all_evidence_records(self) -> list[dict[str, Any]]:
        if not self.evidence_dir.is_dir():
            return []
        records: list[dict[str, Any]] = []
        for path in sorted(self.evidence_dir.glob("ev_*.json")):
            raw = self._read_json_file(path)
            records.append(self._verify_evidence_record(raw, path=path, expected_id=path.stem))
        return records

    def find_evidence_by_locator(
        self,
        locator: str,
        *,
        rung: str | None = None,
    ) -> dict[str, Any]:
        if not isinstance(locator, str) or not locator.strip():
            raise EngineError("E_CONTRACT_INVALID", "locator must be a non-empty string", exit_code=2)
        if rung is not None and rung not in schema.ALLOWED_RUNGS:
            raise EngineError("E_CONTRACT_INVALID", f"unknown source rung: {rung!r}", exit_code=2)
        normalized = _normalize_locator(locator)
        results = []
        for record in self._all_evidence_records():
            if record.get("locatorNormalized") != normalized:
                continue
            if rung is not None and record.get("rung") != rung:
                continue
            results.append(
                {
                    "evidenceId": record["evidenceId"],
                    "evidenceRef": record["evidenceId"],
                    "locator": record["locator"],
                    "rung": record["rung"],
                    "state": record["state"],
                    "acquiredAt": record["acquiredAt"],
                    "snippetSha256": record["snippetSha256"],
                    "contentSha256": record.get("contentSha256"),
                }
            )
        results.sort(key=lambda item: (item["acquiredAt"], item["evidenceId"]))
        return {
            "ok": True,
            "locator": locator,
            "locatorNormalized": normalized,
            "rung": rung,
            "total": len(results),
            "results": results,
        }

    def record_evidence_state(
        self,
        evidence_id: str,
        state: str,
        *,
        note: str | None = None,
    ) -> dict[str, Any]:
        if state not in _EVIDENCE_STATE_INDEX:
            raise EngineError(
                "E_EVIDENCE_STATE",
                f"unknown evidence state: {state!r}",
                details={"allowedStates": list(EVIDENCE_STATES)},
                exit_code=2,
            )
        if note is not None and not isinstance(note, str):
            raise EngineError("E_EVIDENCE_STATE", "note must be a string or null", exit_code=2)
        path = self._evidence_path(evidence_id)
        record = self._verify_evidence_record(self._read_json_file(path), path=path, expected_id=evidence_id)
        current = record["state"]
        current_index = _EVIDENCE_STATE_INDEX[current]
        target_index = _EVIDENCE_STATE_INDEX[state]
        if target_index < current_index:
            raise EngineError(
                "E_EVIDENCE_STATE",
                "evidence state cannot move backwards",
                details={"current": current, "requested": state},
                exit_code=1,
            )
        if target_index == current_index:
            return {
                "ok": True,
                "evidenceId": evidence_id,
                "state": current,
                "stateHistory": copy.deepcopy(record["stateHistory"]),
                "updated": False,
            }
        now_iso = _iso_from_epoch(_now_epoch(self.clock))
        entry: dict[str, Any] = {"state": state, "at": now_iso}
        if note is not None:
            entry["note"] = note
        updated_record = copy.deepcopy(record)
        updated_record["state"] = state
        updated_record["stateHistory"].append(entry)
        # Immutable content fields must remain byte-for-byte identical.
        if self._immutable_evidence_view(updated_record) != self._immutable_evidence_view(record):
            raise EngineError("E_ARTIFACT_INTEGRITY", "evidence state update mutated immutable fields", exit_code=1)
        self._verify_evidence_record(updated_record, path=path, expected_id=evidence_id)
        self._replace_atomic(path, updated_record)
        return {
            "ok": True,
            "evidenceId": evidence_id,
            "state": state,
            "stateHistory": copy.deepcopy(updated_record["stateHistory"]),
            "updated": True,
        }

    def acquire_source(
        self,
        locator: str,
        rung: str,
        fetcher: Callable[[str], str | bytes],
        *,
        refresh: bool = False,
        max_age_seconds: float | None = None,
        context: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        if not isinstance(locator, str) or not locator.strip():
            raise EngineError("E_CONTRACT_INVALID", "locator must be a non-empty string", exit_code=2)
        if rung not in schema.ALLOWED_RUNGS:
            raise EngineError("E_CONTRACT_INVALID", f"unknown source rung: {rung!r}", exit_code=2)
        if not callable(fetcher):
            raise EngineError("E_CONTRACT_INVALID", "fetcher must be callable", exit_code=2)
        if max_age_seconds is not None:
            if isinstance(max_age_seconds, bool) or not isinstance(max_age_seconds, (int, float)) or max_age_seconds < 0:
                raise EngineError("E_CONTRACT_INVALID", "max_age_seconds must be non-negative or null", exit_code=2)
        normalized = _normalize_locator(locator)
        now = _now_epoch(self.clock)
        existing_records = [
            record
            for record in self._all_evidence_records()
            if record.get("locatorNormalized") == normalized and record.get("rung") == rung
        ]
        existing_records.sort(key=lambda item: (item.get("acquiredAtEpoch", 0.0), item["evidenceId"]), reverse=True)
        if existing_records and not refresh:
            newest = existing_records[0]
            age = max(0.0, now - float(newest.get("acquiredAtEpoch", 0.0)))
            if max_age_seconds is None or age <= float(max_age_seconds):
                summary = self._evidence_summary(newest, already_known=True)
                summary["downloaded"] = False
                return summary
        try:
            raw = fetcher(locator)
        except Exception as exc:
            raise EngineError(
                "E_SOURCE_FETCH",
                f"source acquisition failed: {exc}",
                details={"locator": locator, "reason": str(exc)},
                exit_code=1,
            ) from exc
        if isinstance(raw, bytes):
            content_sha = hashlib.sha256(raw).hexdigest()
            text = raw.decode("utf-8", errors="replace")
            content_length = len(raw)
        elif isinstance(raw, str):
            content_sha = hashlib.sha256(raw.encode("utf-8")).hexdigest()
            text = raw
            content_length = len(raw.encode("utf-8"))
        else:
            raise EngineError(
                "E_SOURCE_FETCH",
                "fetcher returned unsupported content type",
                details={"type": type(raw).__name__},
                exit_code=1,
            )
        snippet_limit = self.config.runtime.lookup_snippet_chars
        snippet = text[:snippet_limit]
        if not snippet.strip():
            raise EngineError("E_SOURCE_FETCH", "fetched source is empty", details={"locator": locator}, exit_code=1)
        merged_context = dict(context or {})
        merged_context.setdefault("contentSha256", content_sha)
        merged_context.setdefault("contentLength", content_length)
        record, created = self._create_evidence_record(
            locator=locator,
            rung=rung,
            snippet=snippet,
            context=merged_context,
            content_sha256=content_sha,
        )
        summary = self._evidence_summary(record, already_known=not created, created=created)
        summary["downloaded"] = True
        return summary
