"""Lazy, deterministic SDK version gate (M3 + M3.01 corrections).

Sources are kept explicitly distinct:

* local SDK ``version.txt`` (first line is the version; further lines are
  preserved as uninterpreted ``additionalLines``);
* local documentation version file when identifiable;
* actual documentation/samples availability;
* official release-notes page, parsed structurally from SDK release headings
  (never from arbitrary body mentions such as simulator features);
* official SDK manifest (``sdk.json``): simulator versions, SDK Core installer,
  Documentation installer and individual sample installers are kept distinct.

The gate is lazy and shared per run across processes/CLI invocations via a
small locked cache under ``paths.state/version_gate`` with TTL and controlled
refresh. Missing/offline/ambiguous sources never produce a false ``equal``.
"""

from __future__ import annotations

import contextlib
import copy
import hashlib
import html
import json
import os
import re
import socket
import time
import urllib.error
import urllib.request
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping
from urllib.parse import urlsplit

from .config import EngineConfig
from .errors import EngineError
from .jsonutil import StrictJSONError, loads_strict
from .schema import canonical_digest

MILESTONE = "M3"
VERSION_GATE_DOMAIN = "msfs_engine.version_gate.v1"
TRACKS = ("retail", "flighting")

_VERSION_FULL_RE = re.compile(r"^v?(\d+(?:\.\d+){1,3})$")
_VERSION_LABEL_RE = re.compile(
    r"^(?:(?:msfs\s*)?sdk\s+)?version\s*[:=]?\s*v?(\d+(?:\.\d+){1,3})$",
    re.IGNORECASE,
)
_RELEASE_HEADING_RE = re.compile(
    r"^SDK\s+Release\s+(\d+(?:\.\d+){1,3})(?:\s+\(([^)]*)\))?$",
    re.IGNORECASE,
)
_TRACK_MARKER_RE = re.compile(r"^(retail|flighting)(?:\s+(?:release\s+notes|channel))?$", re.IGNORECASE)
_URL_TRACK_RE = re.compile(r"/(retail|flighting)(?:/|$)", re.IGNORECASE)
_FILENAME_VERSION_RE = re.compile(r"(\d+(?:\.\d+){1,3})(?=\.[A-Za-z0-9]+$)")
_HEADING_TAGS = {"h1", "h2", "h3", "h4", "h5", "h6"}


def parse_version(text: str) -> dict[str, Any]:
    """Parse a single explicit dotted-numeric version (no SemVer assumption)."""
    if not isinstance(text, str):
        raise EngineError(
            "E_VERSION_PARSE",
            "version text must be a string",
            details={"reason": "not a string"},
        )
    raw = text.lstrip("\ufeff").strip()
    match = _VERSION_FULL_RE.match(raw) or _VERSION_LABEL_RE.match(raw)
    if not match:
        raise EngineError(
            "E_VERSION_PARSE",
            "version text does not match a verified dotted-numeric format",
            details={"raw": raw[:160], "expected": "MAJOR.MINOR[.PATCH[.BUILD]]"},
        )
    token = match.group(1)
    parts = tuple(int(part) for part in token.split("."))
    return {
        "raw": raw,
        "normalized": ".".join(str(part) for part in parts),
        "parts": list(parts),
        "format": "dotted-numeric",
        "componentCount": len(parts),
    }


def parse_version_file(text: str) -> dict[str, Any]:
    """Parse a version file whose first non-empty line is the version.

    Further non-empty lines are preserved as ``additionalLines`` without
    parsing or assigning them any meaning (e.g. the SDK Core build number line
    ``2634044`` is not an SDK version).
    """
    if not isinstance(text, str):
        raise EngineError("E_VERSION_PARSE", "version file text must be a string")
    lines = text.lstrip("\ufeff").splitlines()
    if not lines or not lines[0].strip():
        raise EngineError(
            "E_VERSION_PARSE",
            "version file first line is empty",
            details={"reason": "empty_first_line"},
        )
    version = parse_version(lines[0])
    additional = [line for line in lines[1:] if line.strip()]
    result = dict(version)
    result["format"] = "version-file-first-line-dotted-numeric"
    result["additionalLines"] = additional
    return result


