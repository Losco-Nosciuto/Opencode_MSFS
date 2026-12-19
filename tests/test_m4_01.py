from __future__ import annotations

import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from msfs_engine import apply as apply_mod
from msfs_engine import authority, journal, validation, views
from msfs_engine.config import load_config
from msfs_engine.errors import EngineError

from _support import BASELINE_CACHE, REPO_ROOT, load_json, make_config, run_cli, write_json


def _view_ref(config) -> str:
    return views.build_cache_view(config.paths.cache, config=config).view_ref


def _entry(title: str, *, status: str = "`inferred`", sources=None) -> dict:
    return {
        "title": title,
        "kind": "entry",
        "claim": f"Synthetic claim for {title}.",
        "status": status,
        "statusValues": ["inferred"] if status == "`inferred`" else [status.strip("`")],
        "confidence": None,
        "sources": list(sources if sources is not None else ["synthetic"]),
        "user": None,
        "added": "2026-12-19",
        "updated": None,
        "resolved": None,
        "supersedes": [],
        "related": [],
        "tags": ["m4.01"],
        "_notes": None,
    }


def _ordinary_insert(config, title: str = "M4.01 inserted entry") -> dict:
    return {
        "contract": "change-set",
        "draftVersion": 1,
        "sourceContracts": ["C"],
        "viewRef": _view_ref(config),
        "date": "2026-12-19",
        "editionTrail": [{"date": "2026-12-19", "summary": "M4.01 identity test edition."}],
        "operations": [
            {
                "type": "entry.insert",
                "category": "Scenery Objects",
                "insertAfterId": None,
                "entry": _entry(title),
            }
        ],
        "decisions": [{"operation": "entry.insert", "reason": "M4.01 identity test."}],
        "authorityRef": [],
        "approvalRef": [],
    }


def _update_request(ref: str, exact_claim: str, *, flagged=None) -> dict:
    authority_obj = {"authorityRef": ref, "exactClaim": exact_claim}
    if flagged is not None:
        authority_obj["flaggedConflicts"] = list(flagged)
    return {
        "contract": "update-request",
        "draftVersion": 1,
        "requestedContract": "A",
        "scope": "Maintainer clarification",
        "authority": authority_obj,
    }


def _contract_a_change_set(
    config,
    *,
    ref: str,
    exact_claim: str | None = None,
    claim_form: str = "placeholder",
    status: str = "`user-typed (authoritative)`",
    entry_title: str = "M4.01 authoritative entry",
    extra_c_entry: bool = False,
    source_contracts=None,
    authority_refs=None,
) -> dict:
    if claim_form == "placeholder":
        claim = {"fromAuthority": ref}
    elif claim_form == "exact":
        claim = exact_claim if exact_claim is not None else ""
    else:
        claim = exact_claim if exact_claim is not None else ""
    a_entry = _entry(entry_title, status=status, sources=["maintainer statement"])
    a_entry["claim"] = claim
    operations = [
        {
            "type": "entry.insert",
            "category": "Scenery Objects",
            "insertAfterId": None,
            "authorityRef": ref,
            "entry": a_entry,
        }
    ]
    decisions = [{"operation": "entry.insert", "reason": "Contract-A maintainer statement."}]
    trail = [
        {
            "date": "2026-12-19",
            "summary": "Contract-A insertion; research contradiction recorded without altering the claim.",
        }
    ]
    if extra_c_entry:
        operations.append(
            {
                "type": "entry.insert",
                "category": "Scenery Objects",
                "insertAfterId": None,
                "entry": {
                    **_entry("M4.01 research C entry", status="`fact (cited)`", sources=["SDK docs"]),
                    "claim": "Research-sourced C claim.",
                },
            }
        )
        decisions.append({"operation": "entry.insert", "reason": "Research C addition."})
        trail.append({"date": "2026-12-19", "summary": "Research addition (source C)."})
    payload = {
        "contract": "change-set",
        "draftVersion": 1,
        "sourceContracts": list(source_contracts if source_contracts is not None else ["A", "C"]),
        "viewRef": _view_ref(config),
        "date": "2026-12-19",
        "editionTrail": trail,
        "operations": operations,
        "decisions": decisions,
        "authorityRef": list(authority_refs if authority_refs is not None else [ref]),
        "approvalRef": [],
    }
    return payload


