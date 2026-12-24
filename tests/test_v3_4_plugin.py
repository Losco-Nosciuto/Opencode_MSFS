"""V3-4 plugin installation, health, rollback/uninstall and CLI guide-path tests."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from _support import REPO_ROOT, run_python
from msfs_engine.v3 import config, installer, store


class V3PluginInstallerTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.config_dir = self.root / "opencode"
        self.central = self.config_dir / "msfs-knowledge"
        self.plugin_dir = self.config_dir / "plugins" / "msfs-knowledge"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _install(self, **kwargs):
        return installer.install(opencode_config_dir=self.config_dir, source_root=REPO_ROOT, **kwargs)

    def test_plugin_installed_with_pointer_health_and_guide_path(self) -> None:
        result = self._install()
        self.assertTrue(result["ok"])
        self.assertTrue(result["changed"])
        for name in ("package.json", "index.ts", "runtime.mjs", "install.json"):
            self.assertTrue((self.plugin_dir / name).is_file(), name)
        pointer = json.loads((self.plugin_dir / "install.json").read_text(encoding="utf-8"))
        self.assertEqual(pointer["schemaVersion"], 1)
        self.assertEqual(pointer["centralDir"], str(self.central))
        self.assertEqual(pointer["engineConfig"], str(self.central / "engine.json"))
        self.assertTrue(Path(pointer["python"]).is_file())
        self.assertTrue((self.central / "bin" / "msfs-engine.py").is_file())
        self.assertFalse((self.config_dir / "opencode.jsonc").exists())
        self.assertFalse((self.config_dir / "agents").exists())

        manifest = json.loads((self.central / "installation.json").read_text(encoding="utf-8"))
        components: dict[str, int] = {}
        for item in manifest["files"]:
            components[item["component"]] = components.get(item["component"], 0) + 1
        self.assertIn("plugin", components)
        self.assertGreaterEqual(components["plugin"], 4)
        self.assertEqual(manifest["pendingComponents"], [])

        health = installer.health(opencode_config_dir=self.config_dir)
        self.assertTrue(health["ok"], health)
        self.assertTrue(health["healthy"])
        self.assertTrue(health["pluginInstalled"])
        self.assertEqual(health["pendingComponents"], [])

        env = {"MSFS_ENGINE_CONFIG": str(self.central / "engine.json")}
        res = run_python(["-m", "msfs_engine.v3", "knowledge", "info"], env_overrides=env)
        self.assertEqual(res.returncode, 0, res.stderr)
        info = json.loads(res.stdout)
        self.assertEqual(info["guidePath"], str(self.central / "docs" / "KNOWLEDGE_GUIDE.md"))
        self.assertEqual(info["counts"]["entries"], 108)

    @unittest.skipUnless(shutil.which("node"), "node unavailable")
    def test_installed_plugin_search_get_contract_uses_result_id(self) -> None:
        self._install()
        node = shutil.which("node")
        assert node is not None
        script = """
