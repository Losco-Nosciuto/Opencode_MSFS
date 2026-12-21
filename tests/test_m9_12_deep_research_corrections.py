from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import unittest
from pathlib import Path

from msfs_engine import installer, tooling
from msfs_engine.errors import EngineError

from _support import (
    BASELINE_CACHE,
    OPERATIONAL_CACHE,
    REPO_ROOT,
    make_config,
    run_cli,
    sha256_file,
)
from test_m6_agents import parse_frontmatter
from test_m8_installer import _fake_cli, _make_sdk, _opts, _source_tree

TRIAGE_SHA256 = "eaac2d064b4ba643e6cf98ba84bfdfe1f5b02b99da9ec6c4bd44b332fded92b5"
AGENTS_DIR = REPO_ROOT / "custom agent"
AGENT_FILES = {
    "orchestrator": "OpenCode MSFS.md",
    "updater": "msfs-cache-updater.md",
    "writer": "MSFS-Cache-Writer-Subagent.md",
    "research": "MSFS-Research-SubAgent.md",
    "scout": "MSFS-Source-Scout.md",
    "planner": "plan-msfs.md",
}
HOME_FOR_TEST = "/home/tester"
RUNTIME_BASE_RULES = [
    {"action": "*", "resource": "*", "effect": "allow"},
    {"action": "read", "resource": "*.env", "effect": "ask"},
    {"action": "read", "resource": "*.env.*", "effect": "ask"},
    {"action": "read", "resource": "*.env.example", "effect": "allow"},
]
RUNTIME_TILDE_ACTIONS = {"external_directory", "read", "edit"}
_RUNTIME_REGEX_META = set(r".+^${}()|[]\\")


def _runtime_expand_resource(action: str, resource: str, home: str = HOME_FOR_TEST) -> str:
    if action not in RUNTIME_TILDE_ACTIONS:
        return resource
    if resource == "~" or resource == "$HOME":
        return home
    if resource.startswith("~/"):
        return f"{home}/{resource[2:]}"
    if resource.startswith("$HOME/") or resource.startswith("$HOME\\"):
        return f"{home}/{resource[6:]}"
    return resource


def _runtime_wildcard_match(pattern: str, value: str, *, case_insensitive: bool = False) -> bool:
    # Mirrors OpenCode V2 Permission rule matching (170b/2.6.5 embedded source):
    # backslashes normalize to '/'; '*' -> '.*' and '?' -> '.', other regex
    # metacharacters are escaped, a trailing " .*" becomes "( .*)?", and the
    # match is anchored with dot-all (`s`, plus case-insensitive `i` when set).
    value = value.replace("\\", "/")
    converted = pattern.replace("\\", "/")
    out = []
    for ch in converted:
        if ch == "*":
            out.append(".*")
        elif ch == "?":
            out.append(".")
        elif ch in _RUNTIME_REGEX_META:
            out.append("\\" + ch)
        else:
            out.append(ch)
    regex = "".join(out)
    if regex.endswith(" .*"):
        regex = regex[:-3] + "( .*)?"
    regex = "^" + regex + "$"
    flags = re.DOTALL | (re.IGNORECASE if case_insensitive else 0)
    return re.match(regex, value, flags) is not None


def _runtime_case_insensitive(action: str, resource: str) -> bool:
    if action not in {"external_directory", "read", "edit"}:
        return False
    return re.match(r"^(?:[A-Za-z]:[\\/]|//|\\\\)", resource) is not None


def _runtime_effect(
    permissions: list[dict[str, str]],
    action: str,
    resource: str,
    *,
    home: str = HOME_FOR_TEST,
) -> str:
    rules = list(RUNTIME_BASE_RULES) + list(permissions)
    effect = "ask"
    for rule in rules:
        if not _runtime_wildcard_match(str(rule["action"]), action):
            continue
        expected = _runtime_expand_resource(action, str(rule["resource"]), home)
        if _runtime_wildcard_match(
            expected,
            resource,
            case_insensitive=_runtime_case_insensitive(action, resource),
        ):
            effect = str(rule["effect"])
    return effect


def _runtime_resolved_resources(
    path: str | Path,
    workspace: str | Path,
    *,
    kind: str = "file",
) -> tuple[str, str | None]:
    """Model FileAccess.resolve: workspace-relative resources inside the
    workspace, absolute resources + external_directory gating outside it."""
    ws = os.path.normpath(str(workspace))
    raw = str(path)
    absolute = os.path.normpath(raw if os.path.isabs(raw) else os.path.join(ws, raw))
    if absolute == ws:
        return ".", None
    prefix = ws.rstrip("/") + "/"
    if absolute.startswith(prefix):
        return absolute[len(prefix) :].replace(os.sep, "/"), None
    normalized = absolute.replace(os.sep, "/")
    if kind == "directory":
        external = normalized.rstrip("/") + "/*" if normalized != "/" else "/*"
    else:
        parent = os.path.dirname(absolute).replace(os.sep, "/")
        external = (parent.rstrip("/") + "/*") if parent and parent != "/" else "/*"
    return normalized, external


def _runtime_authorize(
    permissions: list[dict[str, str]],
    action: str,
    target: str | Path,
    *,
    workspace: str | Path,
    pattern: str | None = None,
    kind: str | None = None,
    home: str = HOME_FOR_TEST,
) -> str:
    effective_kind = kind or ("directory" if action in ("glob", "grep") else "file")
    resource, external = _runtime_resolved_resources(
        target, workspace, kind=effective_kind
    )
    if external is not None:
        external_effect = _runtime_effect(
            permissions, "external_directory", external, home=home
        )
        if external_effect != "allow":
            return external_effect
    action_resource = pattern if action in ("glob", "grep") and pattern is not None else resource
    return _runtime_effect(permissions, action, action_resource, home=home)


def _first_index(permissions, predicate) -> int | None:
    for index, rule in enumerate(permissions):
        if predicate(rule):
            return index
    return None


def _deny_index(permissions, action: str) -> int | None:
    return _first_index(
        permissions,
        lambda rule: rule["action"] == action
        and rule["resource"] == "*"
        and rule["effect"] == "deny",
    )


