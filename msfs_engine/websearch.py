"""Read-only OpenCode Web Search readiness verification (M9.07).

This module never writes configuration, credentials or provider settings. It
reads the effective OpenCode V2 configuration sources for a location and
classifies the optional ``websearch`` capability so a headless harness can
avoid starting runs that would require an interactive provider-selection form.

Classification states:

* ``configured``: effective ``websearch.provider`` is a non-empty string
  (including the runtime-supported ``random`` selector);
* ``disabled``: effective ``websearch`` is exactly ``false``;
* ``absent``: no configuration source defines ``websearch``;
* ``invalid``: malformed JSON/JSONC or an unsupported/incomplete ``websearch``
  shape.

The check deliberately does not hardcode or validate provider names, acquire
credentials, or infer provider availability/authorization. Choosing any
runtime-compatible provider or disabling Web Search remains a user/operator
decision.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Mapping

from .errors import EngineError
from .jsonutil import StrictJSONError, loads_strict

MILESTONE = "M9.07"

_CONFIG_FILENAMES = ("opencode.json", "opencode.jsonc")
_ENV_PLACEHOLDER_RE = re.compile(r"\{env:([A-Za-z_][A-Za-z0-9_]*)\}")


def _jsonc_to_json(text: str) -> str:
    """Remove JSONC comments and trailing commas outside string literals."""
    out: list[str] = []
    index = 0
    length = len(text)
    in_string = False
    escaped = False
    while index < length:
        char = text[index]
        if in_string:
            out.append(char)
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            index += 1
            continue
        if char == '"':
            in_string = True
            out.append(char)
            index += 1
            continue
        if char == "/" and index + 1 < length:
            nxt = text[index + 1]
            if nxt == "/":
                index += 2
                while index < length and text[index] not in "\r\n":
                    index += 1
                continue
            if nxt == "*":
                end = text.find("*/", index + 2)
                if end < 0:
                    raise ValueError("unterminated block comment")
                # Preserve line structure for diagnostics.
                out.append("\n" * text.count("\n", index, end + 2))
                index = end + 2
                continue
        out.append(char)
        index += 1
    if in_string:
        raise ValueError("unterminated string literal")
    without_comments = "".join(out)
    # Remove trailing commas between a comma and a closing bracket outside strings.
    final: list[str] = []
    index = 0
    length = len(without_comments)
    in_string = False
    escaped = False
    while index < length:
        char = without_comments[index]
        if in_string:
            final.append(char)
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            index += 1
            continue
        if char == '"':
            in_string = True
            final.append(char)
            index += 1
            continue
        if char == ",":
            look = index + 1
            while look < length and without_comments[look] in " \t\r\n":
                look += 1
            if look < length and without_comments[look] in "}]":
                index += 1
                continue
        final.append(char)
        index += 1
    return "".join(final)


def _read_jsonc(path: Path) -> Any:
    text = path.read_text(encoding="utf-8-sig")
    cleaned = _jsonc_to_json(text)
    return loads_strict(cleaned)


def _config_file_candidates(base: Path) -> list[Path]:
    return [base / name for name in _CONFIG_FILENAMES if (base / name).is_file()]


def discover_config_sources(
    opencode_config_dir: str | os.PathLike[str],
    *,
    directory: str | os.PathLike[str] | None = None,
) -> list[dict[str, Any]]:
    """Discover effective OpenCode V2 configuration files in precedence order.

    User global config is loaded first. Direct project ``opencode.json(c)``
    files are then merged from the farthest ancestor to the closest, followed
    by ``.opencode/opencode.json(c)`` files in the same ancestor order. The
    POSIX system config directory is last if present, matching the documented
    precedence for JSON/JSONC config documents.
    """
    config_dir = Path(opencode_config_dir).expanduser().resolve(strict=False)
    sources: list[dict[str, Any]] = []
    seen: set[str] = set()

    def add(path: Path, kind: str) -> None:
        resolved = path.expanduser().resolve(strict=False)
        key = str(resolved)
        if key in seen:
            return
        seen.add(key)
        sources.append({"path": str(resolved), "kind": kind})

    for path in _config_file_candidates(config_dir):
        add(path, "global")

    if directory is not None:
        location = Path(directory).expanduser().resolve(strict=False)
        ancestors = [location, *location.parents]
        ordered = list(reversed(ancestors))
        for current in ordered:
            for path in _config_file_candidates(current):
                add(path, "project-direct")
        for current in ordered:
            for path in _config_file_candidates(current / ".opencode"):
                add(path, "project-opencode")

    if os.name != "nt":
        system_dir = Path("/etc/opencode")
        if system_dir.is_dir():
            for path in _config_file_candidates(system_dir):
                add(path, "system")

    return sources


def _resolve_provider_value(raw: str, env: Mapping[str, str]) -> str:
    def substitute(match: re.Match[str]) -> str:
        return str(env.get(match.group(1), ""))

    return _ENV_PLACEHOLDER_RE.sub(substitute, raw).strip()


def readiness(
    opencode_config_dir: str | os.PathLike[str],
    *,
    directory: str | os.PathLike[str] | None = None,
    env: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Return a deterministic classification of effective Web Search config.

    Read-only: no directory, config, credential or cache is created/modified.
    """
    env_map: Mapping[str, str] = os.environ if env is None else env
    sources_meta = discover_config_sources(opencode_config_dir, directory=directory)
    source_reports: list[dict[str, Any]] = []
    effective: Any = None
    effective_set = False
    effective_source: str | None = None
    errors: list[dict[str, Any]] = []

    for source in sources_meta:
        path = Path(source["path"])
        report: dict[str, Any] = {
            "path": source["path"],
            "kind": source["kind"],
            "hasWebsearch": False,
        }
        try:
            data = _read_jsonc(path)
        except (OSError, UnicodeError, ValueError, json.JSONDecodeError, StrictJSONError) as exc:
            message = f"invalid OpenCode configuration: {exc}"
            report["error"] = message
            errors.append({"path": source["path"], "message": message})
            source_reports.append(report)
            continue
        if not isinstance(data, dict):
            message = "OpenCode configuration root must be an object"
            report["error"] = message
            errors.append({"path": source["path"], "message": message})
            source_reports.append(report)
            continue
        if "websearch" in data:
            report["hasWebsearch"] = True
            effective = data["websearch"]
            effective_set = True
            effective_source = source["path"]
        source_reports.append(report)

    base = {
        "opencodeConfigDir": str(Path(opencode_config_dir).expanduser().resolve(strict=False)),
        "directory": str(Path(directory).expanduser().resolve(strict=False)) if directory is not None else None,
        "sources": source_reports,
        "effectiveSource": effective_source,
    }

    if errors:
        result = {
            **base,
            "status": "invalid",
            "valid": False,
            "providerConfigured": False,
            "websearchDisabled": False,
            "websearchAbsent": False,
            "provider": None,
            "headlessProviderFormSafe": False,
            "headlessWebSearchReady": False,
            "reason": "one or more OpenCode configuration sources are invalid",
            "errors": errors,
        }
        return result

    if not effective_set:
        return {
            **base,
            "status": "absent",
            "valid": True,
            "providerConfigured": False,
            "websearchDisabled": False,
            "websearchAbsent": True,
            "provider": None,
            "headlessProviderFormSafe": False,
            "headlessWebSearchReady": False,
            "reason": "no websearch configuration; the first Web Search can request an interactive provider-selection form",
            "errors": [],
        }

    if effective is False:
        return {
            **base,
            "status": "disabled",
            "valid": True,
            "providerConfigured": False,
            "websearchDisabled": True,
            "websearchAbsent": False,
            "provider": None,
            "headlessProviderFormSafe": True,
            "headlessWebSearchReady": False,
            "reason": "websearch is explicitly disabled; local sources and webfetch remain available",
            "errors": [],
        }

    if isinstance(effective, dict):
        keys = set(effective)
        provider_raw = effective.get("provider")
        if keys == {"provider"} and isinstance(provider_raw, str):
            provider = _resolve_provider_value(provider_raw, env_map)
            if provider:
                return {
                    **base,
                    "status": "configured",
                    "valid": True,
                    "providerConfigured": True,
                    "websearchDisabled": False,
                    "websearchAbsent": False,
                    "provider": provider,
                    "headlessProviderFormSafe": True,
                    "headlessWebSearchReady": True,
                    "reason": "explicit websearch.provider configured; no interactive provider-selection form is requested",
                    "errors": [],
                }
            reason = "websearch.provider resolves to an empty string"
        elif keys != {"provider"}:
            reason = "websearch object must contain only the required provider field"
        else:
            reason = "websearch.provider must be a non-empty string"
    else:
        reason = "websearch must be false or an object with a non-empty provider string"

    return {
        **base,
        "status": "invalid",
        "valid": False,
        "providerConfigured": False,
        "websearchDisabled": False,
        "websearchAbsent": False,
        "provider": None,
        "headlessProviderFormSafe": False,
        "headlessWebSearchReady": False,
        "reason": reason,
        "errors": [{"path": effective_source, "message": reason}],
    }


