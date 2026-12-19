"""Read-only baseline manifest and fixture helpers (M1).

The manifest freezes the byte identity and observable structure of the
reference cache. Counts recorded in a manifest describe that frozen baseline;
they are not permanent limits on future authorized editions and are never
used by the engine as validation caps.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from .errors import EngineError
from .ids import canonical_entry_id
from .jsonutil import StrictJSONError, loads_strict

MILESTONE = "M1"
MANIFEST_VERSION = 1


def _sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _git_blob_sha1(raw: bytes) -> str:
    return hashlib.sha1(b"blob " + str(len(raw)).encode("ascii") + b"\0" + raw).hexdigest()


def _line_endings(raw: bytes) -> dict[str, int]:
    crlf = raw.count(b"\r\n")
    return {"crlf": crlf, "lf": raw.count(b"\n") - crlf}


def _read_cache_json(cache_path: Path) -> tuple[bytes, dict[str, Any]]:
    try:
        raw = cache_path.read_bytes()
    except FileNotFoundError as exc:
        raise EngineError(
            "E_BASELINE_READ",
            f"cache file not found: {cache_path}",
            details={"path": str(cache_path), "reason": "file not found"},
        ) from exc
    except OSError as exc:
        raise EngineError(
            "E_BASELINE_READ",
            f"cannot read cache file: {exc}",
            details={"path": str(cache_path), "reason": str(exc)},
        ) from exc
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise EngineError(
            "E_BASELINE_INVALID_JSON",
            f"cache is not valid UTF-8: {exc}",
            details={"path": str(cache_path), "reason": str(exc)},
        ) from exc
    try:
        data = loads_strict(text)
    except json.JSONDecodeError as exc:
        raise EngineError(
            "E_BASELINE_INVALID_JSON",
            f"cache is not valid JSON: {exc.msg}",
            details={
                "path": str(cache_path),
                "line": exc.lineno,
                "column": exc.colno,
                "reason": exc.msg,
            },
        ) from exc
    except StrictJSONError as exc:
        raise EngineError(
            "E_BASELINE_INVALID_JSON",
            f"cache is not valid JSON: {exc}",
            details={"path": str(cache_path), "reason": str(exc)},
        ) from exc
    if not isinstance(data, dict):
        raise EngineError(
            "E_BASELINE_INVALID_CACHE",
            "cache root must be a JSON object",
            details={"path": str(cache_path), "reason": "root is not an object"},
        )
    return raw, data


def compute_manifest(cache_path: str | Path) -> dict[str, Any]:
    """Compute the deterministic manifest for a cache file without modifying it."""
    path = Path(cache_path)
    raw, data = _read_cache_json(path)
    categories = data.get("categories")
    if not isinstance(categories, list):
        raise EngineError(
            "E_BASELINE_INVALID_CACHE",
            "cache is missing the `categories` array",
            details={"path": str(path), "reason": "missing or invalid categories"},
        )
    entries: list[dict[str, Any]] = []
    categories_manifest: list[dict[str, Any]] = []
    for index, cat in enumerate(categories):
        if not isinstance(cat, dict):
            raise EngineError(
                "E_BASELINE_INVALID_CACHE",
                f"categories[{index}] is not an object",
                details={"path": str(path), "reason": "category is not an object"},
            )
        cat_entries = cat.get("entries", [])
        if not isinstance(cat_entries, list):
            raise EngineError(
                "E_BASELINE_INVALID_CACHE",
                f"categories[{index}].entries is not an array",
                details={"path": str(path), "reason": "category entries not array"},
            )
        for entry in cat_entries:
            if not isinstance(entry, dict):
                raise EngineError(
                    "E_BASELINE_INVALID_CACHE",
                    f"categories[{index}].entries contains a non-object entry",
                    details={"path": str(path), "reason": "entry is not an object"},
                )
            entries.append(entry)
        cross_refs = cat.get("crossReferences", [])
        categories_manifest.append(
            {
                "number": cat.get("number"),
                "title": cat.get("title"),
                "entries": len(cat_entries),
                "has_reserved_note": cat.get("reserved") is not None,
                "cross_references": len(cross_refs) if isinstance(cross_refs, list) else 0,
            }
        )

    trail = data.get("editionTrail")
    trail_rows = trail.get("rows", []) if isinstance(trail, dict) else []
    if not isinstance(trail_rows, list):
        trail_rows = []
    cross_references = 0
    for cat in categories:
        refs = cat.get("crossReferences", [])
        if isinstance(refs, list):
            cross_references += len(refs)
    related = sum(len(e.get("related") or []) for e in entries if isinstance(e.get("related"), list))
    supersedes = sum(
        len(e.get("supersedes") or []) for e in entries if isinstance(e.get("supersedes"), list)
    )
    entry_ids = [e.get("id") for e in entries if isinstance(e.get("id"), str)]
    legacy_uuids: list[dict[str, Any]] = []
    for entry in entries:
        title = entry.get("title")
        entry_id = entry.get("id")
        if not isinstance(title, str) or not isinstance(entry_id, str):
            continue
        canonical = canonical_entry_id(title)
        if canonical != entry_id:
            legacy_uuids.append(
                {
                    "id": entry_id,
                    "title": title,
                    "canonical_uuid": canonical,
                }
            )
    legacy_exceptions: list[dict[str, Any]] = []
    for entry in entries:
        confidence = entry.get("confidence")
        if confidence not in (None, "low", "high"):
            legacy_exceptions.append(
                {
                    "entry_id": entry.get("id"),
                    "title": entry.get("title"),
                    "field": "confidence",
                    "value": confidence,
                }
            )
    status_values = sorted(
        {
            value
            for entry in entries
            for value in (entry.get("statusValues") or [])
            if isinstance(value, str)
        }
    )
    omitted = data.get("omittedMetaSections", [])
    return {
        "manifest_version": MANIFEST_VERSION,
        "file": {
            "name": path.name,
            "size_bytes": len(raw),
            "sha256": _sha256(raw),
            "git_blob_sha1": _git_blob_sha1(raw),
            "bom": raw.startswith(b"\xef\xbb\xbf"),
            "line_endings": _line_endings(raw),
        },
        "format_version": data.get("formatVersion"),
        "counts": {
            "categories": len(categories),
            "entries": len(entries),
            "edition_trail_rows": len(trail_rows),
            "cross_references": cross_references,
            "related": related,
            "supersedes": supersedes,
            "legacy_uuids": len(legacy_uuids),
            "legacy_exceptions": len(legacy_exceptions),
        },
        "categories": categories_manifest,
        "entry_ids": entry_ids,
        "legacy_uuids": legacy_uuids,
        "legacy_exceptions": legacy_exceptions,
        "status_values": status_values,
        "omitted_meta_sections": omitted if isinstance(omitted, list) else [],
    }


def load_manifest(manifest_path: str | Path) -> dict[str, Any]:
    """Read a JSON manifest file (no writes)."""
    path = Path(manifest_path)
    try:
        raw = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError as exc:
        raise EngineError(
            "E_BASELINE_MANIFEST_READ",
            f"manifest file not found: {path}",
            details={"path": str(path), "reason": "file not found"},
        ) from exc
    except OSError as exc:
        raise EngineError(
            "E_BASELINE_MANIFEST_READ",
            f"cannot read manifest file: {exc}",
            details={"path": str(path), "reason": str(exc)},
        ) from exc
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise EngineError(
            "E_BASELINE_MANIFEST_INVALID",
            f"manifest is not valid JSON: {exc.msg}",
            details={"path": str(path), "line": exc.lineno, "column": exc.colno},
        ) from exc
    if not isinstance(data, dict):
        raise EngineError(
            "E_BASELINE_MANIFEST_INVALID",
            "manifest root must be a JSON object",
            details={"path": str(path)},
        )
    return data


def _diff_values(
    expected: Any,
    actual: Any,
    path: str,
    differences: list[dict[str, Any]],
    limit: int,
) -> None:
    if len(differences) >= limit:
        return
    if isinstance(expected, dict) and isinstance(actual, dict):
        keys = list(expected.keys()) + [k for k in actual.keys() if k not in expected]
        for key in keys:
            if len(differences) >= limit:
                return
            child = f"{path}.{key}" if path else str(key)
            if key not in expected:
                differences.append({"path": child, "expected": None, "actual": actual[key], "kind": "extra"})
            elif key not in actual:
                differences.append({"path": child, "expected": expected[key], "actual": None, "kind": "missing"})
            else:
                _diff_values(expected[key], actual[key], child, differences, limit)
        return
    if isinstance(expected, list) and isinstance(actual, list):
        if len(expected) != len(actual):
            differences.append(
                {
                    "path": f"{path}.length",
                    "expected": len(expected),
                    "actual": len(actual),
                    "kind": "length",
                }
            )
        for index, (left, right) in enumerate(zip(expected, actual)):
            if len(differences) >= limit:
                return
            _diff_values(left, right, f"{path}[{index}]", differences, limit)
        return
    if expected != actual:
        differences.append({"path": path, "expected": expected, "actual": actual, "kind": "changed"})


def compare_manifests(
    expected: dict[str, Any],
    actual: dict[str, Any],
    *,
    max_differences: int = 50,
) -> list[dict[str, Any]]:
    differences: list[dict[str, Any]] = []
    _diff_values(expected, actual, "", differences, max_differences)
    return differences


def verify_manifest(
    cache_path: str | Path,
    manifest_path: str | Path,
    *,
    max_differences: int = 50,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Return computed manifest and differences against the frozen manifest."""
    actual = compute_manifest(cache_path)
    expected = load_manifest(manifest_path)
    return actual, compare_manifests(expected, actual, max_differences=max_differences)