class M912DeepResearchCorrectionTests(unittest.TestCase):
    def setUp(self) -> None:
        self._operational_before = sha256_file(OPERATIONAL_CACHE)
        self._fixture_before = sha256_file(BASELINE_CACHE)
        self._triage_before = hashlib.sha256(
            (AGENTS_DIR / "triage-dump.md").read_bytes()
        ).hexdigest()

    def tearDown(self) -> None:
        self.assertEqual(sha256_file(OPERATIONAL_CACHE), self._operational_before)
        self.assertEqual(sha256_file(BASELINE_CACHE), self._fixture_before)
        self.assertEqual(
            hashlib.sha256((AGENTS_DIR / "triage-dump.md").read_bytes()).hexdigest(),
            self._triage_before,
        )
        self.assertEqual(
            hashlib.sha256((AGENTS_DIR / "triage-dump.md").read_bytes()).hexdigest(),
            TRIAGE_SHA256,
        )

    def _fixture(self, tmp: str):
        root = Path(tmp)
        sdk = root / "SDK Späce ü"
        (sdk / "Documentation" / "public").mkdir(parents=True, exist_ok=True)
        (sdk / "Samples").mkdir(parents=True, exist_ok=True)
        docs = root / "Docs O'Brien ü"
        (docs / "public").mkdir(parents=True, exist_ok=True)
        samples = root / "Samples separate ü"
        samples.mkdir(parents=True, exist_ok=True)
        repo = root / "Repo Späce ü"
        repo.mkdir(parents=True, exist_ok=True)
        config, config_path = make_config(
            root,
            cache=BASELINE_CACHE,
            sdk={
                "root": str(sdk),
                "documentation_root": str(docs),
                "samples_root": str(samples),
            },
        )
        return root, sdk, docs, samples, repo, config, config_path

    def _render(
        self,
        role: str,
        *,
        root: Path,
        sdk: Path,
        docs: Path,
        samples: Path,
        repo: Path,
        config,
        platform_name: str = "posix",
    ) -> str:
        source = (AGENTS_DIR / AGENT_FILES[role]).read_text(encoding="utf-8")
        return installer._render_agent_text(
            source,
            role=role,
            source_root=repo,
            config=config,
            platform_name=platform_name,
        )

    def _rendered_perms(self, *args, **kwargs):
        text = self._render(*args, **kwargs)
        self.assertNotIn("{{SDK}}", text)
        self.assertNotIn("{{REPO}}", text)
        self.assertNotIn("{{STAGING}}", text)
        fields, _body = parse_frontmatter_text(text)
        return fields["permissions"], text

    def test_default_deny_order_in_editable_agent_frontmatter(self) -> None:
        parsed = {
            role: parse_frontmatter(AGENTS_DIR / filename)
            for role, filename in AGENT_FILES.items()
        }
        for role, (fields, _body) in parsed.items():
            permissions = fields["permissions"]
            for action in ("read", "glob", "grep", "external_directory"):
                deny_at = _deny_index(permissions, action)
                self.assertIsNotNone(
                    deny_at,
                    f"{role}: missing default-deny for {action}",
                )
                allow_at = _first_index(
                    permissions,
                    lambda rule, action=action: rule["action"] == action
                    and rule["effect"] == "allow",
                )
                if allow_at is not None:
                    self.assertLess(
                        deny_at,
                        allow_at,
                        f"{role}: default-deny for {action} must precede allows",
                    )
        # Triage is intentionally unchanged and has no editable-role rewrite.
        self.assertEqual(
            hashlib.sha256((AGENTS_DIR / "triage-dump.md").read_bytes()).hexdigest(),
            TRIAGE_SHA256,
        )

    def test_runtime_permission_precedence_across_roles(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root, sdk, docs, samples, repo, config, _ = self._fixture(tmp)
            staging = config.paths.staging
            workspace = root / "workspace"
            workspace.mkdir()
            common = dict(root=root, sdk=sdk, docs=docs, samples=samples, repo=repo, config=config)
            perms = {
                role: self._rendered_perms(role, **common)[0]
                for role in ("orchestrator", "updater", "writer", "research", "scout", "planner")
            }
            for role, rules in perms.items():
                self.assertFalse(
                    any(rule["resource"] == "*..*" for rule in rules),
                    f"{role}: broad *..* deny must be replaced by path-segment patterns",
                )

            workspace_file = "src/main.py"
            workspace_pattern = "**/*.py"
            traversal_literal = "../outside.txt"
            outside_file = "/etc/passwd"
            outside_abs = str(root / "other" / "secret.txt")
            windows_host = "C:/Windows/win.ini"
            sdk_file = f"{sdk}/Schematics/foo.h"
            docs_file = f"{docs}/public/index.md"
            samples_file = f"{samples}/README.txt"
            repo_file = f"{repo}/msfs_engine/cli.py"
            staging_file = f"{staging}/extracts/dump_extract_01.md"
            plan_file = f"{HOME_FOR_TEST}/.opencode/plan/plan.md"
            plan_root = f"{HOME_FOR_TEST}/.opencode/plan"
            plan_pattern = f"{HOME_FOR_TEST}/.opencode/plan/*"
            traversal_resources = ("..", "../leaf", "a/../b", "a/..")

            # Orchestrator: workspace relative access preserved; host paths denied.
            orch = perms["orchestrator"]
            self.assertEqual(_runtime_effect(orch, "read", workspace_file), "allow")
            self.assertEqual(_runtime_effect(orch, "read", "."), "allow")
            self.assertEqual(_runtime_effect(orch, "glob", workspace_pattern), "allow")
            self.assertEqual(_runtime_effect(orch, "grep", workspace_pattern), "allow")
            self.assertEqual(_runtime_effect(orch, "read", "foo..bar"), "allow")
            self.assertEqual(_runtime_effect(orch, "read", outside_file), "deny")
            self.assertEqual(_runtime_effect(orch, "read", outside_abs), "deny")
            self.assertEqual(_runtime_effect(orch, "read", windows_host), "deny")
            self.assertEqual(_runtime_effect(orch, "read", sdk_file), "deny")
            self.assertEqual(_runtime_effect(orch, "glob", "/etc/*"), "deny")
            self.assertEqual(_runtime_effect(orch, "grep", windows_host), "deny")
            self.assertEqual(_runtime_effect(orch, "external_directory", sdk_file), "deny")
            self.assertEqual(
                _runtime_effect(orch, "external_directory", f"{sdk}/*"), "deny"
            )
            for action in ("read", "glob", "grep"):
                for bad in traversal_resources:
                    self.assertEqual(
                        _runtime_effect(orch, action, bad),
                        "deny",
                        f"orchestrator {action} {bad}",
                    )

            # Updater: only configured repo/staging roots (external roots allowed).
            updater = perms["updater"]
            for action in ("read", "glob", "grep"):
                self.assertEqual(_runtime_effect(updater, action, repo_file), "allow")
                self.assertEqual(_runtime_effect(updater, action, staging_file), "allow")
                self.assertEqual(_runtime_effect(updater, action, str(repo)), "allow")
                self.assertEqual(_runtime_effect(updater, action, str(staging)), "allow")
                self.assertEqual(_runtime_effect(updater, action, workspace_file), "deny")
                self.assertEqual(_runtime_effect(updater, action, outside_file), "deny")
                self.assertEqual(_runtime_effect(updater, action, sdk_file), "deny")
                self.assertEqual(_runtime_effect(updater, action, f"{repo}/../secret"), "deny")
                self.assertEqual(_runtime_effect(updater, action, f"{repo}/.."), "deny")
                for bad in traversal_resources:
                    self.assertEqual(
                        _runtime_effect(updater, action, bad),
                        "deny",
                        f"updater {action} {bad}",
                    )
            self.assertEqual(_runtime_effect(updater, "read", f"{repo}/foo..bar"), "allow")
            self.assertEqual(_runtime_effect(updater, "external_directory", str(repo)), "allow")
            self.assertEqual(
                _runtime_effect(updater, "external_directory", f"{repo}/*"), "allow"
            )
            self.assertEqual(
                _runtime_effect(updater, "external_directory", str(staging)), "allow"
            )
            self.assertEqual(
                _runtime_effect(updater, "external_directory", f"{staging}/*"), "allow"
            )
            self.assertEqual(
                _runtime_effect(updater, "external_directory", f"{sdk}/*"), "deny"
            )

            # Writer has no filesystem-read need and everything is denied.
            writer = perms["writer"]
            for action in ("read", "glob", "grep"):
                for resource in (
                    workspace_file,
                    sdk_file,
                    repo_file,
                    staging_file,
                    outside_file,
                    windows_host,
                    traversal_literal,
                ):
                    self.assertEqual(
                        _runtime_effect(writer, action, resource),
                        "deny",
                        f"writer {action} {resource}",
                    )
            for resource in (
                workspace_file,
                sdk_file,
                docs_file,
                samples_file,
                repo_file,
                staging_file,
                outside_file,
            ):
                self.assertEqual(
                    _runtime_effect(writer, "external_directory", resource),
                    "deny",
                )

            # Research and Scout: configured-root read/external only; glob/grep
            # are fully denied (default deny final, no allow overrides).
            for role in ("research", "scout"):
                permissions = perms[role]
                self.assertFalse(
                    any(
                        rule["action"] in ("glob", "grep")
                        and rule["effect"] == "allow"
                        for rule in permissions
                    ),
                    f"{role}: glob/grep allows must be removed",
                )
                for resource in (sdk_file, docs_file, samples_file):
                    self.assertEqual(
                        _runtime_effect(permissions, "read", resource), "allow", role
                    )
                for root_path in (sdk, docs, samples):
                    for resource in (str(root_path), f"{root_path}/*"):
                        self.assertEqual(
                            _runtime_effect(permissions, "read", resource), "allow", role
                        )
                        self.assertEqual(
                            _runtime_effect(permissions, "external_directory", resource),
                            "allow",
                            role,
                        )
                    self.assertEqual(
                        _runtime_effect(
                            permissions, "external_directory", f"{root_path}/nested/*"
                        ),
                        "allow",
                        role,
                    )
                self.assertEqual(
                    _runtime_effect(permissions, "read", f"{sdk}/foo..bar"), "allow", role
                )
                self.assertEqual(
                    _runtime_effect(permissions, "read", f"{sdk}/../secret"), "deny", role
                )
                self.assertEqual(
                    _runtime_effect(permissions, "read", f"{sdk}/.."), "deny", role
                )
                for resource in (
                    workspace_file,
                    workspace_pattern,
                    outside_file,
                    outside_abs,
                    repo_file,
                    staging_file,
                    windows_host,
                    traversal_literal,
                    "**/*.h",
                    "SimConnect",
                ):
                    self.assertEqual(
                        _runtime_effect(permissions, "read", resource),
                        "deny",
                        f"{role} read {resource}",
                    )
                for action in ("glob", "grep"):
                    for resource in (
                        workspace_file,
                        workspace_pattern,
                        outside_file,
                        outside_abs,
                        repo_file,
                        staging_file,
                        windows_host,
                        traversal_literal,
                        sdk_file,
                        docs_file,
                        samples_file,
                        str(sdk),
                        f"{sdk}/*",
                        "**/*.h",
                        "SimConnect",
                    ):
                        self.assertEqual(
                            _runtime_effect(permissions, action, resource),
                            "deny",
                            f"{role} {action} {resource}",
                        )
                for resource in (f"{repo}/*", f"{staging}/*", "/etc/*", "C:/Windows/*"):
                    self.assertEqual(
                        _runtime_effect(permissions, "external_directory", resource),
                        "deny",
                        f"{role} external {resource}",
                    )

            # Planner: workspace project plus configured roots; plan writes preserved.
            planner = perms["planner"]
            for action in ("read", "glob", "grep"):
                self.assertEqual(_runtime_effect(planner, action, workspace_file), "allow")
                self.assertEqual(_runtime_effect(planner, action, workspace_pattern), "allow")
                self.assertEqual(_runtime_effect(planner, action, "."), "allow")
                self.assertEqual(_runtime_effect(planner, action, "foo..bar"), "allow")
                self.assertEqual(_runtime_effect(planner, action, sdk_file), "allow")
                self.assertEqual(_runtime_effect(planner, action, docs_file), "allow")
                self.assertEqual(_runtime_effect(planner, action, samples_file), "allow")
                for root_path in (sdk, docs, samples):
                    self.assertEqual(
                        _runtime_effect(planner, action, str(root_path)), "allow"
                    )
                self.assertEqual(_runtime_effect(planner, action, f"{sdk}/foo..bar"), "allow")
                self.assertEqual(_runtime_effect(planner, action, outside_file), "deny")
                self.assertEqual(_runtime_effect(planner, action, outside_abs), "deny")
                self.assertEqual(_runtime_effect(planner, action, windows_host), "deny")
                self.assertEqual(_runtime_effect(planner, action, traversal_literal), "deny")
                self.assertEqual(_runtime_effect(planner, action, f"{sdk}/../secret"), "deny")
                self.assertEqual(_runtime_effect(planner, action, f"{sdk}/.."), "deny")
                for bad in traversal_resources:
                    self.assertEqual(
                        _runtime_effect(planner, action, bad),
                        "deny",
                        f"planner {action} {bad}",
                    )
            for root_path in (sdk, docs, samples):
                for resource in (str(root_path), f"{root_path}/*"):
                    self.assertEqual(
                        _runtime_effect(planner, "external_directory", resource), "allow"
                    )
            self.assertEqual(_runtime_effect(planner, "external_directory", plan_root), "allow")
            self.assertEqual(_runtime_effect(planner, "external_directory", plan_pattern), "allow")
            self.assertEqual(_runtime_effect(planner, "edit", plan_file), "allow")
            self.assertEqual(
                _runtime_effect(planner, "edit", f"{HOME_FOR_TEST}/.opencode/plan/sub/plan.md"),
                "allow",
            )
            self.assertEqual(_runtime_effect(planner, "edit", workspace_file), "deny")
            self.assertEqual(_runtime_effect(planner, "edit", sdk_file), "deny")
            self.assertEqual(
                _runtime_effect(planner, "external_directory", f"{repo}/*"), "deny"
            )
            self.assertEqual(
                _runtime_effect(planner, "external_directory", "/etc/*"), "deny"
            )

    def test_resolution_aware_external_roots_and_workspace_contained_roots(self) -> None:
        # External configured roots (outside workspace) authorize only the roles
        # that own them; workspace-relative resources for workspace-contained
        # roots do not match those absolute root rules (documented runtime limit).
        with tempfile.TemporaryDirectory() as tmp:
            root, sdk, docs, samples, repo, config, _ = self._fixture(tmp)
            workspace = root / "workspace"
            workspace.mkdir()
            common = dict(root=root, sdk=sdk, docs=docs, samples=samples, repo=repo, config=config)
            perms = {
                role: self._rendered_perms(role, **common)[0]
                for role in ("orchestrator", "updater", "research", "scout", "planner")
            }
            sdk_file = sdk / "Schematics" / "foo.h"
            docs_file = docs / "public" / "index.md"
            samples_file = samples / "README.txt"
            repo_file = repo / "msfs_engine" / "cli.py"
            staging = config.paths.staging
            staging_file = staging / "extracts" / "dump_extract_01.md"
            ws_file = workspace / "src" / "main.py"

            for role in ("research", "scout"):
                permissions = perms[role]
                for target in (sdk_file, docs_file, samples_file, sdk, docs, samples):
                    self.assertEqual(
                        _runtime_authorize(
                            permissions,
                            "read",
                            target,
                            workspace=workspace,
                            kind="directory" if target in (sdk, docs, samples) else "file",
                        ),
                        "allow",
                        f"{role} external read {target}",
                    )
                self.assertEqual(
                    _runtime_authorize(
                        permissions, "read", ws_file, workspace=workspace
                    ),
                    "deny",
                    role,
                )
                self.assertEqual(
                    _runtime_authorize(
                        permissions,
                        "glob",
                        workspace,
                        workspace=workspace,
                        pattern="**/*.py",
                    ),
                    "deny",
                    role,
                )
                self.assertEqual(
                    _runtime_authorize(
                        permissions,
                        "grep",
                        workspace,
                        workspace=workspace,
                        pattern="foo",
                    ),
                    "deny",
                    role,
                )

            self.assertEqual(
                _runtime_authorize(perms["updater"], "read", repo_file, workspace=workspace),
                "allow",
            )
            self.assertEqual(
                _runtime_authorize(
                    perms["updater"], "read", staging_file, workspace=workspace
                ),
                "allow",
            )
            self.assertEqual(
                _runtime_authorize(
                    perms["updater"], "read", repo_file, workspace=workspace, kind="file"
                ),
                "allow",
            )
            self.assertEqual(
                _runtime_authorize(
                    perms["orchestrator"], "read", sdk_file, workspace=workspace
                ),
                "deny",
            )
            for role in ("orchestrator", "planner"):
                for action in ("read", "glob", "grep"):
                    self.assertEqual(
                        _runtime_authorize(
                            perms[role],
                            action,
                            ws_file,
                            workspace=workspace,
                            pattern="**/*.py" if action != "read" else None,
                        ),
                        "allow",
                        f"{role} workspace {action}",
                    )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workspace = root / "workspace"
            sdk = workspace / "SDK"
            (sdk / "Documentation" / "public").mkdir(parents=True, exist_ok=True)
            (sdk / "Samples").mkdir(parents=True, exist_ok=True)
            docs = workspace / "Docs"
            (docs / "public").mkdir(parents=True, exist_ok=True)
            samples = workspace / "Samples"
            samples.mkdir(parents=True, exist_ok=True)
            repo = workspace / "Repo"
            repo.mkdir(parents=True, exist_ok=True)
            cfg_root = workspace / "cfg"
            cfg_root.mkdir()
            config, _ = make_config(
                cfg_root,
                cache=BASELINE_CACHE,
                sdk={
                    "root": str(sdk),
                    "documentation_root": str(docs),
                    "samples_root": str(samples),
                },
            )
            common = dict(root=root, sdk=sdk, docs=docs, samples=samples, repo=repo, config=config)
            perms = {
                role: self._rendered_perms(role, **common)[0]
                for role in ("orchestrator", "updater", "research", "scout", "planner")
            }
            sdk_file = sdk / "Schematics" / "foo.h"
            docs_file = docs / "public" / "index.md"
            samples_file = samples / "README.txt"
            repo_file = repo / "msfs_engine" / "cli.py"
            staging = config.paths.staging
            staging_file = staging / "extracts" / "dump_extract_01.md"
            ws_file = workspace / "src" / "main.py"

            for role in ("research", "scout"):
                for target in (sdk_file, docs_file, samples_file):
                    self.assertEqual(
                        _runtime_authorize(
                            perms[role], "read", target, workspace=workspace, kind="file"
                        ),
                        "deny",
                        f"{role} workspace-contained read {target}",
                    )
                self.assertEqual(
                    _runtime_authorize(
                        perms[role],
                        "glob",
                        workspace,
                        workspace=workspace,
                        pattern="**/*.h",
                    ),
                    "deny",
                    role,
                )
            for target in (repo_file, staging_file):
                self.assertEqual(
                    _runtime_authorize(
                        perms["updater"], "read", target, workspace=workspace, kind="file"
                    ),
                    "deny",
                    f"updater workspace-contained read {target}",
                )
            for role in ("orchestrator", "planner"):
                for action in ("read", "glob", "grep"):
                    self.assertEqual(
                        _runtime_authorize(
                            perms[role],
                            action,
                            ws_file,
                            workspace=workspace,
                            pattern="**/*.py" if action != "read" else None,
                        ),
                        "allow",
                        f"{role} workspace access {action}",
                    )
            self.assertEqual(
                _runtime_authorize(
                    perms["planner"], "read", sdk_file, workspace=workspace, kind="file"
                ),
                "allow",
                "planner workspace-contained SDK read via workspace access",
            )

    def test_rendered_rules_use_platform_separators_and_yaml_escaping(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root, sdk, docs, samples, repo, config, _ = self._fixture(tmp)
            common = dict(root=root, sdk=sdk, docs=docs, samples=samples, repo=repo, config=config)
            windows_docs = str(docs).replace("/", "\\")
            windows_samples = str(samples).replace("/", "\\")
            windows_sdk = str(sdk).replace("/", "\\")
            for role in ("updater", "research", "scout", "planner"):
                rendered_permissions, text = self._rendered_perms(
                    role, platform_name="nt", **common
                )
                if role in ("research", "scout", "planner"):
                    for path in (windows_sdk, windows_docs, windows_samples):
                        self.assertIn(path.replace("'", "''") + "\\*", text, f"{role} {path}")
                        self.assertIn(f"resource: '{path.replace(chr(39), chr(39) * 2)}'", text)
                    self.assertIn("O''Brien", text)
                    rendered_perms = parse_frontmatter_text(text)[0]["permissions"]
                    for expected in (windows_sdk, windows_docs, windows_samples):
                        self.assertTrue(
                            any(
                                rule["resource"] == expected + "\\*"
                                for rule in rendered_perms
                            ),
                            f"{role} {expected}/*",
                        )
                        self.assertTrue(
                            any(rule["resource"] == expected for rule in rendered_perms),
                            f"{role} {expected}",
                        )
                    # Runtime normalizes '\' to '/' before wildcard matching.
                    self.assertEqual(
                        _runtime_effect(rendered_permissions, "read", f"{sdk}/Schematics/foo.h"),
                        "allow",
                        role,
                    )
                    self.assertEqual(
                        _runtime_effect(rendered_permissions, "read", f"{docs}/public/index.md"),
                        "allow",
                        role,
                    )
                    self.assertEqual(
                        _runtime_effect(rendered_permissions, "read", "/etc/passwd"),
                        "deny",
                        role,
                    )
                    expected_glob = "deny" if role in ("research", "scout") else "allow"
                    self.assertEqual(
                        _runtime_effect(
                            rendered_permissions, "glob", f"{sdk}/Schematics/foo.h"
                        ),
                        expected_glob,
                        role,
                    )
                    self.assertEqual(
                        _runtime_effect(rendered_permissions, "grep", "**/*.h"),
                        expected_glob,
                        role,
                    )
                if role == "updater":
                    windows_repo = str(repo).replace("/", "\\")
                    windows_staging = str(config.paths.staging).replace("/", "\\")
                    self.assertIn(windows_repo + "\\*", text)
                    self.assertIn(windows_staging + "\\*", text)
                    self.assertIn(f"resource: '{windows_repo}'", text)
                    self.assertIn(f"resource: '{windows_staging}'", text)

            # Direct cross-platform extra rules with Windows drive paths and an apostrophe.
            extra = installer._agent_extra_permission_rules(
                "research",
                sdk_root=Path("C:/SDK"),
                docs_path=Path("D:/Docs O'Brien ü"),
                samples_path=Path("E:/Samples"),
                platform_name="nt",
            )
            self.assertIn("resource: 'D:\\Docs O''Brien ü'", extra)
            self.assertIn("resource: 'D:\\Docs O''Brien ü\\*'", extra)
            self.assertIn("resource: 'E:\\Samples'", extra)
            self.assertIn("resource: 'E:\\Samples\\*'", extra)
            self.assertEqual(extra.count("action: external_directory"), 8)
            self.assertEqual(extra.count("action: read"), 8)
            self.assertNotIn("action: glob", extra)
            self.assertNotIn("action: grep", extra)
            for line in extra.splitlines():
                if "Docs O" in line or "Samples" in line:
                    self.assertNotIn("/", line)

            planner_extra = installer._agent_extra_permission_rules(
                "planner",
                sdk_root=Path("C:/SDK"),
                docs_path=Path("D:/Docs O'Brien ü"),
                samples_path=None,
                platform_name="nt",
            )
            for action in ("external_directory", "read", "glob", "grep"):
                self.assertIn(f"action: {action}", planner_extra)

    def test_installer_separate_docs_samples_rules_and_health(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = _source_tree(root)
            sdk = _make_sdk(root, "SDK core only", docs=False, samples=False)
            docs = root / "Docs O'Brien ü"
            (docs / "public").mkdir(parents=True)
            samples = root / "Samples separate ü"
            samples.mkdir()
            cli = _fake_cli(root / "bin" / "opencode-cli")
            opts = _opts(
                root,
                src,
                cli,
                opencode_config_dir=root / "cfg separate",
                sdk_root=str(sdk),
                documentation_path=str(docs),
                samples_path=str(samples),
            )
            installed = installer.install(opts)
            self.assertEqual(installed["status"], "installed")
            health = installer.health_check(opts)
            self.assertTrue(health["ok"], health)
            self.assertEqual(health["status"], "healthy")
            self.assertEqual(health["components"]["permissions"]["status"], "ok")

            cfg_dir = root / "cfg separate"
            expected_docs = str(docs.resolve())
            expected_samples = str(samples.resolve())
            expected_sdk = str(sdk.resolve())
            for role in ("research", "scout", "planner"):
                path = cfg_dir / "agents" / AGENT_FILES[role]
                fields = installer.parse_agent_frontmatter(path).fields
                permissions = fields["permissions"]
                allowed_actions = (
                    ("external_directory", "read")
                    if role in ("research", "scout")
                    else ("external_directory", "read", "glob", "grep")
                )
                for action in ("external_directory", "read", "glob", "grep"):
                    deny_at = _deny_index(permissions, action)
                    self.assertIsNotNone(deny_at, f"{role} {action}")
                    if action not in allowed_actions:
                        self.assertFalse(
                            any(
                                rule["action"] == action and rule["effect"] == "allow"
                                for rule in permissions
                            ),
                            f"{role} unexpected {action} allow",
                        )
                        continue
                    sdk_rules = [
                        index
                        for index, rule in enumerate(permissions)
                        if rule["action"] == action
                        and rule["effect"] == "allow"
                        and rule["resource"] in (expected_sdk, f"{expected_sdk}/*")
                    ]
                    self.assertEqual(len(set(sdk_rules)), 2, f"{role} {action} SDK exact + /*")
                    for doc_root in (expected_docs, expected_samples):
                        doc_rules = [
                            index
                            for index, rule in enumerate(permissions)
                            if rule["action"] == action
                            and rule["effect"] == "allow"
                            and rule["resource"] in (doc_root, f"{doc_root}/*")
                        ]
                        self.assertEqual(
                            len(set(doc_rules)),
                            2,
                            f"{role} {action} {doc_root} exact + /*",
                        )
                        for doc_index in doc_rules:
                            self.assertGreater(doc_index, deny_at)
                            self.assertGreater(doc_index, max(sdk_rules))
                for bad in ("..", "../*", "*/../*", "*/.."):
                    for action in allowed_actions:
                        self.assertTrue(
                            any(
                                rule["action"] == action
                                and rule["resource"] == bad
                                and rule["effect"] == "deny"
                                for rule in permissions
                            ),
                            f"{role} missing traversal deny {action} {bad}",
                        )
                self.assertFalse(
                    any(rule["resource"] == "*..*" for rule in permissions),
                    role,
                )
                self.assertNotIn("{{SDK}}", path.read_text(encoding="utf-8"))
                self.assertNotIn("{{REPO}}", path.read_text(encoding="utf-8"))
                self.assertNotIn("{{STAGING}}", path.read_text(encoding="utf-8"))

    def test_config_roots_and_root_search_scope(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workspace = root / "workspace"
            workspace.mkdir()
            sdk = workspace / "SDK Späce ü"
            (sdk / "Schematics").mkdir(parents=True)
            (sdk / "Schemas").mkdir()
            docs = workspace / "Docs O'Brien ü"
            (docs / "public").mkdir(parents=True)
            samples = workspace / "Samples separate ü"
            samples.mkdir()
            (workspace / "Other").mkdir()
            outside = root / "outside secret"
            outside.mkdir()
            secret_file = outside / "secret.txt"
            secret_file.write_text("SimConnect SECRET OUTSIDE\n", encoding="utf-8")
            (workspace / "Other" / "workspace.txt").write_text(
                "SimConnect WORKSPACE ONLY\n", encoding="utf-8"
            )
            (sdk / "Schematics" / "foo.h").write_text(
                "// SimConnect header\nclass SimConnectThing {};\n", encoding="utf-8"
            )
            (sdk / "Schemas" / "readme.md").write_text(
                "SimConnect schemas\n", encoding="utf-8"
            )
            (sdk / "binary.bin").write_bytes(b"\x00SimConnect binary\x00")
            (sdk / "large.txt").write_text(
                ("padding line for size limit\n" * 20), encoding="utf-8"
            )
            (docs / "public" / "index.md").write_text(
                "Official SimConnect docs\n", encoding="utf-8"
            )
            (samples / "README.txt").write_text(
                "Sample SimConnect content\n", encoding="utf-8"
            )
            symlink_ok = True
            try:
                os.symlink(secret_file, sdk / "escape.txt")
                os.symlink(outside, sdk / "escape_dir")
            except (OSError, NotImplementedError):
                symlink_ok = False
            config, config_path = make_config(
                root,
                cache=BASELINE_CACHE,
                sdk={
                    "root": str(sdk),
                    "documentation_root": str(docs),
                    "samples_root": str(samples),
                },
            )
            roots_cli = run_cli("config", "roots", "--config", str(config_path))
            self.assertEqual(roots_cli.returncode, 0, msg=roots_cli.stderr)
            roots_payload = json.loads(roots_cli.stdout)["result"]
            self.assertEqual(
                roots_payload,
                {
                    "sdk": str(sdk.resolve()),
                    "documentation": str(docs.resolve()),
                    "samples": str(samples.resolve()),
                    "staging": str(config.paths.staging.resolve()),
                },
            )
            research = {
                "sessionID": "ses_m912_search_r",
                "agent": "MSFS-Research-SubAgent",
                "chainAgents": ["MSFS-Research-SubAgent"],
            }
            scout = {
                "sessionID": "ses_m912_search_s",
                "agent": "MSFS-Source-Scout",
                "chainAgents": ["MSFS-Source-Scout"],
            }
            planner = {
                "sessionID": "ses_m912_search_p",
                "agent": "plan-msfs",
                "chainAgents": ["plan-msfs"],
            }
            result = tooling.call_tool(
                "root_search",
                {"pattern": "SimConnect", "maxFileBytes": 1024},
                config=config,
                runtime=research,
            )
            self.assertEqual(result["roots"], ["sdk", "docs", "samples"])
            paths = {(item["root"], item["relativePath"]) for item in result["matches"]}
            self.assertEqual(
                paths,
                {
                    ("sdk", "Schematics/foo.h"),
                    ("sdk", "Schemas/readme.md"),
                    ("docs", "public/index.md"),
                    ("samples", "README.txt"),
                },
            )
            for item in result["matches"]:
                match_path = Path(item["path"])
                self.assertTrue(match_path.is_absolute(), item)
                expected_root = {"sdk": sdk, "docs": docs, "samples": samples}[item["root"]]
                self.assertEqual(match_path, (expected_root / item["relativePath"]).resolve())
                self.assertIn("SimConnect", match_path.read_text(encoding="utf-8"))
            self.assertFalse(
                any(
                    "secret" in item["relativePath"] or "escape" in item["relativePath"]
                    for item in result["matches"]
                )
            )
            self.assertFalse(any("workspace" in item["relativePath"].lower() for item in result["matches"]))
            self.assertGreaterEqual(result["skippedFiles"], 1)  # binary and/or large file
            self.assertTrue(all("line" in item and "snippet" in item for item in result["matches"]))

            files_result = tooling.call_tool(
                "root_search",
                {"pattern": "*.h", "mode": "files", "root": "sdk"},
                config=config,
                runtime=scout,
            )
            self.assertEqual(len(files_result["matches"]), 1)
            self.assertEqual(files_result["matches"][0]["root"], "sdk")
            self.assertEqual(files_result["matches"][0]["relativePath"], "Schematics/foo.h")
            self.assertEqual(
                files_result["matches"][0]["path"], str((sdk / "Schematics" / "foo.h").resolve())
            )
            docs_result = tooling.call_tool(
                "root_search",
                {"pattern": "simconnect", "root": "docs", "caseSensitive": False},
                config=config,
                runtime=planner,
            )
            self.assertEqual(
                [(m["root"], m["relativePath"]) for m in docs_result["matches"]],
                [("docs", "public/index.md")],
            )
            self.assertTrue(Path(docs_result["matches"][0]["path"]).is_absolute())
            literal_result = tooling.call_tool(
                "root_search",
                {"pattern": "simconnect", "literal": True, "caseSensitive": False},
                config=config,
                runtime=research,
            )
            self.assertEqual(literal_result["count"], 5)

            limited = tooling.call_tool(
                "root_search",
                {"pattern": "SimConnect", "maxResults": 1},
                config=config,
                runtime=research,
            )
            self.assertEqual(len(limited["matches"]), 1)
            self.assertTrue(limited["truncated"])
            large = tooling.call_tool(
                "root_search",
                {"pattern": "SimConnect", "root": "sdk", "maxFileBytes": 100},
                config=config,
                runtime=research,
            )
            self.assertTrue(large["truncated"])
            self.assertGreaterEqual(large["skippedFiles"], 1)

            # External configured roots return directly readable absolute paths too.
            ext_root = root / "External roots Späce ü"
            ext_sdk = ext_root / "SDK'ext"
            (ext_sdk / "Docs").mkdir(parents=True)
            ext_docs = ext_root / "Docs separate"
            (ext_docs / "public").mkdir(parents=True)
            ext_samples = ext_root / "Samples separate"
            ext_samples.mkdir(parents=True)
            (ext_sdk / "header.h").write_text("// External SimConnect header\n", encoding="utf-8")
            (ext_docs / "public" / "guide.md").write_text("External SimConnect guide\n", encoding="utf-8")
            (ext_samples / "README.txt").write_text("External SimConnect sample\n", encoding="utf-8")
            ext_config, _ext_config_path = make_config(
                root,
                name="external engine.json",
                cache=BASELINE_CACHE,
                sdk={
                    "root": str(ext_sdk),
                    "documentation_root": str(ext_docs),
                    "samples_root": str(ext_samples),
                },
            )
            ext_result = tooling.call_tool(
                "root_search",
                {"pattern": "External SimConnect"},
                config=ext_config,
                runtime=research,
            )
            self.assertEqual(ext_result["roots"], ["sdk", "docs", "samples"])
            ext_paths = {Path(item["path"]) for item in ext_result["matches"]}
            self.assertEqual(
                ext_paths,
                {
                    (ext_sdk / "header.h").resolve(),
                    (ext_docs / "public" / "guide.md").resolve(),
                    (ext_samples / "README.txt").resolve(),
                },
            )
            for ext_path in ext_paths:
                self.assertTrue(ext_path.is_absolute())
                self.assertIn("External SimConnect", ext_path.read_text(encoding="utf-8"))

            # Overlapping roots are deduplicated order-independently: a nested
            # documentation root under SDK is searched once as part of SDK.
            overlap_root = root / "Overlap Späce"
            overlap_sdk = overlap_root / "SDK"
            overlap_docs = overlap_sdk / "Documentation"
            (overlap_docs / "public").mkdir(parents=True)
            (overlap_docs / "public" / "only.md").write_text("Overlap SimConnect\n", encoding="utf-8")
            overlap_config, _ = make_config(
                root,
                name="overlap engine.json",
                cache=BASELINE_CACHE,
                sdk={
                    "root": str(overlap_sdk),
                    "documentation_root": str(overlap_docs),
                    "samples_root": str(overlap_docs),
                },
            )
            overlap_result = tooling.call_tool(
                "root_search",
                {"pattern": "Overlap SimConnect"},
                config=overlap_config,
                runtime=research,
            )
            self.assertEqual(overlap_result["roots"], ["sdk"])
            self.assertEqual(overlap_result["count"], 1)
            self.assertEqual(
                overlap_result["matches"][0]["path"],
                str((overlap_docs / "public" / "only.md").resolve()),
            )

            # A configured child root listed before its parent is deduplicated
            # ancestor-first, independent of root configuration order.
            child_parent_root = root / "Child parent roots Späce"
            samples_parent = child_parent_root / "Samples parent"
            docs_child = samples_parent / "Documentation child"
            (docs_child / "public").mkdir(parents=True)
            child_doc = docs_child / "public" / "child.md"
            child_doc.write_text("ChildParentMarker SimConnect\n", encoding="utf-8")
            child_parent_config, _ = make_config(
                root,
                name="child parent engine.json",
                cache=BASELINE_CACHE,
                sdk={
                    "documentation_root": str(docs_child),
                    "samples_root": str(samples_parent),
                },
            )
            child_parent_result = tooling.call_tool(
                "root_search",
                {"pattern": "ChildParentMarker"},
                config=child_parent_config,
                runtime=research,
            )
            self.assertEqual(child_parent_result["roots"], ["samples"])
            self.assertEqual(child_parent_result["count"], 1)
            self.assertEqual(child_parent_result["matches"][0]["root"], "samples")
            self.assertEqual(child_parent_result["matches"][0]["path"], str(child_doc.resolve()))

            for bad_args in (
                {"pattern": "SimConnect", "path": "../outside secret"},
                {"pattern": "SimConnect", "path": str(outside)},
            ):
                with self.assertRaises(EngineError) as ctx:
                    tooling.call_tool("root_search", bad_args, config=config, runtime=research)
                self.assertEqual(ctx.exception.code, "E_SEARCH_PATH")
            if symlink_ok:
                with self.assertRaises(EngineError) as ctx:
                    tooling.call_tool(
                        "root_search",
                        {"pattern": "SimConnect", "root": "sdk", "path": "escape_dir"},
                        config=config,
                        runtime=research,
                    )
                self.assertEqual(ctx.exception.code, "E_SEARCH_PATH")
                unresolved = tooling.call_tool(
                    "root_search",
                    {"pattern": "SECRET", "root": "sdk"},
                    config=config,
                    runtime=research,
                )
                self.assertEqual(unresolved["count"], 0)
            with self.assertRaises(EngineError) as ctx:
                tooling.call_tool(
                    "root_search",
                    {"pattern": "["},
                    config=config,
                    runtime=research,
                )
            self.assertEqual(ctx.exception.code, "E_SEARCH_PATTERN")
            for agent in ("OpenCode MSFS", "msfs-cache-updater", "MSFS-Cache-Writer-Subagent"):
                runtime = {
                    "sessionID": f"ses_m912_search_{agent}",
                    "agent": agent,
                    "chainAgents": [agent],
                }
                with self.assertRaises(EngineError) as ctx:
                    tooling.call_tool(
                        "root_search",
                        {"pattern": "SimConnect"},
                        config=config,
                        runtime=runtime,
                    )
                self.assertEqual(ctx.exception.code, "E_CALLER_ROLE")

    def test_scout_and_research_prompt_discipline(self) -> None:
        scout = (AGENTS_DIR / AGENT_FILES["scout"]).read_text(encoding="utf-8").lower()
        for phrase in (
            "absent from the configured sdk root(s)",
            "state the concrete limit and stop searching",
            "do not search for alternative sdk installations or wander host filesystem directories/paths",
            "absence of evidence is not proof of technical impossibility",
            "before longer optional exploration or when approaching step exhaustion",
            "seal coherent verified findings",
            "reserve capacity to submit rather than spending the last step on more reads",
            "not after every tool call",
            "never auto-promote a partial result to complete",
            "only for a concrete semantic reason",
            "stop when the assigned question is answered or a legitimate limit is established",
            "calibration guidance, not a hard cap",
            "when web search is disabled/unavailable",
            "do not scrape multiple general search engines via `webfetch`",
            "official resources, forums and known urls",
            "unless concrete conditions changed",
            "never replace it with invented evidence",
            "separate from the persisted semantic content",
            "terminate promptly with a concise receipt",
            "resultref",
            "outcome",
            "finding count, flags, limits/conflicts",
            "do not restate full findings",
            "targeted `read`",
            "configured sdk/docs/samples roots",
            "do not use `glob`/`grep` (denied to this role)",
            "root_search",
            "read-only bounded search limited to configured sdk/docs/samples roots",
        ):
            self.assertIn(phrase, scout, phrase)
        self.assertNotIn("read/glob/grep", scout)
        # Existing M6/M9.03/M9.09 scout guarantees are preserved.
        for phrase in (
            "scout-result",
            "result_submit",
            "outcome",
            "findings",
            "silent",
            "source-unavailable",
            "incomplete",
            "technical-error",
            "contradictionswithinsource",
            "limitations",
            "cache_lookup",
            "version_gate",
            "never write files",
            "incomplete` scout-result may carry",
            "not after every tool call",
            "requestref",
            "never reconstruct truncated",
            "typed `scout-result` schema",
            "directly",
        ):
            self.assertIn(phrase, scout, phrase)

        research = (AGENTS_DIR / AGENT_FILES["research"]).read_text(encoding="utf-8").lower()
        for phrase in (
            "access sealed scout results directly with `result_get`",
            "reuse their evidence/snippets",
            "new acquisition of the same source is allowed when needed to resolve real gaps, contradictions or limits",
            "do not re-fetch the same source solely to restate or register it",
            "register evidence only when useful/reusable",
            "avoid late registration with no reuse",
            "check the exact `requestref` once and report the absence/limits",
            "do not poll or loop",
            "when web search is disabled/unavailable",
            "do not scrape multiple general search engines via `webfetch`",
            "available official resources, forums and known urls",
            "unless concrete conditions changed",
            "declare it honestly and never replace it with invented evidence",
            "once the final deliverable is sealed/registered via `result_submit`",
            "terminate promptly with a concise receipt",
            "result reference",
            "outcome/contract",
            "counts/flags",
            "do not duplicate the complete findings/contradictions report",
            "the artifact is authoritative",
            "orchestrator preserves the complete user-facing final answer",
            "for interim `incomplete` submissions, continue only for a concrete remaining semantic gap",
            "calibration baseline, not a rigid cap",
            "targeted `read` on the configured roots",
            "do not use `glob`/`grep` (denied to this role)",
            "root_search",
            "read-only bounded search limited to configured sdk/docs/samples roots",
        ):
            self.assertIn(phrase, research, phrase)
        self.assertNotIn("read/glob/grep", research)
        for phrase in (
            "cache_lookup",
            "version_gate",
            "result_submit",
            "research-result",
            "scoutrefs",
            "evidence_register",
            "fact (cited)",
            "inferred",
            "unknown",
            "msfs 2020",
            "2024",
            "contradictions",
            "limitations",
            "absence of evidence is not proof",
            "hypotheses",
            "workarounds",
            "partial `research-result`",
            "not after every tool call",
            "requestref",
            "never reconstruct truncated",
            "cacheviewref",
            "reuse them with that viewref",
            "complete typed draft contract",
            "without pre-validation loops",
        ):
            self.assertIn(phrase, research, phrase)

    def test_orchestrator_consolidation_and_final_answer_prompt(self) -> None:
        path = AGENTS_DIR / AGENT_FILES["orchestrator"]
        raw = path.read_text(encoding="utf-8")
        orchestrator = raw.lower()
        for phrase in (
            "receive predominantly refs plus concise operational summaries",
            "`outcome`/counts/limits",
            "do not pre-read full scout envelopes or re-transfer results research will consolidate",
            "`full=true` only when needed for the final answer, recovery/interruption or a concrete gap",
            "avoid redundant summary+full rereads",
            "repeated lookups for the same missing `requestref`",
            "follow-ups without new information",
            "preserve a complete final user-facing answer",
            "all substantive findings, citations, 2020/2024 distinctions and limitations",
            "not a truncated/partial answer",
            "never bounce raw payloads",
        ):
            self.assertIn(phrase, orchestrator, phrase)
        # Existing M7/M9.01/M9.03 phrases remain and the prompt stays lightweight.
        for phrase in (
            "shortest compatible path",
            "never call `msfs-cache-writer-subagent` or `triage-dump` directly",
            "call `result_get` with the brief's exact `requestref`",
            "deterministic first path",
            "partial",
            "resultref",
        ):
            self.assertIn(phrase, orchestrator, phrase)
        self.assertLess(len(raw.encode("utf-8")), 16000)

    def test_preserved_agent_set_tools_and_docs_workflow_guarantees(self) -> None:
        self.assertEqual(
            {path.name for path in AGENTS_DIR.glob("*.md")},
            set(AGENT_FILES.values()) | {"triage-dump.md"},
        )
        self.assertEqual(
            hashlib.sha256((AGENTS_DIR / "triage-dump.md").read_bytes()).hexdigest(),
            TRIAGE_SHA256,
        )
        manifest = tooling.tool_manifest()
        names = [tool["name"] for tool in manifest["tools"]]
        self.assertEqual(len(names), 17)
        self.assertEqual(manifest["policy"]["msfs_root_search"]["allowedRoles"], ["research", "scout", "planner"])
        self.assertIn("root_search", names)
        root_search_spec = next(item for item in tooling.TOOL_SPECS if item["name"] == "root_search")
        self.assertIn("resolved absolute file path", root_search_spec["description"])
        self.assertIn("relativePath", root_search_spec["description"])
        self.assertNotIn("validate_payload", names)
        self.assertNotIn("validate_preconditions", names)
        updater = (AGENTS_DIR / AGENT_FILES["updater"]).read_text(encoding="utf-8").lower()
        for phrase in (
            "ingest_recover",
            "operation=\"prepare\"",
            "operation=\"consolidate\"",
            "operation=\"sync\"",
            "operation=\"record_receipt\"",
            "never edit the inventory json manually",
            "explicitly partial",
            "never present partial output as complete",
        ):
            self.assertIn(phrase, updater, phrase)
        writer = (AGENTS_DIR / AGENT_FILES["writer"]).read_text(encoding="utf-8").lower()
        for phrase in (
            "cache_apply_ordinary",
            "one semantic integration/batch and one `change-set`",
            "never reconstruct truncated",
            "incomplete`/partial result",
        ):
            self.assertIn(phrase, writer, phrase)
        planner = (AGENTS_DIR / AGENT_FILES["planner"]).read_text(encoding="utf-8").lower()
        for phrase in (
            "root_search",
            "read-only bounded deterministic search limited to configured sdk/docs/samples roots",
            "~/.opencode/plan",
        ):
            self.assertIn(phrase, planner, phrase)
        self.assertEqual(
            hashlib.sha256((REPO_ROOT / "MSFS2024_informations.json").read_bytes()).hexdigest(),
            hashlib.sha256(BASELINE_CACHE.read_bytes()).hexdigest(),
        )


def parse_frontmatter_text(text: str):
    """Parse rendered frontmatter without requiring a temporary file."""
    if not text.startswith("---\n"):
        raise AssertionError("missing opening frontmatter delimiter")
    end = text.find("\n---\n", 4)
    if end < 0:
        raise AssertionError("missing closing frontmatter delimiter")
    header = text[4:end].splitlines()
    body = text[end + 5 :]
    fields = {}
    permissions = []
    index = 0
    while index < len(header):
        line = header[index]
        if not line.strip():
            index += 1
            continue
        key, sep, raw_value = line.partition(":")
        if not sep:
            raise AssertionError(f"invalid frontmatter line {line!r}")
        key = key.strip()
        raw_value = raw_value.strip()
        if key == "permissions":
            index += 1
            current = None
            while index < len(header) and (
                header[index].startswith("  ")
                or header[index].strip().startswith("#")
                or not header[index].strip()
            ):
                item_line = header[index]
                if not item_line.strip() or item_line.strip().startswith("#"):
                    index += 1
                    continue
                if item_line.startswith("  - "):
                    if current is not None:
                        permissions.append(current)
                    current = {}
                    item_key, item_sep, item_value = item_line[4:].partition(":")
                    if not item_sep:
                        raise AssertionError(f"invalid permission item {item_line!r}")
                    current[item_key.strip()] = _unquote(item_value)
                elif item_line.startswith("    ") and current is not None:
                    sub_key, sub_sep, sub_value = item_line.strip().partition(":")
                    if not sub_sep:
                        raise AssertionError(f"invalid permission field {item_line!r}")
                    current[sub_key.strip()] = _unquote(sub_value)
                else:
                    raise AssertionError(f"invalid permission line {item_line!r}")
                index += 1
            if current is not None:
                permissions.append(current)
            fields["permissions"] = permissions
            continue
        fields[key] = _unquote(raw_value)
        index += 1
    return fields, body


def _unquote(value: str) -> str:
    value = value.strip()
    if value.startswith("'") and value.endswith("'"):
        return value[1:-1].replace("''", "'")
    if value.startswith('"') and value.endswith('"'):
        import json

        return json.loads(value)
    return value


if __name__ == "__main__":
    unittest.main()