class _ReleaseNotesHTMLParser(HTMLParser):
    """Collect headings/summaries (scoped to <main> when present) and URLs."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.events: list[dict[str, Any]] = []
        self.canonical_url: str | None = None
        self._current_tag: str | None = None
        self._current_in_main = False
        self._buffer: list[str] = []
        self._main_depth = 0
        self._saw_main = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        attr_map = {key.lower(): (value or "") for key, value in attrs}
        if tag == "main":
            self._main_depth += 1
            self._saw_main = True
        if tag == "link" and "canonical" in attr_map.get("rel", "").lower().split():
            if attr_map.get("href"):
                self.canonical_url = attr_map["href"]
        if tag == "meta" and attr_map.get("property", "").lower() == "og:url":
            if attr_map.get("content"):
                self.canonical_url = attr_map["content"]
        if tag in _HEADING_TAGS or tag == "summary":
            self._current_tag = tag
            self._current_in_main = self._main_depth > 0
            self._buffer = []

    def handle_data(self, data: str) -> None:
        if self._current_tag is not None:
            self._buffer.append(data)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if self._current_tag == tag:
            text = "".join(self._buffer)
            self.events.append(
                {
                    "tag": self._current_tag,
                    "text": text,
                    "in_main": self._current_in_main,
                }
            )
            self._current_tag = None
            self._buffer = []
        if tag == "main" and self._main_depth > 0:
            self._main_depth -= 1


def _normalize_heading_text(text: str) -> str:
    value = " ".join(html.unescape(text).replace("\xa0", " ").split())
    while value.endswith("#"):
        value = value[:-1].rstrip()
    return value


def _track_from_url(url: str | None) -> str | None:
    if not url:
        return None
    match = _URL_TRACK_RE.search(urlsplit(url).path or url)
    return match.group(1).lower() if match else None


def parse_release_notes_version(text: str, *, track: str = "retail") -> dict[str, Any]:
    """Extract the current SDK release from structural release headings.

    Only headings/summaries whose text is an SDK release heading
    (``SDK Release <version>``) are considered. Arbitrary body text mentioning
    versions (e.g. an Electrical System version) and previous-release summaries
    are ignored for the current release. Retail and Flighting sections/tracks
    are separated explicitly.
    """
    if not isinstance(text, str):
        raise EngineError("E_VERSION_PARSE", "release notes must be text")
    requested_track = (track or "retail").lower()
    if requested_track not in TRACKS:
        raise EngineError(
            "E_VERSION_PARSE",
            f"unknown release track: {track!r}",
            details={"track": track, "allowedTracks": list(TRACKS)},
        )
    parser = _ReleaseNotesHTMLParser()
    parser.feed(text)
    parser.close()
    events = [event for event in parser.events if event["in_main"]]
    if not events:
        events = parser.events
    page_track = _track_from_url(parser.canonical_url)
    current_track = page_track or requested_track
    previous_mode = False
    current_candidates: list[tuple[dict[str, Any], str, str]] = []
    previous_releases: list[str] = []
    for event in events:
        normalized = _normalize_heading_text(event["text"])
        if not normalized:
            continue
        folded = normalized.casefold()
        marker = _TRACK_MARKER_RE.match(normalized)
        if marker:
            current_track = marker.group(1).lower()
            continue
        if "previous sdk release notes" in folded:
            previous_mode = True
            continue
        if folded == "sdk release notes":
            continue
        match = _RELEASE_HEADING_RE.match(normalized)
        if match:
            parsed_version = parse_version(match.group(1))
            if previous_mode or event["tag"] == "summary":
                if current_track == requested_track:
                    previous_releases.append(parsed_version["normalized"])
            elif current_track == requested_track:
                current_candidates.append((parsed_version, event["tag"], normalized))
            continue
        if folded.startswith("sdk release"):
            raise EngineError(
                "E_VERSION_PARSE",
                "malformed SDK release heading",
                details={"reason": "malformed_sdk_release_header", "text": normalized[:160]},
            )
    if not current_candidates:
        if page_track and page_track != requested_track:
            raise EngineError(
                "E_VERSION_PARSE",
                f"page track `{page_track}` does not match requested track `{requested_track}`",
                details={"reason": "track_mismatch", "pageTrack": page_track, "requestedTrack": requested_track},
            )
        raise EngineError(
            "E_VERSION_PARSE",
            "no current SDK release heading found",
            details={"reason": "no_sdk_release_header", "requestedTrack": requested_track},
        )
    distinct = {version["normalized"]: version for version, _tag, _text in current_candidates}
    if len(distinct) > 1:
        raise EngineError(
            "E_VERSION_PARSE",
            "multiple distinct SDK release headings found",
            details={"reason": "ambiguous_sdk_release_headers", "versions": sorted(distinct)},
        )
    chosen = next(iter(distinct.values()))
    # De-duplicate previous releases while preserving page order.
    seen_previous: set[str] = set()
    previous_unique: list[str] = []
    for item in previous_releases:
        if item not in seen_previous:
            seen_previous.add(item)
            previous_unique.append(item)
    result = dict(chosen)
    result["track"] = requested_track
    result["pageTrack"] = page_track
    result["previousReleases"] = previous_unique
    result["headerTag"] = current_candidates[0][1]
    result["sourceHeader"] = current_candidates[0][2]
    result["candidateCount"] = len(current_candidates)
    return result


def _padded_parts(parts: list[int] | tuple[int, ...]) -> tuple[int, ...]:
    values = list(parts)
    while len(values) < 4:
        values.append(0)
    return tuple(values[:4])


def _compare_versions(left: Mapping[str, Any] | None, right: Mapping[str, Any] | None) -> str:
    if not left or not right:
        return "unavailable"
    left_parts = left.get("parts")
    right_parts = right.get("parts")
    if not isinstance(left_parts, list) or not isinstance(right_parts, list):
        return "unavailable"
    if _padded_parts(left_parts) == _padded_parts(right_parts):
        return "equal"
    return "left_newer" if _padded_parts(left_parts) > _padded_parts(right_parts) else "right_newer"


def _parse_download_version(value: str) -> dict[str, Any]:
    if not isinstance(value, str) or not value.strip():
        raise EngineError("E_MANIFEST_PARSE", "download URL must be a non-empty string")
    clean = value.split("?", 1)[0].split("#", 1)[0]
    basename = clean.replace("\\", "/").split("/")[-1]
    match = _FILENAME_VERSION_RE.search(basename)
    token: str | None = None
    if match:
        token = match.group(1)
    else:
        for part in clean.replace("\\", "/").split("/"):
            if _VERSION_FULL_RE.match(part):
                token = part
                break
    if token is None:
        raise EngineError(
            "E_MANIFEST_PARSE",
            "cannot identify installer version in download URL",
            details={"value": value},
        )
    try:
        return parse_version(token)
    except EngineError as exc:
        raise EngineError(
            "E_MANIFEST_PARSE",
            f"invalid installer version in download URL: {exc.message}",
            details={"value": value},
        ) from exc


def _parse_download_node(node: Any, label: str) -> dict[str, Any]:
    if not isinstance(node, dict) or node.get("type") != "DownloadURL" or not isinstance(node.get("value"), str):
        raise EngineError(
            "E_MANIFEST_PARSE",
            f"manifest entry `{label}` is not a DownloadURL",
            details={"label": label},
        )
    value = node["value"]
    return {"version": _parse_download_version(value), "file": value}


def _walk_download_urls(node: Any, path: tuple[str, ...] = ()) -> Iterator[tuple[tuple[str, ...], str]]:
    if isinstance(node, dict):
        if node.get("type") == "DownloadURL" and isinstance(node.get("value"), str):
            yield path, node["value"]
            return
        for key, value in node.items():
            if key in ("type", "value"):
                continue
            yield from _walk_download_urls(value, path + (str(key),))
    elif isinstance(node, list):
        for item in node:
            yield from _walk_download_urls(item, path)


def parse_sdk_manifest(payload: str | bytes | Mapping[str, Any]) -> dict[str, Any]:
    """Parse the official sdk.json manifest keeping version roles distinct.

    ``game_versions[].version`` is exposed only as the simulator version.
    SDK Core installer, Documentation installer and individual sample installer
    versions are derived separately from their download URLs and are never
    assumed to equal the simulator version.
    """
    if isinstance(payload, bytes):
        try:
            payload = payload.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise EngineError("E_MANIFEST_PARSE", f"manifest is not valid UTF-8: {exc}") from exc
    if isinstance(payload, str):
        try:
            data = loads_strict(payload)
        except json.JSONDecodeError as exc:
            raise EngineError(
                "E_MANIFEST_PARSE",
                f"manifest is not valid JSON: {exc.msg}",
                details={"line": exc.lineno, "column": exc.colno},
            ) from exc
        except StrictJSONError as exc:
            raise EngineError("E_MANIFEST_PARSE", f"manifest is not valid JSON: {exc}") from exc
    elif isinstance(payload, Mapping):
        data = dict(payload)
    else:
        raise EngineError("E_MANIFEST_PARSE", "manifest payload must be JSON text or object")
    if not isinstance(data, dict):
        raise EngineError("E_MANIFEST_PARSE", "manifest root must be an object")
    game_versions = data.get("game_versions")
    if not isinstance(game_versions, list) or not game_versions:
        raise EngineError("E_MANIFEST_PARSE", "manifest game_versions must be a non-empty array")
    parsed_entries: list[dict[str, Any]] = []
    for index, item in enumerate(game_versions):
        if not isinstance(item, dict):
            raise EngineError("E_MANIFEST_PARSE", f"game_versions[{index}] must be an object")
        simulator_raw = item.get("version")
        if not isinstance(simulator_raw, str):
            raise EngineError("E_MANIFEST_PARSE", f"game_versions[{index}].version must be a string")
        try:
            simulator_version = parse_version(simulator_raw)
        except EngineError as exc:
            raise EngineError(
                "E_MANIFEST_PARSE",
                f"game_versions[{index}].version is not a numeric version: {exc.message}",
            ) from exc
        release_notes_raw = item.get("release_notes", [])
        if not isinstance(release_notes_raw, list):
            raise EngineError("E_MANIFEST_PARSE", f"game_versions[{index}].release_notes must be an array")
        release_notes: list[str] = []
        for note_index, note in enumerate(release_notes_raw):
            if not isinstance(note, str):
                raise EngineError(
                    "E_MANIFEST_PARSE",
                    f"game_versions[{index}].release_notes[{note_index}] must be a string",
                )
            try:
                release_notes.append(parse_version(note)["normalized"])
            except EngineError as exc:
                raise EngineError(
                    "E_MANIFEST_PARSE",
                    f"game_versions[{index}].release_notes[{note_index}] is invalid: {exc.message}",
                ) from exc
        downloads = item.get("downloads_menu")
        if not isinstance(downloads, dict):
            raise EngineError("E_MANIFEST_PARSE", f"game_versions[{index}].downloads_menu must be an object")
        core = _parse_download_node(downloads.get("SDK Installer (Core)"), "SDK Installer (Core)")
        documentation = _parse_download_node(
            downloads.get("SDK Installer (Documentation)"), "SDK Installer (Documentation)"
        )
        samples_node = downloads.get("Samples")
        if not isinstance(samples_node, dict):
            raise EngineError("E_MANIFEST_PARSE", f"game_versions[{index}].downloads_menu.Samples must be an object")
        samples_installers: list[dict[str, Any]] = []
        for raw_path, value in _walk_download_urls(samples_node, ("Samples",)):
            clean_path: list[str] = []
            for part in raw_path:
                if part == "items":
                    continue
                if not clean_path or clean_path[-1] != part:
                    clean_path.append(part)
            name = clean_path[-1] if clean_path else "Samples"
            samples_installers.append(
                {
                    "name": name,
                    "menuPath": clean_path,
                    "version": _parse_download_version(value),
                    "file": value,
                }
            )
        if not samples_installers:
            raise EngineError("E_MANIFEST_PARSE", f"game_versions[{index}].downloads_menu.Samples has no downloads")
        online_doc = item.get("online_doc")
        if online_doc is not None and not isinstance(online_doc, str):
            raise EngineError("E_MANIFEST_PARSE", f"game_versions[{index}].online_doc must be a string or null")
        parsed_entries.append(
            {
                "simulatorVersion": simulator_version,
                "onlineDoc": online_doc,
                "releaseNotes": release_notes,
                "sdkInstallerCore": core,
                "sdkInstallerDocumentation": documentation,
                "samplesInstallers": samples_installers,
            }
        )
    return {"gameVersions": parsed_entries}


# Compatibility helpers kept for callers/tests that imported the old names.
def _plain_text_from_remote(text: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", " ", text))


def _resource_available(path: Path | None) -> bool:
    if path is None:
        return False
    try:
        if path.is_file():
            return path.stat().st_size > 0
        if path.is_dir():
            return any(path.iterdir())
    except OSError:
        return False
    return False


def _read_version_file(path: Path | None, *, label: str) -> dict[str, Any]:
    if path is None:
        return {
            "status": "unavailable",
            "version": None,
            "source": None,
            "reason": f"{label}_path_not_configured",
        }
    if not path.is_file():
        return {
            "status": "unavailable",
            "version": None,
            "source": str(path),
            "reason": f"{label}_file_missing",
        }
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        return {
            "status": "unavailable",
            "version": None,
            "source": str(path),
            "reason": f"{label}_read_error",
            "error": str(exc),
        }
    try:
        version = parse_version_file(text)
    except EngineError as exc:
        return {
            "status": "parse_error",
            "version": None,
            "source": str(path),
            "reason": f"{label}_parse_error",
            "error": exc.message,
            "rawPreview": text.lstrip("\ufeff").strip()[:120],
        }
    return {
        "status": "available",
        "version": version,
        "source": str(path),
        "reason": None,
    }


def _default_fetch(url: str, timeout: float) -> bytes:
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "msfs_engine/0.1 (M3 version-gate; read-only)"},
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read(5 * 1024 * 1024)


def _lock_key(run_id: str, mode: str) -> str:
    return hashlib.sha256((run_id + "|" + mode).encode("utf-8")).hexdigest()[:32]


class VersionGate:
    """Per-run lazy/shared version gate with persistent cross-process reuse."""

    def __init__(
        self,
        config: EngineConfig,
        *,
        fetch: Callable[[str, float], str | bytes] | None = None,
        clock: Callable[[], float] | None = None,
        online_enabled: bool = True,
    ) -> None:
        self.config = config
        self.fetch = fetch or _default_fetch
        self.clock = clock or time.time
        self.online_enabled = bool(online_enabled)
        self._run_cache: dict[tuple[str, str], dict[str, Any]] = {}
        self.remote_call_count = 0

    @property
    def _state_dir(self) -> Path:
        return self.config.paths.state / "version_gate"

    def _cache_path(self, run_id: str, mode: str) -> Path:
        return self._state_dir / f"run_{_lock_key(run_id, mode)}.json"

    def _lock_path(self, run_id: str, mode: str) -> Path:
        return self._state_dir / "locks" / f"run_{_lock_key(run_id, mode)}.lock"

    def _read_persistent_cache(self, run_id: str, mode: str) -> tuple[float, dict[str, Any]] | None:
        path = self._cache_path(run_id, mode)
        if not path.is_file():
            return None
        try:
            raw = path.read_text(encoding="utf-8-sig")
            record = loads_strict(raw)
        except (OSError, json.JSONDecodeError, StrictJSONError):
            return None
        if not isinstance(record, dict):
            return None
        if record.get("cacheVersion") != 1 or record.get("runId") != run_id or record.get("mode") != mode:
            return None
        created = record.get("created")
        result = record.get("result")
        if not isinstance(created, (int, float)) or isinstance(created, bool) or not isinstance(result, dict):
            return None
        return float(created), result

    def _write_persistent_cache(self, run_id: str, mode: str, created: float, result: Mapping[str, Any]) -> None:
        state_dir = self._state_dir
        try:
            state_dir.mkdir(parents=True, exist_ok=True)
            path = self._cache_path(run_id, mode)
            temp = path.with_name(f".{path.name}.tmp-{os.getpid()}-{os.urandom(6).hex()}")
            payload = {
                "cacheVersion": 1,
                "runId": run_id,
                "mode": mode,
                "created": created,
                "result": dict(result),
            }
            temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            os.replace(temp, path)
        except OSError as exc:
            raise EngineError(
                "E_VERSION_GATE_CACHE",
                f"cannot persist run cache: {exc}",
                details={"path": str(state_dir), "reason": str(exc)},
                exit_code=1,
            ) from exc

    @contextlib.contextmanager
    def _run_lock(self, run_id: str, mode: str, timeout_seconds: float) -> Iterator[None]:
        lock_path = self._lock_path(run_id, mode)
        try:
            lock_path.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise EngineError("E_VERSION_GATE_CACHE", f"cannot create lock directory: {exc}", exit_code=1) from exc
        lock_wait = max(5.0, min(float(timeout_seconds) * 2.0 + 1.0, 60.0))
        deadline = time.monotonic() + lock_wait
        fd: int | None = None
        while True:
            try:
                fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
                try:
                    os.write(fd, str(os.getpid()).encode("ascii"))
                except OSError:
                    pass
                break
            except FileExistsError:
                try:
                    if time.time() - lock_path.stat().st_mtime > 120.0:
                        lock_path.unlink(missing_ok=True)
                        continue
                except OSError:
                    pass
                if time.monotonic() >= deadline:
                    raise EngineError(
                        "E_VERSION_GATE_LOCK_TIMEOUT",
                        "timed out waiting for concurrent version gate check",
                        details={"runId": run_id, "mode": mode},
                        exit_code=1,
                    )
                time.sleep(0.05)
            except OSError as exc:
                raise EngineError(
                    "E_VERSION_GATE_CACHE",
                    f"cannot acquire run lock: {exc}",
                    details={"path": str(lock_path), "reason": str(exc)},
                    exit_code=1,
                ) from exc
        try:
            yield
        finally:
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass
            try:
                lock_path.unlink(missing_ok=True)
            except OSError:
                pass

    def _resource_state(self) -> dict[str, Any]:
        docs_path = self.config.sdk.documentation
        samples_path = self.config.sdk.samples
        return {
            "documentation": _resource_available(docs_path),
            "samples": _resource_available(samples_path),
            "documentationPath": str(docs_path) if docs_path is not None else None,
            "samplesPath": str(samples_path) if samples_path is not None else None,
        }

    def _local_documentation_state(self) -> dict[str, Any]:
        sdk = self.config.sdk
        candidates: list[Path] = []
        if sdk.documentation_version_file is not None:
            candidates.append(sdk.documentation_version_file)
        if sdk.documentation is not None:
            fallback = sdk.documentation.joinpath(
                "public", *sdk.documentation_version_file_spec.split("/")
            )
            if fallback not in candidates:
                candidates.append(fallback)
        for candidate in candidates:
            if candidate.is_file():
                return _read_version_file(candidate, label="local_documentation")
        return {
            "status": "unavailable",
            "version": None,
            "source": str(candidates[0]) if candidates else None,
            "reason": "local_documentation_version_not_identifiable",
            "checkedPaths": [str(path) for path in candidates],
        }

    def _local_state(self) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
        sdk_state = _read_version_file(self.config.sdk.version_file, label="sdk")
        docs_state = self._local_documentation_state()
        resources = self._resource_state()
        return sdk_state, docs_state, resources

    def _fetch_remote_text(
        self,
        url: str,
        timeout_seconds: float,
    ) -> tuple[str | None, dict[str, Any] | None]:
        self.remote_call_count += 1
        try:
            raw = self.fetch(url, timeout_seconds)
        except urllib.error.HTTPError as exc:
            try:
                exc.close()
            except Exception:
                pass
            return None, {
                "status": "unavailable",
                "reason": "http_error",
                "httpStatus": exc.code,
                "error": str(exc),
            }
        except (TimeoutError, socket.timeout) as exc:
            return None, {"status": "unavailable", "reason": "timeout", "error": str(exc)}
        except urllib.error.URLError as exc:
            reason = "timeout" if isinstance(exc.reason, (TimeoutError, socket.timeout)) else "network_error"
            return None, {"status": "unavailable", "reason": reason, "error": str(exc)}
        except OSError as exc:
            return None, {"status": "unavailable", "reason": "network_error", "error": str(exc)}
        except Exception as exc:
            return None, {"status": "unavailable", "reason": "fetch_error", "error": str(exc)}
        if isinstance(raw, bytes):
            try:
                return raw.decode("utf-8-sig"), None
            except UnicodeDecodeError as exc:
                return None, {
                    "status": "parse_error",
                    "reason": "decode_error",
                    "error": str(exc),
                }
        if isinstance(raw, str):
            return raw, None
        return None, {
            "status": "parse_error",
            "reason": "invalid_payload",
            "error": f"unexpected response type {type(raw).__name__}",
        }

    def _online_state(
        self,
        *,
        cache_only: bool,
        offline: bool,
        timeout_seconds: float,
    ) -> tuple[dict[str, Any], bool]:
        url = self.config.sdk.release_notes_url
        if cache_only:
            return (
                {
                    "status": "cache_only",
                    "version": None,
                    "source": url,
                    "reason": "cache_only_path_does_not_contact_remote",
                },
                False,
            )
        if not self.online_enabled:
            return (
                {
                    "status": "disabled",
                    "version": None,
                    "source": url,
                    "reason": "online_version_gate_disabled",
                },
                False,
            )
        if offline:
            return (
                {
                    "status": "offline",
                    "version": None,
                    "source": url,
                    "reason": "offline_mode",
                },
                False,
            )
        text, error = self._fetch_remote_text(url, timeout_seconds)
        if error is not None:
            return (
                {
                    "status": error["status"],
                    "version": None,
                    "source": url,
                    "reason": "online_release_notes_" + error["reason"],
                    "error": error.get("error"),
                    **({"httpStatus": error["httpStatus"]} if "httpStatus" in error else {}),
                },
                True,
            )
        assert text is not None
        try:
            parsed = parse_release_notes_version(text, track=self.config.sdk.release_notes_track)
        except EngineError as exc:
            return (
                {
                    "status": "parse_error",
                    "version": None,
                    "source": url,
                    "reason": "online_release_notes_parse_error",
                    "error": exc.message,
                    "parseReason": exc.details.get("reason"),
                    "parseDetails": exc.details,
                },
                True,
            )
        version = {
            key: parsed[key]
            for key in ("raw", "normalized", "parts", "format", "componentCount")
        }
        return (
            {
                "status": "available",
                "version": version,
                "source": url,
                "track": parsed["track"],
                "previousReleases": parsed["previousReleases"],
                "reason": None,
            },
            True,
        )

    def _manifest_state(
        self,
        *,
        cache_only: bool,
        offline: bool,
        timeout_seconds: float,
    ) -> tuple[dict[str, Any], bool]:
        url = self.config.sdk.manifest_url
        if cache_only:
            return (
                {
                    "status": "cache_only",
                    "source": url,
                    "reason": "cache_only_path_does_not_contact_remote",
                },
                False,
            )
        if not self.online_enabled:
            return (
                {
                    "status": "disabled",
                    "source": url,
                    "reason": "online_version_gate_disabled",
                },
                False,
            )
        if offline:
            return (
                {
                    "status": "offline",
                    "source": url,
                    "reason": "offline_mode",
                },
                False,
            )
        text, error = self._fetch_remote_text(url, timeout_seconds)
        if error is not None:
            return (
                {
                    "status": error["status"],
                    "source": url,
                    "reason": "manifest_" + error["reason"],
                    "error": error.get("error"),
                    **({"httpStatus": error["httpStatus"]} if "httpStatus" in error else {}),
                },
                True,
            )
        assert text is not None
        try:
            parsed = parse_sdk_manifest(text)
        except EngineError as exc:
            return (
                {
                    "status": "parse_error",
                    "source": url,
                    "reason": "manifest_parse_error",
                    "error": exc.message,
                    "parseDetails": exc.details,
                },
                True,
            )
        return (
            {
                "status": "available",
                "source": url,
                "gameVersions": parsed["gameVersions"],
                "reason": None,
            },
            True,
        )

    def _build_result(
        self,
        *,
        run_id: str,
        cache_only: bool,
        offline: bool,
        timeout_seconds: float,
        ttl_seconds: int,
    ) -> dict[str, Any]:
        sdk_state, docs_state, resources = self._local_state()
        online_state, online_checked = self._online_state(
            cache_only=cache_only,
            offline=offline,
            timeout_seconds=timeout_seconds,
        )
        manifest_state, manifest_checked = self._manifest_state(
            cache_only=cache_only,
            offline=offline,
            timeout_seconds=timeout_seconds,
        )
        sdk_version = sdk_state.get("version") if sdk_state.get("status") == "available" else None
        docs_version = docs_state.get("version") if docs_state.get("status") == "available" else None
        online_version = online_state.get("version") if online_state.get("status") == "available" else None
        comparisons = {
            "sdkVsLocalDocumentation": _compare_versions(sdk_version, docs_version),
            "sdkVsOnline": _compare_versions(sdk_version, online_version),
            "localDocumentationVsOnline": _compare_versions(docs_version, online_version),
        }
        base = {
            "runId": run_id,
            "track": self.config.sdk.release_notes_track,
            "sdk": sdk_state,
            "localDocumentation": docs_state,
            "online": online_state,
            "manifest": manifest_state,
            "resources": resources,
            "comparisons": comparisons,
        }
        version_gate_ref = "vg_" + canonical_digest({"domain": VERSION_GATE_DOMAIN, "result": base})[:24]
        result = dict(base)
        result["versionGateRef"] = version_gate_ref
        result["ttlSeconds"] = ttl_seconds
        result["remoteChecked"] = bool(online_checked or manifest_checked)
        result["fromRunCache"] = False
        return result

    @staticmethod
    def _reused_result(stored: Mapping[str, Any]) -> dict[str, Any]:
        reused = copy.deepcopy(dict(stored))
        reused["fromRunCache"] = True
        reused["remoteChecked"] = False
        return reused

    def evaluate(
        self,
        run_id: str = "default",
        *,
        cache_only: bool = False,
        offline: bool = False,
        refresh: bool = False,
        timeout_seconds: float | None = None,
        ttl_seconds: int | None = None,
    ) -> dict[str, Any]:
        if not isinstance(run_id, str) or not run_id.strip():
            raise EngineError("E_VERSION_GATE_ARGUMENT", "run_id must be a non-empty string", exit_code=2)
        if not isinstance(cache_only, bool) or not isinstance(offline, bool) or not isinstance(refresh, bool):
            raise EngineError("E_VERSION_GATE_ARGUMENT", "cache_only/offline/refresh must be booleans", exit_code=2)
        timeout = (
            self.config.runtime.version_gate_timeout_seconds
            if timeout_seconds is None
            else timeout_seconds
        )
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0:
            raise EngineError("E_VERSION_GATE_ARGUMENT", "timeout_seconds must be positive", exit_code=2)
        ttl = self.config.runtime.version_gate_ttl_seconds if ttl_seconds is None else ttl_seconds
        if isinstance(ttl, bool) or not isinstance(ttl, int) or ttl < 0:
            raise EngineError("E_VERSION_GATE_ARGUMENT", "ttl_seconds must be a non-negative integer", exit_code=2)
        if cache_only:
            return self._build_result(
                run_id=run_id,
                cache_only=True,
                offline=False,
                timeout_seconds=float(timeout),
                ttl_seconds=int(ttl),
            )
        mode = "offline" if offline else "online"
        key = (run_id, mode)
        now = float(self.clock())
        memory = self._run_cache.get(key)
        if memory is not None and not refresh:
            age = now - memory["created"]
            if int(ttl) > 0 and age < int(ttl):
                return self._reused_result(memory["result"])
        if not refresh:
            disk = self._read_persistent_cache(run_id, mode)
            if disk is not None:
                created, stored = disk
                if int(ttl) > 0 and now - created < int(ttl):
                    self._run_cache[key] = {"created": created, "result": stored}
                    return self._reused_result(stored)
        with self._run_lock(run_id, mode, float(timeout)):
            if not refresh:
                # Another process/thread may have populated the run cache while
                # we waited for the lock.
                disk = self._read_persistent_cache(run_id, mode)
                if disk is not None:
                    created, stored = disk
                    if int(ttl) > 0 and now - created < int(ttl):
                        self._run_cache[key] = {"created": created, "result": stored}
                        return self._reused_result(stored)
            built = self._build_result(
                run_id=run_id,
                cache_only=False,
                offline=offline,
                timeout_seconds=float(timeout),
                ttl_seconds=int(ttl),
            )
            self._write_persistent_cache(run_id, mode, now, built)
            self._run_cache[key] = {"created": now, "result": built}
            return copy.deepcopy(built)


def evaluate_version_gate(
    config: EngineConfig,
    run_id: str = "default",
    **kwargs: Any,
) -> dict[str, Any]:
    return VersionGate(config).evaluate(run_id, **kwargs)