class M401IdentityTests(unittest.TestCase):
    def _same_cache_alias_configs(self, tmp: str):
        root = Path(tmp)
        real = root / "real"
        real.mkdir()
        cache = real / "MSFS2024_informations.json"
        shutil.copyfile(BASELINE_CACHE, cache)
        state = root / "state_real"
        journal_dir = root / "journal_real"
        backup = root / "backup_real"
        for directory in (state, journal_dir, backup):
            directory.mkdir()
        cache_link = root / "cache_alias.json"
        os.symlink(cache, cache_link)
        state_link = root / "state_alias"
        os.symlink(state, state_link)
        journal_link = root / "journal_alias"
        os.symlink(journal_dir, journal_link)
        backup_link = root / "backup_alias"
        os.symlink(backup, backup_link)
        cfg_a_dir = root / "cfg_a"
        cfg_b_dir = root / "cfg_b"
        cfg_a_dir.mkdir()
        cfg_b_dir.mkdir()
        cfg_a = cfg_a_dir / "config.json"
        cfg_b = cfg_b_dir / "config.json"
        write_json(
            cfg_a,
            {
                "paths": {
                    "cache": "../real/MSFS2024_informations.json",
                    "state": "../state_real",
                    "journal": "../journal_real",
                    "backup": "../backup_real",
                    "staging": "../staging_a",
                    "artifact": "../artifact_a",
                    "log": "../log_a",
                },
                "features": {"cache_apply_ordinary": True, "cache_apply_structural": True},
            },
        )
        write_json(
            cfg_b,
            {
                "paths": {
                    "cache": "../cache_alias.json",
                    "state": "../state_alias",
                    "journal": "../journal_alias",
                    "backup": "../backup_alias",
                    "staging": "../staging_b",
                    "artifact": "../artifact_b",
                    "log": "../log_b",
                },
                "features": {"cache_apply_ordinary": True, "cache_apply_structural": True},
            },
        )
        config_a = load_config(cfg_a, env={})
        config_b = load_config(cfg_b, env={})
        return config_a, config_b, cache

    def test_equivalent_cache_and_state_aliases_share_one_transactional_identity(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config_a, config_b, cache = self._same_cache_alias_configs(tmp)
            engine_a = apply_mod.CacheApplyEngine(config_a)
            engine_b = apply_mod.CacheApplyEngine(config_b)
            self.assertEqual(engine_a.cache_path, engine_b.cache_path)
            self.assertEqual(engine_a.lock_path, engine_b.lock_path)
            self.assertEqual(engine_a.binding_path, engine_b.binding_path)
            self.assertEqual(engine_a.lock_path.parent.parent, cache.parent)
            self.assertNotEqual(engine_a.lock_path, cache)
            self.assertNotIn(str(config_a.paths.state), str(engine_a.lock_path))

            receipt_a = engine_a.apply(_ordinary_insert(config_a, "Alias entry A"))
            # Config B resolves to the same canonical cache/state and can
            # continue with the authoritative journal and identity.
            receipt_b = engine_b.apply(_ordinary_insert(config_b, "Alias entry B"))
            self.assertEqual(engine_b.lock_path, engine_a.lock_path)
            data = load_json(cache)
            titles = [e["title"] for c in data["categories"] for e in c["entries"]]
            self.assertIn("Alias entry A", titles)
            self.assertIn("Alias entry B", titles)
            self.assertEqual(receipt_a["state"], "completed")
            self.assertEqual(receipt_b["state"], "completed")
            status_a = engine_a.status()
            status_b = engine_b.status()
            self.assertTrue(status_a["identity"]["compatible"])
            self.assertTrue(status_b["identity"]["compatible"])
            self.assertEqual(status_a["identity"]["bindingPath"], status_b["identity"]["bindingPath"])
            # Both configs' journal path aliases point to the same completed receipt.
            completed = Path(config_b.paths.journal) / "completed" / f"{receipt_b['changeSetId']}.json"
            self.assertTrue(completed.exists())

    def test_incompatible_config_for_same_cache_is_rejected_before_any_write(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache = root / "shared_cache.json"
            shutil.copyfile(BASELINE_CACHE, cache)
            config_a, _ = make_config(root / "a", cache=cache)
            config_b, _ = make_config(root / "b", cache=cache)
            receipt_a = apply_mod.CacheApplyEngine(config_a).apply(
                _ordinary_insert(config_a, "Authoritative config entry")
            )
            self.assertEqual(receipt_a["state"], "completed")
            after_a = cache.read_bytes()

            # Config B points at the same cache with different state/journal/backup.
            b_engine = apply_mod.CacheApplyEngine(config_b)
            payload_b = _ordinary_insert(config_b, "Conflicting config entry")
            with self.assertRaises(EngineError) as ctx:
                b_engine.apply(payload_b)
            self.assertEqual(ctx.exception.code, "E_CACHE_CONFIG_CONFLICT")
            self.assertEqual(cache.read_bytes(), after_a)
            self.assertFalse((Path(config_b.paths.state) / "approvals").exists())
            self.assertFalse((Path(config_b.paths.journal) / "current.json").exists())

            # Registering authority through an incompatible config is rejected too.
            with self.assertRaises(EngineError) as ctx:
                authority.AuthorityStore(config_b).register(
                    _update_request("auth-from-b", "B claim")
                )
            self.assertEqual(ctx.exception.code, "E_CACHE_CONFIG_CONFLICT")
            self.assertFalse((Path(config_b.paths.state) / "authorities").exists())

            # Alternative config cannot recover/overwrite or bypass the binding.
            with self.assertRaises(EngineError) as ctx:
                b_engine.recover()
            self.assertEqual(ctx.exception.code, "E_CACHE_CONFIG_CONFLICT")
            structural = {
                "contract": "structural-request",
                "draftVersion": 1,
                "approvalRef": "placeholder",
                "editionTrail": [{"date": "2026-12-19", "summary": "Alternative structural."}],
                "operations": [{"type": "category.add", "title": "Alternative Cat"}],
            }
            with self.assertRaises(EngineError) as ctx:
                b_engine.apply(structural)
            self.assertEqual(ctx.exception.code, "E_CACHE_CONFIG_CONFLICT")
            self.assertEqual(cache.read_bytes(), after_a)
            # Authoritative config continues to work.
            receipt_a2 = apply_mod.CacheApplyEngine(config_a).apply(
                _ordinary_insert(config_a, "Authoritative second entry")
            )
            self.assertEqual(receipt_a2["state"], "completed")

    def test_alternative_config_cannot_ignore_pending_recovery_or_legacy_retirement(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache = root / "shared_cache.json"
            shutil.copyfile(BASELINE_CACHE, cache)
            config_a, _ = make_config(root / "a", cache=cache)
            config_b, _ = make_config(root / "b", cache=cache)
            medium_id = "019eec22-ec04-5b52-b5b5-10e9ea2c722e"
            correction = {
                "contract": "change-set",
                "draftVersion": 1,
                "sourceContracts": ["C"],
                "viewRef": _view_ref(config_a),
                "date": "2026-12-19",
                "editionTrail": [{"date": "2026-12-19", "summary": "Legacy retirement."}],
                "operations": [
                    {
                        "type": "entry.update",
                        "entryId": medium_id,
                        "changes": {
                            "confidence": "low",
                            "updated": {"date": "2026-12-19", "note": "correction"},
                        },
                    }
                ],
                "decisions": [{"operation": "entry.update", "reason": "correct legacy"}],
                "authorityRef": [],
                "approvalRef": [],
            }

            def hook(stage, _record):
                if stage == "after_swap":
                    raise RuntimeError("simulated crash")

            with self.assertRaises(RuntimeError):
                apply_mod.CacheApplyEngine(config_a, fault_hook=hook).apply(correction)
            swapped = cache.read_bytes()
            # Pending transaction exists in config A's authoritative journal.
            self.assertIn(journal.JournalStore(config_a).load_current()["state"], ("applying", "applied"))
            # Alternative config B is rejected before inspecting its own empty journal.
            with self.assertRaises(EngineError) as ctx:
                apply_mod.CacheApplyEngine(config_b).recover()
            self.assertEqual(ctx.exception.code, "E_CACHE_CONFIG_CONFLICT")
            self.assertEqual(cache.read_bytes(), swapped)
            # A recovers to completion and persists the retirement.
            recovered = apply_mod.CacheApplyEngine(config_a).recover()
            self.assertEqual(recovered["state"], "completed")
            active_a = journal.load_active_legacy_state(
                config_a,
                frozen_registry=validation.load_legacy_registry(),
                missing_ok=False,
            )
            self.assertTrue(any(k.startswith("legacy_confidence:") for k in active_a["retired"]))
            # B still cannot perform an apply against the cache using its alternative state.
            b_payload = {
                "contract": "change-set",
                "draftVersion": 1,
                "sourceContracts": ["C"],
                "viewRef": _view_ref(config_b),
                "date": "2026-12-19",
                "editionTrail": [{"date": "2026-12-19", "summary": "Attempt from alternative config."}],
                "operations": [
                    {
                        "type": "entry.update",
                        "entryId": medium_id,
                        "changes": {
                            "tags": ["alternative-config-attempt"],
                            "updated": {"date": "2026-12-19", "note": "attempt"},
                        },
                    }
                ],
                "decisions": [{"operation": "entry.update", "reason": "attempt"}],
                "authorityRef": [],
                "approvalRef": [],
            }
            with self.assertRaises(EngineError) as ctx:
                apply_mod.CacheApplyEngine(config_b).apply(b_payload)
            self.assertEqual(ctx.exception.code, "E_CACHE_CONFIG_CONFLICT")
            # The rejected legacy medium correction is also rejected before any write.
            b_revert = copy.deepcopy(b_payload)
            b_revert["operations"][0]["changes"] = {
                "confidence": "medium",
                "updated": {"date": "2026-12-19", "note": "attempt revert"},
            }
            with self.assertRaises(EngineError) as ctx:
                apply_mod.CacheApplyEngine(config_b).apply(b_revert)
            self.assertEqual(ctx.exception.code, "E_PAYLOAD_INVALID")
            self.assertEqual(cache.read_bytes(), swapped)
            self.assertFalse(journal.active_state_path(config_b).exists())

    def test_independent_caches_keep_separate_locks_journals_and_retirements(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache1 = root / "cache1.json"
            cache2 = root / "cache2.json"
            shutil.copyfile(BASELINE_CACHE, cache1)
            shutil.copyfile(BASELINE_CACHE, cache2)
            config1, _ = make_config(root / "cfg1", cache=cache1)
            config2, _ = make_config(root / "cfg2", cache=cache2)
            engine1 = apply_mod.CacheApplyEngine(config1)
            engine2 = apply_mod.CacheApplyEngine(config2)
            self.assertNotEqual(engine1.lock_path, engine2.lock_path)
            self.assertNotEqual(engine1.binding_path, engine2.binding_path)
            receipt1 = engine1.apply(_ordinary_insert(config1, "Independent cache 1 entry"))
            receipt2 = engine2.apply(_ordinary_insert(config2, "Independent cache 2 entry"))
            self.assertEqual(receipt1["state"], "completed")
            self.assertEqual(receipt2["state"], "completed")
            data1 = load_json(cache1)
            data2 = load_json(cache2)
            titles1 = [e["title"] for c in data1["categories"] for e in c["entries"]]
            titles2 = [e["title"] for c in data2["categories"] for e in c["entries"]]
            self.assertIn("Independent cache 1 entry", titles1)
            self.assertNotIn("Independent cache 2 entry", titles1)
            self.assertIn("Independent cache 2 entry", titles2)
            self.assertNotIn("Independent cache 1 entry", titles2)
            # Escalating cache1 does not block cache2.
            def hook(stage, _record):
                if stage == "after_journal_applying":
                    raise RuntimeError("stop")

            payload2 = {
                "contract": "change-set",
                "draftVersion": 1,
                "sourceContracts": ["C"],
                "viewRef": _view_ref(config1),
                "date": "2026-12-19",
                "editionTrail": [{"date": "2026-12-19", "summary": "Escalate cache1."}],
                "operations": [
                    {
                        "type": "entry.update",
                        "entryId": "8cf8364f-9f46-5c46-ab7c-9f8a50da91bf",
                        "changes": {
                            "tags": ["escalate"],
                            "updated": {"date": "2026-12-19", "note": "escalate"},
                        },
                    }
                ],
                "decisions": [{"operation": "entry.update", "reason": "escalate"}],
                "authorityRef": [],
                "approvalRef": [],
            }
            with self.assertRaises(RuntimeError):
                apply_mod.CacheApplyEngine(config1, fault_hook=hook).apply(payload2)
            cache1.write_bytes(BASELINE_CACHE.read_bytes() + b"\n")
            with self.assertRaises(EngineError):
                apply_mod.CacheApplyEngine(config1).recover()
            receipt2b = engine2.apply(
                {
                    "contract": "change-set",
                    "draftVersion": 1,
                    "sourceContracts": ["C"],
                    "viewRef": _view_ref(config2),
                    "date": "2026-12-19",
                    "editionTrail": [{"date": "2026-12-19", "summary": "Independent second."}],
                    "operations": [
                        {
                            "type": "entry.insert",
                            "category": "Scenery Objects",
                            "insertAfterId": None,
                            "entry": _entry("Independent cache 2 entry B"),
                        }
                    ],
                    "decisions": [{"operation": "entry.insert", "reason": "independent"}],
                    "authorityRef": [],
                    "approvalRef": [],
                }
            )
            self.assertEqual(receipt2b["state"], "completed")

    def test_unresolved_symlink_aliases_canonicalized_and_status_is_read_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            real_cache = root / "real" / "cache.json"
            real_cache.parent.mkdir()
            shutil.copyfile(BASELINE_CACHE, real_cache)
            link_cache = root / "link_cache.json"
            os.symlink(real_cache, link_cache)
            real_state = root / "real_state"
            real_journal = root / "real_journal"
            real_backup = root / "real_backup"
            for directory in (real_state, real_journal, real_backup):
                directory.mkdir()
            link_state = root / "link_state"
            link_journal = root / "link_journal"
            link_backup = root / "link_backup"
            os.symlink(real_state, link_state)
            os.symlink(real_journal, link_journal)
            os.symlink(real_backup, link_backup)
            cfg_real = SimpleNamespace(
                paths=SimpleNamespace(
                    cache=real_cache,
                    state=real_state,
                    journal=real_journal,
                    backup=real_backup,
                )
            )
            cfg_link = SimpleNamespace(
                paths=SimpleNamespace(
                    cache=link_cache,
                    state=link_state,
                    journal=link_journal,
                    backup=link_backup,
                )
            )
            # Direct unresolved-alias checks (bypassing load_config.resolve()).
            self.assertEqual(
                journal.cache_sidecar_dir(link_cache),
                journal.cache_sidecar_dir(real_cache),
            )
            self.assertEqual(
                journal.cache_lock_path_for(link_cache),
                journal.cache_lock_path_for(real_cache),
            )
            self.assertEqual(
                journal.canonical_identity_key(link_cache),
                journal.canonical_identity_key(real_cache),
            )
            relative_alias = os.path.relpath(real_cache, Path.cwd())
            self.assertEqual(
                journal.cache_sidecar_dir(relative_alias),
                journal.cache_sidecar_dir(real_cache),
            )
            with journal.CacheFileLock(journal.cache_lock_path_for(link_cache), timeout_seconds=2):
                binding = journal.ensure_cache_binding(
                    cfg_link, link_cache, created_at="2026-12-19T00:00:00Z"
                )
            self.assertEqual(
                journal.canonical_identity_key(binding["cachePath"]),
                journal.canonical_identity_key(real_cache),
            )
            with journal.CacheFileLock(journal.cache_lock_path_for(real_cache), timeout_seconds=2):
                # Equivalent alias config is accepted without rewriting.
                same = journal.ensure_cache_binding(cfg_real, real_cache, created_at="")
                self.assertEqual(same["paths"], binding["paths"])
                conflicting = SimpleNamespace(
                    paths=SimpleNamespace(
                        cache=real_cache,
                        state=root / "other_state",
                        journal=real_journal,
                        backup=real_backup,
                    )
                )
                with self.assertRaises(EngineError) as ctx:
                    journal.ensure_cache_binding(conflicting, real_cache, created_at="")
                self.assertEqual(ctx.exception.code, "E_CACHE_CONFIG_CONFLICT")

            # Read-only status/inspection never creates the sidecar or binding.
            fresh_root = root / "fresh"
            fresh_root.mkdir()
            fresh_cache = fresh_root / "cache.json"
            shutil.copyfile(BASELINE_CACHE, fresh_cache)
            config, _ = make_config(fresh_root / "cfg", cache=fresh_cache)
            engine = apply_mod.CacheApplyEngine(config)
            status = engine.status()
            self.assertFalse(status["identity"]["bindingExists"])
            self.assertFalse(engine.lock_path.parent.exists())
            self.assertFalse(engine.binding_path.exists())
            # If a previously existing binding is removed, status reports it
            # read-only and still does not recreate it.
            engine.apply(_ordinary_insert(config, "Status read-only entry"))
            self.assertTrue(engine.binding_path.exists())
            engine.binding_path.unlink()
            status2 = engine.status()
            self.assertFalse(status2["identity"]["bindingExists"])
            self.assertFalse(engine.binding_path.exists())

    def test_two_distinct_caches_cannot_share_same_transaction_layout_dirs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache1 = root / "cache1.json"
            cache2 = root / "cache2.json"
            shutil.copyfile(BASELINE_CACHE, cache1)
            shutil.copyfile(BASELINE_CACHE, cache2)
            shared_state = root / "shared_state"
            shared_journal = root / "shared_journal"
            shared_backup = root / "shared_backup"
            cfg1_path = root / "cfg1.json"
            cfg2_path = root / "cfg2.json"
            for cfg_path, cache in ((cfg1_path, cache1), (cfg2_path, cache2)):
                write_json(
                    cfg_path,
                    {
                        "paths": {
                            "cache": str(cache),
                            "state": str(shared_state),
                            "journal": str(shared_journal),
                            "backup": str(shared_backup),
                            "staging": str(root / "staging"),
                            "artifact": str(root / "artifact"),
                            "log": str(root / "log"),
                        },
                        "features": {
                            "cache_apply_ordinary": True,
                            "cache_apply_structural": True,
                        },
                    },
                )
            config1 = load_config(cfg1_path, env={})
            config2 = load_config(cfg2_path, env={})
            receipt1 = apply_mod.CacheApplyEngine(config1).apply(
                _ordinary_insert(config1, "Shared layout cache1 entry")
            )
            self.assertEqual(receipt1["state"], "completed")
            bytes2 = cache2.read_bytes()
            with self.assertRaises(EngineError) as ctx:
                apply_mod.CacheApplyEngine(config2).apply(
                    _ordinary_insert(config2, "Shared layout cache2 entry")
                )
            self.assertEqual(ctx.exception.code, "E_CACHE_CONFIG_CONFLICT")
            self.assertEqual(cache2.read_bytes(), bytes2)
            with self.assertRaises(EngineError) as ctx:
                apply_mod.CacheApplyEngine(config2).recover()
            self.assertEqual(ctx.exception.code, "E_CACHE_CONFIG_CONFLICT")
            # Both caches can still opt into distinct independent layouts.
            cfg2b_path = root / "cfg2b.json"
            write_json(
                cfg2b_path,
                {
                    "paths": {
                        "cache": str(cache2),
                        "state": str(root / "state2"),
                        "journal": str(root / "journal2"),
                        "backup": str(root / "backup2"),
                        "staging": str(root / "staging2"),
                        "artifact": str(root / "artifact2"),
                        "log": str(root / "log2"),
                    },
                    "features": {"cache_apply_ordinary": True, "cache_apply_structural": True},
                },
            )
            config2b = load_config(cfg2b_path, env={})
            receipt2 = apply_mod.CacheApplyEngine(config2b).apply(
                _ordinary_insert(config2b, "Independent cache2 entry")
            )
            self.assertEqual(receipt2["state"], "completed")

    def test_same_cache_conflicting_configs_interprocess_race_has_one_winner(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache = root / "shared.json"
            shutil.copyfile(BASELINE_CACHE, cache)
            config_a, path_a = make_config(root / "a", cache=cache)
            config_b, path_b = make_config(root / "b", cache=cache)
            payload = _ordinary_insert(config_a, "Race winner entry")
            draft = root / "draft.json"
            draft.write_text(json.dumps(payload), encoding="utf-8")
            env = os.environ.copy()
            env.pop("MSFS_ENGINE_CONFIG", None)
            env["PYTHONPATH"] = str(REPO_ROOT)
            env["PYTHONDONTWRITEBYTECODE"] = "1"

            def spawn(cfg_path: Path):
                return subprocess.Popen(
                    [
                        sys.executable,
                        "-B",
                        "-m",
                        "msfs_engine",
                        "apply",
                        "--config",
                        str(cfg_path),
                        "--file",
                        str(draft),
                    ],
                    cwd=str(REPO_ROOT),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                    env=env,
                )

            p_a = spawn(path_a)
            p_b = spawn(path_b)
            outs = [p.communicate(timeout=60) for p in (p_a, p_b)]
            results = [
                (p_a.returncode, outs[0][0], outs[0][1]),
                (p_b.returncode, outs[1][0], outs[1][1]),
            ]
            successes = [r for r in results if r[0] == 0]
            conflicts = [
                r
                for r in results
                if r[0] != 0 and json.loads(r[2])["error"]["code"] == "E_CACHE_CONFIG_CONFLICT"
            ]
            self.assertEqual(len(successes), 1, msg=str(results))
            self.assertEqual(len(conflicts), 1, msg=str(results))
            titles = [e["title"] for c in load_json(cache)["categories"] for e in c["entries"]]
            self.assertEqual(titles.count("Race winner entry"), 1)
            self.assertEqual(len(titles), 66)


class M401ContractATests(unittest.TestCase):
    def _env(self, tmp: str):
        root = Path(tmp)
        cache = root / "cache.json"
        shutil.copyfile(BASELINE_CACHE, cache)
        config, config_path = make_config(root, cache=cache)
        return config, config_path, cache

    def test_authority_registration_cli_immutability_and_contract_a_apply(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config, config_path, cache = self._env(tmp)
            exact = " Maintainer wording — exact: keep quotes, unicode ù, and spacing. "
            request = _update_request("auth-maintainer-001", exact, flagged=["research conflict"])
            req_path = Path(tmp) / "update-request.json"
            req_path.write_text(json.dumps(request, ensure_ascii=False), encoding="utf-8")
            first = run_cli(
                "authority", "register", "--config", str(config_path), "--file", str(req_path)
            )
            self.assertEqual(first.returncode, 0, msg=first.stderr)
            registered = json.loads(first.stdout)["result"]
            self.assertEqual(registered["authorityRef"], "auth-maintainer-001")
            self.assertEqual(registered["exactClaim"], exact)
            self.assertEqual(registered["requestedContract"], "A")
            # Idempotent replay.
            second = run_cli(
                "authority", "register", "--config", str(config_path), "--file", str(req_path)
            )
            self.assertEqual(second.returncode, 0, msg=second.stderr)
            self.assertEqual(json.loads(second.stdout)["result"], registered)
            # Same authorityRef with different content conflicts.
            conflicting = _update_request("auth-maintainer-001", exact + " altered")
            bad_path = Path(tmp) / "conflict.json"
            bad_path.write_text(json.dumps(conflicting, ensure_ascii=False), encoding="utf-8")
            bad = run_cli(
                "authority", "register", "--config", str(config_path), "--file", str(bad_path)
            )
            self.assertEqual(bad.returncode, 1)
            self.assertEqual(json.loads(bad.stderr)["error"]["code"], "E_AUTHORITY_CONFLICT")
            got = run_cli(
                "authority", "get", "--config", str(config_path), "--ref", "auth-maintainer-001"
            )
            self.assertEqual(got.returncode, 0, msg=got.stderr)
            self.assertEqual(json.loads(got.stdout)["result"]["exactClaim"], exact)

            # A+C mixed change-set: A claim is materialized verbatim; C status untouched.
            payload = _contract_a_change_set(
                config,
                ref="auth-maintainer-001",
                exact_claim=exact,
                claim_form="placeholder",
                extra_c_entry=True,
            )
            receipt = apply_mod.CacheApplyEngine(config).apply(payload)
            self.assertEqual(receipt["state"], "completed")
            self.assertIn("authority-a", receipt.get("flags", []))
            data = load_json(cache)
            entries = {e["title"]: e for c in data["categories"] for e in c["entries"]}
            a_entry = entries["M4.01 authoritative entry"]
            self.assertEqual(a_entry["claim"], exact)
            self.assertEqual(a_entry["status"], "`user-typed (authoritative)`")
            self.assertEqual(a_entry["statusValues"], ["user-typed (authoritative)"])
            c_entry = entries["M4.01 research C entry"]
            self.assertEqual(c_entry["claim"], "Research-sourced C claim.")
            self.assertEqual(c_entry["status"], "`fact (cited)`")
            self.assertEqual(c_entry["statusValues"], ["fact (cited)"])
            # Flagged conflict stays in authority record/trail, never rewrites claim.
            self.assertEqual(
                authority.AuthorityStore(config).get("auth-maintainer-001")["flaggedConflicts"],
                ["research conflict"],
            )
            report = validation.validate_cache_file(cache)
            self.assertTrue(report["ok"], msg=report["errors"])

            # Exact-string (non-placeholder) form is also preserved verbatim.
            payload_exact = _contract_a_change_set(
                config,
                ref="auth-maintainer-001",
                exact_claim=exact,
                claim_form="exact",
                entry_title="M4.01 authoritative exact-string entry",
            )
            receipt_exact = apply_mod.CacheApplyEngine(config).apply(payload_exact)
            self.assertEqual(receipt_exact["state"], "completed")
            entries = {
                e["title"]: e
                for c in load_json(cache)["categories"]
                for e in c["entries"]
            }
            self.assertEqual(entries["M4.01 authoritative exact-string entry"]["claim"], exact)

    def test_contract_a_fail_closed_matrix(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config, config_path, cache = self._env(tmp)
            before = cache.read_bytes()
            engine = apply_mod.CacheApplyEngine(config)
            exact = "Exact maintainer claim."
            store = authority.AuthorityStore(config)
            store.register(_update_request("auth-verified", exact))

            # Unregistered authority reference is rejected even if declared.
            unregistered = _contract_a_change_set(
                config,
                ref="auth-missing",
                exact_claim="Anything.",
                claim_form="placeholder",
            )
            with self.assertRaises(EngineError) as ctx:
                engine.apply(unregistered)
            self.assertEqual(ctx.exception.code, "E_AUTHORITY_NOT_REGISTERED")
            self.assertEqual(cache.read_bytes(), before)

            # Modified/truncated claim fails verbatim preservation.
            mismatch = _contract_a_change_set(
                config,
                ref="auth-verified",
                exact_claim=exact[:-1],
                claim_form="exact",
            )
            with self.assertRaises(EngineError) as ctx:
                engine.apply(mismatch)
            self.assertEqual(ctx.exception.code, "E_AUTHORITY_CLAIM_MISMATCH")
            self.assertEqual(cache.read_bytes(), before)

            # Wrong status for a verified authority ref is rejected.
            wrong_status = _contract_a_change_set(
                config,
                ref="auth-verified",
                exact_claim=exact,
                claim_form="placeholder",
                status="`fact (cited)`",
            )
            with self.assertRaises(EngineError) as ctx:
                engine.apply(wrong_status)
            self.assertEqual(ctx.exception.code, "E_AUTHORITY_STATUS")
            self.assertEqual(cache.read_bytes(), before)

            # Authoritative status without any verified authority ref is rejected.
            forged_status = {
                "contract": "change-set",
                "draftVersion": 1,
                "sourceContracts": ["C"],
                "viewRef": _view_ref(config),
                "date": "2026-12-19",
                "editionTrail": [{"date": "2026-12-19", "summary": "Forged authoritative."}],
                "operations": [
                    {
                        "type": "entry.insert",
                        "category": "Scenery Objects",
                        "insertAfterId": None,
                        "entry": _entry(
                            "Forged authoritative entry",
                            status="`user-typed (authoritative)`",
                        ),
                    }
                ],
                "decisions": [{"operation": "entry.insert", "reason": "forged"}],
                "authorityRef": [],
                "approvalRef": [],
            }
            with self.assertRaises(EngineError) as ctx:
                engine.apply(forged_status)
            self.assertEqual(ctx.exception.code, "E_AUTHORITY_REQUIRED")
            self.assertEqual(cache.read_bytes(), before)

            # authorityRef without sourceContracts A is rejected.
            no_a_contract = _contract_a_change_set(
                config,
                ref="auth-verified",
                exact_claim=exact,
                claim_form="placeholder",
                source_contracts=["C"],
            )
            with self.assertRaises(EngineError) as ctx:
                engine.apply(no_a_contract)
            self.assertEqual(ctx.exception.code, "E_AUTHORITY_CONTRACT")
            self.assertEqual(cache.read_bytes(), before)

            # Authoritative status cannot be injected through entry.update.
            update_forged = {
                "contract": "change-set",
                "draftVersion": 1,
                "sourceContracts": ["C"],
                "viewRef": _view_ref(config),
                "date": "2026-12-19",
                "editionTrail": [{"date": "2026-12-19", "summary": "Forged update."}],
                "operations": [
                    {
                        "type": "entry.update",
                        "entryId": "8cf8364f-9f46-5c46-ab7c-9f8a50da91bf",
                        "changes": {
                            "status": "`user-typed (authoritative)`",
                            "statusValues": ["user-typed (authoritative)"],
                            "updated": {"date": "2026-12-19", "note": "forged update"},
                        },
                    }
                ],
                "decisions": [{"operation": "entry.update", "reason": "forged"}],
                "authorityRef": [],
                "approvalRef": [],
            }
            with self.assertRaises(EngineError) as ctx:
                engine.apply(update_forged)
            self.assertEqual(ctx.exception.code, "E_AUTHORITY_REQUIRED")
            self.assertEqual(cache.read_bytes(), before)

            # Corrupt authority registry state fails closed.
            auth_files = list((Path(config.paths.state) / "authorities").glob("*.json"))
            self.assertEqual(len(auth_files), 1)
            saved = auth_files[0].read_bytes()
            auth_files[0].write_bytes(b"{broken")
            valid_after = _contract_a_change_set(
                config,
                ref="auth-verified",
                exact_claim=exact,
                claim_form="placeholder",
                entry_title="M4.01 should not apply",
            )
            with self.assertRaises(EngineError) as ctx:
                engine.apply(valid_after)
            self.assertEqual(ctx.exception.code, "E_AUTHORITY_STATE_CORRUPT")
            self.assertEqual(cache.read_bytes(), before)
            auth_files[0].write_bytes(saved)

            # Registered authority works after restoring state.
            receipt = engine.apply(valid_after)
            self.assertEqual(receipt["state"], "completed")

    def test_contract_a_authority_shared_across_compatible_alias_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            real = root / "real"
            real.mkdir()
            cache = real / "cache.json"
            shutil.copyfile(BASELINE_CACHE, cache)
            state_dir = root / "state_real"
            journal_dir = root / "journal_real"
            backup_dir = root / "backup_real"
            for d in (state_dir, journal_dir, backup_dir):
                d.mkdir()
            cache_link = root / "cache_link.json"
            os.symlink(cache, cache_link)
            state_link = root / "state_link"
            os.symlink(state_dir, state_link)
            journal_link = root / "journal_link"
            os.symlink(journal_dir, journal_link)
            backup_link = root / "backup_link"
            os.symlink(backup_dir, backup_link)
            cfg_a_path = root / "a.json"
            cfg_b_path = root / "b.json"
            common_b = {
                "paths": {
                    "cache": str(cache_link),
                    "state": str(state_link),
                    "journal": str(journal_link),
                    "backup": str(backup_link),
                    "staging": str(root / "staging_b"),
                    "artifact": str(root / "artifact_b"),
                    "log": str(root / "log_b"),
                },
                "features": {"cache_apply_ordinary": True, "cache_apply_structural": True},
            }
            write_json(
                cfg_a_path,
                {
                    "paths": {
                        "cache": str(cache),
                        "state": str(state_dir),
                        "journal": str(journal_dir),
                        "backup": str(backup_dir),
                        "staging": str(root / "staging_a"),
                        "artifact": str(root / "artifact_a"),
                        "log": str(root / "log_a"),
                    },
                    "features": {"cache_apply_ordinary": True, "cache_apply_structural": True},
                },
            )
            write_json(cfg_b_path, common_b)
            config_a = load_config(cfg_a_path, env={})
            config_b = load_config(cfg_b_path, env={})
            authority.AuthorityStore(config_a).register(_update_request("auth-alias", "Alias exact claim."))
            payload_b = _contract_a_change_set(
                config_b,
                ref="auth-alias",
                exact_claim="Alias exact claim.",
                claim_form="placeholder",
                entry_title="Alias config authoritative entry",
            )
            receipt = apply_mod.CacheApplyEngine(config_b).apply(payload_b)
            self.assertEqual(receipt["state"], "completed")
            self.assertIn("authority-a", receipt.get("flags", []))
            entries = {
                e["title"]: e
                for c in load_json(cache)["categories"]
                for e in c["entries"]
            }
            self.assertEqual(entries["Alias config authoritative entry"]["claim"], "Alias exact claim.")


if __name__ == "__main__":
    unittest.main()
