from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

from msfs_engine import config as config_mod
from msfs_engine import installer
from msfs_engine.errors import ConfigError, EngineError

from _support import (
    BASELINE_CACHE,
    OPERATIONAL_CACHE,
    REPO_ROOT,
    load_json,
    run_cli,
    run_python,
    sha256_bytes,
    sha256_file,
    write_json,
)


def _source_tree(root: Path) -> Path:
    src = root / "source Späce ü"
    shutil.copytree(
        REPO_ROOT / "msfs_engine",
        src / "msfs_engine",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    shutil.copytree(REPO_ROOT / "plugin" / "msfs-cache", src / "plugin" / "msfs-cache")
    shutil.copytree(REPO_ROOT / "custom agent", src / "custom agent")
    shutil.copytree(
        REPO_ROOT / "utilities",
        src / "utilities",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    shutil.copyfile(REPO_ROOT / "MSFS2024_informations.json", src / "MSFS2024_informations.json")
    return src


def _make_sdk(root: Path, name: str = "SDK Späce ü", *, docs: bool = True, samples: bool = True, version: bool = True) -> Path:
    sdk = root / name
    sdk.mkdir(parents=True, exist_ok=True)
    if docs:
        (sdk / "Documentation" / "public").mkdir(parents=True, exist_ok=True)
    if samples:
        (sdk / "Samples").mkdir(parents=True, exist_ok=True)
    if version:
        (sdk / "version.txt").write_text("1.7.3\n", encoding="utf-8")
    return sdk


def _fake_cli(path: Path, *, desktop: bool = False, version: str = "2.6.4") -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    if desktop:
        script = "#!/bin/sh\nif [ \"$1\" = \"--help\" ]; then echo 'usage: app --snap OUT.png'; fi\nexit 0\n"
    else:
        script = (
            "#!/bin/sh\n"
            "if [ \"$1\" = \"--help\" ]; then\n"
            "  echo 'USAGE opencode <subcommand> [flags]'\n"
            "  echo 'SUBCOMMANDS run debug serve auth'\n"
            "  exit 0\n"
            "fi\n"
            "if [ \"$1\" = \"--version\" ]; then echo 'opencode v2.6.4'; exit 0; fi\n"
            "exit 1\n"
        )
    path.write_text(script, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return str(path)


def _fake_old_python(path: Path) -> str:
    path.write_text("#!/bin/sh\necho '{\"version\":[3,8,0],\"executable\":\"/tmp/oldpython\"}'\n", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return str(path)


def _env_for(home: Path, *, extra: dict[str, str] | None = None) -> dict[str, str]:
    env = dict(os.environ)
    for key in list(env):
        if key.startswith("MSFS_") or key.startswith("OPENCODE_") or key in ("STEAM_ROOT", "STEAM_PATH"):
            env.pop(key, None)
    home.mkdir(parents=True, exist_ok=True)
    env["HOME"] = str(home)
    if extra:
        env.update(extra)
    return env


def _opts(root: Path, src: Path, cli: str, **overrides) -> installer.InstallOptions:
    home = root / "home"
    v = dict(
        source_root=src,
        opencode_cli=cli,
        opencode_config_dir=root / "xdg-config" / "opencode",
        python=sys_executable(),
        sdk_root=None,
        yes=True,
        env=_env_for(home),
        home=home,
        platform_name=os.name,
    )
    v.update(overrides)
    return installer.InstallOptions(**v)


def sys_executable() -> str:
    import sys

    return sys.executable


class M8ConfigPathTests(unittest.TestCase):
    def test_separate_documentation_and_samples_roots(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sdk = root / "SDK"
            sdk.mkdir()
            (sdk / "version.txt").write_text("1.7.3\n", encoding="utf-8")
            docs = root / "Docs Späce ü"
            (docs / "public").mkdir(parents=True)
            (docs / "public" / "version.txt").write_text("1.8.0\n", encoding="utf-8")
            samples = root / "Samples ü"
            samples.mkdir()
            cfg = root / "engine.json"
            write_json(
                cfg,
                {
                    "paths": {"cache": str(BASELINE_CACHE)},
                    "sdk": {
                        "root": str(sdk),
                        "documentation_root": str(docs),
                        "samples_root": str(samples),
                    },
                },
            )
            loaded = config_mod.load_config(cfg, env={})
            self.assertEqual(loaded.sdk.documentation, docs.resolve())
            self.assertEqual(loaded.sdk.samples, samples.resolve())
            self.assertEqual(loaded.sdk.documentation_version_file, (docs / "version.txt").resolve())
            self.assertEqual(loaded.sdk.version_file, (sdk / "version.txt").resolve())

    @unittest.skipIf(os.name == "nt", "Wine/Proton prefix mapping is Linux/POSIX-specific")
    def test_windows_sdk_and_separate_paths_in_prefix(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            prefix = root / "Proton Prefix ü"
            docs_win = prefix / "drive_c" / "MSFS Docs"
            samples_win = prefix / "drive_c" / "MSFS Samples"
            (docs_win / "public").mkdir(parents=True)
            (samples_win).mkdir(parents=True)
            cfg = root / "wine.json"
            write_json(
                cfg,
                {
                    "paths": {"cache": str(BASELINE_CACHE)},
                    "sdk": {
                        "root": r"C:\MSFS 2024 SDK",
                        "wine_prefix": str(prefix),
                        "documentation_root": r"C:\MSFS Docs",
                        "samples_root": r"C:\MSFS Samples",
                    },
                },
            )
            loaded = config_mod.load_config(cfg, env={})
            self.assertEqual(loaded.sdk.root, (prefix / "drive_c" / "MSFS 2024 SDK").resolve())
            self.assertEqual(loaded.sdk.documentation, docs_win.resolve())
            self.assertEqual(loaded.sdk.samples, samples_win.resolve())


@unittest.skipIf(os.name == "nt", "POSIX sandbox tests use shell test fixtures; Windows real run remains UNVERIFIED")
class M8InstallerTests(unittest.TestCase):
    def test_clean_install_idempotent_health_and_source_cache_preserved(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = _source_tree(root)
            sdk = _make_sdk(root)
            cli = _fake_cli(root / "bin" / "opencode-cli")
            opts = _opts(root, src, cli, sdk_root=str(sdk))
            source_cache_hash = sha256_file(src / "MSFS2024_informations.json")
            operational_hash = sha256_file(OPERATIONAL_CACHE)

            preview = installer.install(dataclasses.replace(opts, dry_run=True))
            self.assertEqual(preview["status"], "preview")
            self.assertTrue(preview["changed"])
            self.assertFalse((root / "xdg-config" / "opencode").exists())
            self.assertEqual(sha256_file(src / "MSFS2024_informations.json"), source_cache_hash)

            result = installer.install(opts)
            self.assertEqual(result["status"], "installed")
            self.assertEqual(result["action"], "installed")
            self.assertTrue(result["changed"])
            self.assertIsNotNone(result["backupId"])
            cfg_dir = root / "xdg-config" / "opencode"
            self.assertEqual(len(list((cfg_dir / "agents").glob("*.md"))), 7)
            for rel in installer.PLUGIN_REQUIRED_FILES:
                self.assertTrue((cfg_dir / "plugins" / "msfs-cache" / rel).is_file(), rel)
            self.assertTrue((cfg_dir / "plugins" / "msfs-cache" / "install.json").is_file())
            config = load_json(cfg_dir / "msfs-cache" / "engine.json")
            self.assertTrue(all(value is False for value in config["features"].values()))
            self.assertEqual(config["sdk"]["root"], str(sdk.resolve()))
            runtime_dir = cfg_dir / "msfs-cache" / "runtime"
            self.assertTrue((runtime_dir / "msfs_engine" / "__init__.py").is_file())
            self.assertTrue((runtime_dir / "utilities" / "MSFS2024_informations.guide.json").is_file())
            self.assertTrue((runtime_dir / "utilities" / "declog_chat.py").is_file())
            self.assertTrue((runtime_dir / "utilities" / "split_extracts.py").is_file())
            manifest = load_json(cfg_dir / "msfs-cache" / "installation.json")
            self.assertEqual(manifest["mode"], "standard")
            self.assertEqual(manifest["runtime"]["engineRoot"], str(runtime_dir.resolve()))
            self.assertFalse(manifest["runtime"]["linked"])
            pointer = load_json(cfg_dir / "plugins" / "msfs-cache" / "install.json")
            self.assertEqual(pointer["engineRoot"], str(runtime_dir.resolve()))
            self.assertIn(str(runtime_dir.resolve()), (cfg_dir / "agents" / "msfs-cache-updater.md").read_text(encoding="utf-8"))
            self.assertNotIn("{{REPO}}", (cfg_dir / "agents" / "msfs-cache-updater.md").read_text(encoding="utf-8"))
            user_cache = cfg_dir / "msfs-cache" / "user" / "MSFS2024_informations.json"
            self.assertEqual(sha256_file(user_cache), source_cache_hash)
            self.assertFalse((cfg_dir / "opencode.jsonc").exists())
            self.assertEqual(sha256_file(src / "MSFS2024_informations.json"), source_cache_hash)
            self.assertEqual(sha256_file(OPERATIONAL_CACHE), operational_hash)
            # Rendered agents have no unresolved placeholders and preserve approved modes/frontmatter.
            for filename in installer.AGENT_FILES:
                text = (cfg_dir / "agents" / filename).read_text(encoding="utf-8")
                self.assertNotIn("{{REPO}}", text)
                self.assertNotIn("{{SDK}}", text)
            self.assertIn("mode: primary", (cfg_dir / "agents" / "OpenCode MSFS.md").read_text(encoding="utf-8"))
            self.assertIn("mode: subagent", (cfg_dir / "agents" / "msfs-cache-updater.md").read_text(encoding="utf-8"))

            snapshot = {
                p.relative_to(cfg_dir).as_posix(): sha256_file(p)
                for p in cfg_dir.rglob("*")
                if p.is_file()
            }
            again = installer.install(opts)
            self.assertEqual(again["status"], "unchanged")
            self.assertFalse(again["changed"])
            self.assertIsNone(again["backupId"])
            self.assertEqual(
                {
                    p.relative_to(cfg_dir).as_posix(): sha256_file(p)
                    for p in cfg_dir.rglob("*")
                    if p.is_file()
                },
                snapshot,
            )
            self.assertEqual(len(list((cfg_dir / "msfs-cache" / "install-backups").glob("bk_*"))), 1)

            health = installer.health_check(opts)
            self.assertTrue(health["ok"])
            self.assertEqual(health["status"], "healthy")
            self.assertEqual(health["components"]["cache"]["entries"], 65)
            self.assertEqual(health["components"]["agents"]["installed"], 7)
            self.assertEqual(health["components"]["permissions"]["status"], "ok")
            self.assertEqual(health["components"]["hardcoding"]["status"], "ok")

    def test_real_opencode_v2_loads_installed_agents_and_plugin_pointer(self) -> None:
        actual_candidates = installer.find_opencode_cli_candidates(
            installer.InstallOptions(env=_env_for(Path.home()), home=Path.home(), platform_name=os.name)
        )
        if not actual_candidates:
            self.skipTest("no real OpenCode V2 CLI available on this machine")
        actual_cli = actual_candidates[0]["path"]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = _source_tree(root)
            sdk = _make_sdk(root)
            opts = _opts(root, src, actual_cli, sdk_root=str(sdk))
            installer.install(opts)
            runtime_dir = root / "xdg-config" / "opencode" / "msfs-cache" / "runtime"
            self.assertTrue((runtime_dir / "msfs_engine" / "__init__.py").is_file())
            # Standard install must not depend on the source checkout after installation.
            shutil.rmtree(src)
            self.assertFalse(src.exists())
            xdg_config = root / "xdg-config"
            cfg_dir = xdg_config / "opencode"
            run_env = os.environ.copy()
            for key in list(run_env):
                if key.startswith("MSFS_ENGINE_"):
                    run_env.pop(key, None)
            run_env.update(
                {
                    "XDG_CONFIG_HOME": str(xdg_config),
                    "XDG_DATA_HOME": str(root / "xdg-data"),
                    "XDG_CACHE_HOME": str(root / "xdg-cache"),
                    "XDG_STATE_HOME": str(root / "xdg-state"),
                }
            )
            project = root / "proj"
            project.mkdir()
            proc = subprocess.run(
                [actual_cli, "--standalone", "debug", "agents"],
                cwd=project,
                env=run_env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=45,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            agents = json.loads(proc.stdout)
            ids = {agent["id"] for agent in agents}
            expected_ids = {name[:-3] for name in installer.AGENT_FILES}
            self.assertTrue(expected_ids.issubset(ids), sorted(expected_ids - ids))
            self.assertIn("OpenCode MSFS", ids)
            log = root / "xdg-data" / "opencode" / "log" / "opencode.log"
            self.assertTrue(log.is_file())
            log_text = log.read_text(encoding="utf-8", errors="replace")
            self.assertIn("msfs-cache", log_text)
            self.assertNotIn("E_PLUGIN_INSTALL_CONFIG", log_text)
            self.assertNotIn("E_PLUGIN_MANIFEST", log_text)

    def test_upgrade_preserves_user_cache_state_foreign_files_and_features(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = _source_tree(root)
            sdk = _make_sdk(root)
            cli = _fake_cli(root / "bin" / "opencode-cli")
            user_cache = root / "user custom cache.json"
            user_cache.parent.mkdir(parents=True, exist_ok=True)
            data = load_json(BASELINE_CACHE)
            data["editionTrail"]["rows"][0]["summary"] += " (user evolution)"
            write_json(user_cache, data)
            cache_hash = sha256_file(user_cache)
            cfg_dir = root / "xdg-config" / "opencode"
            cfg_dir.mkdir(parents=True)
            jsonc = cfg_dir / "opencode.jsonc"
            jsonc_text = (
                "{\n"
                "  // keep this comment\n"
                "  \"provider\": {\"custom\": {\"apiKey\": \"not-a-real-secret\"}},\n"
                "  \"mcp\": {\"local\": {\"type\": \"local\", \"command\": [\"echo\", \"hi\"]}},\n"
                "  \"plugin\": [\"other-plugin\"]\n"
                "}\n"
            )
            jsonc.write_text(jsonc_text, encoding="utf-8")
            foreign_agents = {
                "architect.md": "---\nmode: primary\n---\nfake architect\n",
                "developer.md": "---\nmode: subagent\n---\nfake developer\n",
                "auditor.md": "---\nmode: subagent\n---\nfake auditor\n",
            }
            (cfg_dir / "agents").mkdir(parents=True)
            for name, text in foreign_agents.items():
                (cfg_dir / "agents" / name).write_text(text, encoding="utf-8")
            other_plugin = cfg_dir / "plugins" / "other-plugin"
            other_plugin.mkdir(parents=True)
            (other_plugin / "index.ts").write_text("other plugin\n", encoding="utf-8")

            opts = _opts(root, src, cli, sdk_root=str(sdk), cache_path=user_cache)
            result = installer.install(opts)
            self.assertEqual(result["status"], "installed")
            self.assertTrue(result["cache"]["preservedExisting"])
            self.assertFalse(result["cache"]["copiedFromDistribution"])
            self.assertEqual(sha256_file(user_cache), cache_hash)
            for name, text in foreign_agents.items():
                self.assertEqual((cfg_dir / "agents" / name).read_text(encoding="utf-8"), text)
            self.assertEqual((other_plugin / "index.ts").read_text(encoding="utf-8"), "other plugin\n")
            self.assertEqual(jsonc.read_text(encoding="utf-8"), jsonc_text)

            # Simulate operational transactional state associated with the configured cache.
            config_path = cfg_dir / "msfs-cache" / "engine.json"
            config_data = load_json(config_path)
            state_dir = Path(config_data["paths"]["state"])
            journal_dir = Path(config_data["paths"]["journal"])
            state_dir.mkdir(parents=True, exist_ok=True)
            journal_dir.mkdir(parents=True, exist_ok=True)
            (state_dir / "legacy_active.json").write_text('{"stateVersion":1,"retired":{}}\n', encoding="utf-8")
            (journal_dir / "current.json").write_text('{"journalVersion":1,"state":"completed"}\n', encoding="utf-8")
            sidecar = user_cache.parent / f".{user_cache.name}.msfs_engine"
            sidecar.mkdir(exist_ok=True)
            binding = sidecar / "identity.json"
            binding.write_text('{"bindingVersion":1}\n', encoding="utf-8")
            # Preserve existing feature flag and trigger an actual upgrade by changing a source agent.
            config_data["features"]["cache_apply_ordinary"] = True
            config_path.write_bytes(installer._json_bytes(config_data))
            state_hashes = {
                "legacy": sha256_file(state_dir / "legacy_active.json"),
                "journal": sha256_file(journal_dir / "current.json"),
                "binding": sha256_file(binding),
            }
            agent_src = src / "custom agent" / "OpenCode MSFS.md"
            agent_src.write_text(agent_src.read_text(encoding="utf-8") + "\n<!-- M8 upgrade fixture -->\n", encoding="utf-8")
            upgrade_opts = _opts(root, src, cli, cache_path=None)  # no SDK override: preserve existing config
            upgrade = installer.install(upgrade_opts)
            self.assertEqual(upgrade["status"], "updated")
            self.assertEqual(upgrade["detection"]["status"], "installed")
            self.assertIn("<!-- M8 upgrade fixture -->", (cfg_dir / "agents" / "OpenCode MSFS.md").read_text(encoding="utf-8"))
            self.assertEqual(sha256_file(user_cache), cache_hash)
            upgraded_config = load_json(config_path)
            self.assertTrue(upgraded_config["features"]["cache_apply_ordinary"])
            self.assertEqual(upgraded_config["paths"], config_data["paths"])
            self.assertEqual(sha256_file(state_dir / "legacy_active.json"), state_hashes["legacy"])
            self.assertEqual(sha256_file(journal_dir / "current.json"), state_hashes["journal"])
            self.assertEqual(sha256_file(binding), state_hashes["binding"])
            for name, text in foreign_agents.items():
                self.assertEqual((cfg_dir / "agents" / name).read_text(encoding="utf-8"), text)
            self.assertEqual((other_plugin / "index.ts").read_text(encoding="utf-8"), "other plugin\n")
            self.assertEqual(jsonc.read_text(encoding="utf-8"), jsonc_text)
            self.assertEqual(len(list((cfg_dir / "msfs-cache" / "install-backups").glob("bk_*"))), 2)

    def test_legacy_migration_backs_up_agents_and_adopts_existing_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = _source_tree(root)
            sdk = _make_sdk(root)
            cli = _fake_cli(root / "bin" / "opencode-cli")
            cfg_dir = root / "xdg-config" / "opencode"
            agents_dir = cfg_dir / "agents"
            agents_dir.mkdir(parents=True)
            legacy_text = "---\ndescription: legacy updater\nmode: primary\n---\nlegacy prompt\n"
            (agents_dir / "msfs-cache-updater.md").write_text(legacy_text, encoding="utf-8")
            (agents_dir / "plan-msfs.md").write_text("---\ndescription: old planner\nmode: all\n---\nold\n", encoding="utf-8")
            (agents_dir / "architect.md").write_text("foreign architect\n", encoding="utf-8")
            staging = src / ".cache_staging"
            (staging / "state").mkdir(parents=True, exist_ok=True)
            (staging / "journal").mkdir(parents=True, exist_ok=True)
            state_file = staging / "state" / "legacy_active.json"
            journal_file = staging / "journal" / "current.json"
            state_file.write_text('{"stateVersion":1,"retired":{"legacy_confidence:x":1}}\n', encoding="utf-8")
            journal_file.write_text('{"journalVersion":1,"state":"completed"}\n', encoding="utf-8")
            sidecar = src / ".MSFS2024_informations.json.msfs_engine"
            sidecar.mkdir()
            binding = sidecar / "identity.json"
            binding.write_text('{"bindingVersion":1,"cachePath":"legacy"}\n', encoding="utf-8")
            source_cache_hash = sha256_file(src / "MSFS2024_informations.json")
            state_hashes = (sha256_file(state_file), sha256_file(journal_file), sha256_file(binding))

            result = installer.install(_opts(root, src, cli, sdk_root=str(sdk)))
            self.assertEqual(result["detection"]["status"], "legacy")
            self.assertEqual(result["status"], "migrated-legacy")
            self.assertEqual(result["backupId"], "bk_0001")
            config = load_json(cfg_dir / "msfs-cache" / "engine.json")
            self.assertEqual(config["paths"]["cache"], str((src / "MSFS2024_informations.json").resolve()))
            self.assertEqual(config["paths"]["state"], str((staging / "state").resolve()))
            self.assertEqual(config["paths"]["journal"], str((staging / "journal").resolve()))
            self.assertTrue(result["cache"]["legacyStateDetected"])
            self.assertEqual(sha256_file(src / "MSFS2024_informations.json"), source_cache_hash)
            self.assertEqual(
                (sha256_file(state_file), sha256_file(journal_file), sha256_file(binding)),
                state_hashes,
            )
            backup_manifest = load_json(cfg_dir / "msfs-cache" / "install-backups" / "bk_0001" / "transaction.json")
            self.assertEqual(backup_manifest["operation"], "install")
            backed_targets = {entry["target"] for entry in backup_manifest["entries"] if entry.get("existed")}
            self.assertIn(str(agents_dir / "msfs-cache-updater.md"), backed_targets)
            self.assertIn(str(agents_dir / "plan-msfs.md"), backed_targets)
            self.assertEqual((agents_dir / "architect.md").read_text(encoding="utf-8"), "foreign architect\n")
            self.assertEqual(len(list(agents_dir.glob("*.md"))), 8)

    def test_untracked_previous_v2_upgrade_and_stale_file_cleanup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = _source_tree(root)
            sdk = _make_sdk(root)
            cli = _fake_cli(root / "bin" / "opencode-cli")
            cfg_dir = root / "xdg-config" / "opencode"
            (cfg_dir / "agents").mkdir(parents=True)
            (cfg_dir / "agents" / "OpenCode MSFS.md").write_text("old v2 orchestrator\n", encoding="utf-8")
            plugin_dir = cfg_dir / "plugins" / "msfs-cache"
            plugin_dir.mkdir(parents=True)
            (plugin_dir / "index.ts").write_text("old plugin\n", encoding="utf-8")
            result = installer.install(_opts(root, src, cli, sdk_root=str(sdk)))
            self.assertEqual(result["detection"]["status"], "previous-v2")
            self.assertEqual(result["status"], "upgraded-v2")
            self.assertIn("mode: primary", (cfg_dir / "agents" / "OpenCode MSFS.md").read_text(encoding="utf-8"))
            self.assertTrue((plugin_dir / "runtime.mjs").is_file())
            backup = load_json(cfg_dir / "msfs-cache" / "install-backups" / "bk_0001" / "transaction.json")
            existed = {entry["target"] for entry in backup["entries"] if entry.get("existed")}
            self.assertIn(str(cfg_dir / "agents" / "OpenCode MSFS.md"), existed)
            self.assertIn(str(plugin_dir / "index.ts"), existed)

            # Introduce a stale file recorded in the previous manifest to exercise owned cleanup.
            install_file = cfg_dir / "msfs-cache" / "installation.json"
            manifest = load_json(install_file)
            stale = plugin_dir / "old-stale.js"
            stale.write_text("stale\n", encoding="utf-8")
            manifest["files"].append({"component": "plugin", "path": str(stale), "sha256": hashlib.sha256(b"stale\n").hexdigest()})
            install_file.write_bytes(installer._json_bytes(manifest))
            second = installer.install(_opts(root, src, cli, sdk_root=str(sdk)))
            self.assertEqual(second["status"], "updated")
            self.assertFalse(stale.exists())

    def test_rollback_and_selective_uninstall_preserve_unrelated_and_user_data(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = _source_tree(root)
            sdk = _make_sdk(root)
            cli = _fake_cli(root / "bin" / "opencode-cli")
            cfg_dir = root / "xdg-config" / "opencode"
            (cfg_dir / "agents").mkdir(parents=True)
            (cfg_dir / "agents" / "auditor.md").write_text("foreign auditor\n", encoding="utf-8")
            (cfg_dir / "opencode.jsonc").write_text("{\n // comment\n \"mcp\": {}\n}\n", encoding="utf-8")
            opts = _opts(root, src, cli, sdk_root=str(sdk))
            first = installer.install(opts)
            self.assertEqual(first["status"], "installed")
            cfg_file = cfg_dir / "msfs-cache" / "engine.json"
            agent_file = cfg_dir / "agents" / "OpenCode MSFS.md"
            plugin_file = cfg_dir / "plugins" / "msfs-cache" / "index.ts"
            runtime_file = cfg_dir / "msfs-cache" / "runtime" / "msfs_engine" / "__init__.py"
            cache_file = cfg_dir / "msfs-cache" / "user" / "MSFS2024_informations.json"
            baseline_files = {p: sha256_file(p) for p in (cfg_file, agent_file, plugin_file, runtime_file, cache_file)}

            dry_uninstall = installer.uninstall(dataclasses.replace(opts, components=["plugin"], dry_run=True))
            self.assertEqual(dry_uninstall["status"], "preview")
            self.assertTrue(plugin_file.exists())
            plugin_uninstall = installer.uninstall(dataclasses.replace(opts, components=["plugin"]))
            self.assertEqual(plugin_uninstall["status"], "uninstalled")
            self.assertFalse((cfg_dir / "plugins" / "msfs-cache").exists())
            self.assertTrue(agent_file.exists())
            self.assertTrue(cfg_file.exists())
            self.assertTrue(runtime_file.exists())
            self.assertEqual((cfg_dir / "agents" / "auditor.md").read_text(encoding="utf-8"), "foreign auditor\n")
            self.assertEqual((cfg_dir / "opencode.jsonc").read_text(encoding="utf-8"), "{\n // comment\n \"mcp\": {}\n}\n")
            restored_plugin = installer.rollback(opts)
            self.assertEqual(restored_plugin["status"], "rolled_back")
            self.assertTrue(plugin_file.exists())
            self.assertEqual(sha256_file(plugin_file), baseline_files[plugin_file])

            uninstall_all = installer.uninstall(opts)
            self.assertEqual(uninstall_all["status"], "uninstalled")
            self.assertFalse(agent_file.exists())
            self.assertFalse(cfg_file.exists())
            self.assertFalse(runtime_file.exists())
            self.assertTrue(cache_file.exists())
            self.assertEqual(sha256_file(cache_file), baseline_files[cache_file])
            self.assertEqual((cfg_dir / "agents" / "auditor.md").read_text(encoding="utf-8"), "foreign auditor\n")
            self.assertEqual((cfg_dir / "opencode.jsonc").read_text(encoding="utf-8"), "{\n // comment\n \"mcp\": {}\n}\n")

            restored_all = installer.rollback(opts)
            self.assertEqual(restored_all["status"], "rolled_back")
            self.assertEqual(sha256_file(cfg_file), baseline_files[cfg_file])
            self.assertEqual(sha256_file(agent_file), baseline_files[agent_file])
            self.assertEqual(sha256_file(runtime_file), baseline_files[runtime_file])
            self.assertEqual(sha256_file(cache_file), baseline_files[cache_file])

            explicit_data = installer.uninstall(dataclasses.replace(opts, components=["data"]))
            self.assertEqual(explicit_data["status"], "uninstalled")
            self.assertFalse(cache_file.exists())
            self.assertTrue(agent_file.exists())
            self.assertTrue(cfg_file.exists())

    def test_interrupted_install_is_recovered_on_next_install(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = _source_tree(root)
            sdk = _make_sdk(root)
            cli = _fake_cli(root / "bin" / "opencode-cli")
            opts = _opts(root, src, cli, sdk_root=str(sdk))

            def crash(operation: str, target: Path, index: int) -> None:
                if index == 2:
                    raise SystemExit("simulated process interruption")

            crashing = dataclasses.replace(opts, fault_hook=crash)
            with self.assertRaises(SystemExit):
                installer.install(crashing)
            cfg_dir = root / "xdg-config" / "opencode"
            self.assertTrue((cfg_dir / "msfs-cache" / "install-backups" / "bk_0001" / "transaction.json").is_file())
            tx = load_json(cfg_dir / "msfs-cache" / "install-backups" / "bk_0001" / "transaction.json")
            self.assertEqual(tx["status"], "in_progress")
            # Some files were written before the simulated crash; the manifest is still absent.
            self.assertFalse((cfg_dir / "msfs-cache" / "installation.json").exists())

            recovered = installer.install(opts)
            self.assertEqual(recovered["status"], "installed")
            self.assertEqual(recovered["recoveredTransactions"], ["bk_0001"])
            self.assertEqual(recovered["backupId"], "bk_0002")
            first_tx = load_json(cfg_dir / "msfs-cache" / "install-backups" / "bk_0001" / "transaction.json")
            self.assertEqual(first_tx["status"], "rolled_back")
            self.assertTrue(first_tx.get("recovered"))
            health = installer.health_check(opts)
            self.assertTrue(health["ok"])
            self.assertEqual(health["status"], "healthy")
            self.assertTrue((cfg_dir / "agents" / "OpenCode MSFS.md").is_file())
            self.assertTrue((cfg_dir / "msfs-cache" / "installation.json").is_file())

    def test_wine_prefix_separate_sdk_paths_symlink_and_steam_detection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = _source_tree(root)
            cli = _fake_cli(root / "bin" / "opencode-cli")
            home = root / "Home Späce"
            home.mkdir()
            # Steam root + two library folders, each with a Wine/Proton prefix SDK.
            steam = home / ".local" / "share" / "Steam"
            (steam / "steamapps").mkdir(parents=True)
            lib1 = root / "Library One ü"
            lib2 = root / "Library Two"
            for i, lib in enumerate((lib1, lib2), 1):
                pfx = lib / "steamapps" / "compatdata" / str(2537590 + i) / "pfx"
                sdk_dir = pfx / "drive_c" / "MSFS 2024 SDK"
                (sdk_dir / "Documentation" / "public").mkdir(parents=True)
                (sdk_dir / "Samples").mkdir()
                (sdk_dir / "version.txt").write_text("1.7.3\n", encoding="utf-8")
            (steam / "steamapps" / "libraryfolders.vdf").write_text(
                f'"libraryfolders"\n{{\n  "0"\n  {{\n    "path" "{lib1.as_posix()}"\n  }}\n  "1"\n  {{\n    "path" "{lib2.as_posix()}"\n  }}\n}}\n',
                encoding="utf-8",
            )
            env = _env_for(home, extra={"STEAM_ROOT": str(steam)})
            detect_opts = installer.InstallOptions(env=env, home=home, platform_name=os.name)
            candidates = installer.detect_sdk_candidates(detect_opts)
            self.assertEqual(len(candidates), 2, candidates)
            self.assertTrue(all(c["kind"] == "wine-prefix" for c in candidates))
            self.assertTrue(all(c["root"] == r"C:\MSFS 2024 SDK" for c in candidates))

            ambig_opts = installer.InstallOptions(
                source_root=src,
                opencode_cli=cli,
                opencode_config_dir=root / "cfg ambig",
                python=sys_executable(),
                env=env,
                home=home,
                platform_name=os.name,
                yes=True,
            )
            with self.assertRaises(EngineError) as ctx:
                installer.install(ambig_opts)
            self.assertEqual(ctx.exception.code, "E_INSTALL_SDK_AMBIGUOUS")

            chosen = candidates[0]
            opts = installer.InstallOptions(
                source_root=src,
                opencode_cli=cli,
                opencode_config_dir=root / "cfg chosen",
                python=sys_executable(),
                sdk_root=chosen["root"],
                wine_prefix=chosen["wine_prefix"],
                env=env,
                home=home,
                platform_name=os.name,
                yes=True,
            )
            result = installer.install(opts)
            self.assertEqual(result["status"], "installed")
            self.assertEqual(result["sdk"]["kind"], "wine-prefix")
            cfg = load_json(root / "cfg chosen" / "msfs-cache" / "engine.json")
            expected_sdk = Path(chosen["wine_prefix"]) / "drive_c" / "MSFS 2024 SDK"
            self.assertEqual(cfg["sdk"]["root"], r"C:\MSFS 2024 SDK")
            self.assertEqual(cfg["paths"]["cache"], str((root / "cfg chosen" / "msfs-cache" / "user" / "MSFS2024_informations.json").resolve()))
            loaded = config_mod.load_config(root / "cfg chosen" / "msfs-cache" / "engine.json", env={})
            self.assertEqual(loaded.sdk.root, expected_sdk.resolve())
            self.assertEqual(loaded.sdk.documentation, (expected_sdk / "Documentation").resolve())
            health = installer.health_check(opts)
            self.assertTrue(health["ok"], health)
            self.assertEqual(health["components"]["sdk"]["resources"]["sdkRoot"], True)

            # Separate native docs/samples with spaces/unicode and a symlinked SDK root.
            sdk_core = _make_sdk(root, "SDK core only", docs=False, samples=False)
            docs = root / "Docs separate ü"
            (docs / "public").mkdir(parents=True)
            samples = root / "Samples separate ü"
            samples.mkdir()
            link = root / "SDK link"
            os.symlink(sdk_core, link)
            opts2 = _opts(
                root,
                src,
                cli,
                opencode_config_dir=root / "cfg separate",
                sdk_root=str(link),
                documentation_path=str(docs),
                samples_path=str(samples),
            )
            res2 = installer.install(opts2)
            self.assertEqual(res2["status"], "installed")
            loaded2 = config_mod.load_config(root / "cfg separate" / "msfs-cache" / "engine.json", env={})
            self.assertEqual(loaded2.sdk.root, sdk_core.resolve())
            self.assertEqual(loaded2.sdk.documentation, docs.resolve())
            self.assertEqual(loaded2.sdk.samples, samples.resolve())
            plan_text = (root / "cfg separate" / "agents" / "plan-msfs.md").read_text(encoding="utf-8")
            self.assertIn(str(docs.resolve()), plan_text)
            self.assertIn(str(samples.resolve()), plan_text)
            health2 = installer.health_check(opts2)
            self.assertTrue(health2["ok"], health2)
            self.assertTrue(health2["components"]["sdk"]["resources"]["documentation"])
            self.assertTrue(health2["components"]["sdk"]["resources"]["samples"])

    def test_relative_paths_and_native_sdk_autodetection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = _source_tree(root)
            home = root / "home"
            native_sdk = home / "MSFS 2024 SDK"
            (native_sdk / "Documentation" / "public").mkdir(parents=True)
            (native_sdk / "Samples").mkdir()
            (native_sdk / "version.txt").write_text("1.7.3\n", encoding="utf-8")
            env = _env_for(home)
            detect_candidates = installer.detect_sdk_candidates(
                installer.InstallOptions(env=env, home=home, platform_name=os.name)
            )
            self.assertEqual(len(detect_candidates), 1)
            self.assertEqual(detect_candidates[0]["kind"], "native")
            self.assertEqual(Path(detect_candidates[0]["resolved_root"]), native_sdk.resolve())

            cli = _fake_cli(root / "bin" / "opencode-cli")
            result = run_cli(
                "install",
                "--repo", str(src),
                "--opencode-config-dir", "cfg relative ü/opencode",
                "--opencode-cli", cli,
                "--python", sys_executable(),
                "--sdk", "home/MSFS 2024 SDK",
                "--cache", "cache relative ü/user cache.json",
                "--yes",
                cwd=root,
            )
            self.assertEqual(result.returncode, 0, msg=result.stderr)
            payload = json.loads(result.stdout)["result"]
            self.assertEqual(payload["status"], "installed")
            resolved_cfg = root / "cfg relative ü" / "opencode"
            resolved_cache = root / "cache relative ü" / "user cache.json"
            self.assertEqual(payload["paths"]["opencodeConfigDir"], str(resolved_cfg.resolve()))
            self.assertEqual(payload["cache"]["path"], str(resolved_cache.resolve()))
            self.assertTrue(resolved_cache.is_file())
            config_data = load_json(resolved_cfg / "msfs-cache" / "engine.json")
            self.assertEqual(config_data["sdk"]["root"], str(native_sdk.resolve()))
            self.assertEqual(config_data["paths"]["cache"], str(resolved_cache.resolve()))
            health = run_cli("install-health", "--opencode-config-dir", str(resolved_cfg))
            self.assertEqual(health.returncode, 0, msg=health.stderr)
            self.assertEqual(json.loads(health.stdout)["result"]["status"], "healthy")

    def test_standard_runtime_update_rollback_preserves_user_data_and_cache(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = _source_tree(root)
            sdk = _make_sdk(root)
            cli = _fake_cli(root / "bin" / "opencode-cli")
            opts = _opts(root, src, cli, sdk_root=str(sdk))
            first = installer.install(opts)
            self.assertEqual(first["status"], "installed")
            self.assertEqual(first["mode"], "standard")
            cfg_dir = root / "xdg-config" / "opencode"
            runtime_dir = cfg_dir / "msfs-cache" / "runtime"
            init_file = runtime_dir / "msfs_engine" / "__init__.py"
            receipts_file = runtime_dir / "msfs_engine" / "receipts.py"
            declog_file = runtime_dir / "utilities" / "declog_chat.py"
            self.assertIn('__version__ = "0.1.0"', init_file.read_text(encoding="utf-8"))
            self.assertTrue((runtime_dir / "utilities" / "declogger_FS2020_manualonly.py").is_file())
            self.assertTrue((runtime_dir / "utilities" / "split_extracts.py").is_file())
            self.assertFalse((runtime_dir / "utilities" / "validate_cache.py").exists())

            user_cache = cfg_dir / "msfs-cache" / "user" / "MSFS2024_informations.json"
            user_data = load_json(user_cache)
            user_data["editionTrail"]["rows"][0]["summary"] += " (post-install user change)"
            write_json(user_cache, user_data)
            cache_hash = sha256_file(user_cache)
            config = load_json(cfg_dir / "msfs-cache" / "engine.json")
            state_file = Path(config["paths"]["state"]) / "legacy_active.json"
            state_file.parent.mkdir(parents=True, exist_ok=True)
            state_file.write_text('{"stateVersion":1,"retired":{"x":1}}\n', encoding="utf-8")
            state_hash = sha256_file(state_file)
            sidecar = user_cache.parent / f".{user_cache.name}.msfs_engine"
            sidecar.mkdir()
            binding = sidecar / "identity.json"
            binding.write_text('{"bindingVersion":1}\n', encoding="utf-8")
            binding_hash = sha256_file(binding)

            # Simulate a coherent runtime/normative update in the source tree.
            init_file_src = src / "msfs_engine" / "__init__.py"
            init_file_src.write_text(
                init_file_src.read_text(encoding="utf-8").replace('__version__ = "0.1.0"', '__version__ = "0.1.1"'),
                encoding="utf-8",
            )
            receipts_src = src / "msfs_engine" / "receipts.py"
            receipts_src.write_text(receipts_src.read_text(encoding="utf-8") + "\n# M8.01 runtime update fixture\n", encoding="utf-8")
            declog_src = src / "utilities" / "declog_chat.py"
            declog_src.write_text(declog_src.read_text(encoding="utf-8") + "\n# M8.01 normative update fixture\n", encoding="utf-8")
            extra_src = src / "msfs_engine" / "extra_runtime.py"
            extra_src.write_text("# M8.01 extra runtime module fixture\n", encoding="utf-8")

            updated = installer.install(opts)
            self.assertEqual(updated["status"], "updated")
            self.assertEqual(updated["runtime"]["version"], "0.1.1")
            self.assertIsNotNone(updated["backupId"])
            self.assertIn('__version__ = "0.1.1"', init_file.read_text(encoding="utf-8"))
            self.assertIn("M8.01 runtime update fixture", receipts_file.read_text(encoding="utf-8"))
            self.assertIn("M8.01 normative update fixture", declog_file.read_text(encoding="utf-8"))
            extra_installed = runtime_dir / "msfs_engine" / "extra_runtime.py"
            self.assertTrue(extra_installed.is_file())
            manifest = load_json(cfg_dir / "msfs-cache" / "installation.json")
            self.assertEqual(manifest["runtime"]["version"], "0.1.1")
            self.assertEqual(manifest["mode"], "standard")
            self.assertIn(str(extra_installed), {rec["path"] for rec in manifest["files"]})
            self.assertEqual(sha256_file(user_cache), cache_hash)
            self.assertEqual(sha256_file(state_file), state_hash)
            self.assertEqual(sha256_file(binding), binding_hash)
            health = installer.health_check(opts)
            self.assertTrue(health["ok"], health)
            self.assertEqual(health["status"], "healthy")

            rollback_update = installer.rollback(opts)
            self.assertEqual(rollback_update["status"], "rolled_back")
            self.assertEqual(rollback_update["backupId"], "bk_0002")
            self.assertIn('__version__ = "0.1.0"', init_file.read_text(encoding="utf-8"))
            self.assertNotIn("M8.01 runtime update fixture", receipts_file.read_text(encoding="utf-8"))
            self.assertNotIn("M8.01 normative update fixture", declog_file.read_text(encoding="utf-8"))
            self.assertFalse(extra_installed.exists())
            manifest = load_json(cfg_dir / "msfs-cache" / "installation.json")
            self.assertEqual(manifest["runtime"]["version"], "0.1.0")
            self.assertEqual(sha256_file(user_cache), cache_hash)
            self.assertEqual(sha256_file(state_file), state_hash)
            self.assertEqual(sha256_file(binding), binding_hash)
            health = installer.health_check(opts)
            self.assertTrue(health["ok"], health)
            self.assertEqual(health["status"], "healthy")

            # Rolling back the original install removes product runtime files but never
            # rolls back or deletes the user cache changed after installation.
            rollback_initial = installer.rollback(opts)
            self.assertEqual(rollback_initial["status"], "rolled_back")
            self.assertEqual(rollback_initial["backupId"], "bk_0001")
            self.assertIn(str(user_cache), rollback_initial["preserved"])
            self.assertFalse(init_file.exists())
            self.assertFalse((cfg_dir / "agents" / "OpenCode MSFS.md").exists())
            self.assertFalse((cfg_dir / "msfs-cache" / "engine.json").exists())
            self.assertEqual(sha256_file(user_cache), cache_hash)
            self.assertEqual(sha256_file(state_file), state_hash)
            self.assertEqual(sha256_file(binding), binding_hash)

    def test_source_removed_installed_runtime_health_and_external_cache_uninstall(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = _source_tree(root)
            sdk = _make_sdk(root)
            cli = _fake_cli(root / "bin" / "opencode-cli")
            external_cache = root / "external cache ü" / "user cache.json"
            external_cache.parent.mkdir(parents=True)
            cache_data = load_json(BASELINE_CACHE)
            cache_data["editionTrail"]["rows"][0]["summary"] += " (external user cache)"
            write_json(external_cache, cache_data)
            cache_hash = sha256_file(external_cache)
            opts = _opts(root, src, cli, sdk_root=str(sdk), cache_path=external_cache)
            install_result = installer.install(opts)
            self.assertEqual(install_result["status"], "installed")
            self.assertTrue(install_result["cache"]["preservedExisting"])
            cfg_dir = root / "xdg-config" / "opencode"
            runtime_dir = cfg_dir / "msfs-cache" / "runtime"
            config = load_json(cfg_dir / "msfs-cache" / "engine.json")
            state_file = Path(config["paths"]["state"]) / "legacy_active.json"
            state_file.parent.mkdir(parents=True, exist_ok=True)
            state_file.write_bytes(b'{"stateVersion":1}\n')
            state_hash = sha256_file(state_file)
            sidecar = external_cache.parent / f".{external_cache.name}.msfs_engine"
            sidecar.mkdir()
            binding = sidecar / "identity.json"
            binding.write_bytes(b'{"bindingVersion":1}\n')
            binding_hash = sha256_file(binding)

            # Remove the source checkout used for installation.
            shutil.rmtree(src)
            self.assertFalse(src.exists())
            # The managed runtime is independent and its installed CLI stays operational.
            for rel in installer.RUNTIME_REQUIRED_FILES:
                self.assertTrue((runtime_dir / rel).is_file(), rel)
            env = os.environ.copy()
            env.pop("PYTHONPATH", None)
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            version_proc = subprocess.run(
                [sys_executable(), "-B", "-m", "msfs_engine", "version"],
                cwd=runtime_dir,
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=30,
            )
            self.assertEqual(version_proc.returncode, 0, msg=version_proc.stderr)
            version_payload = json.loads(version_proc.stdout)
            self.assertTrue(version_payload["ok"])
            self.assertEqual(version_payload["engine"]["name"], "msfs_engine")
            health_proc = subprocess.run(
                [sys_executable(), "-B", "-m", "msfs_engine", "install-health", "--opencode-config-dir", str(cfg_dir)],
                cwd=runtime_dir,
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=60,
            )
            self.assertEqual(health_proc.returncode, 0, msg=health_proc.stderr or health_proc.stdout)
            health_payload = json.loads(health_proc.stdout)["result"]
            self.assertTrue(health_payload["ok"], health_payload)
            self.assertEqual(health_payload["status"], "healthy")
            self.assertEqual(health_payload["components"]["runtime"]["mode"], "standard")
            self.assertFalse(health_payload["components"]["runtime"]["sourceOriginExists"])
            self.assertEqual(health_payload["components"]["runtime"]["path"], str(runtime_dir.resolve()))

            uninstall_result = installer.uninstall(opts)
            self.assertEqual(uninstall_result["status"], "uninstalled")
            self.assertFalse((runtime_dir / "msfs_engine" / "__init__.py").exists())
            self.assertFalse(runtime_dir.exists())
            self.assertFalse((cfg_dir / "plugins" / "msfs-cache" / "index.ts").exists())
            self.assertFalse((cfg_dir / "agents" / "OpenCode MSFS.md").exists())
            self.assertFalse((cfg_dir / "msfs-cache" / "engine.json").exists())
            self.assertTrue(external_cache.is_file())
            self.assertEqual(sha256_file(external_cache), cache_hash)
            self.assertEqual(sha256_file(state_file), state_hash)
            self.assertEqual(sha256_file(binding), binding_hash)

    def test_development_mode_explicitly_links_source_checkout(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = _source_tree(root)
            sdk = _make_sdk(root)
            cli = _fake_cli(root / "bin" / "opencode-cli")
            opts = _opts(root, src, cli, sdk_root=str(sdk), mode="development")
            result = installer.install(opts)
            self.assertEqual(result["status"], "installed")
            self.assertEqual(result["mode"], "development")
            self.assertTrue(result["runtime"]["linked"])
            cfg_dir = root / "xdg-config" / "opencode"
            runtime_dir = cfg_dir / "msfs-cache" / "runtime"
            self.assertFalse(runtime_dir.exists())
            manifest = load_json(cfg_dir / "msfs-cache" / "installation.json")
            self.assertEqual(manifest["mode"], "development")
            self.assertTrue(manifest["runtime"]["linked"])
            self.assertEqual(manifest["runtime"]["engineRoot"], str(src.resolve()))
            pointer = load_json(cfg_dir / "plugins" / "msfs-cache" / "install.json")
            self.assertEqual(pointer["engineRoot"], str(src.resolve()))
            self.assertIn(str(src.resolve()), (cfg_dir / "agents" / "msfs-cache-updater.md").read_text(encoding="utf-8"))
            health = installer.health_check(opts)
            self.assertTrue(health["ok"], health)
            self.assertEqual(health["status"], "healthy")
            self.assertEqual(health["components"]["runtime"]["mode"], "development")
            shutil.rmtree(src)
            linked_broken = installer.health_check(opts)
            self.assertFalse(linked_broken["ok"])
            self.assertEqual(linked_broken["status"], "error")
            codes = {item["code"] for item in linked_broken["blocking"]}
            self.assertIn("runtime-root-missing", codes)

    def test_missing_dependencies_partial_and_blocking_health_codes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = _source_tree(root)
            sdk = _make_sdk(root, docs=False, samples=False)
            cli = _fake_cli(root / "bin" / "opencode-cli")
            desktop = _fake_cli(root / "desktop-bin" / "opencode-desktop", desktop=True)
            opts = _opts(root, src, cli, sdk_root=str(sdk))

            with self.assertRaises(EngineError) as ctx:
                installer.install(dataclasses.replace(opts, python=str(root / "missing-python")))
            self.assertEqual(ctx.exception.code, "E_INSTALL_PYTHON_NOT_FOUND")

            old_python = _fake_old_python(root / "bin" / "old-python")
            with self.assertRaises(EngineError) as ctx:
                installer.install(dataclasses.replace(opts, python=old_python))
            self.assertEqual(ctx.exception.code, "E_INSTALL_PYTHON_INCOMPATIBLE")

            with self.assertRaises(EngineError) as ctx:
                installer.probe_opencode_cli(desktop)
            self.assertEqual(ctx.exception.code, "E_INSTALL_OPENCODE_CLI_INVALID")
            with self.assertRaises(EngineError) as ctx:
                installer.resolve_opencode_cli(
                    installer.InstallOptions(
                        env=_env_for(root / "empty-home", extra={"PATH": str(Path(desktop).parent)}),
                        home=root / "empty-home",
                        platform_name=os.name,
                    )
                )
            self.assertEqual(ctx.exception.code, "E_INSTALL_OPENCODE_NOT_FOUND")

            bad_src = _source_tree(root / "bad")
            (bad_src / "plugin" / "msfs-cache" / "runtime.mjs").unlink()
            with self.assertRaises(EngineError) as ctx:
                installer.install(dataclasses.replace(opts, source_root=bad_src, opencode_config_dir=root / "cfg bad src"))
            self.assertEqual(ctx.exception.code, "E_INSTALL_SOURCE_MISSING")

            with self.assertRaises(EngineError) as ctx:
                installer.install(dataclasses.replace(opts, sdk_root=None, require_sdk=True, opencode_config_dir=root / "cfg require sdk"))
            self.assertEqual(ctx.exception.code, "E_INSTALL_SDK_NOT_FOUND")

            partial_opts = _opts(root, src, cli, opencode_config_dir=root / "cfg partial", sdk_root=str(sdk))
            partial = installer.install(partial_opts)
            self.assertEqual(partial["configurationStatus"], "partial")
            self.assertIn("documentation-missing", partial["warnings"])
            self.assertIn("samples-missing", partial["warnings"])
            health = installer.health_check(partial_opts)
            self.assertTrue(health["ok"])
            self.assertEqual(health["status"], "partial")
            self.assertIn("documentation-missing", health["warnings"])

            # Tamper with an installed agent and remove the cache -> blocking health errors.
            agent = root / "cfg partial" / "agents" / "OpenCode MSFS.md"
            agent.write_text(agent.read_text(encoding="utf-8").replace("mode: primary", "mode: subagent\nmodel: some/model"), encoding="utf-8")
            cache = root / "cfg partial" / "msfs-cache" / "user" / "MSFS2024_informations.json"
            cache.unlink()
            broken = installer.health_check(partial_opts)
            self.assertFalse(broken["ok"])
            self.assertEqual(broken["status"], "error")
            codes = {item["code"] for item in broken["blocking"]}
            self.assertIn("cache-missing", codes)
            self.assertTrue(
                any(code in codes for code in ("agent-hardcoded-field", "agent-mode-mismatch", "agent-plugin-permissions-mismatch")),
                codes,
            )
            self.assertEqual(broken["components"]["hardcoding"]["status"], "error")
            cli_health = run_cli("install-health", "--opencode-config-dir", str(root / "cfg partial"))
            self.assertEqual(cli_health.returncode, 1)
            self.assertEqual(json.loads(cli_health.stderr)["error"]["code"], "E_INSTALL_HEALTH")

    def test_interactive_simple_ui_and_noninteractive_cli_entrypoints(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = _source_tree(root)
            sdk = _make_sdk(root)
            fake_bin = root / "fake-bin"
            cli = _fake_cli(fake_bin / "opencode-cli")
            cfg_dir = root / "xdg-config" / "opencode"
            home = root / "home"
            env = _env_for(home, extra={"PATH": f"{fake_bin}:/usr/bin:/bin", "XDG_CONFIG_HOME": str(root / "xdg-config")})
            opts = installer.InstallOptions(source_root=src, env=env, home=home, platform_name=os.name)
            prompts = iter(["", "", "", str(sdk), "", "", "", "y"])
            output: list[str] = []
            result = installer.interactive_install(
                opts,
                prompt_fn=lambda _prompt: next(prompts),
                output_fn=output.append,
                check_tty=False,
            )
            self.assertEqual(result["status"], "installed")
            self.assertTrue(any("Planned changes" in line for line in output))
            self.assertTrue((cfg_dir / "agents" / "OpenCode MSFS.md").is_file())
            self.assertEqual(result["opencodeCli"]["path"], str(Path(cli).resolve()))

            # --interactive on non-TTY stdin fails closed, not hanging.
            non_tty = run_cli("install", "--interactive", cwd=root)
            self.assertEqual(non_tty.returncode, 1)
            self.assertEqual(json.loads(non_tty.stderr)["error"]["code"], "E_INSTALL_NONINTERACTIVE")

            # Canonical non-interactive CLI + legacy wrapper use the same implementation.
            cli_cfg = root / "cli-config" / "opencode"
            cli_args = [
                "install", "--repo", str(src), "--opencode-config-dir", str(cli_cfg),
                "--opencode-cli", cli, "--python", sys_executable(), "--sdk", str(sdk), "--yes",
            ]
            cli_result = run_cli(*cli_args)
            self.assertEqual(cli_result.returncode, 0, msg=cli_result.stderr)
            self.assertEqual(json.loads(cli_result.stdout)["result"]["status"], "installed")
            prev_hash = sha256_file(cli_cfg / "agents" / "OpenCode MSFS.md")
            dry = run_cli("install", *cli_args[1:], "--dry-run")
            self.assertEqual(dry.returncode, 0, msg=dry.stderr)
            self.assertEqual(json.loads(dry.stdout)["result"]["status"], "preview")
            self.assertFalse(json.loads(dry.stdout)["result"]["changed"])
            self.assertEqual(sha256_file(cli_cfg / "agents" / "OpenCode MSFS.md"), prev_hash)

            legacy_agents = root / "legacy-config" / "agents"
            legacy = run_python(
                [
                    str(REPO_ROOT / "utilities" / "install_agents.py"),
                    "--repo", str(src),
                    "--agents-dir", str(legacy_agents),
                    "--opencode-cli", cli,
                    "--python", sys_executable(),
                    "--sdk", str(sdk),
                    "--yes",
                ],
                cwd=root,
            )
            self.assertEqual(legacy.returncode, 0, msg=legacy.stderr)
            self.assertIn("OpenCode MSFS:", legacy.stdout)
            self.assertTrue((legacy_agents / "OpenCode MSFS.md").is_file())
            self.assertTrue((root / "legacy-config" / "plugins" / "msfs-cache" / "index.ts").is_file())
            self.assertTrue((root / "legacy-config" / "msfs-cache" / "engine.json").is_file())

            health_cli = run_cli("install-health", "--opencode-config-dir", str(cli_cfg))
            self.assertEqual(health_cli.returncode, 0, msg=health_cli.stderr)
            self.assertEqual(json.loads(health_cli.stdout)["result"]["status"], "healthy")
            rollback_cli = run_cli("rollback", "--opencode-config-dir", str(cli_cfg))
            # The latest transaction is the initial install (the no-op dry run created no backup).
            self.assertEqual(rollback_cli.returncode, 0, msg=rollback_cli.stderr)
            self.assertEqual(json.loads(rollback_cli.stdout)["result"]["status"], "rolled_back")


if __name__ == "__main__":
    unittest.main()
