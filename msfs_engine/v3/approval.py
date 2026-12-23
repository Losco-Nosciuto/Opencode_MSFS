"""V3.6 deterministic native-Form approval sessions.

Operational consent channel for OpenCode Desktop; TTY remains available.
This is not an OS security boundary against same-user shell/API processes.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import hmac
import json
import secrets
import sqlite3
from pathlib import Path
from typing import Any

from ..errors import EngineError
from . import store, write
from .canonical import canonical_json

DEFAULT_APPROVAL_TTL_SECONDS = 15 * 60


def _now(now: _dt.datetime | None = None) -> _dt.datetime:
    return now or _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0)


def _iso(v: _dt.datetime) -> str:
    return v.replace(microsecond=0).isoformat()


def _parse(v: str) -> _dt.datetime:
    return _dt.datetime.fromisoformat(v)


def _err(code: str, message: str, **details: Any) -> EngineError:
    return EngineError(code, message, details=details)


def _token(row: sqlite3.Row | dict[str, Any], action: str) -> str:
    aid = row["approval_id"]
    nonce = row["nonce"]
    mac = hmac.new(str(nonce).encode(), f"{aid}:{action}".encode(), hashlib.sha256).hexdigest()[:32]
    return f"v1:{aid}:{action}:{mac}"


def _matches(answer: Any, row: sqlite3.Row | dict[str, Any], action: str) -> bool:
    return isinstance(answer, str) and hmac.compare_digest(answer, _token(row, action))


def _operations(conn: sqlite3.Connection, proposal_id: str) -> list[dict[str, Any]]:
    row = conn.execute("SELECT payload_json FROM write_grants WHERE grant_id=?", (proposal_id,)).fetchone()
    if row is None:
        raise _err("E_PROPOSAL_NOT_FOUND", "proposal not found", proposalId=proposal_id)
    payload = json.loads(row["payload_json"])
    out = []
    for i, op in enumerate(payload.get("operations") or []):
        out.append({
            "index": i,
            "op": op.get("op"),
            "entryId": op.get("entryId") or (op.get("entry") or {}).get("id"),
            "category": op.get("category"),
            "title": (op.get("entry") or {}).get("title"),
            "summary": payload.get("summary"),
        })
    return out


def _next_question(row: sqlite3.Row, ops: list[dict[str, Any]]) -> dict[str, Any] | None:
    aid = row["approval_id"]
    status = row["status"]
    if status == "awaiting_form":
        return {
            "kind": "initial",
            "titleKey": "approval.title",
            "descriptionKey": "approval.description",
            "options": {
                "approve_all": _token(row, "approve_all"),
                "single_entry": _token(row, "single_entry"),
                "deny": _token(row, "deny"),
            },
            "operationCount": len(ops),
            "summary": ops[0]["summary"] if ops else "",
        }
    if status == "selecting" and row["current_index"] < len(ops):
        idx = int(row["current_index"])
        op = ops[idx]
        return {
            "kind": "operation",
            "index": idx,
            "total": len(ops),
            "operation": op,
            "titleKey": "approval.operation.title",
            "descriptionKey": "approval.operation.description",
            "options": {
                "approve": _token(row, f"approve_op_{idx}"),
                "deny": _token(row, f"deny_op_{idx}"),
            },
        }
    return None


def _serialize(conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    ops = _operations(conn, row["proposal_id"])
    return {
        "ok": True,
        "approvalId": row["approval_id"],
        "proposalId": row["proposal_id"],
        "batchDigest": row["batch_digest"],
        "sessionId": row["session_id"],
        "projectRoot": row["project_root"],
        "status": row["status"],
        "formId": row["form_id"],
        "currentIndex": row["current_index"],
        "operationCount": len(ops),
        "operations": ops,
        "expiresAt": row["expires_at"],
        "receiptId": row["receipt_id"],
        "clarification": row["clarification"],
        "question": _next_question(row, ops),
    }


def _apply_outcome(db: Path, proposal_id: str, approval_id: str, indexes: list[int] | None, current: _dt.datetime, backup_dir: str | Path | None) -> dict[str, Any]:
    try:
        receipt = write.apply_approval_decision(db, proposal_id, approval_id=approval_id, channel="desktop-form", operation_indexes=indexes, now=current, backup_dir=backup_dir)
    except EngineError as exc:
        outcome = store_error_outcome(db, approval_id, exc.code, exc.message, now=current)
        return {"ok": False, "kind": "error", "approvalId": approval_id, "error": {"code": exc.code, "message": exc.message}, "outcome": outcome}
    out = {"ok": True, "kind": "applied", "approvalId": approval_id, "receipt": receipt}
    out["outcome"] = get_outcome(db, approval_id)
    return out


def ensure_approval(
    db_path: str | Path,
    proposal_id: str,
    *,
    session_id: str,
    project_root: str,
    message_id: str | None = None,
    ttl_seconds: int = DEFAULT_APPROVAL_TTL_SECONDS,
    now: _dt.datetime | None = None,
) -> dict[str, Any]:
    if not session_id or not project_root:
        raise _err("E_APPROVAL_CORRELATION", "session and project are required")
    current = _now(now)
    conn = store.connect(write._require_db_file(db_path))
    try:
        store.ensure_schema(conn)
        conn.execute("BEGIN IMMEDIATE")
        try:
            grant = conn.execute("SELECT * FROM write_grants WHERE grant_id=?", (proposal_id,)).fetchone()
            if grant is None:
                raise _err("E_PROPOSAL_NOT_FOUND", "proposal not found", proposalId=proposal_id)
            if grant["session_id"] and grant["session_id"] != session_id:
                raise _err("E_APPROVAL_CORRELATION", "proposal belongs to a different session", proposalId=proposal_id)
            if grant["status"] != "pending" or write._parse_iso(grant["expires_at"]) <= current:
                raise _err("E_PROPOSAL_NOT_PENDING", "proposal is not pending", proposalId=proposal_id)
            active = conn.execute(
                "SELECT * FROM approval_sessions WHERE proposal_id=? AND status IN ('awaiting_form','awaiting_decision','selecting','clarification')",
                (proposal_id,),
            ).fetchone()
            if active is not None:
                if active["session_id"] != session_id or active["project_root"] != project_root:
                    raise _err("E_APPROVAL_CORRELATION", "active approval belongs to another session/project", approvalId=active["approval_id"])
                if active["status"] == "awaiting_form" and active["form_id"] is None:
                    out = _serialize(conn, active)
                    conn.execute("ROLLBACK")
                    return out
                out = _serialize(conn, active)
                conn.execute("ROLLBACK")
                return out
            previous = conn.execute("SELECT * FROM approval_sessions WHERE proposal_id=? ORDER BY created_at DESC LIMIT 1", (proposal_id,)).fetchone()
            if previous is not None and (previous["status"] in ("applied", "denied", "superseded")):
                raise _err("E_APPROVAL_INVALID_STATE", "proposal approval is already settled", status=previous["status"])
            if previous is not None and (previous["session_id"] != session_id or previous["project_root"] != project_root):
                raise _err("E_APPROVAL_CORRELATION", "previous approval belongs to another session/project")
            aid = "apr_" + secrets.token_hex(12)
            nonce = secrets.token_urlsafe(24)
            expires = min(_parse(grant["expires_at"]), current + _dt.timedelta(seconds=int(ttl_seconds)))
            conn.execute(
                "INSERT INTO approval_sessions(approval_id, proposal_id, batch_digest, session_id, project_root, message_id, nonce, status, form_id, current_index, expires_at, created_at, updated_at, clarification, receipt_id) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, 'awaiting_form', NULL, 0, ?, ?, ?, NULL, NULL)",
                (aid, proposal_id, grant["batch_digest"], session_id, project_root, message_id, nonce, _iso(expires), _iso(current), _iso(current)),
            )
            row = conn.execute("SELECT * FROM approval_sessions WHERE approval_id=?", (aid,)).fetchone()
            out = _serialize(conn, row)
            conn.execute("COMMIT")
            return out
        except Exception:
            try: conn.execute("ROLLBACK")
            except sqlite3.Error: pass
            raise
    finally:
        conn.close()


def sync_approvals(
    db_path: str | Path,
    *,
    session_id: str,
    project_root: str,
    now: _dt.datetime | None = None,
) -> dict[str, Any]:
    """Create/reconcile approval sessions for all pending proposals of this session."""
    current = _now(now)
    db = write._require_db_file(db_path)
    conn = store.connect(db, readonly=True)
    try:
        store._require_readable_schema(conn)
        rows = conn.execute(
            "SELECT grant_id FROM write_grants WHERE session_id=? AND status='pending' ORDER BY created_at",
            (session_id,),
        ).fetchall()
    finally:
        conn.close()
    sessions = []
    for r in rows:
        sessions.append(ensure_approval(db, r["grant_id"], session_id=session_id, project_root=project_root, now=current))
    return {"ok": True, "sessionId": session_id, "projectRoot": project_root, "sessions": sessions, "outcomes": pending_outcomes(db, session_id=session_id)}


def attach_form(db_path: str | Path, approval_id: str, *, form_id: str, session_id: str, now: _dt.datetime | None = None) -> dict[str, Any]:
    current = _now(now)
    conn = store.connect(write._require_db_file(db_path))
    try:
        store.ensure_schema(conn)
        conn.execute("BEGIN IMMEDIATE")
        try:
            row = conn.execute("SELECT * FROM approval_sessions WHERE approval_id=?", (approval_id,)).fetchone()
            if row is None:
                raise _err("E_APPROVAL_NOT_FOUND", "approval session not found")
            if row["session_id"] != session_id:
                raise _err("E_APPROVAL_CORRELATION", "form session does not match approval session")
            if row["status"] not in ("awaiting_form", "selecting"):
                raise _err("E_APPROVAL_INVALID_STATE", "approval is not waiting for a form", status=row["status"])
            if row["form_id"] and row["form_id"] != form_id:
                raise _err("E_APPROVAL_FORM_MISMATCH", "approval already has a form")
            new_status = 'selecting' if row["status"] == 'selecting' else 'awaiting_decision'
            conn.execute("UPDATE approval_sessions SET form_id=?, status=?, updated_at=? WHERE approval_id=?", (form_id, new_status, _iso(current), approval_id))
            row = conn.execute("SELECT * FROM approval_sessions WHERE approval_id=?", (approval_id,)).fetchone()
            out = _serialize(conn, row)
            conn.execute("COMMIT")
            return out
        except Exception:
            try: conn.execute("ROLLBACK")
            except sqlite3.Error: pass
            raise
    finally:
        conn.close()


def invalidate_form(db_path: str | Path, approval_id: str, *, form_id: str, now: _dt.datetime | None = None) -> dict[str, Any]:
    current = _now(now)
    conn = store.connect(write._require_db_file(db_path))
    try:
        store.ensure_schema(conn)
        conn.execute("BEGIN IMMEDIATE")
        try:
            row = conn.execute("SELECT * FROM approval_sessions WHERE approval_id=?", (approval_id,)).fetchone()
            if row is None:
                raise _err("E_APPROVAL_NOT_FOUND", "approval session not found")
            if row["form_id"] != form_id or row["status"] not in ("awaiting_decision", "selecting"):
                raise _err("E_APPROVAL_INVALID_STATE", "form is not the active approval form")
            conn.execute("UPDATE approval_sessions SET status='invalidated', form_id=NULL, updated_at=? WHERE approval_id=?", (_iso(current), approval_id))
            out = _serialize(conn, conn.execute("SELECT * FROM approval_sessions WHERE approval_id=?", (approval_id,)).fetchone())
            conn.execute("COMMIT")
            return out
        except Exception:
            try: conn.execute("ROLLBACK")
            except sqlite3.Error: pass
            raise
    finally:
        conn.close()


def _deny_in_conn(conn: sqlite3.Connection, row: sqlite3.Row, current: _dt.datetime) -> None:
    grant = conn.execute("SELECT * FROM write_grants WHERE grant_id=?", (row["proposal_id"],)).fetchone()
    if grant is None:
        raise _err("E_PROPOSAL_NOT_FOUND", "proposal not found")
    if grant["status"] == "consumed":
        raise _err("E_APPROVAL_STALE", "proposal was already consumed")
    if grant["status"] == "pending":
        conn.execute("UPDATE write_grants SET status='revoked', consumed_at=NULL, receipt_id=NULL WHERE grant_id=?", (row["proposal_id"],))
    conn.execute("UPDATE approval_sessions SET status='denied', form_id=NULL, updated_at=? WHERE approval_id=?", (_iso(current), row["approval_id"]))


def answer_approval(
    db_path: str | Path,
    approval_id: str,
    *,
    form_id: str,
    answer: str | None = None,
    cancelled: bool = False,
    now: _dt.datetime | None = None,
    backup_dir: str | Path | None = None,
) -> dict[str, Any]:
    current = _now(now)
    db = write._require_db_file(db_path)
    conn = store.connect(db)
    try:
        store.ensure_schema(conn)
        conn.execute("BEGIN IMMEDIATE")
        try:
            row = conn.execute("SELECT * FROM approval_sessions WHERE approval_id=?", (approval_id,)).fetchone()
            if row is None:
                raise _err("E_APPROVAL_NOT_FOUND", "approval session not found")
            if row["form_id"] != form_id or row["status"] not in ("awaiting_decision", "selecting"):
                raise _err("E_APPROVAL_INVALID_STATE", "form is not active for this approval", status=row["status"])
            if _parse(row["expires_at"]) <= current:
                conn.execute("UPDATE approval_sessions SET status='expired', form_id=NULL, updated_at=? WHERE approval_id=?", (_iso(current), approval_id))
                conn.execute("COMMIT")
                out = {"ok": False, "kind": "expired", "approvalId": approval_id}; out["outcome"] = get_outcome(db, approval_id); return out
            if cancelled:
                conn.execute("UPDATE approval_sessions SET status='cancelled', form_id=NULL, updated_at=? WHERE approval_id=?", (_iso(current), approval_id))
                out = _serialize(conn, conn.execute("SELECT * FROM approval_sessions WHERE approval_id=?", (approval_id,)).fetchone())
                conn.execute("COMMIT")
                out["kind"] = "cancelled"; out["outcome"] = get_outcome(db, approval_id)
                return out
            ops = _operations(conn, row["proposal_id"])
            idx = int(row["current_index"])
            if row["status"] == "awaiting_decision":
                if _matches(answer, row, "approve_all"):
                    conn.execute("ROLLBACK")
                    return _apply_outcome(db, row["proposal_id"], approval_id, None, current, backup_dir)
                if _matches(answer, row, "deny"):
                    _deny_in_conn(conn, row, current)
                    conn.execute("COMMIT")
                    out = {"ok": True, "kind": "denied", "approvalId": approval_id}; out["outcome"] = get_outcome(db, approval_id); return out
                if _matches(answer, row, "single_entry"):
                    if not ops:
                        _deny_in_conn(conn, row, current); conn.execute("COMMIT"); out = {"ok": True, "kind": "denied", "approvalId": approval_id}; out["outcome"] = get_outcome(db, approval_id); return out
                    conn.execute("UPDATE approval_sessions SET status='selecting', current_index=0, form_id=NULL, updated_at=? WHERE approval_id=?", (_iso(current), approval_id))
                    out = _serialize(conn, conn.execute("SELECT * FROM approval_sessions WHERE approval_id=?", (approval_id,)).fetchone())
                    conn.execute("COMMIT")
                    out["kind"] = "next_question"
                    return out
                text = str(answer or "")
                conn.execute("UPDATE approval_sessions SET status='clarification', clarification=?, form_id=NULL, updated_at=? WHERE approval_id=?", (text, _iso(current), approval_id))
                out = _serialize(conn, conn.execute("SELECT * FROM approval_sessions WHERE approval_id=?", (approval_id,)).fetchone())
                conn.execute("COMMIT")
                out["kind"] = "open_question"
                out["text"] = text
                return out
            # selecting: per-operation answer
            if row["status"] != "selecting" or idx >= len(ops):
                raise _err("E_APPROVAL_INVALID_STATE", "approval is not selecting operations")
            approve_ok = _matches(answer, row, f"approve_op_{idx}")
            deny_ok = _matches(answer, row, f"deny_op_{idx}")
            if not approve_ok and not deny_ok:
                text = str(answer or "")
                conn.execute("UPDATE approval_sessions SET status='clarification', clarification=?, form_id=NULL, updated_at=? WHERE approval_id=?", (text, _iso(current), approval_id))
                out = _serialize(conn, conn.execute("SELECT * FROM approval_sessions WHERE approval_id=?", (approval_id,)).fetchone())
                conn.execute("COMMIT")
                out["kind"] = "open_question"; out["text"] = text
                return out
            conn.execute(
                "INSERT INTO approval_decisions(approval_id, op_index, decision, decided_at) VALUES (?, ?, ?, ?) ON CONFLICT(approval_id, op_index) DO UPDATE SET decision=excluded.decision, decided_at=excluded.decided_at",
                (approval_id, idx, "approve" if approve_ok else "deny", _iso(current)),
            )
            if idx + 1 < len(ops):
                conn.execute("UPDATE approval_sessions SET status='selecting', current_index=?, form_id=NULL, updated_at=? WHERE approval_id=?", (idx + 1, _iso(current), approval_id))
                out = _serialize(conn, conn.execute("SELECT * FROM approval_sessions WHERE approval_id=?", (approval_id,)).fetchone())
                conn.execute("COMMIT")
                out["kind"] = "next_question"
                return out
            decisions = conn.execute("SELECT op_index, decision FROM approval_decisions WHERE approval_id=? ORDER BY op_index", (approval_id,)).fetchall()
            approved = [int(d["op_index"]) for d in decisions if d["decision"] == "approve"]
            if not approved:
                _deny_in_conn(conn, row, current)
                conn.execute("COMMIT")
                out = {"ok": True, "kind": "denied", "approvalId": approval_id}; out["outcome"] = get_outcome(db, approval_id); return out
            conn.execute("UPDATE approval_sessions SET form_id=NULL, updated_at=? WHERE approval_id=?", (_iso(current), approval_id))
            conn.execute("COMMIT")
            out = _apply_outcome(db, row["proposal_id"], approval_id, approved, current, backup_dir)
            if out.get("kind") == "applied":
                out["approvedIndexes"] = approved
            return out
        except Exception:
            try: conn.execute("ROLLBACK")
            except sqlite3.Error: pass
            raise
    finally:
        conn.close()


# --- V3.6.1 engine-sourced approval outcome ---------------------------------

def _op_title(conn: sqlite3.Connection, op: dict[str, Any]) -> tuple[str | None, str | None]:
    entry_id = op.get("entryId") or (op.get("entry") or {}).get("id")
    title = (op.get("entry") or {}).get("title") or (op.get("changes") or {}).get("title")
    if op.get("op") == "entry.update" and entry_id:
        try:
            row = conn.execute("SELECT raw_json FROM entries WHERE id=?", (entry_id,)).fetchone()
            if row is not None:
                title = json.loads(row["raw_json"]).get("title") or title
        except Exception:
            pass
    return entry_id, title


def _ops_detail(conn: sqlite3.Connection, proposal_id: str, indexes: list[int] | None = None, receipt_ops: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    row = conn.execute("SELECT payload_json FROM write_grants WHERE grant_id=?", (proposal_id,)).fetchone()
    payload = json.loads(row["payload_json"]) if row else {"operations": []}
    raw_ops = payload.get("operations") or []
    wanted = list(range(len(raw_ops))) if indexes is None else indexes
    details = []
    for pos, idx in enumerate(wanted):
        if idx < 0 or idx >= len(raw_ops):
            continue
        op = raw_ops[idx]
        entry_id, title = _op_title(conn, op)
        item: dict[str, Any] = {"index": idx, "op": op.get("op"), "entryId": entry_id, "title": title}
        if receipt_ops and pos < len(receipt_ops) and isinstance(receipt_ops[pos], dict):
            if receipt_ops[pos].get("revision") is not None:
                item["revision"] = receipt_ops[pos]["revision"]
        details.append(item)
    return details


def get_outcome(db_path: str | Path, approval_id: str) -> dict[str, Any]:
    conn = store.connect(write._require_db_file(db_path), readonly=True)
    try:
        store._require_readable_schema(conn)
        row = conn.execute("SELECT * FROM approval_sessions WHERE approval_id=?", (approval_id,)).fetchone()
        if row is None:
            raise _err("E_APPROVAL_NOT_FOUND", "approval session not found")
        if row["outcome_json"]:
            stored = json.loads(row["outcome_json"])
            if isinstance(stored, dict) and stored.get("kind"):
                return stored
        status = row["status"]
        kind_map = {"applied": "applied", "denied": "denied", "cancelled": "cancelled", "expired": "expired", "invalidated": "invalidated", "superseded": "error"}
        kind = kind_map.get(status, "error" if status != "superseded" else "error")
        applied = status == "applied"
        receipt_id = None
        edition = None
        receipt_ops = None
        applied_indexes = None
        applied_digest = None
        if applied and row["receipt_id"]:
            receipt = conn.execute("SELECT * FROM receipts WHERE receipt_id=?", (row["receipt_id"],)).fetchone()
            if receipt is not None:
                res = json.loads(receipt["result_json"])
                receipt_id = receipt["receipt_id"]
                edition = receipt["edition_number"]
                receipt_ops = res.get("operations")
                applied_indexes = res.get("appliedOperationIndexes")
                applied_digest = receipt["batch_digest"]
        decisions = conn.execute("SELECT op_index, decision FROM approval_decisions WHERE approval_id=? ORDER BY op_index", (approval_id,)).fetchall()
        denied_indexes = [int(d["op_index"]) for d in decisions if d["decision"] == "deny"]
        if status == "denied":
            denied_indexes = list(range(len(_operations(conn, row["proposal_id"]))))
        applied_ops = _ops_detail(conn, row["proposal_id"], applied_indexes, receipt_ops) if applied else []
        denied_ops = _ops_detail(conn, row["proposal_id"], denied_indexes) if denied_indexes else []
        error = None
        if status == "superseded":
            error = {"code": "E_APPROVAL_STALE", "message": "proposal was already consumed by another channel"}
        outcome = {
            "outcomeId": "out_" + hashlib.sha256(f"{approval_id}:{status}:{receipt_id or ''}".encode()).hexdigest()[:24],
            "approvalId": approval_id,
            "proposalId": row["proposal_id"],
            "sessionId": row["session_id"],
            "originalDigest": row["batch_digest"],
            "kind": kind,
            "applied": applied,
            "cacheChanged": applied,
            "receiptId": receipt_id,
            "editionNumber": edition,
            "appliedDigest": applied_digest,
            "appliedOperations": applied_ops,
            "deniedOperations": denied_ops,
            "error": error,
            "delivered": bool(row["outcome_delivered"]),
        }
        outcome["messageId"] = "msg_" + hashlib.sha256(("msfs-approval-outcome:" + outcome["outcomeId"]).encode()).hexdigest()[:24]
        return outcome
    finally:
        conn.close()


def store_error_outcome(db_path: str | Path, approval_id: str, code: str, message: str, now: _dt.datetime | None = None) -> dict[str, Any]:
    current = _now(now)
    conn = store.connect(write._require_db_file(db_path))
    try:
        store.ensure_schema(conn)
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM approval_sessions WHERE approval_id=?", (approval_id,)).fetchone()
        if row is None:
            conn.execute("ROLLBACK")
            raise _err("E_APPROVAL_NOT_FOUND", "approval session not found")
        outcome = {
            "outcomeId": "out_" + hashlib.sha256(f"{approval_id}:error:{code}".encode()).hexdigest()[:24],
            "approvalId": approval_id, "proposalId": row["proposal_id"], "sessionId": row["session_id"],
            "originalDigest": row["batch_digest"], "kind": "error", "applied": False, "cacheChanged": False,
            "receiptId": None, "editionNumber": None, "appliedDigest": None,
            "appliedOperations": [], "deniedOperations": [], "error": {"code": code, "message": message},
            "delivered": False,
        }
        outcome["messageId"] = "msg_" + hashlib.sha256(("msfs-approval-outcome:" + outcome["outcomeId"]).encode()).hexdigest()[:24]
        conn.execute("UPDATE approval_sessions SET status='invalidated', form_id=NULL, outcome_json=?, updated_at=? WHERE approval_id=?", (canonical_json(outcome), _iso(current), approval_id))
        conn.execute("COMMIT")
        return outcome
    finally:
        conn.close()


def mark_outcome_delivered(db_path: str | Path, approval_id: str) -> dict[str, Any]:
    conn = store.connect(write._require_db_file(db_path))
    try:
        store.ensure_schema(conn)
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT outcome_delivered FROM approval_sessions WHERE approval_id=?", (approval_id,)).fetchone()
        if row is None:
            conn.execute("ROLLBACK")
            raise _err("E_APPROVAL_NOT_FOUND", "approval session not found")
        conn.execute("UPDATE approval_sessions SET outcome_delivered=1 WHERE approval_id=?", (approval_id,))
        conn.execute("COMMIT")
        return {"ok": True, "approvalId": approval_id, "outcomeDelivered": True}
    finally:
        conn.close()


def pending_outcomes(db_path: str | Path, *, session_id: str) -> list[dict[str, Any]]:
    conn = store.connect(write._require_db_file(db_path), readonly=True)
    try:
        store._require_readable_schema(conn)
        rows = conn.execute(
            "SELECT approval_id FROM approval_sessions WHERE session_id=? AND outcome_delivered=0 AND status IN ('applied','denied','cancelled','expired','invalidated','superseded')",
            (session_id,),
        ).fetchall()
    finally:
        conn.close()
    return [get_outcome(db_path, r["approval_id"]) for r in rows]
