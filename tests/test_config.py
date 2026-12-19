from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from msfs_engine.config import ENV_CONFIG_VAR, load_config
from msfs_engine.errors import ConfigError

from _support import BASELINE_CACHE, REPO_ROOT, write_json


class ConfigTests(unittest.TestCase):
    def test_default_config_is_portable_and_read_only(self) -> None:
        staging = REPO_ROOT / ".cache_staging"
        before_entries = sorted(p.relative_to(staging).as_posix() for p in staging.rglob("*"))
        config = load_config(env={})
        after_entries = sorted(p.relative_to(staging).as_posix() for p in staging.rglob("*"))
        self.assertEqual(before_entries, after_entries)
        self.assertIsNone(config.source)
        self.assertEqual(config.base_dir, REPO_ROOT.resolve())
        self.assertEqual(config.paths.cache, REPO_ROOT / "MSFS2024_informations.json")
        self.assertEqual(config.paths.staging, REPO_ROOT / ".cache_staging")
        self.assertEqual(config.paths.state, REPO_ROOT / ".cache_staging" / "state")
        self.assertEqual(config.paths.journal, REPO_ROOT / ".cache_staging" / "journal")
        self.assertEqual(config.paths.backup, REPO_ROOT / ".cache_staging" / "backups")
        self.assertEqual(config.paths.artifact, REPO_ROOT / ".cache_staging" / "artifacts")
        self.assertEqual(config.paths.log, REPO_ROOT / ".cache_staging" / "logs")
        self.assertIsNone(config.sdk.root)
        self.assertIsNone(config.sdk.documentation)
        self.assertIsNone(config.sdk.samples)
        self.assertIsNone(config.sdk.version_file)
        self.assertEqual(config.runtime.lock_timeout_seconds, 30.0)
        self.assertEqual(config.runtime.staging_retention_days, 30)
        self.assertTrue(all(value is False for value in config.features.values()))
        status = config.validate_paths(require_cache=True)
        self.assertTrue(status["cache"]["exists"])
        json.dumps(config.to_dict())

    def test_partial_config_unicode_paths_and_relative_resolution(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Config Späce üñïcode 2024"
            config_dir = root / "conf dir"
            cache_path = root / "cache dir ü" / "MSFS2024_informations.json"
            cache_path.parent.mkdir(parents=True)
            cache_path.write_bytes(BASELINE_CACHE.read_bytes())
            cfg_path = config_dir / "engine config.json"
            write_json(
                cfg_path,
                {
                    "paths": {
                        "cache": "../cache dir ü/MSFS2024_informations.json",
                        "staging": "../staging ü",
                        "state": "../state ü",
                        "journal": "../journal ü",
                        "backup": "../backup ü",
                        "artifact": "../artifact ü",
                        "log": "../log ü",
                    },
                    "runtime": {"lock_timeout_seconds": 12.5, "staging_retention_days": 7},
                    "features": {"cache_apply_ordinary": False},
                },
            )
            config = load_config(cfg_path, env={})
            self.assertEqual(config.source, cfg_path.resolve())
            self.assertEqual(config.base_dir, config_dir.resolve())
            self.assertEqual(config.paths.cache, cache_path.resolve())
            self.assertEqual(config.paths.staging, (root / "staging ü").resolve())
            self.assertEqual(config.paths.journal, (root / "journal ü").resolve())
            self.assertEqual(config.runtime.lock_timeout_seconds, 12.5)
            self.assertEqual(config.runtime.staging_retention_days, 7)
            self.assertEqual(config.runtime.journal_retention_days, 30)
            self.assertTrue(all(value is False for value in config.features.values()))
            # Resolving a partial config never creates the configured directories.
            self.assertFalse((root / "staging ü").exists())
            status = config.validate_paths(require_cache=True)
            self.assertTrue(status["cache"]["exists"])
            self.assertFalse(status["staging"]["exists"])

            env_result = load_config(env={ENV_CONFIG_VAR: str(cfg_path)})
            self.assertEqual(env_result.paths.cache, config.paths.cache)

    def test_env_precedence_and_base_dir_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env_cfg = root / "env.json"
            explicit_cfg = root / "explicit.json"
            write_json(env_cfg, {"runtime": {"lock_timeout_seconds": 11}})
            write_json(explicit_cfg, {"runtime": {"lock_timeout_seconds": 22}})
            chosen = load_config(
                explicit_cfg,
                env={ENV_CONFIG_VAR: str(env_cfg)},
            )
            self.assertEqual(chosen.runtime.lock_timeout_seconds, 22)
            env_chosen = load_config(env={ENV_CONFIG_VAR: str(env_cfg)})
            self.assertEqual(env_chosen.runtime.lock_timeout_seconds, 11)

            custom_base = root / "custom base ü"
            custom_base.mkdir()
            write_json(root / "rel.json", {"paths": {"cache": "sub/cache.json"}})
            config = load_config(root / "rel.json", base_dir=custom_base, env={})
            self.assertEqual(config.paths.cache, (custom_base / "sub" / "cache.json").resolve())

    def test_native_sdk_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            native_sdk = root / "SDK nativo ü"
            (native_sdk / "Documentation").mkdir(parents=True)
            (native_sdk / "Samples").mkdir()
            (native_sdk / "version.txt").write_text("1.7.3\n", encoding="utf-8")
            cfg = root / "native.json"
            write_json(
                cfg,
                {
                    "paths": {"cache": str(BASELINE_CACHE)},
                    "sdk": {"root": str(native_sdk)},
                },
            )
            config = load_config(cfg, env={})
            self.assertEqual(config.sdk.root, native_sdk.resolve())
            self.assertEqual(config.sdk.documentation, (native_sdk / "Documentation").resolve())
            self.assertEqual(config.sdk.samples, (native_sdk / "Samples").resolve())
            self.assertEqual(config.sdk.version_file, (native_sdk / "version.txt").resolve())
            status = config.validate_paths(require_cache=True, require_sdk=True)
            self.assertTrue(status["sdk_documentation"]["exists"])
            self.assertTrue(status["sdk_version_file"]["exists"])

    @unittest.skipIf(os.name == "nt", "Wine/Proton prefix mapping is Linux/POSIX-specific")
    def test_wine_proton_prefix_mapping(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            prefix = root / "Proton Prefix ü" / "pfx"
            sdk_in_prefix = prefix / "drive_c" / "MSFS 2024 SDK"
            (sdk_in_prefix / "Documentation").mkdir(parents=True)
            (sdk_in_prefix / "Samples").mkdir()
            (sdk_in_prefix / "version.txt").write_text("1.8.2\n", encoding="utf-8")
            wine_cfg = root / "wine.json"
            write_json(
                wine_cfg,
                {
                    "paths": {"cache": str(BASELINE_CACHE)},
                    "sdk": {
                        "root": r"C:\MSFS 2024 SDK",
                        "wine_prefix": str(prefix),
                        "documentation": "Documentation",
                        "samples": "Samples",
                        "version_file": "version.txt",
                    },
                },
            )
            wine_config = load_config(wine_cfg, env={})
            self.assertEqual(wine_config.sdk.root, (prefix / "drive_c" / "MSFS 2024 SDK").resolve())
            self.assertEqual(
                wine_config.sdk.documentation,
                (prefix / "drive_c" / "MSFS 2024 SDK" / "Documentation").resolve(),
            )
            self.assertEqual(wine_config.sdk.version_file.read_text(encoding="utf-8"), "1.8.2\n")
            self.assertEqual(wine_config.sdk.root_spec, r"C:\MSFS 2024 SDK")
            self.assertEqual(wine_config.sdk.wine_prefix, prefix.resolve())

            # Non-C drive maps through dosdevices (portable path logic).
            d_cfg = root / "wine-d.json"
            write_json(
                d_cfg,
                {
                    "paths": {"cache": str(BASELINE_CACHE)},
                    "sdk": {"root": r"D:\SDK Folder", "wine_prefix": str(prefix)},
                },
            )
            d_config = load_config(d_cfg, env={})
            self.assertEqual(
                d_config.sdk.root,
                (prefix / "dosdevices" / "d:" / "SDK Folder").resolve(),
            )

    def test_config_errors_are_structured(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            missing = root / "missing.json"
            with self.assertRaises(ConfigError) as ctx:
                load_config(missing, env={})
            self.assertEqual(ctx.exception.code, "E_CONFIG_FILE_NOT_FOUND")

            def check(code: str, data=None, *, raw: str | None = None, field: str | None = None) -> ConfigError:
                path = root / f"{code.lower()}_{len(list(root.iterdir()))}.json"
                if raw is not None:
                    path.write_text(raw, encoding="utf-8")
                else:
                    write_json(path, data)
                with self.assertRaises(ConfigError) as caught:
                    load_config(path, env={})
                self.assertEqual(caught.exception.code, code, msg=str(caught.exception))
                if field is not None:
                    self.assertEqual(caught.exception.details.get("field"), field)
                return caught.exception

            check("E_CONFIG_INVALID_JSON", raw="{bad")
            check("E_CONFIG_INVALID_JSON", raw='{"paths": {"cache": "a"}, "paths": {"cache": "b"}}')
            check("E_CONFIG_INVALID_JSON", raw='{"runtime": {"lock_timeout_seconds": NaN}}')
            check("E_CONFIG_INVALID_JSON", raw='{"runtime": {"lock_timeout_seconds": Infinity}}')
            check("E_CONFIG_INVALID_ROOT", raw="[]")
            check("E_CONFIG_UNKNOWN_KEY", {"model": "forbidden"}, field="model")
            check("E_CONFIG_UNKNOWN_KEY", {"paths": {"bogus": "x"}}, field="paths.bogus")
            check("E_CONFIG_INVALID_TYPE", {"paths": {"cache": 123}}, field="paths.cache")
            check("E_CONFIG_INVALID_VALUE", {"runtime": {"lock_timeout_seconds": 0}}, field="runtime.lock_timeout_seconds")
            check("E_CONFIG_INVALID_VALUE", {"runtime": {"version_gate_timeout_seconds": 0}}, field="runtime.version_gate_timeout_seconds")
            check("E_CONFIG_INVALID_VALUE", {"runtime": {"lookup_default_limit": 200, "lookup_max_limit": 100}}, field="runtime.lookup_default_limit")
            check("E_CONFIG_INVALID_VALUE", {"runtime": {"staging_retention_days": -1}}, field="runtime.staging_retention_days")
            check("E_CONFIG_INVALID_TYPE", {"runtime": {"journal_retention_days": True}}, field="runtime.journal_retention_days")
            check("E_CONFIG_INVALID_VALUE", {"sdk": {"release_notes_url": "ftp://example.invalid/notes"}}, field="sdk.release_notes_url")
            check("E_CONFIG_INVALID_TYPE", {"sdk": {"release_notes_url": 3}}, field="sdk.release_notes_url")
            check("E_CONFIG_INVALID_VALUE", {"sdk": {"manifest_url": "ftp://example.invalid/sdk.json"}}, field="sdk.manifest_url")
            check("E_CONFIG_INVALID_VALUE", {"sdk": {"release_notes_track": "beta"}}, field="sdk.release_notes_track")
            check("E_CONFIG_INVALID_VALUE", {"config_version": 99}, field="config_version")
            check("E_CONFIG_INVALID_TYPE", {"features": {"plugin_tools": "yes"}}, field="features.plugin_tools")
            check("E_CONFIG_UNKNOWN_KEY", {"features": {"unknown_flag": True}}, field="features.unknown_flag")
            check("E_CONFIG_INVALID_PATH", {"sdk": {"documentation": "../outside"}}, field="sdk.documentation")
            check("E_CONFIG_INVALID_PATH", {"sdk": {"samples": "/absolute"}}, field="sdk.samples")
            check(
                "E_CONFIG_PATH_COLLISION",
                {"paths": {"cache": "same", "staging": "same"}},
                field="paths.staging",
            )

            wcfg = root / "windows_no_prefix.json"
            write_json(wcfg, {"sdk": {"root": r"C:\MSFS 2024 SDK"}})
            with self.assertRaises(ConfigError) as ctx:
                load_config(wcfg, env={})
            self.assertEqual(ctx.exception.code, "E_CONFIG_SDK_PREFIX_REQUIRED")

            if os.name != "nt":
                bad_native = root / "windows_cache.json"
                write_json(bad_native, {"paths": {"cache": r"C:\cache.json"}})
                with self.assertRaises(ConfigError) as ctx:
                    load_config(bad_native, env={})
                self.assertEqual(ctx.exception.code, "E_CONFIG_INVALID_PATH")

            missing_cache_cfg = root / "missing_cache.json"
            write_json(missing_cache_cfg, {"paths": {"cache": "not-there.json"}})
            loaded = load_config(missing_cache_cfg, env={})
            with self.assertRaises(ConfigError) as ctx:
                loaded.validate_paths(require_cache=True)
            self.assertEqual(ctx.exception.code, "E_CONFIG_CACHE_NOT_FOUND")

            sdk_missing_cfg = root / "missing_sdk.json"
            write_json(
                sdk_missing_cfg,
                {
                    "paths": {"cache": str(BASELINE_CACHE)},
                    "sdk": {"root": "absent-sdk-dir"},
                },
            )
            loaded_sdk = load_config(sdk_missing_cfg, env={})
            with self.assertRaises(ConfigError) as ctx:
                loaded_sdk.validate_paths(require_sdk=True)
            self.assertEqual(ctx.exception.code, "E_CONFIG_SDK_NOT_FOUND")


if __name__ == "__main__":
    unittest.main()
