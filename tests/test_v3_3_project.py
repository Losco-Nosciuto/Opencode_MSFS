"""V3-3 project activation tests: AGENTS/CLAUDE coexistence, reversibility, isolation."""

from __future__ import annotations

import codecs
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from _support import REPO_ROOT
from msfs_engine.errors import EngineError
from msfs_engine.v3 import config, installer, project, store

FANOUT_PARAGRAPH = (
    "Durante le investigazioni complesse, privilegia la delegazione parallela ai subagenti nativi "
    "quando individui quesiti, ambiti tecnici o percorsi di ricerca indipendenti. Sfrutta questa "
    "possibilità per ampliare la copertura delle fonti, aumentare la profondità investigativa e "
    "verificare eventuali evidenze contrastanti. Mantieni piena autonomia nella scelta della "
    "strategia, delle fonti, del numero di subagenti e della suddivisione del lavoro."
)


class V3ProjectActivationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.config_dir = self.root / "opencode config"
        self.central = self.config_dir / "msfs-knowledge"
        installer.install(opencode_config_dir=self.config_dir)
        self.cfg = config.load_config(self.central / "engine.json")
        self.project = self.root / "project with spaces ü"
        self.project.mkdir(parents=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _activate(self, path=None, **kwargs):
        return project.activate_project(self.cfg, path or self.project, **kwargs)

    def _deactivate(self, path=None, **kwargs):
        return project.deactivate_project(self.cfg, path or self.project, **kwargs)

    def _backup_count(self) -> int:
        d = self.central / "install-backups"
        return len([p for p in d.iterdir() if p.is_dir() and p.name.startswith("project-")]) if d.is_dir() else 0

    def _replace_template_with_previous(self) -> tuple[Path, str]:
        template_path = self.cfg.template_path
        current = template_path.read_text(encoding="utf-8")
        previous = current.replace(FANOUT_PARAGRAPH + "\n", "")
        self.assertNotEqual(previous, current)
        self.assertNotIn(FANOUT_PARAGRAPH, previous)
        template_path.write_text(previous, encoding="utf-8")
        return template_path, current

    def test_fresh_activation_creates_marker_and_block_and_deactivation_restores_absence(self) -> None:
        dry = self._activate(dry_run=True)
        self.assertTrue(dry["dryRun"])
        self.assertFalse((self.project / "AGENTS.md").exists())
        self.assertFalse((self.project / ".opencode").exists())

        result = self._activate()
        self.assertTrue(result["changed"])
        self.assertEqual(result["instructionsFile"], "AGENTS.md")
        agents = self.project / "AGENTS.md"
        marker_path = self.project / ".opencode" / "msfs-knowledge.json"
        self.assertTrue(agents.is_file())
        self.assertTrue(marker_path.is_file())
        marker = json.loads(marker_path.read_text(encoding="utf-8"))
        self.assertEqual(marker["product"], "OpenCode MSFS")
        self.assertTrue(marker["instructionsFileCreated"])
        self.assertTrue(marker["opencodeDirectoryCreated"])
        self.assertEqual(marker["blockLeadingNewlines"], 0)
        text = agents.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("<!-- msfs-knowledge:begin v1 -->"))
        self.assertTrue(text.rstrip().endswith("<!-- msfs-knowledge:end -->"))
        self.assertEqual(text.count(FANOUT_PARAGRAPH), 1)
        self.assertIn(FANOUT_PARAGRAPH + "\n<!-- msfs-knowledge:end -->", text)
        # No machine-specific paths in portable project files.
        self.assertNotIn(str(self.central), marker_path.read_text(encoding="utf-8"))
        self.assertNotIn(str(self.project), marker_path.read_text(encoding="utf-8"))
        self.assertNotIn(str(self.central), text)
        self.assertEqual(project.project_status(self.cfg, self.project)["state"], "active")

        deact = self._deactivate()
        self.assertTrue(deact["changed"])
        self.assertFalse(agents.exists())
        self.assertFalse((self.project / ".opencode").exists())
        self.assertEqual(project.project_status(self.cfg, self.project)["state"], "inactive")

    def test_byte_identical_deactivation_for_existing_files_including_no_trailing_newline(self) -> None:
        cases = {
            "no-trailing-newline": b"# Project instructions\nRule A",
            "trailing-newline": b"# Project instructions\nRule A\n",
            "crlf": b"# Project instructions\r\nRule A\r\n",
            "crlf-no-final": b"# Project instructions\r\nRule A",
            "utf8-bom-no-final": codecs.BOM_UTF8 + b"# Project instructions\nRule A",
            "empty-existing": b"",
        }
        for name, original in cases.items():
            with self.subTest(name=name):
                p = self.root / f"case-{name}"
                p.mkdir()
                target = p / "AGENTS.md"
                target.write_bytes(original)
                self._activate(p)
                modified = target.read_bytes()
                self.assertIn(b"<!-- msfs-knowledge:begin v1 -->", modified)
                self.assertIn(b"<!-- msfs-knowledge:end -->", modified)
                self.assertTrue(modified.startswith(original[: len(original)] if original else b""))
                self._deactivate(p)
                self.assertTrue(target.is_file())
                self.assertEqual(target.read_bytes(), original, name)
                self.assertFalse((p / ".opencode").exists())

    def test_claude_fallback_and_both_files_coexistence(self) -> None:
        claude_project = self.root / "claude-only"
        claude_project.mkdir()
        claude = claude_project / "CLAUDE.md"
        original = b"# Claude project rules\nKeep me\n"
        claude.write_bytes(original)
        result = self._activate(claude_project)
        self.assertEqual(result["instructionsFile"], "CLAUDE.md")
        self.assertFalse((claude_project / "AGENTS.md").exists())
        self.assertIn(b"<!-- msfs-knowledge:begin v1 -->", claude.read_bytes())
        self.assertTrue(claude.read_bytes().startswith(original))
        marker = json.loads((claude_project / ".opencode" / "msfs-knowledge.json").read_text(encoding="utf-8"))
        self.assertEqual(marker["instructionsFile"], "CLAUDE.md")
        self._deactivate(claude_project)
        self.assertEqual(claude.read_bytes(), original)
        self.assertFalse((claude_project / "AGENTS.md").exists())

        both = self.root / "both-files"
        both.mkdir()
        agents = both / "AGENTS.md"
        claude2 = both / "CLAUDE.md"
        agents_text = b"# AGENTS\n"
        claude_text = b"# CLAUDE\n"
        agents.write_bytes(agents_text)
        claude2.write_bytes(claude_text)
        result = self._activate(both)
        self.assertEqual(result["instructionsFile"], "AGENTS.md")
        self.assertEqual(claude2.read_bytes(), claude_text)
        self.assertIn(b"<!-- msfs-knowledge:begin v1 -->", agents.read_bytes())
        self.assertEqual(claude2.read_bytes(), claude_text)
        self._deactivate(both)
        self.assertEqual(agents.read_bytes(), agents_text)
        self.assertEqual(claude2.read_bytes(), claude_text)
        self.assertTrue(any(w.get("path") == "CLAUDE.md" for w in result.get("warnings", [])))

    def test_idempotent_activation_update_template_and_conflict(self) -> None:
        agents = self.project / "AGENTS.md"
        original = b"# Project\nno newline"
        agents.write_bytes(original)
        first = self._activate()
        marker_path = self.project / ".opencode" / "msfs-knowledge.json"
        marker1 = json.loads(marker_path.read_text(encoding="utf-8"))
        bytes1 = agents.read_bytes()
        backups1 = self._backup_count()

        second = self._activate()
        self.assertFalse(second["changed"])
        self.assertEqual(agents.read_bytes(), bytes1)
        self.assertEqual(self._backup_count(), backups1)
        self.assertEqual(json.loads(marker_path.read_text(encoding="utf-8"))["activationId"], marker1["activationId"])

        # Simulate distribution of a newer template in the central install.
        template_path = self.cfg.template_path
        old_template = template_path.read_text(encoding="utf-8")
        new_template = old_template.replace(
            "For MSFS 2024 technical work",
            "For MSFS 2024 technical work (updated template)",
        )
        template_path.write_text(new_template, encoding="utf-8")
        updated = project.update_project(self.cfg, self.project)
        self.assertTrue(updated["changed"])
        marker2 = json.loads(marker_path.read_text(encoding="utf-8"))
        self.assertNotEqual(marker2["templateSha256"], marker1["templateSha256"])
        self.assertIn(b"updated template", agents.read_bytes())
        self.assertTrue(agents.read_bytes().startswith(original))
        self.assertEqual(project.project_status(self.cfg, self.project)["templateOutdated"], False)

        # Modified managed block conflicts fail closed.
        updated_bytes = agents.read_bytes()
        tampered_bytes = updated_bytes.replace(b"updated template", b"user tampered block")
        agents.write_bytes(tampered_bytes)
        with self.assertRaises(EngineError) as ctx:
            project.update_project(self.cfg, self.project)
        self.assertEqual(ctx.exception.code, "E_BLOCK_CONFLICT")
        self.assertEqual(agents.read_bytes(), tampered_bytes)
        with self.assertRaises(EngineError) as ctx:
            self._deactivate()
        self.assertEqual(ctx.exception.code, "E_BLOCK_CONFLICT")
        self.assertEqual(agents.read_bytes(), tampered_bytes)

        # Restore the block then deactivate; original no-newline bytes return.
        agents.write_bytes(updated_bytes)
        self._deactivate()
        self.assertEqual(agents.read_bytes(), original)

    def test_old_template_project_deactivates_after_central_update_without_update(self) -> None:
        template_path, current = self._replace_template_with_previous()
        self.assertEqual(
            (REPO_ROOT / "docs" / "AGENTS.block.md").read_text(encoding="utf-8"),
            current,
        )
        agents = self.project / "AGENTS.md"
        original = b"# Project\r\nKeep me\r\n"
        agents.write_bytes(original)
        self._activate()
        self.assertNotIn(FANOUT_PARAGRAPH, agents.read_text(encoding="utf-8"))

        template_path.write_text(current, encoding="utf-8")
        status = project.project_status(self.cfg, self.project)
        self.assertEqual(status["state"], "active")
        self.assertTrue(status["templateOutdated"])
        self.assertFalse(status["blockCurrent"])
        self.assertEqual(status["conflicts"], [])

        deact = self._deactivate()
        self.assertTrue(deact["changed"])
        self.assertEqual(agents.read_bytes(), original)
        self.assertFalse((self.project / ".opencode").exists())
        self.assertEqual(project.project_status(self.cfg, self.project)["state"], "inactive")

    def test_old_template_tampered_block_still_fails_closed_after_central_update(self) -> None:
        template_path, current = self._replace_template_with_previous()
        agents = self.project / "AGENTS.md"
        original = b"# Project\nRule\n"
        agents.write_bytes(original)
        self._activate()
        block = agents.read_bytes()
        tampered = block.replace(b"structural changes are administrator CLI operations.", b"user tampered block")
        self.assertNotEqual(tampered, block)
        agents.write_bytes(tampered)
        template_path.write_text(current, encoding="utf-8")

        with self.assertRaises(EngineError) as ctx:
            self._deactivate()
        self.assertEqual(ctx.exception.code, "E_BLOCK_CONFLICT")
        self.assertEqual(agents.read_bytes(), tampered)
        self.assertTrue((self.project / ".opencode" / "msfs-knowledge.json").exists())

    def test_old_template_update_adds_fanout_paragraph_and_preserves_surroundings(self) -> None:
        template_path, current = self._replace_template_with_previous()
        agents = self.project / "AGENTS.md"
        original = codecs.BOM_UTF8 + b"# Project\r\nRule A\r\n"
        agents.write_bytes(original)
        self._activate()
        self.assertNotIn(FANOUT_PARAGRAPH, agents.read_text(encoding="utf-8-sig"))
        template_path.write_text(current, encoding="utf-8")

        status = project.project_status(self.cfg, self.project)
        self.assertTrue(status["templateOutdated"])
        updated = project.update_project(self.cfg, self.project)
        self.assertTrue(updated["changed"])
        raw = agents.read_bytes()
        self.assertTrue(raw.startswith(original))
        self.assertIn((FANOUT_PARAGRAPH + "\r\n<!-- msfs-knowledge:end -->").encode("utf-8"), raw)
        self.assertEqual(project.project_status(self.cfg, self.project)["templateOutdated"], False)
        self._deactivate()
        self.assertEqual(agents.read_bytes(), original)

    def test_conflicts_tokens_markers_and_nested_instructions_fail_closed(self) -> None:
        p = self.root / "conflict-unmarked"
        p.mkdir()
        (p / "AGENTS.md").write_text("# Rules\nUse msfs-engine for cache checks.\n", encoding="utf-8")
        with self.assertRaises(EngineError) as ctx:
            self._activate(p)
        self.assertEqual(ctx.exception.code, "E_ACTIVATION_CONFLICT")
        self.assertFalse((p / ".opencode").exists())
        self.assertEqual((p / "AGENTS.md").read_text(encoding="utf-8"), "# Rules\nUse msfs-engine for cache checks.\n")

        p2 = self.root / "conflict-markers"
        p2.mkdir()
        (p2 / "AGENTS.md").write_text("<!-- msfs-knowledge:begin v1 -->\nbroken\n", encoding="utf-8")
        with self.assertRaises(EngineError) as ctx:
            self._activate(p2)
        self.assertEqual(ctx.exception.code, "E_BLOCK_CONFLICT")
        self.assertFalse((p2 / ".opencode").exists())

        p3 = self.root / "conflict-nested"
        p3.mkdir()
        (p3 / "AGENTS.md").write_text("# Root\n", encoding="utf-8")
        (p3 / "sub").mkdir()
        nested = p3 / "sub" / "AGENTS.md"
        nested.write_text("# Sub\nRead KNOWLEDGE_GUIDE.md before editing.\n", encoding="utf-8")
        nested_bytes = nested.read_bytes()
        with self.assertRaises(EngineError) as ctx:
            self._activate(p3)
        self.assertEqual(ctx.exception.code, "E_ACTIVATION_CONFLICT")
        self.assertEqual(nested.read_bytes(), nested_bytes)
        self.assertEqual((p3 / "AGENTS.md").read_bytes(), b"# Root\n")
        self.assertFalse((p3 / ".opencode").exists())

        # Invalid marker status report.
        p4 = self.root / "bad-marker"
        (p4 / ".opencode").mkdir(parents=True)
        (p4 / ".opencode" / "msfs-knowledge.json").write_text('{"schemaVersion":99}', encoding="utf-8")
        status = project.project_status(self.cfg, p4)
        self.assertEqual(status["state"], "conflict")
        self.assertTrue(status["conflicts"])

    def test_root_detection_nested_path_and_worktree(self) -> None:
        root = self.root / "repo-root"
        (root / ".git").mkdir(parents=True)
        nested = root / "packages" / "feature"
        nested.mkdir(parents=True)
        result = self._activate(nested)
        self.assertEqual(Path(result["projectRoot"]), root.resolve())
        self.assertEqual(result["detectedBy"], ".git")
        self.assertTrue((root / "AGENTS.md").is_file())
        self.assertFalse((nested / "AGENTS.md").exists())
        self._deactivate(nested)
        self.assertFalse((root / "AGENTS.md").exists())

        wt = self.root / "worktree-checkout"
        wt.mkdir()
        (wt / ".git").write_text("gitdir: /elsewhere\n", encoding="utf-8")
        sub = wt / "src"
        sub.mkdir()
        result = self._activate(sub)
        self.assertEqual(Path(result["projectRoot"]), wt.resolve())
        self.assertTrue((wt / "AGENTS.md").is_file())
        self._deactivate(wt)
        self.assertFalse((wt / "AGENTS.md").exists())

    def test_clone_shared_marker_and_distinct_worktree_never_restore_foreign_backup(self) -> None:
        a = self.root / "checkout-a"
        a.mkdir()
        (a / "AGENTS.md").write_bytes(b"# A original\nRule")
        act_a = self._activate(a)
        self.assertEqual(Path(act_a["projectRoot"]), a.resolve())
        a_marker = json.loads((a / ".opencode" / "msfs-knowledge.json").read_text(encoding="utf-8"))
        a_agents_before = (a / "AGENTS.md").read_bytes()
        self.assertIn(b"msfs-knowledge:begin", a_agents_before)

        # Clone carries marker + block with the same activationId.
        b = self.root / "checkout-b"
        shutil.copytree(a, b)
        self.assertEqual(json.loads((b / ".opencode" / "msfs-knowledge.json").read_text(encoding="utf-8"))["activationId"], a_marker["activationId"])
        self._deactivate(b)
        # Clone deactivation removes only the block; it cannot touch A or resurrect A backups.
        self.assertEqual((b / "AGENTS.md").read_bytes(), b"# A original\nRule")
        self.assertFalse((b / ".opencode").exists())
        self.assertEqual((a / "AGENTS.md").read_bytes(), a_agents_before)
        self.assertTrue((a / "AGENTS.md").exists())
        self.assertTrue((a / ".opencode" / "msfs-knowledge.json").exists())

        # Explicit restore of A's backup in B is refused by canonical root binding.
        backups = sorted((self.central / "install-backups").glob("project-*"))
        a_backup = None
        for backup in backups:
            meta = json.loads((backup / "backup.json").read_text(encoding="utf-8"))
            if meta.get("projectRoot") == str(a.resolve()):
                a_backup = backup
                break
        self.assertIsNotNone(a_backup)
        with self.assertRaises(EngineError) as ctx:
            project.restore_project_backup(self.cfg, a_backup, b)
        self.assertEqual(ctx.exception.code, "E_BACKUP_PROJECT_MISMATCH")
        # Same-root explicit restore works and restores original bytes.
        restored = project.restore_project_backup(self.cfg, a_backup, a)
        self.assertTrue(restored["ok"])
        self.assertEqual((a / "AGENTS.md").read_bytes(), b"# A original\nRule")
        self.assertFalse((a / ".opencode").exists())

        # Two distinct worktrees remain independent.
        wt1 = self.root / "wt1"
        wt2 = self.root / "wt2"
        for wt in (wt1, wt2):
            wt.mkdir()
            (wt / ".git").write_text("gitdir: shared\n", encoding="utf-8")
            (wt / "AGENTS.md").write_bytes(b"# worktree\n")
        self._activate(wt1)
        self._activate(wt2)
        self._deactivate(wt1)
        self.assertEqual((wt1 / "AGENTS.md").read_bytes(), b"# worktree\n")
        self.assertIn(b"msfs-knowledge:begin", (wt2 / "AGENTS.md").read_bytes())
        self.assertTrue((wt2 / ".opencode" / "msfs-knowledge.json").exists())

    def test_no_git_metadata_is_modified(self) -> None:
        git_dir = self.project / ".git"
        git_dir.mkdir()
        files = {
            git_dir / "HEAD": b"ref: refs/heads/main\n",
            git_dir / "config": b"[core]\n\trepositoryformatversion = 0\n",
            git_dir / "index": b"fake-index",
        }
        info_dir = git_dir / "info"
        info_dir.mkdir()
        files[info_dir / "exclude"] = b"# keep\n*.tmp\n"
        for path, data in files.items():
            path.write_bytes(data)
        before = {p: p.read_bytes() for p in files}
        all_before = sorted(str(p.relative_to(git_dir)) for p in git_dir.rglob("*"))
        self._activate()
        self._deactivate()
        for path, data in before.items():
            self.assertEqual(path.read_bytes(), data, str(path))
        after = sorted(str(p.relative_to(git_dir)) for p in git_dir.rglob("*"))
        self.assertEqual(after, all_before)

    def test_symlink_instruction_file_is_preserved(self) -> None:
        real = self.project / "docs" / "TEAM_AGENTS.md"
        real.parent.mkdir()
        original = b"# Team rules\nno trailing newline"
        real.write_bytes(original)
        link = self.project / "AGENTS.md"
        try:
            link.symlink_to(real.relative_to(self.project))
        except OSError:
            self.skipTest("symlink unavailable")
        self._activate()
        self.assertTrue(link.is_symlink())
        self.assertIn(b"<!-- msfs-knowledge:begin v1 -->", real.read_bytes())
        self._deactivate()
        self.assertTrue(link.is_symlink())
        self.assertEqual(real.read_bytes(), original)

    def test_activation_with_dry_run_never_writes(self) -> None:
        agents = self.project / "AGENTS.md"
        agents.write_bytes(b"# project\n")
        before = agents.read_bytes()
        backups = self._backup_count()
        result = self._activate(dry_run=True)
        self.assertTrue(result["dryRun"])
        self.assertEqual(agents.read_bytes(), before)
        self.assertFalse((self.project / ".opencode").exists())
        self.assertEqual(self._backup_count(), backups)


if __name__ == "__main__":
    unittest.main()
