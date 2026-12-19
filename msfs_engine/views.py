"""Deterministic read-only cache views and lookup service (M3).

The service scans the parsed cache in memory (no database, FTS, embeddings or
external dependencies). Results are deterministic candidates: returning a
candidate is never a semantic sufficiency judgment. A ``viewRef`` binds a
snapshot to its exact cache bytes/hash; using it against a modified cache
fails closed with ``E_CACHE_VIEW_STALE``.
"""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
from typing import Any, Iterable, Mapping

from . import validation
from .config import DEFAULT_RUNTIME, EngineConfig, load_config
from .errors import EngineError
from .jsonutil import StrictJSONError, loads_strict
from .schema import canonical_digest

MILESTONE = "M3"
VIEW_PREFIX = "view_"
VIEW_DOMAIN = "msfs_engine.view.v1"


def _make_view_ref(cache_hash: str) -> str:
    digest = hashlib.sha256((VIEW_DOMAIN + "|" + cache_hash).encode("utf-8")).hexdigest()
    return VIEW_PREFIX + digest[:24]


def _load_cache_payload(
    cache_path: str | Path | None = None,
    *,
    data: dict[str, Any] | None = None,
    config: EngineConfig | None = None,
) -> tuple[dict[str, Any], str, str | None]:
    if data is not None:
        if not isinstance(data, dict):
            raise EngineError("E_CACHE_INVALID", "cache data must be an object", details={"reason": "not an object"})
        cache_hash = canonical_digest(data)
        return data, cache_hash, None
    if cache_path is not None:
        path = Path(cache_path)
    elif config is not None:
        path = config.paths.cache
    else:
        path = load_config().paths.cache
    try:
        raw = path.read_bytes()
    except FileNotFoundError as exc:
        raise EngineError(
            "E_CACHE_READ",
            f"cache file not found: {path}",
            details={"path": str(path), "reason": "file not found"},
        ) from exc
    except OSError as exc:
        raise EngineError(
            "E_CACHE_READ",
            f"cannot read cache file: {exc}",
            details={"path": str(path), "reason": str(exc)},
        ) from exc
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise EngineError(
            "E_CACHE_INVALID_JSON",
            f"cache is not valid UTF-8: {exc}",
            details={"path": str(path), "reason": str(exc)},
        ) from exc
    try:
        parsed = loads_strict(text)
    except json.JSONDecodeError as exc:
        raise EngineError(
            "E_CACHE_INVALID_JSON",
            f"cache is not valid JSON: {exc.msg}",
            details={"path": str(path), "line": exc.lineno, "column": exc.colno},
        ) from exc
    except StrictJSONError as exc:
        raise EngineError(
            "E_CACHE_INVALID_JSON",
            f"cache is not valid JSON: {exc}",
            details={"path": str(path), "reason": str(exc)},
        ) from exc
    if not isinstance(parsed, dict):
        raise EngineError("E_CACHE_INVALID", "cache root must be an object", details={"path": str(path)})
    return parsed, hashlib.sha256(raw).hexdigest(), str(path)


def _stale_error(provided: Any, current: str, cache_hash: str) -> EngineError:
    return EngineError(
        "E_CACHE_VIEW_STALE",
        "cache changed since the viewRef was generated",
        details={"providedViewRef": provided, "currentViewRef": current, "cacheHash": cache_hash},
        exit_code=1,
    )


def _require_string_filter(value: Any, name: str, *, nullable: bool = True) -> str | None:
    if value is None:
        if nullable:
            return None
        raise EngineError("E_LOOKUP_ARGUMENT", f"{name} must be a string", exit_code=2)
    if not isinstance(value, str):
        raise EngineError(
            "E_LOOKUP_ARGUMENT",
            f"{name} must be a string",
            details={"field": name, "actual": type(value).__name__},
            exit_code=2,
        )
    return value


