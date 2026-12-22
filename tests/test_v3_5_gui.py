"""V3-5 GUI packaging, RPC availability, status precedence, guard and precondition tests."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from _support import REPO_ROOT
from msfs_engine.v3 import installer


class V3FiveGuiTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(dir="/tmp/opencode" if Path("/tmp/opencode").is_dir() else None)
        self.root = Path(self._tmp.name)
        self.config_dir = self.root / "opencode"
        self.plugin_dir = self.config_dir / "plugins" / "msfs-knowledge"
        installer.install(opencode_config_dir=self.config_dir, source_root=REPO_ROOT)
        self.project = self.root / "project"
        self.project.mkdir()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_gui_metadata_and_installer_packaging_are_isolated_and_minimal(self) -> None:
        for rel in (
            "rpc.ts",
            "gui/plugin.toml",
            "gui/init.js",
            "gui/locales/en.json",
            "gui/locales/it.json",
            "gui/icons/msfs-ok.svg",
            "gui/icons/msfs-off.svg",
            "gui/icons/msfs-warn.svg",
        ):
            self.assertTrue((self.plugin_dir / rel).is_file(), rel)
        manifest = (self.plugin_dir / "gui" / "plugin.toml").read_text(encoding="utf-8")
        self.assertIn('name = "OpenCode MSFS"', manifest)
        self.assertIn('version = "3.5.2"', manifest)
        self.assertIn('contract = "1.22"', manifest)
        self.assertIn('capabilities = ["server-rpc", "server-write"]', manifest)
        package = json.loads((self.plugin_dir / "package.json").read_text(encoding="utf-8"))
        self.assertEqual(package["version"], "3.5.2")
        self.assertEqual(package["exports"]["./gui-experimental"], "./gui/plugin.toml")
        self.assertEqual(package["exports"]["./rpc"], "./rpc.ts")
        gui = (self.plugin_dir / "gui" / "init.js").read_text(encoding="utf-8")
        en = json.loads((self.plugin_dir / "gui" / "locales" / "en.json").read_text(encoding="utf-8"))
        it = json.loads((self.plugin_dir / "gui" / "locales" / "it.json").read_text(encoding="utf-8"))
        self.assertEqual(set(en), set(it))
        self.assertIn("I18n", gui)
        self.assertIn('I18n.T(key', gui)
        self.assertIn('fill: "bg-base"', gui)
        self.assertEqual(en["action.activate"], "Activate project")
        self.assertEqual(it["action.activate"], "Attiva progetto")
        for forbidden in ("AddSettingsPage", "AddPanel", "AddCommand", "Toast", "Notifications"):
            self.assertNotIn(forbidden, gui)
        for required in ("AddTitlebarItem", "AddPopover", "RpcAsync", "/api/location/reload"):
            self.assertIn(required, gui)
        self.assertTrue(installer.health(opencode_config_dir=self.config_dir)["ok"])

    @unittest.skipUnless(shutil.which("node"), "node unavailable")
    def test_status_guard_and_stale_precondition_with_real_engine(self) -> None:
        pointer = json.loads((self.plugin_dir / "install.json").read_text(encoding="utf-8"))
        runtime = {
            "python": pointer["python"],
            "launcherPy": str(Path(pointer["centralDir"]) / "bin" / "msfs-engine.py"),
            "centralDir": pointer["centralDir"],
            "engineConfig": pointer["engineConfig"],
        }
        second = self.root / "project two"
        second.mkdir()
        context = {
            "module": str(self.plugin_dir / "runtime.mjs"),
            "runtime": runtime,
            "project": str(self.project),
            "second": str(second),
        }
        script = r'''
import { pathToFileURL } from "node:url";
import { spawnSync } from "node:child_process";
import { writeFileSync } from "node:fs";
const c = JSON.parse(process.env.MSFS_V35_CONTEXT);
const mod = await import(pathToFileURL(c.module).href);
const runner = mod.runEngineProcess;
const env = process.env;
function cli(args) {
  const r = spawnSync(c.runtime.python, ["-I", c.runtime.launcherPy, ...args], { env, encoding: "utf8" });
  if (r.status !== 0) throw new Error(r.stderr || r.stdout || "cli failed");
  return r.stdout.trim() ? JSON.parse(r.stdout) : null;
}
function check(cond, message) { if (!cond) throw new Error(message); }

let s = await mod.inspectProjectStatus({ runtime: c.runtime, directory: c.project, toolsRegistered: false, runner, env });
check(s.state === "red" && s.code === "INACTIVE", "inactive must be red: " + JSON.stringify(s));

const preview = await mod.previewProjectAction({ runtime: c.runtime, directory: c.project, action: "activate", runner, env });
check(preview.ok, "preview failed: " + JSON.stringify(preview));
const applied = await mod.applyProjectAction({ runtime: c.runtime, directory: c.project, action: "activate", precondition: preview.precondition, toolsRegistered: false, runner, env });
check(applied.ok && applied.applied, "apply failed: " + JSON.stringify(applied));
check(applied.status.state === "yellow" && applied.status.reloadRequired === true, "activation before reload must be yellow: " + JSON.stringify(applied.status));

s = await mod.inspectProjectStatus({ runtime: c.runtime, directory: c.project, toolsRegistered: true, runner, env });
check(s.state === "green" && s.operational === true, "active + registered must be green: " + JSON.stringify(s));

// Simulate an external CLI deactivation while the old tool registration is still alive.
cli(["project", "deactivate", "--yes", c.project]);
s = await mod.inspectProjectStatus({ runtime: c.runtime, directory: c.project, toolsRegistered: true, runner, env });
check(s.state === "yellow" && s.code === "RELOAD_REQUIRED", "deactivated residual tools must be yellow: " + JSON.stringify(s));
const residualInputs = {
  knowledge_search: { query: "SimConnect", limit: 1 },
  knowledge_get: { id: "00000000-0000-0000-0000-000000000000" },
  knowledge_info: {},
  knowledge_update: { idempotencyKey: "residual-k", summary: "residual", operations: [{}] },
};
for (const [toolName, input] of Object.entries(residualInputs)) {
  let permission = false;
  let toolRunner = false;
  let rejected = false;
  try {
    await mod.executeTool({
      ctx: { permission: { async assert() { permission = true; } } },
      toolName,
      input,
      context: { agent: "build" },
      runtime: c.runtime,
      runner: async () => { toolRunner = true; return { code: 0, stdout: "{}", stderr: "", timedOut: false, cancelled: false }; },
      activationGuard: async () => await mod.assertProjectActive({ runtime: c.runtime, directory: c.project, runner, env }),
    });
  } catch (err) {
    rejected = /E_PROJECT_NOT_ACTIVE/.test(String(err));
  }
  check(rejected && !permission && !toolRunner, "residual tool was not blocked before permission/runner: " + toolName);
}
s = await mod.inspectProjectStatus({ runtime: c.runtime, directory: c.project, toolsRegistered: false, runner, env });
check(s.state === "red", "clean inactive must be red: " + JSON.stringify(s));

// A CLI modification between preview and apply must invalidate the precondition.
const p2 = await mod.previewProjectAction({ runtime: c.runtime, directory: c.second, action: "activate", runner, env });
check(p2.ok, "second preview failed");
cli(["project", "activate", "--yes", c.second]);
const stale = await mod.applyProjectAction({ runtime: c.runtime, directory: c.second, action: "activate", precondition: p2.precondition, toolsRegistered: false, runner, env });
check(stale.ok === false && stale.stale === true && stale.error.code === "E_PLUGIN_PRECONDITION_STALE", "concurrent CLI change not rejected: " + JSON.stringify(stale));

console.log(JSON.stringify({ ok: true }));
'''
        env = os.environ.copy()
        env["MSFS_V35_CONTEXT"] = json.dumps(context)
        proc = subprocess.run(
            [shutil.which("node"), "--input-type=module", "-e", script],
            env=env,
            text=True,
            capture_output=True,
            timeout=90,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        self.assertEqual(json.loads(proc.stdout.strip())["ok"], True)


if __name__ == "__main__":
    unittest.main()