import { pathToFileURL } from "node:url";
const ctxInfo = JSON.parse(process.env.MSFS_TEST_PLUGIN_CTX);
const mod = await import(pathToFileURL(ctxInfo.runtimeModule).href);
const runtime = ctxInfo.runtime;
const ctx = { permission: { async assert() {} } };
const activationGuard = async () => ({ active: true, conflicts: [] });
const context = { agent: "build", sessionID: "s1", messageID: "m1", id: "t1" };
const run = (args) => mod.runEngineProcess(args);
const search = await mod.executeTool({
  ctx, toolName: "knowledge_search", input: { query: "SimConnect", limit: 1 }, context, runtime, runner: run, activationGuard,
});
const payload = JSON.parse(search.content);
if (!payload.ok || !payload.results?.length) throw new Error("search returned no results");
const id = payload.results[0].id;
if (typeof id !== "string" || !id) throw new Error("search result has no id");
const got = await mod.executeTool({
  ctx, toolName: "knowledge_get", input: { id }, context, runtime, runner: run, activationGuard,
});
const entry = JSON.parse(got.content);
if (!entry.ok || entry.entry?.id !== id) throw new Error("knowledge_get id mismatch");
let rejected = false;
try {
  await mod.executeTool({
    ctx, toolName: "knowledge_get", input: { entryId: id }, context, runtime, runner: run, activationGuard,
  });
} catch (err) {
  rejected = /E_PLUGIN_INPUT/.test(String(err));
}
if (!rejected) throw new Error("legacy entryId input was not rejected");
console.log(JSON.stringify({ ok: true, id }));
"""
        context = {
            "runtimeModule": str(self.plugin_dir / "runtime.mjs"),
            "runtime": {
                "python": json.loads((self.plugin_dir / "install.json").read_text(encoding="utf-8"))["python"],
                "launcherPy": str(self.central / "bin" / "msfs-engine.py"),
                "centralDir": str(self.central),
                "engineConfig": str(self.central / "engine.json"),
            },
        }
        env = os.environ.copy()
        env["MSFS_TEST_PLUGIN_CTX"] = json.dumps(context)
        proc = subprocess.run(
            [node, "--input-type=module", "-e", script],
            env=env,
            text=True,
            capture_output=True,
            timeout=60,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        result = json.loads(proc.stdout.strip())
        self.assertTrue(result["ok"])
        self.assertRegex(result["id"], r"^[0-9a-f-]{36}$")

    def test_plugin_source_contract_and_no_agents_or_model(self) -> None:
        for rel in ("package.json", "index.ts", "runtime.mjs"):
            self.assertTrue((REPO_ROOT / "plugin" / "msfs-knowledge" / rel).is_file())
        package = json.loads((REPO_ROOT / "plugin" / "msfs-knowledge" / "package.json").read_text(encoding="utf-8"))
        self.assertEqual(package["name"], "msfs-knowledge")
        self.assertEqual(package["exports"]["."], "./index.ts")
        index = (REPO_ROOT / "plugin" / "msfs-knowledge" / "index.ts").read_text(encoding="utf-8")
        runtime = (REPO_ROOT / "plugin" / "msfs-knowledge" / "runtime.mjs").read_text(encoding="utf-8")
        for name in ("knowledge_search", "knowledge_get", "knowledge_info", "knowledge_update"):
            self.assertIn(name, runtime)
        for action in ("msfs_knowledge_search", "msfs_knowledge_get", "msfs_knowledge_info", "msfs_knowledge_update"):
            self.assertIn(action, runtime)
        self.assertIn("options: { permission: spec.action }", index)
        self.assertIn("resolveActivation(ctx.location)", index)
        self.assertIn("E_PLAN_READ_ONLY", runtime)
        self.assertIn('required: ["id"]', runtime)
        self.assertIn("E_PLUGIN_INPUT: id must be a non-empty string", runtime)
        self.assertNotIn("entryId", runtime)
        for forbidden in ("knowledge_approve", "knowledge_deny", "knowledge_restore", "knowledge_backup"):
            self.assertNotIn(forbidden, runtime)
        combined = (index + runtime).lower()
        for forbidden in ("deepseek", "openai", "anthropic", "plan-msfs", "msfs-cache-updater"):
            self.assertNotIn(forbidden, combined)

    def test_health_detects_modified_plugin_and_uninstall_removes_only_managed_plugin(self) -> None:
        unrelated = self.config_dir / "plugins" / "other-plugin"
        unrelated.mkdir(parents=True)
        (unrelated / "index.ts").write_text("// keep\n", encoding="utf-8")
        self._install()
        runtime = self.plugin_dir / "runtime.mjs"
        runtime.write_text(runtime.read_text(encoding="utf-8") + "\n// user edit\n", encoding="utf-8")
        health = installer.health(opencode_config_dir=self.config_dir)
        self.assertFalse(health["ok"])
        self.assertTrue(any(e["code"] == "E_INSTALL_FILE_MODIFIED" for e in health["errors"]))
        self.assertFalse(health["pluginInstalled"])

        result = installer.uninstall(opencode_config_dir=self.config_dir)
        self.assertTrue(result["ok"])
        self.assertTrue(runtime.is_file())
        self.assertIn("../plugins/msfs-knowledge/runtime.mjs", result["preserved"])
        self.assertFalse((self.plugin_dir / "index.ts").exists())
        self.assertTrue((unrelated / "index.ts").is_file())
        self.assertTrue((self.central / "user" / "knowledge.sqlite").is_file())

    def test_rollback_first_install_removes_plugin_and_preserves_database(self) -> None:
        self._install()
        db = self.central / "user" / "knowledge.sqlite"
        self.assertTrue(db.is_file())
        rolled = installer.rollback(opencode_config_dir=self.config_dir)
        self.assertTrue(rolled["ok"])
        self.assertFalse((self.plugin_dir / "package.json").exists())
        self.assertFalse((self.central / "installation.json").exists())
        self.assertTrue(db.is_file())
        self.assertEqual(store.validate_database(db)["counts"]["entries"], 108)


if __name__ == "__main__":
    unittest.main()
