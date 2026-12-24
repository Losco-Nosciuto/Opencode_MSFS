"""V3-3 installer tests: global install, launcher, health, rollback, uninstall."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from _support import BASELINE_CACHE, REPO_ROOT, load_json, run_python
from msfs_engine.errors import EngineError
from msfs_engine.v3 import config, installer, store

FANOUT_PARAGRAPH = (
    "Durante le investigazioni complesse, privilegia la delegazione parallela ai subagenti nativi "
    "quando individui quesiti, ambiti tecnici o percorsi di ricerca indipendenti. Sfrutta questa "
    "possibilità per ampliare la copertura delle fonti, aumentare la profondità investigativa e "
    "verificare eventuali evidenze contrastanti. Mantieni piena autonomia nella scelta della "
    "strategia, delle fonti, del numero di subagenti e della suddivisione del lavoro."
)


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class V3InstallerTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.config_dir = self.root / "xdg config" / "opencode"
        self.central = self.config_dir / "msfs-knowledge"
        self.backups = sorted((self.central / "install-backups").glob("*")) if (self.central / "install-backups").exists() else []

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _source_checkout(self) -> Path:
        src = self.root / "source checkout"
        if src.exists():
            shutil.rmtree(src)
        (src / "utilities").mkdir(parents=True)
        (src / "docs").mkdir(parents=True)
        shutil.copytree(
            REPO_ROOT / "msfs_engine",
            src / "msfs_engine",
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"),
        )
        shutil.copy2(REPO_ROOT / "utilities" / "MSFS2024_informations.guide.json", src / "utilities" / "MSFS2024_informations.guide.json")
        shutil.copy2(REPO_ROOT / "MSFS2024_informations.json", src / "MSFS2024_informations.json")
        shutil.copy2(REPO_ROOT / "docs" / "KNOWLEDGE_GUIDE.md", src / "docs" / "KNOWLEDGE_GUIDE.md")
        shutil.copy2(REPO_ROOT / "docs" / "AGENTS.block.md", src / "docs" / "AGENTS.block.md")
        shutil.copytree(
            REPO_ROOT / "plugin" / "msfs-knowledge",
            src / "plugin" / "msfs-knowledge",
            ignore=shutil.ignore_patterns("tests", "__pycache__"),
        )
        return src

    def _install(self, **kwargs):
        params = {"opencode_config_dir": self.config_dir, "source_root": self._source_checkout()}
        params.update(kwargs)
        return installer.install(**params)

    def test_dry_run_fresh_install_idempotence_health_and_no_plugin(self) -> None:
        opencode_json = self.config_dir / "opencode.jsonc"
        self.config_dir.mkdir(parents=True, exist_ok=True)
        opencode_json.write_text('{"model":"x"}\n', encoding="utf-8")
        before = opencode_json.read_bytes()

        dry = self._install(dry_run=True)
        self.assertTrue(dry["dryRun"])
        self.assertTrue(dry["changed"])
        self.assertFalse(self.central.exists())
        self.assertFalse((self.config_dir / "plugins").exists())

        result = self._install()
        self.assertTrue(result["ok"])
        self.assertTrue(result["changed"])
        self.assertFalse(result["dryRun"])
        self.assertTrue(result["backupId"])
        self.assertEqual(result["database"]["action"], "create")
        self.assertTrue((self.central / "engine.json").is_file())
        self.assertTrue((self.central / "installation.json").is_file())
        self.assertTrue((self.central / "docs" / "KNOWLEDGE_GUIDE.md").is_file())
        self.assertTrue((self.central / "templates" / "AGENTS.block.md").is_file())
        template_bytes = (self.central / "templates" / "AGENTS.block.md").read_bytes()
        self.assertEqual(template_bytes, (REPO_ROOT / "docs" / "AGENTS.block.md").read_bytes())
        template_text = template_bytes.decode("utf-8")
        self.assertEqual(template_text.count(FANOUT_PARAGRAPH), 1)
        self.assertIn(FANOUT_PARAGRAPH + "\n<!-- msfs-knowledge:end -->", template_text)
        self.assertTrue((self.central / "runtime" / "msfs_engine" / "v3" / "store.py").is_file())
        self.assertTrue((self.central / "runtime" / "utilities" / "MSFS2024_informations.guide.json").is_file())
        self.assertTrue((self.central / "bin" / "msfs-engine").is_file())
        self.assertTrue(os.access(self.central / "bin" / "msfs-engine", os.X_OK))
        self.assertTrue((self.central / "bin" / "msfs-engine.cmd").is_file())
        self.assertTrue((self.central / "user" / "knowledge.sqlite").is_file())
        self.assertEqual(store.validate_database(self.central / "user" / "knowledge.sqlite")["counts"]["entries"], 108)
        self.assertEqual(opencode_json.read_bytes(), before)
        plugin_dir = self.config_dir / "plugins" / "msfs-knowledge"
        self.assertTrue((plugin_dir / "package.json").is_file())
        self.assertTrue((plugin_dir / "index.ts").is_file())
        self.assertTrue((plugin_dir / "runtime.mjs").is_file())
        pointer = json.loads((plugin_dir / "install.json").read_text(encoding="utf-8"))
        self.assertEqual(pointer["centralDir"], str(self.central))
        self.assertEqual(pointer["engineConfig"], str(self.central / "engine.json"))
        self.assertFalse((self.config_dir / "plugins" / "msfs-cache").exists())
        self.assertFalse((self.config_dir / "agents").exists())
        manifest = json.loads((self.central / "installation.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest.get("pendingComponents"), [])
        self.assertTrue(any(item.get("component") == "plugin" for item in manifest["files"]))
        for item in manifest["files"]:
            path = self.central / item["path"]
            self.assertTrue(path.is_file(), item["path"])
            self.assertEqual(_sha(path), item["sha256"])

        health = installer.health(opencode_config_dir=self.config_dir)
        self.assertTrue(health["ok"], health)
        self.assertTrue(health["healthy"])
        self.assertTrue(health["pluginInstalled"])
        self.assertEqual(health["pendingComponents"], [])
        self.assertEqual(health["launcherPath"], str(self.central / "bin" / "msfs-engine"))

        backups_before = sorted((self.central / "install-backups").glob("*"))
        second = self._install()
        self.assertFalse(second["changed"])
        self.assertFalse(second["dryRun"])
        self.assertEqual(sorted((self.central / "install-backups").glob("*")), backups_before)
        self.assertTrue(installer.health(opencode_config_dir=self.config_dir)["ok"])

    def test_updated_template_distribution_update_and_rollback(self) -> None:
        source = self._source_checkout()
        current = (REPO_ROOT / "docs" / "AGENTS.block.md").read_text(encoding="utf-8")
        previous = current.replace(FANOUT_PARAGRAPH + "\n", "")
        self.assertNotEqual(previous, current)
        template_source = source / "docs" / "AGENTS.block.md"
        template_source.write_text(previous, encoding="utf-8")

        first = installer.install(opencode_config_dir=self.config_dir, source_root=source)
        self.assertTrue(first["ok"])
        central_template = self.central / "templates" / "AGENTS.block.md"
        self.assertEqual(central_template.read_text(encoding="utf-8"), previous)
        self.assertNotIn(FANOUT_PARAGRAPH, central_template.read_text(encoding="utf-8"))

        shutil.copy2(REPO_ROOT / "docs" / "AGENTS.block.md", template_source)
        second = installer.install(opencode_config_dir=self.config_dir, source_root=source)
        self.assertTrue(second["ok"])
        self.assertTrue(second["changed"])
        self.assertEqual(central_template.read_text(encoding="utf-8"), current)
        self.assertEqual(central_template.read_text(encoding="utf-8").count(FANOUT_PARAGRAPH), 1)
        health = installer.health(opencode_config_dir=self.config_dir)
        self.assertTrue(health["ok"], health)
        self.assertTrue(health["healthy"])

        rolled = installer.rollback(opencode_config_dir=self.config_dir)
        self.assertTrue(rolled["ok"])
        self.assertEqual(central_template.read_text(encoding="utf-8"), previous)
        self.assertTrue(installer.health(opencode_config_dir=self.config_dir)["ok"])

    def test_launcher_uses_installed_runtime_after_source_removed_and_cwd_decoy(self) -> None:
        source = self._source_checkout()
        result = installer.install(opencode_config_dir=self.config_dir, source_root=source)
        launcher = Path(result["launcherPath"])
        self.assertTrue(launcher.is_file())
        shutil.rmtree(source)
        self.assertFalse(source.exists())

        decoy = self.root / "decoy cwd"
        (decoy / "msfs_engine").mkdir(parents=True)
        (decoy / "msfs_engine" / "__init__.py").write_text("raise RuntimeError('decoy cwd package imported')\n", encoding="utf-8")
        env = os.environ.copy()
        for key in ("MSFS_ENGINE_CONFIG", "MSFS_ENGINE_ROOT", "PYTHONPATH"):
            env.pop(key, None)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        proc = subprocess.run(
            [str(launcher), "knowledge", "info"],
            cwd=str(decoy), env=env, text=True, capture_output=True, timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        info = json.loads(proc.stdout)
        self.assertTrue(info["ok"])
        self.assertEqual(info["counts"]["entries"], 108)
        self.assertNotIn("decoy cwd package imported", proc.stderr + proc.stdout)
        proc = subprocess.run([str(launcher), "install-health"], cwd=str(decoy), env=env, text=True, capture_output=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(json.loads(proc.stdout)["healthy"])

    def test_install_and_launcher_with_spaces_and_unicode_paths(self) -> None:
        config_dir = self.root / "config spazî ünicode" / "opencode"
        result = installer.install(opencode_config_dir=config_dir, source_root=self._source_checkout())
        self.assertTrue(result["ok"])
        launcher = result["launcherPath"]
        env = os.environ.copy()
        env.pop("MSFS_ENGINE_CONFIG", None)
        env.pop("PYTHONPATH", None)
        proc = subprocess.run([launcher, "knowledge", "info"], cwd=str(self.root), env=env, text=True, capture_output=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(json.loads(proc.stdout)["ok"])
        self.assertTrue(installer.health(opencode_config_dir=config_dir)["ok"])

    def test_rollback_restores_previous_managed_files_and_preserves_database(self) -> None:
        source = self._source_checkout()
        first = installer.install(opencode_config_dir=self.config_dir, source_root=source)
        db = self.central / "user" / "knowledge.sqlite"
        db_hash = _sha(db)
        old_guide = (self.central / "docs" / "KNOWLEDGE_GUIDE.md").read_bytes()
        (source / "docs" / "KNOWLEDGE_GUIDE.md").write_text("# Updated guide\n", encoding="utf-8")
        second = installer.install(opencode_config_dir=self.config_dir, source_root=source)
        self.assertTrue(second["changed"])
        self.assertNotEqual((self.central / "docs" / "KNOWLEDGE_GUIDE.md").read_bytes(), old_guide)
        self.assertEqual(_sha(db), db_hash)
        rolled = installer.rollback(opencode_config_dir=self.config_dir)
        self.assertTrue(rolled["ok"])
        self.assertEqual((self.central / "docs" / "KNOWLEDGE_GUIDE.md").read_bytes(), old_guide)
        self.assertEqual(_sha(db), db_hash)
        self.assertTrue(installer.health(opencode_config_dir=self.config_dir)["ok"])

    def test_interrupted_install_is_recovered_on_next_run(self) -> None:
        source = self._source_checkout()

        def fail(stage: str) -> None:
            if stage == "after_files":
                raise KeyboardInterrupt("simulated crash")

        with self.assertRaises(KeyboardInterrupt):
            installer.install(opencode_config_dir=self.config_dir, source_root=source, fault_hook=fail)
        self.assertTrue((self.central / "bin" / "msfs-engine").exists())
        self.assertFalse((self.central / "installation.json").exists())
        recovered = installer.install(opencode_config_dir=self.config_dir, source_root=source)
        self.assertTrue(recovered["ok"])
        self.assertTrue(recovered["changed"])
        self.assertTrue(installer.health(opencode_config_dir=self.config_dir)["ok"])
        # No pending transactions remain.
        for tx in (self.central / "install-backups").glob("*/transaction.json"):
            self.assertNotEqual(json.loads(tx.read_text(encoding="utf-8"))["status"], "pending")

    def test_uninstall_preserves_user_data_and_modified_files(self) -> None:
        self._install()
        db = self.central / "user" / "knowledge.sqlite"
        guide = self.central / "docs" / "KNOWLEDGE_GUIDE.md"
        guide.write_bytes(guide.read_bytes() + b"\nuser edit\n")
        dry = installer.uninstall(opencode_config_dir=self.config_dir, dry_run=True)
        self.assertTrue(dry["dryRun"])
        self.assertTrue(guide.exists())
        result = installer.uninstall(opencode_config_dir=self.config_dir)
        self.assertTrue(result["ok"])
        self.assertTrue(db.is_file())
        self.assertTrue(guide.is_file())
        self.assertIn("docs/KNOWLEDGE_GUIDE.md", result["preserved"])
        self.assertFalse((self.central / "installation.json").exists())
        self.assertFalse((self.central / "runtime").exists())
        self.assertFalse((self.central / "bin" / "msfs-engine").exists())
        self.assertTrue((self.central / "install-backups").is_dir())

        # Fresh install with purge-data removes the user database explicitly.
        config2 = self.root / "config2" / "opencode"
        installer.install(opencode_config_dir=config2, source_root=self._source_checkout())
        central2 = config2 / "msfs-knowledge"
        installer.uninstall(opencode_config_dir=config2, purge_data=True)
        self.assertFalse((central2 / "user").exists())

    def test_fault_none_install_preserves_foreign_opencode_files(self) -> None:
        plugin = self.config_dir / "plugins" / "msfs-cache"
        plugin.mkdir(parents=True)
        (plugin / "index.ts").write_text("// old plugin\n", encoding="utf-8")
        agents = self.config_dir / "agents"
        agents.mkdir()
        (agents / "architect.md").write_text("custom agent\n", encoding="utf-8")
        before = {p: p.read_bytes() for p in (plugin / "index.ts", agents / "architect.md")}
        self._install()
        for path, data in before.items():
            self.assertEqual(path.read_bytes(), data)
        self.assertTrue((self.config_dir / "plugins" / "msfs-knowledge").is_dir())

    def test_cli_install_dry_run_confirmation_health_and_project_commands(self) -> None:
        env = {"OPENCODE_CONFIG_DIR": str(self.config_dir)}
        # non-TTY without --yes fails without writes
        res = run_python(["-m", "msfs_engine.v3", "install", "--opencode-config-dir", str(self.config_dir)], env_overrides=env)
        self.assertNotEqual(res.returncode, 0)
        self.assertEqual(json.loads(res.stderr)["error"]["code"], "E_CONFIRMATION_REQUIRED")
        self.assertFalse(self.central.exists())

        res = run_python(["-m", "msfs_engine.v3", "install", "--opencode-config-dir", str(self.config_dir), "--dry-run"], env_overrides=env)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertTrue(json.loads(res.stdout)["dryRun"])
        self.assertFalse(self.central.exists())

        res = run_python(["-m", "msfs_engine.v3", "install", "--opencode-config-dir", str(self.config_dir), "--yes"], env_overrides=env)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertTrue(json.loads(res.stdout)["changed"])
        res = run_python(["-m", "msfs_engine.v3", "install-health", "--opencode-config-dir", str(self.config_dir)], env_overrides=env)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertTrue(json.loads(res.stdout)["healthy"])

        project = self.root / "cli-project"
        project.mkdir()
        res = run_python(
            ["-m", "msfs_engine.v3", "project", "activate", str(project), "--opencode-config-dir", str(self.config_dir)],
            env_overrides=env,
        )
        self.assertNotEqual(res.returncode, 0)
        self.assertEqual(json.loads(res.stderr)["error"]["code"], "E_CONFIRMATION_REQUIRED")
        self.assertFalse((project / "AGENTS.md").exists())
        res = run_python(
            ["-m", "msfs_engine.v3", "project", "activate", str(project), "--opencode-config-dir", str(self.config_dir), "--yes"],
            env_overrides=env,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertTrue((project / "AGENTS.md").is_file())
        status = run_python(
            ["-m", "msfs_engine.v3", "project", "status", str(project), "--opencode-config-dir", str(self.config_dir)],
            env_overrides=env,
        )
        self.assertEqual(status.returncode, 0, status.stderr)
        self.assertEqual(json.loads(status.stdout)["state"], "active")
        deact = run_python(
            ["-m", "msfs_engine.v3", "project", "deactivate", str(project), "--opencode-config-dir", str(self.config_dir), "--yes"],
            env_overrides=env,
        )
        self.assertEqual(deact.returncode, 0, deact.stderr)
        self.assertFalse((project / "AGENTS.md").exists())


if __name__ == "__main__":
    unittest.main()