def assert_headless_ready(
    result: Mapping[str, Any],
    *,
    require_websearch: bool = False,
) -> None:
    """Fail closed when a headless run could hit the interactive form."""
    status = result.get("status")
    if status == "invalid":
        raise EngineError(
            "E_WEBSEARCH_CONFIG_INVALID",
            "OpenCode Web Search configuration is invalid",
            details={"readiness": dict(result)},
            exit_code=1,
        )
    if require_websearch and status != "configured":
        raise EngineError(
            "E_WEBSEARCH_NOT_READY",
            "headless Web Search was required but no explicit websearch.provider is configured",
            details={"readiness": dict(result)},
            exit_code=1,
        )
    if status not in ("configured", "disabled"):
        raise EngineError(
            "E_WEBSEARCH_HEADLESS_UNSAFE",
            "headless run would be subject to the interactive Web Search provider-selection form; configure websearch.provider or disable websearch",
            details={"readiness": dict(result)},
            exit_code=1,
        )


def headless_preflight(
    opencode_config_dir: str | os.PathLike[str],
    *,
    directory: str | os.PathLike[str] | None = None,
    env: Mapping[str, str] | None = None,
    require_websearch: bool = False,
) -> dict[str, Any]:
    """Compute readiness and raise on unsafe headless configurations."""
    result = readiness(opencode_config_dir, directory=directory, env=env)
    assert_headless_ready(result, require_websearch=require_websearch)
    return result