class CacheView:
    """Immutable read-only view of one parsed cache snapshot."""

    def __init__(
        self,
        data: Mapping[str, Any],
        *,
        cache_hash: str,
        source: str | None = None,
        guide: Mapping[str, Any] | str | Path | None = None,
        config: EngineConfig | None = None,
        validate: bool = True,
    ) -> None:
        if validate:
            report = validation.validate_cache_document(data, guide=guide)
            if not report["ok"]:
                raise EngineError(
                    "E_CACHE_INVALID",
                    "cache validation failed",
                    details={"report": report},
                    exit_code=1,
                )
        self._data = data
        self.cache_hash = cache_hash
        self.source = source
        self.view_ref = _make_view_ref(cache_hash)
        runtime = config.runtime if config is not None else None
        self._default_limit = (
            runtime.lookup_default_limit
            if runtime is not None
            else int(DEFAULT_RUNTIME["lookup_default_limit"])
        )
        self._max_limit = (
            runtime.lookup_max_limit
            if runtime is not None
            else int(DEFAULT_RUNTIME["lookup_max_limit"])
        )
        self._snippet_chars = (
            runtime.lookup_snippet_chars
            if runtime is not None
            else int(DEFAULT_RUNTIME["lookup_snippet_chars"])
        )
        self._records: list[dict[str, Any]] = []
        self._by_id: dict[str, dict[str, Any]] = {}
        self._build_indexes()

    def _build_indexes(self) -> None:
        categories = self._data.get("categories", [])
        for category in categories:
            if not isinstance(category, dict):
                continue
            number = category.get("number")
            category_title = category.get("title", "")
            for index, entry in enumerate(category.get("entries", [])):
                if not isinstance(entry, dict):
                    continue
                entry_id = entry.get("id", "")
                title = entry.get("title", "")
                claim = entry.get("claim", "")
                status = entry.get("status")
                status_values = [str(v) for v in entry.get("statusValues", [])]
                sources = [str(v) for v in entry.get("sources", [])]
                tags = [str(v) for v in entry.get("tags", [])]
                notes = entry.get("_notes")
                user = entry.get("user")
                fields = {
                    "entryId": str(entry_id),
                    "title": str(title),
                    "category": f"{category_title} {number}",
                    "tags": " ".join(tags),
                    "content": "\n".join(
                        part
                        for part in (
                            str(claim),
                            str(notes) if isinstance(notes, str) else "",
                            str(user) if isinstance(user, str) else "",
                        )
                        if part
                    ),
                    "status": " ".join(
                        [status if isinstance(status, str) else "", " ".join(status_values)]
                    ),
                    "sources": " ".join(sources),
                }
                folded = {key: value.casefold() for key, value in fields.items()}
                record = {
                    "entry": entry,
                    "entryId": entry_id,
                    "title": title,
                    "categoryNumber": number,
                    "categoryTitle": category_title,
                    "index": index,
                    "folded": folded,
                    "searchable": " \n ".join(folded.values()),
                    "tagsFolded": {tag.casefold() for tag in tags},
                    "statusFolded": {sv.casefold() for sv in status_values},
                    "kind": entry.get("kind"),
                    "statusValues": status_values,
                }
                self._records.append(record)
                if isinstance(entry_id, str):
                    self._by_id[entry_id] = record

    @property
    def data(self) -> Mapping[str, Any]:
        return self._data

    def summary(self) -> dict[str, Any]:
        return {
            "viewRef": self.view_ref,
            "cacheHash": self.cache_hash,
            "source": self.source,
            "entries": len(self._records),
            "categories": len(self._data.get("categories", [])),
        }

    def _snippet(self, record: dict[str, Any], terms: list[str], max_chars: int) -> tuple[str, bool]:
        claim = str(record["entry"].get("claim", ""))
        if len(claim) <= max_chars:
            return claim, False
        folded_claim = claim.casefold()
        position = -1
        for term in terms:
            found = folded_claim.find(term)
            if found != -1 and (position == -1 or found < position):
                position = found
        if position < 0:
            start = 0
        else:
            start = max(0, position - max_chars // 3)
            if start + max_chars > len(claim):
                start = max(0, len(claim) - max_chars)
        snippet = claim[start : start + max_chars]
        return snippet, True

    def lookup(
        self,
        query: str = "",
        *,
        entry_id: str | None = None,
        title: str | None = None,
        category: str | None = None,
        tag: str | None = None,
        status: str | Iterable[str] | None = None,
        kind: str | None = None,
        limit: int | None = None,
        offset: int = 0,
        include_full: bool = False,
        snippet_chars: int | None = None,
    ) -> dict[str, Any]:
        if not isinstance(query, str):
            raise EngineError("E_LOOKUP_ARGUMENT", "query must be a string", exit_code=2)
        entry_id = _require_string_filter(entry_id, "entry_id")
        title = _require_string_filter(title, "title")
        category = _require_string_filter(category, "category")
        tag = _require_string_filter(tag, "tag")
        kind = _require_string_filter(kind, "kind")
        if status is not None and not isinstance(status, str):
            if isinstance(status, (list, tuple, set)) and all(isinstance(item, str) for item in status):
                statuses = list(status)
            else:
                raise EngineError("E_LOOKUP_ARGUMENT", "status must be a string or array of strings", exit_code=2)
        elif isinstance(status, str):
            statuses = [status]
        else:
            statuses = []
        if not isinstance(offset, int) or isinstance(offset, bool) or offset < 0:
            raise EngineError("E_LOOKUP_ARGUMENT", "offset must be a non-negative integer", exit_code=2)
        if limit is None:
            effective_limit = self._default_limit
            limit_clamped = False
        else:
            if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
                raise EngineError("E_LOOKUP_ARGUMENT", "limit must be a positive integer", exit_code=2)
            effective_limit = limit
            limit_clamped = False
            if effective_limit > self._max_limit:
                effective_limit = self._max_limit
                limit_clamped = True
        if snippet_chars is None:
            max_chars = self._snippet_chars
        else:
            if not isinstance(snippet_chars, int) or isinstance(snippet_chars, bool) or snippet_chars < 1:
                raise EngineError("E_LOOKUP_ARGUMENT", "snippet_chars must be a positive integer", exit_code=2)
            max_chars = snippet_chars

        terms = [term for term in query.casefold().split() if term]
        status_folded = [value.casefold() for value in statuses]
        matches: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
        for record in self._records:
            matched_fields: list[str] = []
            ok = True
            if entry_id is not None:
                if record["folded"]["entryId"] != entry_id.casefold():
                    ok = False
                else:
                    matched_fields.append("entryId")
            if ok and title is not None:
                if title.casefold() not in record["folded"]["title"]:
                    ok = False
                else:
                    matched_fields.append("title")
            if ok and category is not None:
                category_folded = category.casefold()
                if category_folded.isdigit():
                    category_ok = category_folded == str(record["categoryNumber"])
                else:
                    category_ok = category_folded in str(record["categoryTitle"]).casefold()
                if not category_ok:
                    ok = False
                else:
                    matched_fields.append("category")
            if ok and tag is not None:
                if tag.casefold() not in record["tagsFolded"]:
                    ok = False
                else:
                    matched_fields.append("tags")
            if ok and status_folded:
                if not any(value in record["statusFolded"] for value in status_folded):
                    ok = False
                else:
                    matched_fields.append("status")
            if ok and kind is not None:
                if record["kind"] != kind:
                    ok = False
                else:
                    matched_fields.append("kind")
            if ok and terms:
                if not all(term in record["searchable"] for term in terms):
                    ok = False
                else:
                    for field_name in ("entryId", "title", "category", "tags", "content", "status", "sources"):
                        if any(term in record["folded"][field_name] for term in terms):
                            if field_name not in matched_fields:
                                matched_fields.append(field_name)
            if not ok:
                continue
            exact_rank = 1
            if entry_id is not None or title is not None:
                exact_rank = 0
            if query:
                query_folded = query.strip().casefold()
                if query_folded == record["folded"]["entryId"] or query_folded == record["folded"]["title"]:
                    exact_rank = 0
            sort_key = (exact_rank, record["categoryNumber"] if isinstance(record["categoryNumber"], int) else -1, record["index"])
            matches.append((sort_key, {"record": record, "matched_fields": matched_fields}))

        matches.sort(key=lambda item: item[0])
        total = len(matches)
        page_slice = matches[offset : offset + effective_limit]
        results: list[dict[str, Any]] = []
        for _sort_key, match in page_slice:
            record = match["record"]
            entry = record["entry"]
            category_meta = {"number": record["categoryNumber"], "title": record["categoryTitle"]}
            citation = f"category {record['categoryNumber']} — {record['title']}"
            snippet, truncated = self._snippet(record, terms, max_chars)
            candidate: dict[str, Any] = {
                "entryId": record["entryId"],
                "title": record["title"],
                "category": category_meta,
                "citation": citation,
                "kind": record["kind"],
                "statusValues": list(record["statusValues"]),
                "matchReason": list(match["matched_fields"]),
                "snippet": snippet,
                "snippetTruncated": truncated,
            }
            if include_full:
                candidate["entry"] = copy.deepcopy(entry)
            results.append(candidate)
        end = offset + len(results)
        has_more = end < total
        return {
            "viewRef": self.view_ref,
            "cacheHash": self.cache_hash,
            "source": self.source,
            "candidateOnly": True,
            "total": total,
            "offset": offset,
            "limit": effective_limit,
            "limitClamped": limit_clamped,
            "returned": len(results),
            "hasMore": has_more,
            "nextOffset": end if has_more else None,
            "results": results,
        }

    def get_entry(self, entry_id: str) -> dict[str, Any]:
        if not isinstance(entry_id, str) or not entry_id.strip():
            raise EngineError("E_LOOKUP_ARGUMENT", "entry_id must be a non-empty string", exit_code=2)
        record = self._by_id.get(entry_id)
        if record is None:
            raise EngineError(
                "E_ENTRY_NOT_FOUND",
                f"entry not found: {entry_id}",
                details={"entryId": entry_id, "viewRef": self.view_ref},
                exit_code=1,
            )
        return {
            "viewRef": self.view_ref,
            "cacheHash": self.cache_hash,
            "source": self.source,
            "entryId": entry_id,
            "category": {"number": record["categoryNumber"], "title": record["categoryTitle"]},
            "citation": f"category {record['categoryNumber']} — {record['title']}",
            "entry": copy.deepcopy(record["entry"]),
        }


def build_cache_view(
    cache_path: str | Path | None = None,
    *,
    data: dict[str, Any] | None = None,
    config: EngineConfig | None = None,
    guide: Mapping[str, Any] | str | Path | None = None,
    validate: bool = True,
) -> CacheView:
    parsed, cache_hash, source = _load_cache_payload(cache_path, data=data, config=config)
    return CacheView(
        parsed,
        cache_hash=cache_hash,
        source=source,
        guide=guide,
        config=config,
        validate=validate,
    )


def build_view(
    cache_path: str | Path | None = None,
    *,
    data: dict[str, Any] | None = None,
    config: EngineConfig | None = None,
    guide: Mapping[str, Any] | str | Path | None = None,
) -> CacheView:
    return build_cache_view(cache_path, data=data, config=config, guide=guide)


def verify_view_ref(
    view_ref: str,
    *,
    cache_path: str | Path | None = None,
    data: dict[str, Any] | None = None,
    config: EngineConfig | None = None,
    guide: Mapping[str, Any] | str | Path | None = None,
) -> dict[str, Any]:
    parsed, cache_hash, source = _load_cache_payload(cache_path, data=data, config=config)
    current = _make_view_ref(cache_hash)
    if not isinstance(view_ref, str) or view_ref != current:
        raise _stale_error(view_ref, current, cache_hash)
    view = CacheView(
        parsed,
        cache_hash=cache_hash,
        source=source,
        guide=guide,
        config=config,
        validate=True,
    )
    return {"ok": True, "viewRef": view.view_ref, "cacheHash": view.cache_hash, "source": view.source}


def cache_lookup(
    query: str = "",
    *,
    cache_path: str | Path | None = None,
    data: dict[str, Any] | None = None,
    config: EngineConfig | None = None,
    guide: Mapping[str, Any] | str | Path | None = None,
    view_ref: str | None = None,
    **filters: Any,
) -> dict[str, Any]:
    parsed, cache_hash, source = _load_cache_payload(cache_path, data=data, config=config)
    if view_ref is not None:
        current = _make_view_ref(cache_hash)
        if not isinstance(view_ref, str) or view_ref != current:
            raise _stale_error(view_ref, current, cache_hash)
    view = CacheView(
        parsed,
        cache_hash=cache_hash,
        source=source,
        guide=guide,
        config=config,
        validate=True,
    )
    return view.lookup(query, **filters)


def get_entry(
    entry_id: str,
    *,
    cache_path: str | Path | None = None,
    data: dict[str, Any] | None = None,
    config: EngineConfig | None = None,
    guide: Mapping[str, Any] | str | Path | None = None,
    view_ref: str | None = None,
) -> dict[str, Any]:
    parsed, cache_hash, source = _load_cache_payload(cache_path, data=data, config=config)
    if view_ref is not None:
        current = _make_view_ref(cache_hash)
        if not isinstance(view_ref, str) or view_ref != current:
            raise _stale_error(view_ref, current, cache_hash)
    view = CacheView(
        parsed,
        cache_hash=cache_hash,
        source=source,
        guide=guide,
        config=config,
        validate=True,
    )
    return view.get_entry(entry_id)


lookup_cache = cache_lookup
