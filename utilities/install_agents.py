#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Legacy entry point for the OpenCode MSFS installer.

This script is a thin wrapper over ``msfs_engine.installer``: it keeps the
historic ``install_agents.py`` flags (``--repo``, ``--agents-dir``, ``--sdk``,
``--yes``, ``--dry-run``) while installing the full OpenCode MSFS product
(seven agents, V2 plugin, central engine configuration and optional SDK
settings). The canonical machine-readable CLI is:

    python -m msfs_engine install [options]
    python -m msfs_engine uninstall [--component ...]
    python -m msfs_engine rollback [--backup-id ...]
    python -m msfs_engine install-health
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from msfs_engine.errors import EngineError  # noqa: E402
from msfs_engine.installer import (  # noqa: E402
    AGENT_FILES,
    InstallOptions,
    install,
    interactive_install,
)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Install or update OpenCode MSFS agents, plugin and configuration.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  python utilities/install_agents.py --dry-run\n"
            "  python utilities/install_agents.py --yes --sdk /path/to/MSFS2024SDK\n"
            "  python utilities/install_agents.py --opencode-config-dir /tmp/xdg/opencode\n"
            "Canonical JSON CLI: python -m msfs_engine install --help\n"
        ),
    )
    parser.add_argument("--repo", dest="source_root", default=None, help="path to the OpenCode MSFS checkout")
    parser.add_argument("--agents-dir", default=None, help="agents directory (legacy override; config dir is its parent)")
    parser.add_argument("--sdk", dest="sdk_root", default=None, help="MSFS SDK root (native or Windows path)")
    parser.add_argument("--yes", "--non-interactive", dest="yes", action="store_true", help="skip prompts")
    parser.add_argument("--dry-run", action="store_true", help="preview changes without writing")
    parser.add_argument("--interactive", action="store_true", help="use the simple text setup UI")
    parser.add_argument("--opencode-cli", default=None, help="effective OpenCode V2 CLI executable")
    parser.add_argument("--opencode-config-dir", default=None, help="OpenCode global config directory")
    parser.add_argument("--plugin-dir", default=None, help="override plugin install directory")
    parser.add_argument("--python", default=None, help="Python >= 3.10 interpreter for the engine")
    parser.add_argument("--wine-prefix", default=None, help="Wine/Proton prefix for Windows SDK paths")
    parser.add_argument("--docs", dest="documentation_path", default=None, help="separate Documentation root")
    parser.add_argument("--samples", dest="samples_path", default=None, help="separate Samples root")
    parser.add_argument("--cache", dest="cache_path", default=None, help="existing/desired user cache path")
    parser.add_argument("--data-dir", default=None, help="central user data directory")
    parser.add_argument("--require-sdk", action="store_true", help="fail when no SDK root is configured/detected")
    parser.add_argument(
        "--mode", choices=("standard", "development"), default="standard",
        help="standard deploys a managed runtime; development links the source checkout",
    )
    return parser.parse_args(argv)


def _print_result(result: dict) -> None:
    print(f"OpenCode MSFS: {result.get('status')} (detection: {result.get('detection', {}).get('status')})")
    paths = result.get("paths")
    if isinstance(paths, dict):
        print(f"  config dir : {paths.get('opencodeConfigDir')}")
        print(f"  agents dir : {paths.get('agentsDir')}")
        print(f"  plugin dir : {paths.get('pluginDir')}")
    cache = result.get("cache")
    if isinstance(cache, dict):
        if cache.get("copiedFromDistribution"):
            print(f"  cache      : copied distributed cache -> {cache.get('path')}")
        elif cache.get("preservedExisting"):
            print(f"  cache      : preserved existing user cache -> {cache.get('path')}")
        else:
            print(f"  cache      : {cache.get('path')}")
    operations = result.get("operations") or []
    if not operations:
        print("  changes    : none (installation is current)")
    else:
        print(f"  changes    : {len(operations)}")
        for op in operations:
            print(f"    {op.get('action'):6} {op.get('component'):8} {op.get('path')}")
    if result.get("backupId"):
        print(f"  backup     : {result.get('backupId')}")
    for warning in result.get("warnings") or []:
        print(f"  warning    : {warning}")
    if result.get("status") == "preview":
        print("dry run — nothing was written")
    else:
        print("Restart OpenCode or start a new session for the installed agents/plugin to load.")


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    options = InstallOptions(
        source_root=args.source_root or REPO_ROOT,
        opencode_cli=args.opencode_cli,
        opencode_config_dir=args.opencode_config_dir,
        agents_dir=args.agents_dir,
        plugin_dir=args.plugin_dir,
        python=args.python,
        sdk_root=args.sdk_root,
        wine_prefix=args.wine_prefix,
        documentation_path=args.documentation_path,
        samples_path=args.samples_path,
        cache_path=args.cache_path,
        data_dir=args.data_dir,
        dry_run=bool(args.dry_run),
        yes=bool(args.yes),
        interactive=bool(args.interactive),
        require_sdk=bool(args.require_sdk),
        mode=str(args.mode),
    )
    try:
        if options.interactive or (not options.yes and not options.dry_run and sys.stdin.isatty()):
            result = interactive_install(options)
        else:
            result = install(options)
    except EngineError as exc:
        print(f"error [{exc.code}]: {exc.message}", file=sys.stderr)
        if exc.details:
            print(f"details: {exc.details}", file=sys.stderr)
        return exc.exit_code or 1
    except OSError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    _print_result(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
