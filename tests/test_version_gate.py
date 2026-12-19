from __future__ import annotations

import concurrent.futures
import json
import tempfile
import threading
import time
import unittest
import urllib.error
from pathlib import Path

from msfs_engine import version_gate as vg
from msfs_engine.errors import EngineError
from msfs_engine.version_gate import (
    VersionGate,
    evaluate_version_gate,
    parse_release_notes_version,
    parse_sdk_manifest,
    parse_version,
    parse_version_file,
)

from _support import (
    BASELINE_CACHE,
    BASELINE_MANIFEST,
    OPERATIONAL_CACHE,
    make_config,
    run_cli,
    sha256_file,
)

RELEASE_URL = "https://docs.flightsimulator.com/msfs2024/retail/introduction/sdk-release-notes/"
MANIFEST_URL = "https://sdk.flightsimulator.com/msfs2024/files/sdk.json"


def _make_sdk(
    root: Path,
    *,
    sdk_version: str | None = "1.7.3\n",
    docs_version: str | None = "1.7.3\n",
    docs: bool = True,
    samples: bool = True,
) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    if sdk_version is not None:
        (root / "version.txt").write_text(sdk_version, encoding="utf-8")
    if docs:
        docs_dir = root / "Documentation"
        docs_dir.mkdir(parents=True, exist_ok=True)
        (docs_dir / "index.html").write_text("<html>docs</html>", encoding="utf-8")
        if docs_version is not None:
            (docs_dir / "version.txt").write_text(docs_version, encoding="utf-8")
    if samples:
        samples_dir = root / "Samples"
        samples_dir.mkdir(parents=True, exist_ok=True)
        (samples_dir / "sample.txt").write_text("sample", encoding="utf-8")
    return root


def _release_html(
    version: str,
    *,
    previous: tuple[str, ...] = ("1.8.1", "1.8.0"),
    body: str = "<h3>Electrical System</h3><p>Version 2.3 is a system value, not an SDK release.</p>",
    canonical: str | None = RELEASE_URL,
) -> str:
    canonical_tag = f"<link rel=canonical href={canonical}>" if canonical else ""
    previous_html = "".join(
        f"<details><summary>SDK Release {old}</summary><div>Older notes Version {old}</div></details>"
        for old in previous
    )
    previous_section = (
        f"<h3 id=previous-sdk-release-notes>Previous SDK Release Notes</h3>{previous_html}"
        if previous
        else ""
    )
    return (
        "<html><head>"
        f"{canonical_tag}"
        "</head><body><main>"
        "<h1>SDK Release Notes</h1>"
        f"<h2 id=sdk-release-{version.replace('.', '')}>SDK Release {version}"
        "<a href=#sdk-release class=anchor aria-hidden=true>#</a></h2>"
        f"{body}"
        f"{previous_section}"
        "</main></body></html>"
    )


def _manifest_data(
    sdk_version: str = "1.8.2",
    *,
    simulator_version: str = "1.9.0.0",
    sample_versions: tuple[tuple[str, str], ...] = (
        ("Samples", "1.8.2"),
        ("Wwise Project", "1.8.1"),
        ("DA62 Sample", "1.8.0"),
        ("CabriG2 Sample", "1.8.0"),
    ),
) -> dict:
    samples_items = {
        name: {
            "type": "DownloadURL",
            "value": f"installers/{version}/MSFS2024_SDK_{name.replace(' ', '_')}_Installer_{version}.zip",
        }
        for name, version in sample_versions
    }
    return {
        "game_versions": [
            {
                "version": simulator_version,
                "online_doc": "https://docs.flightsimulator.com/msfs2024/retail/msfs-2024-sdk-introduction/",
                "alert": "",
                "release_notes": [sdk_version, "1.8.1", "1.7.3"],
                "downloads_menu": {
                    "Downloads": {"type": "Title"},
                    "SDK Installer (Core)": {
                        "type": "DownloadURL",
                        "value": f"installers/{sdk_version}/MSFS2024_SDK_Core_Installer_{sdk_version}.zip",
                    },
                    "SDK Installer (Documentation)": {
                        "type": "DownloadURL",
                        "value": f"installers/{sdk_version}/MSFS2024_SDK_Documentation_Installer_{sdk_version}.zip",
                    },
                    "Samples": {"type": "MenuItem", "items": samples_items},
                },
            }
        ]
    }


def _manifest_json(data: dict | None = None) -> str:
    return json.dumps(data if data is not None else _manifest_data(), ensure_ascii=False)


