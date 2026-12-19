"""Canonical CLI for the MSFS engine (M1 foundation commands).

Commands write one concise JSON object to stdout on success and one structured
JSON error envelope to stderr on failure. M1 commands are read-only.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .baseline import compute_manifest, verify_manifest
from .config import EngineConfig, load_config
from .diagnostics import engine_info, module_status
from .errors import EngineError
from .receipts import dumps, success_receipt


class _ArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:  # pragma: no cover - exercised via CLI
        raise EngineError(
            "E_CLI_ARGUMENT",
            message,
            details={"usage": self.format_usage().strip()},
            exit_code=2,
        )


def _add_config_option(parser: argparse.ArgumentParser, *, suppress_default: bool = False) -> None:
    parser.add_argument(
        "--config",
        metavar="PATH",
        default=argparse.SUPPRESS if suppress_default else None,
        help="path to the engine JSON configuration file (default: MSFS_ENGINE_CONFIG or built-in defaults)",
    )


def _resolve_arg_path(raw: str, *, base_dir: Path | None = None) -> Path:
    try:
        p = Path(os.path.expanduser(raw))
    except (OSError, ValueError) as exc:
        raise EngineError(
            "E_CLI_ARGUMENT",
            f"invalid path argument: {exc}",
            details={"reason": str(exc)},
            exit_code=2,
        ) from exc
    if not p.is_absolute():
        p = (base_dir if base_dir is not None else Path.cwd()) / p
    return p.resolve(strict=False)


def _cache_path(args: argparse.Namespace, config: EngineConfig) -> Path:
    raw_cache = getattr(args, "cache", None)
    if raw_cache:
        return _resolve_arg_path(raw_cache)
    return config.paths.cache


def _cmd_version(_args: argparse.Namespace) -> dict[str, Any]:
    return success_receipt(command="version", engine=engine_info())


def _cmd_health(args: argparse.Namespace) -> dict[str, Any]:
    config = load_config(args.config)
    return success_receipt(
        command="health",
        engine=engine_info(),
        modules=module_status(),
        config_source=str(config.source) if config.source is not None else None,
        path_status=config.path_status(),
    )


def _cmd_config_check(args: argparse.Namespace) -> dict[str, Any]:
    config = load_config(args.config)
    path_status = config.validate_paths(require_cache=True)
    return success_receipt(
        command="config_check",
        config=config.to_dict(),
        path_status=path_status,
    )


def _cmd_baseline_manifest(args: argparse.Namespace) -> dict[str, Any]:
    config = load_config(args.config)
    cache = _cache_path(args, config)
    manifest = compute_manifest(cache)
    return success_receipt(
        command="baseline_manifest",
        cache=str(cache),
        manifest=manifest,
    )


def _cmd_baseline_verify(args: argparse.Namespace) -> dict[str, Any]:
    config = load_config(args.config)
    cache = _cache_path(args, config)
    manifest_path = _resolve_arg_path(args.manifest)
    actual, differences = verify_manifest(cache, manifest_path)
    if differences:
        raise EngineError(
            "E_BASELINE_MISMATCH",
            "cache does not match the frozen baseline manifest",
            details={
                "cache": str(cache),
                "manifest": str(manifest_path),
                "differences": differences,
            },
            exit_code=1,
        )
    return success_receipt(
        command="baseline_verify",
        cache=str(cache),
        manifest=str(manifest_path),
        file=actual["file"],
        counts=actual["counts"],
    )


def build_parser() -> argparse.ArgumentParser:
    parser = _ArgumentParser(
        prog="msfs_engine",
        description="OpenCode MSFS deterministic engine CLI (M1 foundation, read-only).",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"msfs_engine {__version__}",
    )
    _add_config_option(parser)
    subparsers = parser.add_subparsers(dest="command", required=True)

    version_parser = subparsers.add_parser("version", help="show engine version")
    version_parser.set_defaults(handler=_cmd_version)

    health_parser = subparsers.add_parser("health", help="show configured paths and module status")
    _add_config_option(health_parser, suppress_default=True)
    health_parser.set_defaults(handler=_cmd_health)

    config_parser = subparsers.add_parser("config", help="configuration commands")
    config_sub = config_parser.add_subparsers(dest="config_command", required=True)
    config_check_parser = config_sub.add_parser("check", help="resolve and validate configuration")
    _add_config_option(config_check_parser, suppress_default=True)
    config_check_parser.set_defaults(handler=_cmd_config_check)

    baseline_parser = subparsers.add_parser("baseline", help="read-only baseline commands")
    baseline_sub = baseline_parser.add_subparsers(dest="baseline_command", required=True)

    manifest_parser = baseline_sub.add_parser("manifest", help="compute the cache manifest")
    _add_config_option(manifest_parser, suppress_default=True)
    manifest_parser.add_argument("--cache", metavar="PATH", help="override cache path")
    manifest_parser.set_defaults(handler=_cmd_baseline_manifest)

    verify_parser = baseline_sub.add_parser("verify", help="verify cache against a frozen manifest")
    _add_config_option(verify_parser, suppress_default=True)
    verify_parser.add_argument("--cache", metavar="PATH", help="override cache path")
    verify_parser.add_argument("--manifest", metavar="PATH", required=True, help="frozen manifest JSON")
    verify_parser.set_defaults(handler=_cmd_baseline_verify)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
        result = args.handler(args)
        print(dumps(result))
        return 0
    except EngineError as exc:
        print(dumps(exc.to_dict()), file=sys.stderr)
        return exc.exit_code
