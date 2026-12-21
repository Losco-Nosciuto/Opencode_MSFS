"""Central configuration and path resolution for OpenCode MSFS V3 (V3-3).

The installed launcher sets ``MSFS_ENGINE_CONFIG`` to ``<central>/engine.json``.
Configuration paths are stored relative to the configuration directory so the
global installation can be moved without rewriting project files.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from ..errors import EngineError
from ..jsonutil import StrictJSONError, loads_strict

PRODUCT_NAME = "OpenCode MSFS"
PRODUCT_SLUG = "msfs-knowledge"
CONFIG_VERSION = 1
CONFIG_FILENAME = "engine.json"
ENV_CONFIG = "MSFS_ENGINE_CONFIG"
ENV_OPENCODE_CONFIG_DIR = "OPENCODE_CONFIG_DIR"

DEFAULT_PATHS = {
    "runtime": "runtime",
    "docs": "docs",
    "template": "templates/AGENTS.block.md",
    "guide": "docs/KNOWLEDGE_GUIDE.md",
    "database": "user/knowledge.sqlite",
    "backups": "user/backups",
    "bin": "bin",
}


def default_opencode_config_dir(
    *,
    env: Mapping[str, str] | None = None,
    home: str | Path | None = None,
) -> Path:
    env_map = os.environ if env is None else env
    explicit = env_map.get(ENV_OPENCODE_CONFIG_DIR)
    if explicit and explicit.strip():
        return Path(os.path.expanduser(explicit.strip())).resolve(strict=False)
    home_dir = Path(os.path.expanduser(str(home))) if home is not None else Path.home()
    xdg = env_map.get("XDG_CONFIG_HOME")
    base = Path(os.path.expanduser(xdg)) if xdg and xdg.strip() else home_dir / ".config"
    return (base / "opencode").resolve(strict=False)


def central_dir_for(
    *,
    opencode_config_dir: str | Path | None = None,
    env: Mapping[str, str] | None = None,
    home: str | Path | None = None,
) -> Path:
    if opencode_config_dir is not None:
        config_dir = Path(os.path.expanduser(str(opencode_config_dir))).resolve(strict=False)
    else:
        config_dir = default_opencode_config_dir(env=env, home=home)
    return config_dir / PRODUCT_SLUG


def default_config_path(
    *,
    opencode_config_dir: str | Path | None = None,
    env: Mapping[str, str] | None = None,
    home: str | Path | None = None,
) -> Path:
    return central_dir_for(opencode_config_dir=opencode_config_dir, env=env, home=home) / CONFIG_FILENAME


@dataclass(frozen=True)
class V3Config:
    config_path: Path
    central_dir: Path
    runtime_dir: Path
    docs_dir: Path
    template_path: Path
    guide_path: Path
    database_path: Path
    backups_dir: Path
    bin_dir: Path
    installation_path: Path
    install_backups_dir: Path
    raw: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "configPath": str(self.config_path),
            "centralDir": str(self.central_dir),
            "runtimeDir": str(self.runtime_dir),
            "docsDir": str(self.docs_dir),
            "templatePath": str(self.template_path),
            "guidePath": str(self.guide_path),
            "databasePath": str(self.database_path),
            "backupsDir": str(self.backups_dir),
            "binDir": str(self.bin_dir),
            "installationPath": str(self.installation_path),
            "installBackupsDir": str(self.install_backups_dir),
        }


def config_to_payload(paths: Mapping[str, str] | None = None) -> dict[str, Any]:
    return {
        "configVersion": CONFIG_VERSION,
        "product": PRODUCT_NAME,
        "paths": dict(paths or DEFAULT_PATHS),
    }


def _resolve_required_path(raw: Any, field: str, base: Path) -> Path:
    if not isinstance(raw, str) or not raw.strip():
        raise EngineError("E_CONFIG_INVALID", f"config paths.{field} must be a non-empty string", details={"field": field}, exit_code=2)
    p = Path(os.path.expanduser(raw))
    if not p.is_absolute():
        p = base / p
    return p.resolve(strict=False)


def load_config(
    config_path: str | Path | None = None,
    *,
    opencode_config_dir: str | Path | None = None,
    env: Mapping[str, str] | None = None,
    home: str | Path | None = None,
) -> V3Config:
    env_map = os.environ if env is None else env
    if config_path is not None:
        path = Path(os.path.expanduser(str(config_path))).resolve(strict=False)
    elif env_map.get(ENV_CONFIG):
        path = Path(os.path.expanduser(env_map[ENV_CONFIG])).resolve(strict=False)  # type: ignore[arg-type]
    else:
        path = default_config_path(opencode_config_dir=opencode_config_dir, env=env_map, home=home)
    if not path.is_file():
        raise EngineError(
            "E_CONFIG_NOT_FOUND",
            f"V3 engine configuration not found: {path}",
            details={"path": str(path), "hint": "run msfs-engine install first"},
            exit_code=2,
        )
    try:
        data = loads_strict(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError, StrictJSONError) as exc:
        raise EngineError("E_CONFIG_INVALID", f"cannot read configuration: {exc}", details={"path": str(path)}, exit_code=2) from exc
    if not isinstance(data, dict):
        raise EngineError("E_CONFIG_INVALID", "configuration root must be an object", details={"path": str(path)}, exit_code=2)
    if data.get("configVersion") != CONFIG_VERSION:
        raise EngineError("E_CONFIG_INVALID", "unsupported configVersion", details={"field": "configVersion"}, exit_code=2)
    if data.get("product") != PRODUCT_NAME:
        raise EngineError("E_CONFIG_INVALID", "configuration product mismatch", details={"field": "product"}, exit_code=2)
    paths = data.get("paths")
    if not isinstance(paths, dict):
        raise EngineError("E_CONFIG_INVALID", "configuration paths must be an object", details={"field": "paths"}, exit_code=2)
    base = path.parent
    resolved = {key: _resolve_required_path(paths.get(key), key, base) for key in DEFAULT_PATHS}
    central = path.parent
    return V3Config(
        config_path=path,
        central_dir=central,
        runtime_dir=resolved["runtime"],
        docs_dir=resolved["docs"],
        template_path=resolved["template"],
        guide_path=resolved["guide"],
        database_path=resolved["database"],
        backups_dir=resolved["backups"],
        bin_dir=resolved["bin"],
        installation_path=central / "installation.json",
        install_backups_dir=central / "install-backups",
        raw=data,
    )