def _router_fetch(
    release_html: str,
    manifest_text: str,
    *,
    calls: list[str] | None = None,
    timeout_values: list[float] | None = None,
    delay: float = 0.0,
):
    if calls is None:
        calls = []
    if timeout_values is None:
        timeout_values = []

    def fetch(url: str, timeout: float) -> bytes:
        calls.append(url)
        timeout_values.append(timeout)
        if delay:
            time.sleep(delay)
        if url == MANIFEST_URL:
            return manifest_text.encode("utf-8")
        if url == RELEASE_URL:
            return release_html.encode("utf-8")
        raise AssertionError(f"unexpected URL fetched: {url}")

    return fetch, calls, timeout_values


class VersionGateTests(unittest.TestCase):
    def setUp(self) -> None:
        self._operational_before = sha256_file(OPERATIONAL_CACHE)
        self._fixture_before = sha256_file(BASELINE_CACHE)

    def tearDown(self) -> None:
        self.assertEqual(sha256_file(OPERATIONAL_CACHE), self._operational_before)
        self.assertEqual(sha256_file(BASELINE_CACHE), self._fixture_before)

    def test_version_parsing_version_file_and_structural_release_notes(self) -> None:
        self.assertEqual(parse_version("1.7.3\n")["parts"], [1, 7, 3])
        self.assertEqual(parse_version("v1.7.3")["normalized"], "1.7.3")
        self.assertEqual(parse_version("Version: 1.8.2.4")["componentCount"], 4)
        self.assertEqual(parse_version("SDK version 1.8")["normalized"], "1.8")
        for bad in ("", "not-a-version", "1.7.3-beta", "1.7.3.4.5", "2026-12-19"):
            with self.subTest(bad=bad):
                with self.assertRaises(EngineError) as ctx:
                    parse_version(bad)
                self.assertEqual(ctx.exception.code, "E_VERSION_PARSE")

        # Representative SDK Core version.txt format: first line version,
        # second numeric line preserved separately and uninterpreted.
        version_file = parse_version_file("1.8.2\n2634044\n")
        self.assertEqual(version_file["normalized"], "1.8.2")
        self.assertEqual(version_file["additionalLines"], ["2634044"])
        self.assertNotIn("2634044", version_file["normalized"])
        multi = parse_version_file("\ufeff1.8.2\r\n2634044\r\nextra-meta\r\n")
        self.assertEqual(multi["normalized"], "1.8.2")
        self.assertEqual(multi["additionalLines"], ["2634044", "extra-meta"])
        with self.assertRaises(EngineError) as ctx:
            parse_version_file("not-a-version\n2634044\n")
        self.assertEqual(ctx.exception.code, "E_VERSION_PARSE")

        # Structural header parsing: arbitrary body versions and previous
        # release summaries must not hijack the current release.
        page = _release_html("1.8.2", previous=("1.8.1", "1.8.0"))
        parsed = parse_release_notes_version(page, track="retail")
        self.assertEqual(parsed["normalized"], "1.8.2")
        self.assertNotEqual(parsed["normalized"], "2.3")
        self.assertEqual(parsed["previousReleases"], ["1.8.1", "1.8.0"])
        self.assertEqual(parsed["track"], "retail")
        self.assertEqual(parsed["headerTag"], "h2")

        # Previous release summary never wins even when no current header is
        # present; non-SDK "Version X" headings are not SDK release headers.
        only_old = (
            "<html><body><main><h1>SDK Release Notes</h1>"
            "<details><summary>SDK Release 1.8.1</summary></details>"
            "</main></body></html>"
        )
        with self.assertRaises(EngineError) as ctx:
            parse_release_notes_version(only_old, track="retail")
        self.assertEqual(ctx.exception.code, "E_VERSION_PARSE")

        body_only = "<html><body><main><h1>SDK Release Notes</h1><p>Version 2.3</p><h2>Electrical System</h2></main></body></html>"
        with self.assertRaises(EngineError) as ctx:
            parse_release_notes_version(body_only, track="retail")
        self.assertEqual(ctx.exception.code, "E_VERSION_PARSE")

        ambiguous = (
            "<html><body><main><h1>SDK Release Notes</h1>"
            "<h2>SDK Release 1.8.2</h2><h2>SDK Release 1.8.3</h2>"
            "</main></body></html>"
        )
        with self.assertRaises(EngineError) as ctx:
            parse_release_notes_version(ambiguous, track="retail")
        self.assertEqual(ctx.exception.code, "E_VERSION_PARSE")
        self.assertIn("ambiguous", str(ctx.exception.details))

        malformed = "<html><body><main><h2>SDK Release upcoming</h2></main></body></html>"
        with self.assertRaises(EngineError) as ctx:
            parse_release_notes_version(malformed, track="retail")
        self.assertEqual(ctx.exception.code, "E_VERSION_PARSE")

    def test_retail_and_flighting_tracks_are_separated(self) -> None:
        both = (
            "<html><head><link rel=canonical href=" + RELEASE_URL + "></head><body><main>"
            "<h1>SDK Release Notes</h1>"
            "<h2>Retail</h2><h2>SDK Release 1.8.2</h2>"
            "<h2>Flighting</h2><h2>SDK Release 1.9.0</h2>"
            "</main></body></html>"
        )
        retail = parse_release_notes_version(both, track="retail")
        flighting = parse_release_notes_version(both, track="flighting")
        self.assertEqual(retail["normalized"], "1.8.2")
        self.assertEqual(retail["track"], "retail")
        self.assertEqual(flighting["normalized"], "1.9.0")
        self.assertEqual(flighting["track"], "flighting")

        flighting_only = _release_html(
            "1.9.0",
            canonical="https://docs.flightsimulator.com/msfs2024/flighting/introduction/sdk-release-notes/",
        )
        self.assertEqual(parse_release_notes_version(flighting_only, track="flighting")["normalized"], "1.9.0")
        with self.assertRaises(EngineError) as ctx:
            parse_release_notes_version(flighting_only, track="retail")
        self.assertEqual(ctx.exception.code, "E_VERSION_PARSE")
        self.assertEqual(ctx.exception.details.get("reason"), "track_mismatch")
        with self.assertRaises(EngineError) as ctx:
            parse_release_notes_version(both, track="unknown")
        self.assertEqual(ctx.exception.code, "E_VERSION_PARSE")

    def test_sdk_manifest_parser_separates_version_roles(self) -> None:
        data = _manifest_data("1.8.2", simulator_version="1.9.0.0")
        data["game_versions"].append(
            {
                "version": "1.8.0.0",
                "online_doc": "https://docs.flightsimulator.com/msfs2024/retail/introduction/sdk-release-notes/",
                "alert": "",
                "release_notes": ["1.7.3"],
                "downloads_menu": {
                    "SDK Installer (Core)": {
                        "type": "DownloadURL",
                        "value": "installers/1.7.3/MSFS2024_SDK_Core_Installer_1.7.3.zip",
                    },
                    "SDK Installer (Documentation)": {
                        "type": "DownloadURL",
                        "value": "installers/1.7.3/MSFS2024_SDK_Documentation_Installer_1.7.3.zip",
                    },
                    "Samples": {
                        "type": "MenuItem",
                        "items": {
                            "Samples": {
                                "type": "DownloadURL",
                                "value": "installers/1.7.3/MSFS2024_SDK_Samples_Installer_1.7.3.zip",
                            }
                        },
                    },
                },
            }
        )
        parsed = parse_sdk_manifest(_manifest_json(data))
        self.assertEqual(len(parsed["gameVersions"]), 2)
        first = parsed["gameVersions"][0]
        self.assertEqual(first["simulatorVersion"]["normalized"], "1.9.0.0")
        self.assertEqual(first["sdkInstallerCore"]["version"]["normalized"], "1.8.2")
        self.assertEqual(first["sdkInstallerDocumentation"]["version"]["normalized"], "1.8.2")
        self.assertEqual(first["releaseNotes"], ["1.8.2", "1.8.1", "1.7.3"])
        samples = {item["name"]: item["version"]["normalized"] for item in first["samplesInstallers"]}
        self.assertEqual(
            samples,
            {
                "Samples": "1.8.2",
                "Wwise Project": "1.8.1",
                "DA62 Sample": "1.8.0",
                "CabriG2 Sample": "1.8.0",
            },
        )
        # The simulator version is kept distinct and is not used as SDK version.
        self.assertNotEqual(
            first["simulatorVersion"]["normalized"],
            first["sdkInstallerCore"]["version"]["normalized"],
        )
        second = parsed["gameVersions"][1]
        self.assertEqual(second["simulatorVersion"]["normalized"], "1.8.0.0")
        self.assertEqual(second["sdkInstallerCore"]["version"]["normalized"], "1.7.3")
        self.assertEqual(second["samplesInstallers"][0]["version"]["normalized"], "1.7.3")

        for bad in (
            "{bad json",
            "[]",
            json.dumps({"game_versions": []}),
            json.dumps({"game_versions": [{"version": "1.9.0.0"}]}),
            json.dumps(
                {
                    "game_versions": [
                        {
                            "version": "1.9.0.0",
                            "release_notes": [],
                            "downloads_menu": {
                                "SDK Installer (Core)": {"type": "DownloadURL", "value": "no-version.zip"},
                                "SDK Installer (Documentation)": {
                                    "type": "DownloadURL",
                                    "value": "installers/1.8.2/doc.zip",
                                },
                                "Samples": {"type": "MenuItem", "items": {}},
                            },
                        }
                    ]
                }
            ),
        ):
            with self.subTest(bad=bad[:80]):
                with self.assertRaises(EngineError) as ctx:
                    parse_sdk_manifest(bad)
                self.assertEqual(ctx.exception.code, "E_MANIFEST_PARSE")

    def test_local_online_manifest_comparisons_and_cross_instance_reuse(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sdk = _make_sdk(
                root / "SDK ü",
                sdk_version="1.8.2\n2634044\n",
                docs_version="1.8.2\n",
            )
            config, _ = make_config(
                tmp,
                sdk={"root": str(sdk)},
                runtime={"version_gate_timeout_seconds": 2.5, "version_gate_ttl_seconds": 30},
            )
            calls: list[str] = []
            timeouts: list[float] = []
            fetch, calls, timeouts = _router_fetch(
                _release_html("1.8.2", previous=("1.8.1", "1.7.3")),
                _manifest_json(),
                calls=calls,
                timeout_values=timeouts,
            )
            clock = {"now": 100.0}
            gate = VersionGate(config, fetch=fetch, clock=lambda: clock["now"])
            result = gate.evaluate("run-1")
            self.assertTrue(result["remoteChecked"])
            self.assertFalse(result["fromRunCache"])
            self.assertEqual(result["track"], "retail")
            self.assertEqual(result["sdk"]["status"], "available")
            self.assertEqual(result["sdk"]["version"]["normalized"], "1.8.2")
            self.assertEqual(result["sdk"]["version"]["additionalLines"], ["2634044"])
            self.assertEqual(result["localDocumentation"]["version"]["normalized"], "1.8.2")
            self.assertEqual(result["online"]["status"], "available")
            self.assertEqual(result["online"]["version"]["normalized"], "1.8.2")
            self.assertEqual(result["online"]["previousReleases"], ["1.8.1", "1.7.3"])
            self.assertEqual(result["online"]["track"], "retail")
            self.assertEqual(result["manifest"]["status"], "available")
            manifest_entry = result["manifest"]["gameVersions"][0]
            self.assertEqual(manifest_entry["simulatorVersion"]["normalized"], "1.9.0.0")
            self.assertEqual(manifest_entry["sdkInstallerCore"]["version"]["normalized"], "1.8.2")
            self.assertEqual(
                manifest_entry["sdkInstallerDocumentation"]["version"]["normalized"], "1.8.2"
            )
            self.assertEqual(
                {item["name"]: item["version"]["normalized"] for item in manifest_entry["samplesInstallers"]},
                {
                    "Samples": "1.8.2",
                    "Wwise Project": "1.8.1",
                    "DA62 Sample": "1.8.0",
                    "CabriG2 Sample": "1.8.0",
                },
            )
            self.assertTrue(result["resources"]["documentation"])
            self.assertTrue(result["resources"]["samples"])
            self.assertEqual(
                result["comparisons"],
                {
                    "sdkVsLocalDocumentation": "equal",
                    "sdkVsOnline": "equal",
                    "localDocumentationVsOnline": "equal",
                },
            )
            self.assertEqual(set(calls), {RELEASE_URL, MANIFEST_URL})
            self.assertEqual(len(calls), 2)
            self.assertEqual(timeouts, [2.5, 2.5])
            self.assertTrue(result["versionGateRef"].startswith("vg_"))
            self.assertEqual(len(result["versionGateRef"]), len("vg_") + 24)

            # Same-instance memory reuse.
            reused = gate.evaluate("run-1")
            self.assertTrue(reused["fromRunCache"])
            self.assertFalse(reused["remoteChecked"])
            self.assertEqual(reused["versionGateRef"], result["versionGateRef"])
            self.assertEqual(len(calls), 2)

            # Separate Python instance sharing the same config/state reuses the
            # persisted run cache without any remote call.
            def should_not_fetch(url: str, timeout: float):
                raise AssertionError("separate instance should reuse persisted run cache")

            gate2 = VersionGate(config, fetch=should_not_fetch, clock=lambda: clock["now"])
            reused2 = gate2.evaluate("run-1")
            self.assertTrue(reused2["fromRunCache"])
            self.assertFalse(reused2["remoteChecked"])
            self.assertEqual(reused2["versionGateRef"], result["versionGateRef"])

            # New run performs a fresh check; online now newer.
            calls3: list[str] = []
            fetch3, calls3, _ = _router_fetch(
                _release_html("1.9.0", previous=("1.8.2",)),
                _manifest_json(_manifest_data("1.9.0", simulator_version="2.0.0.0")),
                calls=calls3,
            )
            gate3 = VersionGate(config, fetch=fetch3, clock=lambda: clock["now"])
            run2 = gate3.evaluate("run-2")
            self.assertEqual(set(calls3), {RELEASE_URL, MANIFEST_URL})
            self.assertEqual(len(calls3), 2)
            self.assertEqual(run2["online"]["version"]["normalized"], "1.9.0")
            self.assertEqual(run2["comparisons"]["sdkVsOnline"], "right_newer")
            self.assertEqual(run2["comparisons"]["localDocumentationVsOnline"], "right_newer")
            self.assertNotEqual(run2["versionGateRef"], result["versionGateRef"])

            # Refresh on the same run replaces the persisted cache for later
            # instances too.
            calls4: list[str] = []
            fetch4, calls4, _ = _router_fetch(
                _release_html("1.10.0"),
                _manifest_json(_manifest_data("1.10.0")),
                calls=calls4,
            )
            gate4 = VersionGate(config, fetch=fetch4, clock=lambda: clock["now"])
            refreshed = gate4.evaluate("run-1", refresh=True)
            self.assertEqual(len(calls4), 2)
            self.assertFalse(refreshed["fromRunCache"])
            self.assertEqual(refreshed["online"]["version"]["normalized"], "1.10.0")
            gate5 = VersionGate(config, fetch=should_not_fetch, clock=lambda: clock["now"])
            subsequent = gate5.evaluate("run-1")
            self.assertTrue(subsequent["fromRunCache"])
            self.assertEqual(subsequent["online"]["version"]["normalized"], "1.10.0")

    def test_ttl_expiry_uses_injected_clock_and_persistent_cache(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sdk = _make_sdk(Path(tmp) / "SDK")
            config, _ = make_config(tmp, sdk={"root": str(sdk)}, runtime={"version_gate_ttl_seconds": 10})
            calls: list[str] = []
            fetch, calls, _ = _router_fetch(_release_html("1.8.2"), _manifest_json(), calls=calls)
            clock = {"now": 50.0}
            gate = VersionGate(config, fetch=fetch, clock=lambda: clock["now"])
            first = gate.evaluate("run-ttl")
            self.assertEqual(len(calls), 2)
            clock["now"] = 55.0
            self.assertTrue(gate.evaluate("run-ttl")["fromRunCache"])
            self.assertEqual(len(calls), 2)
            clock["now"] = 61.0
            expired = gate.evaluate("run-ttl")
            self.assertFalse(expired["fromRunCache"])
            self.assertEqual(len(calls), 4)
            self.assertEqual(first["versionGateRef"], expired["versionGateRef"])

    def test_cache_only_offline_disabled_never_fetch_or_claim_equal(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sdk = _make_sdk(Path(tmp) / "SDK")
            config, _ = make_config(tmp, sdk={"root": str(sdk)})
            calls: list[str] = []
            fetch, calls, _ = _router_fetch(_release_html("1.8.2"), _manifest_json(), calls=calls)
            gate = VersionGate(config, fetch=fetch)
            cache_only = gate.evaluate("run-cache", cache_only=True)
            self.assertEqual(calls, [])
            self.assertEqual(cache_only["online"]["status"], "cache_only")
            self.assertEqual(cache_only["manifest"]["status"], "cache_only")
            self.assertFalse(cache_only["remoteChecked"])
            self.assertEqual(cache_only["comparisons"]["sdkVsOnline"], "unavailable")
            self.assertEqual(cache_only["comparisons"]["localDocumentationVsOnline"], "unavailable")

            # Cache-only does not poison the normal run gate.
            normal = gate.evaluate("run-cache")
            self.assertEqual(len(calls), 2)
            self.assertEqual(normal["online"]["status"], "available")
            self.assertEqual(normal["manifest"]["status"], "available")
            self.assertEqual(normal["comparisons"]["sdkVsOnline"], "right_newer")

            offline = gate.evaluate("run-offline", offline=True)
            self.assertEqual(len(calls), 2)
            self.assertEqual(offline["online"]["status"], "offline")
            self.assertEqual(offline["manifest"]["status"], "offline")
            self.assertFalse(offline["remoteChecked"])
            self.assertEqual(offline["comparisons"]["sdkVsOnline"], "unavailable")
            self.assertEqual(offline["comparisons"]["localDocumentationVsOnline"], "unavailable")

            disabled = VersionGate(config, fetch=fetch, online_enabled=False).evaluate("run-x")
            self.assertEqual(len(calls), 2)
            self.assertEqual(disabled["online"]["status"], "disabled")
            self.assertEqual(disabled["manifest"]["status"], "disabled")
            self.assertEqual(disabled["comparisons"]["sdkVsOnline"], "unavailable")
            self.assertEqual(disabled["comparisons"]["localDocumentationVsOnline"], "unavailable")

    def test_timeout_http_network_parse_errors_are_not_equal(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sdk = _make_sdk(Path(tmp) / "SDK", sdk_version="1.8.2\n", docs_version="1.8.2\n")
            config, _ = make_config(tmp, sdk={"root": str(sdk)})
            url = config.sdk.release_notes_url

            def timeout_fetch(_url: str, _timeout: float):
                raise TimeoutError("simulated timeout")

            result = VersionGate(config, fetch=timeout_fetch).evaluate("run-timeout")
            self.assertEqual(result["online"]["status"], "unavailable")
            self.assertEqual(result["online"]["reason"], "online_release_notes_timeout")
            self.assertEqual(result["manifest"]["status"], "unavailable")
            self.assertTrue(result["remoteChecked"])
            self.assertEqual(result["comparisons"]["sdkVsOnline"], "unavailable")
            self.assertEqual(result["comparisons"]["localDocumentationVsOnline"], "unavailable")

            def http_error_fetch(_url: str, _timeout: float):
                raise urllib.error.HTTPError(url, 503, "unavailable", None, None)

            result = VersionGate(config, fetch=http_error_fetch).evaluate("run-http")
            self.assertEqual(result["online"]["status"], "unavailable")
            self.assertEqual(result["online"]["reason"], "online_release_notes_http_error")
            self.assertEqual(result["online"]["httpStatus"], 503)
            self.assertNotEqual(result["comparisons"]["sdkVsOnline"], "equal")

            def network_fetch(_url: str, _timeout: float):
                raise urllib.error.URLError("simulated offline")

            result = VersionGate(config, fetch=network_fetch).evaluate("run-net")
            self.assertEqual(result["online"]["status"], "unavailable")
            self.assertEqual(result["online"]["reason"], "online_release_notes_network_error")
            self.assertNotEqual(result["comparisons"]["sdkVsOnline"], "equal")

            # Malformed release page: explicit parse_error, never body 2.3.
            def malformed_page_fetch(url_fetched: str, _timeout: float):
                if url_fetched == MANIFEST_URL:
                    return _manifest_json().encode("utf-8")
                return b"<html><main><p>Electrical System Version 2.3</p></main></html>"

            result = VersionGate(config, fetch=malformed_page_fetch).evaluate("run-parse")
            self.assertEqual(result["online"]["status"], "parse_error")
            self.assertEqual(result["online"]["reason"], "online_release_notes_parse_error")
            self.assertIsNone(result["online"]["version"])
            self.assertEqual(result["manifest"]["status"], "available")
            self.assertNotEqual(result["comparisons"]["sdkVsOnline"], "equal")
            self.assertNotEqual(result["comparisons"]["localDocumentationVsOnline"], "equal")

            # Unknown/ambiguous release header -> parse_error.
            def ambiguous_page_fetch(url_fetched: str, _timeout: float):
                if url_fetched == MANIFEST_URL:
                    return _manifest_json().encode("utf-8")
                return (
                    b"<html><main><h2>SDK Release 1.8.2</h2>"
                    b"<h2>SDK Release 1.8.3</h2></main></html>"
                )

            result = VersionGate(config, fetch=ambiguous_page_fetch).evaluate("run-ambig")
            self.assertEqual(result["online"]["status"], "parse_error")
            self.assertIsNone(result["online"]["version"])

            # Malformed manifest JSON -> manifest parse_error, release still works.
            def malformed_manifest_fetch(url_fetched: str, _timeout: float):
                if url_fetched == MANIFEST_URL:
                    return b"{not valid json"
                return _release_html("1.8.2").encode("utf-8")

            result = VersionGate(config, fetch=malformed_manifest_fetch).evaluate("run-manifest-parse")
            self.assertEqual(result["online"]["status"], "available")
            self.assertEqual(result["online"]["version"]["normalized"], "1.8.2")
            self.assertEqual(result["manifest"]["status"], "parse_error")
            self.assertEqual(result["manifest"]["reason"], "manifest_parse_error")

            # Manifest with simulator version different from SDK version must
            # not override the SDK release comparison.
            def version_roles_fetch(url_fetched: str, _timeout: float):
                if url_fetched == MANIFEST_URL:
                    return _manifest_json(_manifest_data("1.8.2", simulator_version="2.3.0.0")).encode("utf-8")
                return _release_html("1.8.2").encode("utf-8")

            result = VersionGate(config, fetch=version_roles_fetch).evaluate("run-roles")
            self.assertEqual(result["manifest"]["gameVersions"][0]["simulatorVersion"]["normalized"], "2.3.0.0")
            self.assertEqual(result["comparisons"]["sdkVsOnline"], "equal")
            self.assertEqual(result["online"]["version"]["normalized"], "1.8.2")

            def bad_encoding_fetch(url_fetched: str, _timeout: float):
                if url_fetched == MANIFEST_URL:
                    return _manifest_json().encode("utf-8")
                return b"\xff\xfe\x00"

            result = VersionGate(config, fetch=bad_encoding_fetch).evaluate("run-decode")
            self.assertEqual(result["online"]["status"], "parse_error")
            self.assertNotEqual(result["comparisons"]["sdkVsOnline"], "equal")

    def test_local_missing_malformed_resources_and_wine_prefix(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sdk = _make_sdk(root / "SDK", sdk_version="1.7.3-beta\n", docs_version=None, docs=True, samples=False)
            config, _ = make_config(tmp, sdk={"root": str(sdk)})
            fetch, _calls, _ = _router_fetch(_release_html("1.8.2"), _manifest_json())
            result = VersionGate(config, fetch=fetch).evaluate("r1")
            self.assertEqual(result["sdk"]["status"], "parse_error")
            self.assertEqual(result["localDocumentation"]["status"], "unavailable")
            self.assertTrue(result["resources"]["documentation"])
            self.assertFalse(result["resources"]["samples"])
            self.assertEqual(result["comparisons"]["sdkVsOnline"], "unavailable")
            self.assertEqual(result["comparisons"]["localDocumentationVsOnline"], "unavailable")

            missing_sdk = _make_sdk(root / "SDK-empty", sdk_version=None, docs_version=None, docs=False, samples=False)
            config2, _ = make_config(root / "cfg2", cache=BASELINE_CACHE, sdk={"root": str(missing_sdk)})
            result2 = VersionGate(config2, fetch=fetch).evaluate("r1")
            self.assertEqual(result2["sdk"]["status"], "unavailable")
            self.assertEqual(result2["sdk"]["reason"], "sdk_file_missing")
            self.assertFalse(result2["resources"]["documentation"])
            self.assertFalse(result2["resources"]["samples"])
            self.assertNotEqual(result2["comparisons"]["sdkVsOnline"], "equal")

            # Local documentation version fallback under Documentation/public.
            sdk_public = _make_sdk(root / "SDK-public", sdk_version="1.8.2\n2634044\n", docs_version=None)
            public_dir = sdk_public / "Documentation" / "public"
            public_dir.mkdir(parents=True)
            (public_dir / "version.txt").write_text("1.8.2\n", encoding="utf-8")
            config3, _ = make_config(root / "cfg3", sdk={"root": str(sdk_public)})
            result3 = VersionGate(config3, fetch=fetch).evaluate("r1")
            self.assertEqual(result3["sdk"]["version"]["normalized"], "1.8.2")
            self.assertEqual(result3["sdk"]["version"]["additionalLines"], ["2634044"])
            self.assertEqual(result3["localDocumentation"]["status"], "available")
            self.assertEqual(result3["localDocumentation"]["version"]["normalized"], "1.8.2")
            self.assertEqual(result3["comparisons"]["sdkVsLocalDocumentation"], "equal")

        with tempfile.TemporaryDirectory() as tmp:
            prefix = Path(tmp) / "Proton Prefix ü" / "pfx"
            sdk_win = prefix / "drive_c" / "MSFS 2024 SDK"
            _make_sdk(sdk_win, sdk_version="1.8.2\n2634044\n", docs_version="1.8.2\n")
            config, _ = make_config(
                tmp,
                sdk={"root": r"C:\MSFS 2024 SDK", "wine_prefix": str(prefix)},
            )
            offline = evaluate_version_gate(config, "wine-run", offline=True)
            self.assertEqual(offline["sdk"]["status"], "available")
            self.assertEqual(offline["sdk"]["version"]["normalized"], "1.8.2")
            self.assertEqual(offline["sdk"]["version"]["additionalLines"], ["2634044"])
            self.assertTrue(offline["resources"]["documentation"])
            self.assertTrue(offline["resources"]["samples"])
            self.assertEqual(offline["online"]["status"], "offline")
            self.assertEqual(offline["manifest"]["status"], "offline")
            self.assertEqual(offline["comparisons"]["sdkVsOnline"], "unavailable")
            self.assertEqual(offline["comparisons"]["localDocumentationVsOnline"], "unavailable")

    def test_cli_cross_process_reuse_and_concurrency(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sdk = _make_sdk(Path(tmp) / "SDK", sdk_version="1.8.2\n2634044\n", docs_version="1.8.2\n")
            config, config_path = make_config(tmp, sdk={"root": str(sdk)})
            first = run_cli(
                "version-gate",
                "--offline",
                "--run-id",
                "shared-run",
                "--config",
                str(config_path),
            )
            self.assertEqual(first.returncode, 0, msg=first.stderr)
            first_payload = json.loads(first.stdout)
            first_result = first_payload["result"]
            self.assertFalse(first_result["fromRunCache"])
            self.assertEqual(first_result["sdk"]["version"]["normalized"], "1.8.2")
            self.assertEqual(first_result["sdk"]["version"]["additionalLines"], ["2634044"])
            self.assertEqual(first_result["online"]["status"], "offline")
            self.assertEqual(first_result["manifest"]["status"], "offline")
            self.assertEqual(first_result["comparisons"]["sdkVsOnline"], "unavailable")
            state_files = list((config.paths.state / "version_gate").glob("run_*.json"))
            self.assertGreaterEqual(len(state_files), 1)

            # A separate CLI process with the same run_id reuses the persisted
            # cache instead of re-evaluating/fetching.
            second = run_cli(
                "version-gate",
                "--offline",
                "--run-id",
                "shared-run",
                "--config",
                str(config_path),
            )
            self.assertEqual(second.returncode, 0, msg=second.stderr)
            second_result = json.loads(second.stdout)["result"]
            self.assertTrue(second_result["fromRunCache"])
            self.assertFalse(second_result["remoteChecked"])
            self.assertEqual(second_result["versionGateRef"], first_result["versionGateRef"])

            cache_only = run_cli(
                "version-gate",
                "--cache-only",
                "--run-id",
                "shared-run",
                "--config",
                str(config_path),
            )
            self.assertEqual(cache_only.returncode, 0, msg=cache_only.stderr)
            cache_only_result = json.loads(cache_only.stdout)["result"]
            self.assertEqual(cache_only_result["online"]["status"], "cache_only")
            self.assertEqual(cache_only_result["manifest"]["status"], "cache_only")
            self.assertEqual(cache_only_result["comparisons"]["sdkVsOnline"], "unavailable")

        # Concurrent instances in one run share the lock/cache so each remote
        # endpoint is fetched only once.
        with tempfile.TemporaryDirectory() as tmp:
            sdk = _make_sdk(Path(tmp) / "SDK", sdk_version="1.8.2\n", docs_version="1.8.2\n")
            config, _ = make_config(tmp, sdk={"root": str(sdk)})
            lock = threading.Lock()
            fetch_calls: list[str] = []

            def slow_fetch(url: str, timeout: float) -> bytes:
                with lock:
                    fetch_calls.append(url)
                time.sleep(0.15)
                if url == MANIFEST_URL:
                    return _manifest_json().encode("utf-8")
                return _release_html("1.8.2").encode("utf-8")

            barrier = threading.Barrier(2)

            def run_one():
                gate = VersionGate(config, fetch=slow_fetch)
                barrier.wait()
                return gate.evaluate("concurrent-run")

            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(lambda _: run_one(), range(2)))
            self.assertEqual(fetch_calls.count(RELEASE_URL), 1)
            self.assertEqual(fetch_calls.count(MANIFEST_URL), 1)
            self.assertEqual(len(fetch_calls), 2)
            refs = {item["versionGateRef"] for item in results}
            self.assertEqual(len(refs), 1)
            self.assertEqual(sorted(item["fromRunCache"] for item in results), [False, True])
            self.assertTrue(all(item["online"]["version"]["normalized"] == "1.8.2" for item in results))


if __name__ == "__main__":
    unittest.main()
