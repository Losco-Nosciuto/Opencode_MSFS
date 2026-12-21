"""Administrative CLI for the OpenCode MSFS V3 knowledge store (V3-1).

Development invocation:

    python -m msfs_engine.v3 knowledge info --db knowledge.sqlite

The V3-1 surface is read-only plus explicit JSON import/export. No agent write
command, grant consumption or structural operation is exposed.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

from ..errors import EngineError
from ..receipts import dumps
from . import store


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
