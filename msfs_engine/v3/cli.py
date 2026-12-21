"""Administrative CLI for the OpenCode MSFS V3 knowledge store (V3-2).

Development invocation:

    python -m msfs_engine.v3 knowledge info --db knowledge.sqlite

The surface is read-only lookup/import/export plus the separate administrative
proposal/approval channel. Agent-facing tools are added only in V3-4; approval
is never exposed as an agent tool.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

from ..errors import EngineError
from ..jsonutil import StrictJSONError, loads_strict
from ..receipts import dumps
from . import store, write


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:  # pragma: no cover - exercised via CLI
        raise EngineError(
            "E_V3_CLI_ARGUMENT",
            message,
            details={"usage": self.format_usage().strip()},
            exit_code=2,
        )


def _path(value: str) -> Path:
    return Path(os.path.expanduser(value)).resolve(strict=False)


def _resolve_db_arg(args: argparse.Namespace) -> Path:
    return _path(args.db)


def _cmd_import(args: argparse.Namespace) -> dict[str, Any]:
    return store.import_cache_json(_path(args.json), _resolve_db_arg(args), dry_run=bool(args.dry_run))


def _cmd_export(args: argparse.Namespace) -> dict[str, Any]:
    db = _resolve_db_arg(args)
    if args.all:
        document = store.export_db(db, kind="all")
    elif args.category is not None:
        document = store.export_db(db, kind="category", category=args.category)
    else:
        document = store.export_db(db, kind="entry", entry_id=args.entry)
    encoded = json.dumps(document, ensure_ascii=False, indent=None if args.compact else 2, allow_nan=False)
    if args.output:
        target = _path(args.output)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".tmp-v3")
        tmp.write_text(encoded + "\n", encoding="utf-8")
        os.replace(tmp, target)
        return {"ok": True, "exportKind": args.kind, "output": str(target)}
    print(encoded)
    return {"ok": True, "exportKind": args.kind, "output": "stdout"}


def _cmd_validate(args: argparse.Namespace) -> dict[str, Any]:
    report = store.validate_database(_resolve_db_arg(args))
    if not report.get("ok"):
        raise EngineError(
            "E_KNOWLEDGE_VALIDATION",
            "knowledge database validation failed",
            details=report,
            exit_code=1,
        )
    return report


def _cmd_info(args: argparse.Namespace) -> dict[str, Any]:
    return store.info_db(_resolve_db_arg(args))


def _cmd_search(args: argparse.Namespace) -> dict[str, Any]:
    return store.search_db(
        _resolve_db_arg(args),
        query=args.query or "",
        category=args.category,
        tag=args.tag,
        status=args.status,
        kind=args.kind,
        limit=args.limit,
        offset=args.offset,
        snippet_chars=args.snippet_chars,
        force_fallback=bool(args.fallback),
    )


def _cmd_get(args: argparse.Namespace) -> dict[str, Any]:
    return store.get_db_entry(_resolve_db_arg(args), args.id)


def _read_json_arg(raw: str, *, label: str) -> Any:
    if raw == "-":
        text = sys.stdin.read()
        source = "stdin"
    else:
        path = _path(raw)
        try:
            text = path.read_text(encoding="utf-8-sig")
        except FileNotFoundError as exc:
            raise EngineError("E_V3_FILE_NOT_FOUND", f"{label} file not found: {path}", details={"path": str(path)}, exit_code=2) from exc
        except OSError as exc:
            raise EngineError("E_V3_FILE_READ", f"cannot read {label} file: {exc}", details={"path": str(path)}, exit_code=2) from exc
        source = str(path)
    try:
        return loads_strict(text)
    except json.JSONDecodeError as exc:
        raise EngineError("E_V3_INVALID_JSON", f"{label} is not valid JSON: {exc.msg}", details={"source": source, "line": exc.lineno, "column": exc.colno}, exit_code=2) from exc
    except StrictJSONError as exc:
        raise EngineError("E_V3_INVALID_JSON", f"{label} is not valid JSON: {exc}", details={"source": source}, exit_code=2) from exc


def _require_interactive_tty() -> None:
    try:
        interactive = sys.stdin.isatty()
    except (AttributeError, OSError):
        interactive = False
    if not interactive:
        raise EngineError(
            "E_APPROVAL_TTY_REQUIRED",
            "administrative confirmation requires an interactive TTY",
            details={"channel": "cli-tty"},
            exit_code=1,
        )


def _review_to_stderr(proposal: dict[str, Any]) -> None:
    payload = proposal["payload"]
    sys.stderr.write("OpenCode MSFS V3 proposal review\n")
    sys.stderr.write(f"proposalId: {proposal['proposalId']}\n")
    sys.stderr.write(f"kind: {proposal['kind']}  status: {proposal['status']}\n")
    sys.stderr.write(f"summary: {proposal['summary']}\n")
    sys.stderr.write(f"digest: {proposal['batchDigest']}\n")
    sys.stderr.write(f"expiresAt: {proposal['expiresAt']}\n")
    for index, op in enumerate(payload.get("operations") or []):
        sys.stderr.write(f"operation[{index}]: {json.dumps(op, ensure_ascii=False)}\n")
    sys.stderr.flush()


def _cmd_submit(args: argparse.Namespace) -> dict[str, Any]:
    payload = _read_json_arg(args.file, label="proposal")
    return write.submit_proposal(_resolve_db_arg(args), payload, ttl_seconds=args.ttl_seconds)


def _cmd_proposals(args: argparse.Namespace) -> dict[str, Any]:
    return write.list_proposals(_resolve_db_arg(args), status=args.status)


def _cmd_review(args: argparse.Namespace) -> dict[str, Any]:
    return write.get_proposal(_resolve_db_arg(args), args.id)


def _cmd_approve(args: argparse.Namespace) -> dict[str, Any]:
    db = _resolve_db_arg(args)
    proposal = write.get_proposal(db, args.id)
    if proposal["status"] == "consumed":
        receipt = write.get_receipt(db, proposal_id=args.id)
        receipt["replayed"] = True
        return receipt
    if proposal["status"] in ("revoked", "expired"):
        return write.approve_proposal(db, args.id, confirmation="")
    _require_interactive_tty()
    _review_to_stderr(proposal)
    expected = write.APPROVAL_PREFIX + proposal["batchDigest"][:12]
    sys.stderr.write(f"Type exactly `{expected}` to approve: ")
    sys.stderr.flush()
    line = sys.stdin.readline()
    if line == "":
        raise EngineError("E_APPROVAL_ABORTED", "no confirmation received", details={"proposalId": args.id})
    confirmation = line.rstrip("\r\n")
    return write.approve_proposal(db, args.id, confirmation=confirmation, channel="cli-tty")


def _cmd_deny(args: argparse.Namespace) -> dict[str, Any]:
    db = _resolve_db_arg(args)
    proposal = write.get_proposal(db, args.id)
    if proposal["status"] == "revoked":
        return write.deny_proposal(db, args.id)
    if proposal["status"] in ("consumed", "expired"):
        return write.deny_proposal(db, args.id)
    _require_interactive_tty()
    _review_to_stderr(proposal)
    sys.stderr.write("Type `DENY` to reject this proposal: ")
    sys.stderr.flush()
    line = sys.stdin.readline()
    if line.rstrip("\r\n") != "DENY":
        raise EngineError("E_APPROVAL_PHRASE", "denial confirmation did not match", details={"proposalId": args.id})
    return write.deny_proposal(db, args.id, note=args.reason)


def _cmd_receipt(args: argparse.Namespace) -> dict[str, Any]:
    return write.get_receipt(
        _resolve_db_arg(args),
        proposal_id=args.proposal,
        receipt_id=args.receipt,
    )


def _cmd_backup(args: argparse.Namespace) -> dict[str, Any]:
    db = _resolve_db_arg(args)
    output = _path(args.output) if args.output else None
    path = store.backup_database(db, output)
    return {"ok": True, "backup": path}


def _cmd_restore(args: argparse.Namespace) -> dict[str, Any]:
    _require_interactive_tty()
    backup_path = _path(args.backup)
    db = _resolve_db_arg(args)
    expected = "RESTORE " + backup_path.name
    sys.stderr.write(f"Restore `{db}` from `{backup_path}`? This can discard later commits.\n")
    sys.stderr.write(f"Type exactly `{expected}` to restore: ")
    sys.stderr.flush()
    line = sys.stdin.readline()
    if line.rstrip("\r\n") != expected:
        raise EngineError("E_APPROVAL_PHRASE", "restore confirmation did not match", details={"backup": str(backup_path)})
    return store.restore_database(backup_path, db)


def build_parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="msfs-engine", description="OpenCode MSFS V3 deterministic knowledge CLI")
    sub = parser.add_subparsers(dest="command", required=True)
    knowledge = sub.add_parser("knowledge", help="knowledge store operations")
    ksub = knowledge.add_subparsers(dest="knowledge_command", required=True)

    p_import = ksub.add_parser("import", help="validate a legacy JSON cache and import it into a new SQLite DB")
    p_import.add_argument("--json", required=True, metavar="PATH", help="source cache JSON")
    p_import.add_argument("--db", required=True, metavar="PATH", help="target knowledge.sqlite (must be new/empty)")
    p_import.add_argument("--dry-run", action="store_true", help="validate only; do not create the database")
    p_import.set_defaults(handler=_cmd_import)

    p_export = ksub.add_parser("export", help="export knowledge as JSON (all, category or entry)")
    p_export.add_argument("--db", required=True, metavar="PATH")
    group = p_export.add_mutually_exclusive_group(required=True)
    group.add_argument("--all", action="store_true", help="complete V2-compatible cache document")
    group.add_argument("--category", metavar="N|TITLE", help="one category by number or title")
    group.add_argument("--entry", metavar="UUID", help="one entry by UUID")
    p_export.add_argument("--output", metavar="PATH", help="write JSON to PATH atomically (default stdout)")
    p_export.add_argument("--compact", action="store_true", help="compact JSON output")
    p_export.set_defaults(handler=_cmd_export, kind="export")

    p_validate = ksub.add_parser("validate", help="validate database integrity and cache contracts")
    p_validate.add_argument("--db", required=True, metavar="PATH")
    p_validate.set_defaults(handler=_cmd_validate)

    p_info = ksub.add_parser("info", help="database metadata, counts and integrity summary")
    p_info.add_argument("--db", required=True, metavar="PATH")
    p_info.set_defaults(handler=_cmd_info)

    p_search = ksub.add_parser("search", help="deterministic read-only candidate lookup")
    p_search.add_argument("query", nargs="?", default="", help="search terms")
    p_search.add_argument("--db", required=True, metavar="PATH")
    p_search.add_argument("--category", help="category number or title")
    p_search.add_argument("--tag")
    p_search.add_argument("--status", help="statusValues value")
    p_search.add_argument("--kind")
    p_search.add_argument("--limit", type=int, default=store.DEFAULT_SEARCH_LIMIT)
    p_search.add_argument("--offset", type=int, default=0)
    p_search.add_argument("--snippet-chars", type=int, default=store.DEFAULT_SNIPPET_CHARS)
    p_search.add_argument("--fallback", action="store_true", help="force LIKE fallback instead of FTS5")
    p_search.set_defaults(handler=_cmd_search)

    p_get = ksub.add_parser("get", help="retrieve one full entry by UUID")
    p_get.add_argument("--db", required=True, metavar="PATH")
    p_get.add_argument("--id", required=True, metavar="UUID")
    p_get.set_defaults(handler=_cmd_get)

    p_submit = ksub.add_parser("submit", help="validate and stage a pending proposal (never mutates entries)")
    p_submit.add_argument("--db", required=True, metavar="PATH")
    p_submit.add_argument("--file", required=True, metavar="PATH|-", help="proposal JSON file or '-' for stdin")
    p_submit.add_argument("--ttl-seconds", type=int, default=write.DEFAULT_TTL_SECONDS)
    p_submit.set_defaults(handler=_cmd_submit)

    p_proposals = ksub.add_parser("proposals", help="list pending/decided proposals")
    p_proposals.add_argument("--db", required=True, metavar="PATH")
    p_proposals.add_argument("--status", choices=("pending", "consumed", "revoked", "expired"))
    p_proposals.set_defaults(handler=_cmd_proposals)

    p_review = ksub.add_parser("review", help="review one proposal, digest and operations")
    p_review.add_argument("--db", required=True, metavar="PATH")
    p_review.add_argument("--id", required=True, metavar="PROPOSAL_ID")
    p_review.set_defaults(handler=_cmd_review)

    p_approve = ksub.add_parser("approve", help="apply a pending proposal via interactive TTY confirmation")
    p_approve.add_argument("--db", required=True, metavar="PATH")
    p_approve.add_argument("--id", required=True, metavar="PROPOSAL_ID")
    p_approve.set_defaults(handler=_cmd_approve)

    p_deny = ksub.add_parser("deny", help="reject a pending proposal via interactive TTY confirmation")
    p_deny.add_argument("--db", required=True, metavar="PATH")
    p_deny.add_argument("--id", required=True, metavar="PROPOSAL_ID")
    p_deny.add_argument("--reason")
    p_deny.set_defaults(handler=_cmd_deny)

    p_receipt = ksub.add_parser("receipt", help="show a stored receipt")
    p_receipt.add_argument("--db", required=True, metavar="PATH")
    p_receipt_group = p_receipt.add_mutually_exclusive_group(required=True)
    p_receipt_group.add_argument("--proposal", metavar="PROPOSAL_ID")
    p_receipt_group.add_argument("--receipt", metavar="RECEIPT_ID")
    p_receipt.set_defaults(handler=_cmd_receipt)

    p_backup = ksub.add_parser("backup", help="create a consistent SQLite backup")
    p_backup.add_argument("--db", required=True, metavar="PATH")
    p_backup.add_argument("--output", metavar="PATH")
    p_backup.set_defaults(handler=_cmd_backup)

    p_restore = ksub.add_parser("restore", help="restore a database from backup (interactive TTY confirmation)")
    p_restore.add_argument("--db", required=True, metavar="PATH")
    p_restore.add_argument("--backup", required=True, metavar="PATH")
    p_restore.set_defaults(handler=_cmd_restore)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
        result = args.handler(args)
        if args.knowledge_command != "export" or args.output:
            print(dumps(result))
        return 0
    except EngineError as exc:
        print(dumps(exc.to_dict()), file=sys.stderr)
        return exc.exit_code
