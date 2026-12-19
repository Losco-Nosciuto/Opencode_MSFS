"""Shared test helpers (stdlib unittest only)."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Mapping

from msfs_engine.config import EngineConfig, load_config

REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURES = REPO_ROOT / "tests" / "fixtures" / "baseline"
BASELINE_CACHE = FIXTURES / "MSFS2024_informations.json"
BASELINE_MANIFEST = FIXTURES / "manifest.json"
OPERATIONAL_CACHE = REPO_ROOT / "MSFS2024_informations.json"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def run_python(
    args: list[str],
    *,
    cwd: Path = REPO_ROOT,
    input_text: str | None = None,
    env_overrides: Mapping[str, str] | None = None,
    timeout: int = 60,
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env.pop("MSFS_ENGINE_CONFIG", None)
    if env_overrides:
        env.update(env_overrides)
    existing_pythonpath = env.get("PYTHONPATH")
    env["PYTHONPATH"] = str(REPO_ROOT) + (
        os.pathsep + existing_pythonpath if existing_pythonpath else ""
    )
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return subprocess.run(
        [sys.executable, "-B", *args],
        cwd=str(cwd),
        input=input_text,
        text=True,
        encoding="utf-8",
        capture_output=True,
        env=env,
        timeout=timeout,
    )


def run_cli(*args: str, **kwargs: Any) -> subprocess.CompletedProcess[str]:
    return run_python(["-m", "msfs_engine", *args], **kwargs)


def make_config(
    tmp_dir: str | Path,
    *,
    cache: Path = BASELINE_CACHE,
    artifact: Path | None = None,
    sdk: Mapping[str, Any] | None = None,
    runtime: Mapping[str, Any] | None = None,
    features: Mapping[str, Any] | None = None,
    name: str = "engine config.json",
) -> tuple[EngineConfig, Path]:
    """Create an isolated configuration file under a temp directory."""
    root = Path(tmp_dir)
    config_path = root / name
    artifact_dir = Path(artifact) if artifact is not None else root / "artifacts"
    data = {
        "paths": {
            "cache": str(cache),
            "staging": str(root / "staging"),
            "state": str(root / "state"),
            "journal": str(root / "journal"),
            "backup": str(root / "backup"),
            "artifact": str(artifact_dir),
            "log": str(root / "log"),
        },
        "sdk": dict(sdk or {}),
        "runtime": dict(runtime or {}),
        "features": {
            "cache_apply_ordinary": True,
            "cache_apply_structural": True,
            **dict(features or {}),
        },
    }
    write_json(config_path, data)
    return load_config(config_path, env={}), config_path
