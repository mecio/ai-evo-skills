from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path
from unittest.mock import patch

import yaml
from ai_evo_skills.cli import broker_arguments_match, cmd_init

ENGINE = Path(__file__).resolve().parents[1]
CLI_ENV = {**os.environ, "PYTHONPATH": str(ENGINE / "tooling/src")}
COMMAND = [sys.executable, "-m", "ai_evo_skills.cli"]
VALID_COMMAND = """---
name: abc-inspect
description: Inspect a target and report the result.
metadata:
  ai-evo-kind: command
  ai-evo-version: "1.0"
  ai-evo-recipe-only: false
---

# Inspect

## Purpose
Inspect a target.
## Interface
```yaml ai-evo-interface
execution-policy:
  workspace: read-only
  network: disabled
inputs: {}
```
## Procedure
1. Inspect.
## Expected output
A report.
## Constraints
- Do not write.
## Success criteria
- A report exists.
## Examples
```text
/abc-inspect
```
"""
VALID_RECIPE_SKILL = """---
name: abc-recipe-loop
description: Demonstrates a recipe that is structurally valid but cyclic.
metadata:
  ai-evo-kind: recipe
  ai-evo-version: "1.0"
---

# Cyclic recipe

## Purpose
Demonstrate cycle detection.
## Interface
The formal interface is defined in `recipe.yaml`.
## Procedure
1. Plan the recipe.
## Expected output
A result.
## Constraints
- Run sequentially.
## Success criteria
- A result exists.
## Examples
```text
/abc-recipe-loop
```
"""
VALID_FLOW_SKILL = """---
name: abc-recipe-flow
description: Coordinates an example command with a specific adapter.
metadata:
  ai-evo-kind: recipe
  ai-evo-version: "1.0"
---

# Adapter-specific flow

## Purpose
Coordinate an example command.
## Interface
The formal interface is defined in `recipe.yaml`.
## Procedure
1. Plan and run the recipe.
## Expected output
A command result.
## Constraints
- Run sequentially.
## Success criteria
- The command completes.
## Examples
```text
/abc-recipe-flow
```
"""


class CliIntegrationTest(unittest.TestCase):
    @staticmethod
    def bootstrap_fixture(base: Path) -> tuple[Path, Path]:
        core = base / "core"
        core.mkdir()
        for name in ("adapters", "schemas", "templates"):
            (core / name).symlink_to(ENGINE / name, target_is_directory=True)
        (core / "bin").mkdir()
        (core / "bin/ai-evo-skills").symlink_to(ENGINE / "bin/ai-evo-skills")
        target = base / "My App"
        target.mkdir()
        subprocess.run(("git", "init", "-q", str(target)), check=True)
        return core, target

    def test_bootstrap_from_core_creates_three_links_and_default_sibling_areas(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            core, target = self.bootstrap_fixture(base)
            env = {**CLI_ENV, "AI_EVO_CORE_ROOT": str(core)}
            result = subprocess.run(COMMAND + ["workspace", "init", "--project-root", str(target),
                                                   "--namespace", "abc", "--adapter", "codex"],
                                    cwd=core, env=env, text=True, capture_output=True, check=False)
            self.assertEqual(0, result.returncode, result.stderr)
            self.assertEqual(core, (target / ".ai-evo").resolve())
            self.assertEqual(base / "my-app-ai-evo-prj", (target / ".ai-evo-prj").resolve())
            self.assertEqual(base / "my-app-ai-evo-work", (target / ".ai-evo-work").resolve())
            self.assertTrue((base / "my-app-ai-evo-prj/entrypoint.md").is_file())
            self.assertTrue((base / "my-app-ai-evo-work/.gitignore").is_file())
            self.assertFalse((base / "my-app-ai-evo-prj/.git").exists())
            self.assertFalse((base / "my-app-ai-evo-work/.git").exists())
            setup = subprocess.run(COMMAND + ["workspace", "setup"], cwd=target, env=env,
                                   text=True, capture_output=True, check=False)
            self.assertEqual(0, setup.returncode, setup.stderr)
            self.assertIn("READY    core:", setup.stdout)
            self.assertIn("READY    project:", setup.stdout)
            self.assertIn("READY    work:", setup.stdout)

    def test_bootstrap_prompts_from_core_checkout(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            core, target = self.bootstrap_fixture(base)
            previous = Path.cwd()
            try:
                os.chdir(core)
                with patch("ai_evo_skills.cli._core_checkout_root", return_value=core), \
                     patch("sys.stdin.isatty", return_value=True), \
                     patch("builtins.input", side_effect=[str(target), "", "", "abc", "codex"]):
                    cmd_init(Namespace(project_root=None, project_dir=None, work_dir=None,
                                       namespace=None, adapter=[]))
            finally:
                os.chdir(previous)
            self.assertTrue((target / ".ai-evo").is_symlink())
            self.assertTrue((target / ".ai-evo-prj").is_symlink())
            self.assertTrue((target / ".ai-evo-work").is_symlink())

    def test_bootstrap_reuses_existing_area_links(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            core, target = self.bootstrap_fixture(base)
            project = base / "existing-specs"
            work = base / "existing-private-work"
            project.mkdir()
            work.mkdir()
            (project / "keep.txt").write_text("project")
            (work / "keep.txt").write_text("work")
            (target / ".ai-evo").symlink_to(core, target_is_directory=True)
            (target / ".ai-evo-prj").symlink_to(project, target_is_directory=True)
            (target / ".ai-evo-work").symlink_to(work, target_is_directory=True)
            env = {**CLI_ENV, "AI_EVO_CORE_ROOT": str(core)}
            result = subprocess.run(COMMAND + ["workspace", "init", "--project-root", str(target),
                                                   "--namespace", "abc", "--adapter", "codex"],
                                    cwd=core, env=env, text=True, capture_output=True, check=False)
            self.assertEqual(0, result.returncode, result.stderr)
            self.assertEqual("project", (project / "keep.txt").read_text())
            self.assertEqual("work", (work / "keep.txt").read_text())
            self.assertEqual(project, (target / ".ai-evo-prj").resolve())
            self.assertEqual(work, (target / ".ai-evo-work").resolve())

    def test_bootstrap_accepts_explicit_area_locations(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            core, target = self.bootstrap_fixture(base)
            project = base / "chosen" / "specs"
            work = base / "chosen" / "private-work"
            env = {**CLI_ENV, "AI_EVO_CORE_ROOT": str(core)}
            result = subprocess.run(COMMAND + ["workspace", "init", "--project-root", str(target),
                                                   "--project-dir", str(project), "--work-dir", str(work),
                                                   "--namespace", "abc", "--adapter", "codex"],
                                    cwd=core, env=env, text=True, capture_output=True, check=False)
            self.assertEqual(0, result.returncode, result.stderr)
            self.assertEqual(project, (target / ".ai-evo-prj").resolve())
            self.assertEqual(work, (target / ".ai-evo-work").resolve())

    def test_bootstrap_rolls_back_links_and_directories_on_invalid_adapter(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            core, target = self.bootstrap_fixture(base)
            env = {**CLI_ENV, "AI_EVO_CORE_ROOT": str(core)}
            result = subprocess.run(COMMAND + ["workspace", "init", "--project-root", str(target),
                                                   "--namespace", "abc", "--adapter", "unknown"],
                                    cwd=core, env=env, text=True, capture_output=True, check=False)
            self.assertNotEqual(0, result.returncode)
            self.assertIn("unknown adapter", result.stderr)
            for name in (".ai-evo", ".ai-evo-prj", ".ai-evo-work"):
                self.assertFalse(os.path.lexists(target / name))
            self.assertFalse((base / "my-app-ai-evo-prj").exists())
            self.assertFalse((base / "my-app-ai-evo-work").exists())

    def test_bootstrap_does_not_adopt_an_existing_default_directory_implicitly(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            core, target = self.bootstrap_fixture(base)
            existing = base / "my-app-ai-evo-prj"
            existing.mkdir()
            (existing / "owner.txt").write_text("another project")
            env = {**CLI_ENV, "AI_EVO_CORE_ROOT": str(core)}
            result = subprocess.run(COMMAND + ["workspace", "init", "--project-root", str(target),
                                                   "--namespace", "abc", "--adapter", "codex"],
                                    cwd=core, env=env, text=True, capture_output=True, check=False)
            self.assertNotEqual(0, result.returncode)
            self.assertIn("default directory already exists", result.stderr)
            self.assertEqual("another project", (existing / "owner.txt").read_text())
            self.assertFalse(os.path.lexists(target / ".ai-evo"))

    def test_core_install_prints_three_area_setup_steps(self):
        with tempfile.TemporaryDirectory() as directory:
            binary = Path(directory) / "uv"
            binary.write_text("#!/bin/sh\nexit 0\n")
            binary.chmod(0o755)
            env = dict(os.environ, PATH=directory + os.pathsep + os.environ.get("PATH", ""))
            result = subprocess.run((str(ENGINE / "bin/ai-evo-skills"), "core", "install"),
                                    env=env, text=True, capture_output=True, check=False)
            self.assertEqual(0, result.returncode, result.stderr)
            for value in ("workspace init", ".ai-evo-prj", ".ai-evo-work",
                          "progression.yaml", "workspace setup"):
                self.assertIn(value, result.stdout)

    def test_broker_keeps_only_the_planned_standard_or_eligible_deep_model(self):
        standard = ["--sandbox", "workspace-write", "--model", "gpt-5.6-terra"]
        deep = ["--sandbox", "workspace-write", "--model", "gpt-5.6-sol"]
        self.assertTrue(broker_arguments_match(standard, standard, deep, enforced=True))
        self.assertTrue(broker_arguments_match(deep, standard, deep, enforced=True))
        self.assertFalse(broker_arguments_match(deep, standard, None, enforced=True))
        self.assertFalse(broker_arguments_match([*standard, "--model", "other"], standard, deep,
                                                enforced=True))

    def repository(self):
        temporary = tempfile.TemporaryDirectory(prefix="ai-evo-test.")
        root = Path(temporary.name)
        subprocess.run(["git", "init", "-q"], cwd=root, check=True)
        (root / ".ai-evo").symlink_to(ENGINE, target_is_directory=True)
        return temporary, root

    def run_cli(self, root, *arguments):
        return subprocess.run(COMMAND + list(arguments), cwd=root, env=CLI_ENV, text=True, capture_output=True)

    def initialize(self, root, *adapters):
        arguments = ["workspace", "init", "--namespace", "abc"]
        for adapter in adapters:
            arguments.extend(["--adapter", adapter])
        result = self.run_cli(root, *arguments)
        self.assertEqual(0, result.returncode, result.stderr)

    def test_version_reports_beta_release(self):
        result = subprocess.run(COMMAND + ["--version"], env=CLI_ENV, text=True, capture_output=True)
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual("ai-evo-skills 0.1.0-beta.7", result.stdout.strip())

    def test_help_explains_areas_commands_and_important_options(self):
        cases = (
            (("core", "wizard"), ("previously skipped options", "--project-root")),
            ((), ("Manage the AI Evo core", "install or update", "developer work state")),
            (("workspace",), ("initialize, configure or publish", "publish", "setup")),
            (("workspace", "init"), (
                "A namespace is required",
                "3-6 lowercase ASCII letters",
                "repeat to enable multiple adapters",
            )),
            (("runtime", "command", "execute"), (
                "trusted command plan read as JSON from standard input",
                "execution timeout in seconds",
                "preserve native stdout/stderr",
            )),
            (("runtime", "recipe", "recover"), (
                "Reuse verified completed recipe steps",
                "previous recipe runtime state JSON",
                "without creating recovery state",
            )),
            (("work", "discord"), (
                "developer-local Discord activity publisher",
                "process one publisher cycle",
                "safe to delete",
            )),
        )
        for arguments, expected in cases:
            with self.subTest(arguments=arguments):
                result = subprocess.run(
                    COMMAND + [*arguments, "--help"], env=CLI_ENV, text=True, capture_output=True,
                )
                self.assertEqual(0, result.returncode, result.stderr)
                normalized_help = " ".join(result.stdout.split()).casefold()
                for text in expected:
                    self.assertIn(text.casefold(), normalized_help)

    def test_legacy_top_level_commands_are_not_accepted(self):
        for command in (
            "validate", "sync", "init", "create", "profile", "command", "recipe",
            "activity", "setup-sync", "discord-publisher",
        ):
            with self.subTest(command=command):
                result = subprocess.run(
                    COMMAND + [command], env=CLI_ENV, text=True, capture_output=True,
                )
                self.assertEqual(2, result.returncode)
                self.assertIn("invalid choice", result.stderr)

    def add_command(self, root):
        path = root / ".ai-evo-prj/skills/catalog/commands/abc-inspect/SKILL.md"
        path.parent.mkdir(parents=True)
        path.write_text(VALID_COMMAND)

    def test_enforced_catalog_models_route_both_adapters_and_preserve_dialogue(self):
        temporary, root = self.repository()
        with temporary:
            self.initialize(root, "claude", "codex")
            self.add_command(root)
            routing = root / ".ai-evo-prj/skills/config/model-routing.yaml"
            routing.write_text(yaml.safe_dump({
                "version": "1.0", "policy": {"selection": "enforced"},
                "profiles": {"standard": {
                    "claude": {"model": "sonnet", "reasoning": "medium"},
                    "codex": {"model": "gpt-5.6-terra", "reasoning": "medium"}},
                    "deep": {"claude": {"model": "opus", "reasoning": "high"},
                             "codex": {"model": "gpt-5.6-sol", "reasoning": "high"}}},
                "commands": {"abc-inspect": "standard"},
                "escalations": {"deep": {"from_profile": "standard", "commands": ["abc-inspect"]}},
            }), encoding="utf-8")
            for adapter, model in (("claude", "sonnet"), ("codex", "gpt-5.6-terra")):
                with self.subTest(adapter=adapter):
                    result = self.run_cli(root, "runtime", "command", "plan", "abc-inspect",
                                          "--adapter", adapter)
                    self.assertEqual(0, result.returncode, result.stderr)
                    application = json.loads(result.stdout)["application"]
                    self.assertEqual("delegated", application["mode"])
                    self.assertEqual(model, application["cli_arguments"][-1])
                    self.assertEqual("--model", application["cli_arguments"][-2])
                    self.assertIn("Use medium reasoning effort.", application["profile"]["instructions"])
                    if adapter == "claude":
                        index = application["cli_arguments"].index("--effort")
                        self.assertEqual("medium", application["cli_arguments"][index + 1])
                    else:
                        self.assertIn('model_reasoning_effort="medium"', application["cli_arguments"])
                    deep = self.run_cli(root, "runtime", "command", "plan", "abc-inspect",
                                        "--adapter", adapter, "--deep-reason", "cross-component invariants")
                    self.assertEqual(0, deep.returncode, deep.stderr)
                    self.assertEqual("opus" if adapter == "claude" else "gpt-5.6-sol",
                                     json.loads(deep.stdout)["application"]["cli_arguments"][-1])
                    self.assertIn("high" if adapter == "claude" else 'model_reasoning_effort="high"',
                                  json.loads(deep.stdout)["application"]["cli_arguments"])
                    self.assertIn("Use high reasoning effort.",
                                  json.loads(deep.stdout)["application"]["profile"]["instructions"])
            recipe = root / ".ai-evo-prj/skills/catalog/recipes/abc-recipe-flow"
            recipe.mkdir(parents=True)
            (recipe / "SKILL.md").write_text(VALID_FLOW_SKILL)
            (recipe / "recipe.yaml").write_text(yaml.safe_dump({
                "version": "1.0", "name": "abc-recipe-flow", "inputs": {},
                "steps": [{"id": "inspect", "uses": "abc-inspect"}],
                "outputs": {"result": {"value": "${{ steps.inspect.output }}"}},
            }), encoding="utf-8")
            with patch.dict(CLI_ENV, {"AI_EVO_CATALOG_ADAPTER": "claude"}):
                routed = self.run_cli(root, "runtime", "recipe", "plan", "abc-recipe-flow",
                                      "--adapter", "codex", "--conversation-origin")
                self.assertEqual(0, routed.returncode, routed.stderr)
                self.assertEqual("claude", json.loads(routed.stdout)["profile"]["adapter"])
                routed_without_flag = self.run_cli(root, "runtime", "recipe", "plan", "abc-recipe-flow",
                                                   "--adapter", "codex")
                self.assertEqual(0, routed_without_flag.returncode, routed_without_flag.stderr)
                self.assertEqual("claude", json.loads(routed_without_flag.stdout)["profile"]["adapter"])
                explicit = yaml.safe_load((recipe / "recipe.yaml").read_text())
                explicit["steps"][0]["executor"] = "codex"
                (recipe / "recipe.yaml").write_text(yaml.safe_dump(explicit), encoding="utf-8")
                delegated = self.run_cli(root, "runtime", "recipe", "plan", "abc-recipe-flow",
                                         "--adapter", "codex", "--conversation-origin")
                self.assertEqual(0, delegated.returncode, delegated.stderr)
                self.assertEqual("codex", json.loads(delegated.stdout)["execution"]["steps"][0]
                                 ["application"]["executor"])
                del explicit["steps"][0]["executor"]
                (recipe / "recipe.yaml").write_text(yaml.safe_dump(explicit), encoding="utf-8")
            ordinary = self.run_cli(root, "runtime", "recipe", "plan", "abc-recipe-flow",
                                    "--adapter", "codex")
            self.assertEqual(0, ordinary.returncode, ordinary.stderr)
            self.assertEqual("codex", json.loads(ordinary.stdout)["profile"]["adapter"])
            deep_recipe = self.run_cli(root, "runtime", "recipe", "plan", "abc-recipe-flow",
                                       "--adapter", "claude", "--deep-step", "inspect=cross-component invariants")
            self.assertEqual(0, deep_recipe.returncode, deep_recipe.stderr)
            self.assertEqual("opus", json.loads(deep_recipe.stdout)["execution"]["steps"][0]
                             ["application"]["cli_arguments"][-1])
            value = yaml.safe_load(routing.read_text(encoding="utf-8"))
            value["current_mode_commands"] = ["abc-inspect"]
            routing.write_text(yaml.safe_dump(value), encoding="utf-8")
            result = self.run_cli(root, "runtime", "command", "plan", "abc-inspect",
                                  "--adapter", "claude")
            self.assertEqual(0, result.returncode, result.stderr)
            self.assertEqual("current", json.loads(result.stdout)["application"]["mode"])
            result = self.run_cli(root, "runtime", "command", "plan", "abc-inspect",
                                  "--adapter", "claude", "--conversation-origin")
            self.assertEqual(0, result.returncode, result.stderr)
            self.assertEqual("delegated", json.loads(result.stdout)["application"]["mode"])

    def test_init_creates_minimum_valid_project(self):
        temporary, root = self.repository()
        with temporary:
            self.initialize(root, "codex")
            self.assertTrue((root / ".ai-evo-prj/entrypoint.md").is_file())
            self.assertEqual('version: "1.0"\nsetups: []\n',
                             (root / ".ai-evo-prj/setup.yaml").read_text(encoding="utf-8"))
            self.assertTrue((root / ".ai-evo-prj/skills/config/effort-profiles/abc-default.yaml").is_file())
            self.assertTrue((root / ".ai-evo-prj/skills/catalog/recipes/_steps").is_dir())
            self.assertTrue((root / ".ai-evo-prj/skills/catalog/recipes/_iterations").is_dir())
            glossary = root / ".ai-evo-prj/skills/catalog/recipe-input-glossary.yaml"
            self.assertEqual({"version": "1.0", "inputs": {}}, yaml.safe_load(glossary.read_text()))
            self.assertIn("!AGENTS.md", (root / ".gitignore").read_text())
            self.assertTrue((root / ".ai-evo-work").is_dir())
            self.assertEqual(0o700, (root / ".ai-evo-work").stat().st_mode & 0o777)
            self.assertIn(".ai-evo-work", (root / ".gitignore").read_text())
            self.assertEqual(0, self.run_cli(root, "catalog", "validate").returncode)

    def test_catalog_validate_rejects_malformed_recipe_input_glossary(self):
        temporary, root = self.repository()
        with temporary:
            self.initialize(root, "codex")
            glossary = root / ".ai-evo-prj/skills/catalog/recipe-input-glossary.yaml"
            glossary.write_text('version: "1.0"\ninputs:\n  mode:\n    type: boolean\n    description: Mode\n    choices: [yes, no]\n', encoding="utf-8")
            result = self.run_cli(root, "catalog", "validate")
            self.assertNotEqual(0, result.returncode)
            self.assertIn("recipe-input-glossary.yaml", result.stderr)
            self.assertIn("string", result.stderr)
            glossary.unlink()
            self.assertEqual(0, self.run_cli(root, "catalog", "validate").returncode)

    def test_catalog_validate_requires_recipe_input_keys_in_glossary(self):
        temporary, root = self.repository()
        with temporary:
            self.initialize(root, "codex")
            self.add_command(root)
            recipe = root / ".ai-evo-prj/skills/catalog/recipes/abc-recipe-flow"
            recipe.mkdir()
            (recipe / "SKILL.md").write_text(VALID_FLOW_SKILL)
            (recipe / "recipe.yaml").write_text(yaml.safe_dump({
                "version": "1.0", "name": "abc-recipe-flow",
                "inputs": {"mode": {"default": "", "description": "Execution mode."}},
                "steps": [{"id": "inspect", "uses": "abc-inspect"}],
                "outputs": {"result": {"value": "${{ steps.inspect.output }}"}},
            }))
            rejected = self.run_cli(root, "catalog", "validate")
            self.assertNotEqual(0, rejected.returncode)
            self.assertIn("input 'mode' is not defined", rejected.stderr)
            plan = self.run_cli(root, "runtime", "recipe", "plan", "abc-recipe-flow", "--adapter", "codex")
            self.assertNotEqual(0, plan.returncode)
            self.assertIn("input 'mode' is not defined", plan.stderr)
            glossary = root / ".ai-evo-prj/skills/catalog/recipe-input-glossary.yaml"
            glossary.write_text('version: "1.0"\ninputs:\n  mode:\n    type: string\n    description: Execution mode.\n', encoding="utf-8")
            accepted = self.run_cli(root, "catalog", "validate")
            self.assertEqual(0, accepted.returncode, accepted.stderr)
            created = self.run_cli(root, "catalog", "create", "recipe", "draft", "--catalog")
            self.assertEqual(0, created.returncode, created.stderr)
            draft = root / ".ai-evo-prj/skills/catalog/recipes/abc-recipe-draft"
            self.assertIn("recipe-input-glossary.yaml", (draft / "recipe.yaml").read_text())
            self.assertIn("catalog validate", (draft / "SKILL.md").read_text())
            scaffold = yaml.safe_load((draft / "recipe.yaml").read_text())
            self.assertEqual({"action": ["TODO"]}, scaffold["flow"]["areas"])
            self.assertEqual([], scaffold["flow"]["transitions"])

    def test_catalog_validate_requires_command_input_keys_in_glossary(self):
        temporary, root = self.repository()
        with temporary:
            self.initialize(root, "codex")
            self.add_command(root)
            skill = root / ".ai-evo-prj/skills/catalog/commands/abc-inspect/SKILL.md"
            skill.write_text(VALID_COMMAND.replace(
                "inputs: {}", "inputs:\n  target: { default: current, description: Ref to inspect. }"))
            rejected = self.run_cli(root, "catalog", "validate")
            self.assertNotEqual(0, rejected.returncode)
            self.assertIn("input 'target' is not defined", rejected.stderr)
            plan = self.run_cli(root, "runtime", "command", "plan", "abc-inspect", "--adapter", "codex")
            self.assertNotEqual(0, plan.returncode)
            self.assertIn("input 'target' is not defined", plan.stderr)
            glossary = root / ".ai-evo-prj/skills/catalog/recipe-input-glossary.yaml"
            glossary.write_text('version: "1.0"\ninputs:\n  target:\n    type: string\n    description: Ref to inspect.\n', encoding="utf-8")
            accepted = self.run_cli(root, "catalog", "validate")
            self.assertEqual(0, accepted.returncode, accepted.stderr)

    def test_catalog_describe_renders_recipe_and_command_without_execution(self):
        temporary, root = self.repository()
        with temporary:
            self.initialize(root, "codex")
            self.add_command(root)
            command = root / ".ai-evo-prj/skills/catalog/commands/abc-inspect/SKILL.md"
            command.write_text(VALID_COMMAND.replace(
                "inputs: {}", "inputs:\n  target: { default: current, description: Ref to inspect. }"))
            recipe = root / ".ai-evo-prj/skills/catalog/recipes/abc-recipe-flow"
            recipe.mkdir()
            (recipe / "SKILL.md").write_text(VALID_FLOW_SKILL)
            (recipe / "recipe.yaml").write_text(yaml.safe_dump({
                "version": "1.0", "name": "abc-recipe-flow",
                "inputs": {"mode": {"required": True, "description": "Execution mode."}},
                "steps": [{"id": "inspect", "uses": "abc-inspect"}],
                "outputs": {"result": {"value": "${{ steps.inspect.output }}"}},
            }))
            glossary = root / ".ai-evo-prj/skills/catalog/recipe-input-glossary.yaml"
            glossary.write_text('version: "1.0"\ninputs:\n  mode:\n    type: string\n'
                                '    description: Execution mode.\n    choices: [fast, full]\n'
                                '  target:\n    type: string\n    description: Ref to inspect.\n', encoding="utf-8")
            work_before = {path.relative_to(root) for path in (root / ".ai-evo-work").rglob("*")}
            markdown = self.run_cli(root, "catalog", "describe", "recipe", "abc-recipe-flow")
            self.assertEqual(0, markdown.returncode, markdown.stderr)
            for expected in ("# abc-recipe-flow", "Coordinates an example command", "mode=\"<mode>\"",
                             "| mode | string | yes | — | fast, full | Execution mode. |"):
                self.assertIn(expected, markdown.stdout)
            plain = self.run_cli(root, "catalog", "describe", "cmd", "abc-inspect", "--format", "text")
            self.assertEqual(0, plain.returncode, plain.stderr)
            self.assertIn("- target (string; default: 'current'): Ref to inspect.", plain.stdout)
            self.assertNotIn("|---|", plain.stdout)
            discord = self.run_cli(root, "catalog", "describe", "recipe", "abc-recipe-flow",
                                   "--format", "discord")
            self.assertEqual(0, discord.returncode, discord.stderr)
            self.assertIn('Uso: `!abc-recipe-flow mode="<mode>"`', discord.stdout)
            self.assertIn("`mode` — obbligatorio · string · scelte: fast, full: Execution mode.",
                          discord.stdout)
            self.assertNotIn("|---|", discord.stdout)
            unknown = self.run_cli(root, "catalog", "describe", "cmd", "abc-recipe-flow")
            self.assertNotEqual(0, unknown.returncode)
            self.assertIn("unknown cmd", unknown.stderr)
            self.assertEqual(work_before, {path.relative_to(root) for path in
                                           (root / ".ai-evo-work").rglob("*")})

    def test_init_is_idempotent_for_matching_namespace_adapters_and_configuration(self):
        temporary, root = self.repository()
        with temporary:
            self.initialize(root, "codex", "claude")

            def snapshot() -> dict[str, tuple[str, int, bytes | str]]:
                observed = {}
                for path in root.rglob("*"):
                    relative = path.relative_to(root)
                    if relative.parts[0] == ".git":
                        continue
                    if path.is_symlink():
                        observed[str(relative)] = ("link", path.lstat().st_mtime_ns, os.readlink(path))
                    elif path.is_file():
                        observed[str(relative)] = ("file", path.stat().st_mtime_ns, path.read_bytes())
                return observed

            before = snapshot()
            result = self.run_cli(
                root, "workspace", "init", "--namespace", "abc",
                "--adapter", "claude", "--adapter", "codex",
            )
            self.assertEqual(0, result.returncode, result.stderr)
            self.assertIn("Already initialized", result.stdout)
            self.assertEqual(before, snapshot())

    def test_init_preserves_prelinked_private_work_area(self):
        temporary, root = self.repository()
        with temporary, tempfile.TemporaryDirectory(prefix="ai-evo-private-work.") as private:
            work = root / ".ai-evo-work"
            work.symlink_to(private, target_is_directory=True)
            self.initialize(root, "codex")
            self.assertTrue(work.is_symlink())
            self.assertEqual(Path(private), work.resolve())
            self.assertIn(".ai-evo-work", (root / ".gitignore").read_text())

    def test_init_rejects_mismatched_existing_initialization_without_modifying_it(self):
        temporary, root = self.repository()
        with temporary:
            self.initialize(root, "codex")
            config_path = root / ".ai-evo-skills.yaml"
            original = config_path.read_bytes()

            namespace = self.run_cli(
                root, "workspace", "init", "--namespace", "xyz", "--adapter", "codex",
            )
            self.assertNotEqual(0, namespace.returncode)
            self.assertIn("already initialized with namespace 'abc'; requested 'xyz'", namespace.stderr)
            self.assertEqual(original, config_path.read_bytes())

            adapters = self.run_cli(
                root, "workspace", "init", "--namespace", "abc", "--adapter", "claude",
            )
            self.assertNotEqual(0, adapters.returncode)
            self.assertIn("already initialized with adapters ['codex']; requested ['claude']", adapters.stderr)
            self.assertEqual(original, config_path.read_bytes())
            self.assertFalse((root / "CLAUDE.md").exists())

            changed = yaml.safe_load(original)
            changed["targets"][0]["enabled"] = False
            config_path.write_text(yaml.safe_dump(changed, sort_keys=False))
            changed_bytes = config_path.read_bytes()
            configuration = self.run_cli(
                root, "workspace", "init", "--namespace", "abc", "--adapter", "codex",
            )
            self.assertNotEqual(0, configuration.returncode)
            self.assertIn("configuration differs from the requested configuration", configuration.stderr)
            self.assertEqual(changed_bytes, config_path.read_bytes())

    def test_init_rejects_an_incomplete_matching_initialization_without_repairing_it(self):
        temporary, root = self.repository()
        with temporary:
            self.initialize(root, "codex")
            entrypoint = root / ".ai-evo-prj/entrypoint.md"
            entrypoint.unlink()
            result = self.run_cli(
                root, "workspace", "init", "--namespace", "abc", "--adapter", "codex",
            )
            self.assertNotEqual(0, result.returncode)
            self.assertIn("existing initialization is incomplete; refusing to modify", result.stderr)
            self.assertFalse(entrypoint.exists())

    def test_init_rejects_the_engine_checkout_as_current_project(self):
        with tempfile.TemporaryDirectory(prefix="ai-evo-test.") as directory:
            root = Path(directory)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            result = self.run_cli(root, "workspace", "init", "--namespace", "abc", "--adapter", "codex")
            self.assertNotEqual(0, result.returncode)
            self.assertIn("run init from the application Git worktree", result.stderr)

    def test_missing_entrypoint_is_invalid(self):
        temporary, root = self.repository()
        with temporary:
            self.initialize(root, "codex")
            (root / ".ai-evo-prj/entrypoint.md").unlink()
            result = self.run_cli(root, "catalog", "validate")
            self.assertNotEqual(0, result.returncode)
            self.assertIn("missing project entrypoint", result.stderr)

    def test_claude_entrypoint_does_not_need_to_reference_project_entrypoint(self):
        temporary, root = self.repository()
        with temporary:
            (root / "CLAUDE.md").write_text("# Existing Claude instructions\n")
            self.initialize(root, "claude")
            self.assertEqual(0, self.run_cli(root, "catalog", "validate").returncode)

    def test_codex_entrypoint_still_needs_to_reference_project_entrypoint(self):
        temporary, root = self.repository()
        with temporary:
            (root / "AGENTS.md").write_text("# Existing Codex instructions\n")
            result = self.run_cli(root, "workspace", "init", "--namespace", "abc", "--adapter", "codex")
            self.assertNotEqual(0, result.returncode)
            self.assertIn("existing file must reference .ai-evo-prj/entrypoint.md", result.stderr)

    def test_disabling_target_removes_managed_links(self):
        temporary, root = self.repository()
        with temporary:
            self.initialize(root, "codex", "claude")
            self.add_command(root)
            self.assertEqual(0, self.run_cli(root, "workspace", "publish").returncode)
            link = root / ".claude/skills/abc-inspect"
            self.assertTrue(link.is_symlink())
            config_path = root / ".ai-evo-skills.yaml"
            config = yaml.safe_load(config_path.read_text())
            next(target for target in config["targets"] if target["adapter"] == "claude")["enabled"] = False
            config_path.write_text(yaml.safe_dump(config, sort_keys=False))
            self.assertEqual(0, self.run_cli(root, "workspace", "publish").returncode)
            self.assertFalse(link.is_symlink())

    def test_nested_targets_are_rejected_without_changing_the_catalog(self):
        for reverse, alias in ((False, False), (True, False), (False, True)):
            with self.subTest(reverse=reverse, alias=alias):
                temporary, root = self.repository()
                with temporary:
                    self.initialize(root, 'codex', 'claude')
                    self.add_command(root)
                    if alias:
                        (root / '.shared').mkdir()
                        (root / '.alias').symlink_to('.shared', target_is_directory=True)
                    path = root / '.ai-evo-skills.yaml'
                    config = yaml.safe_load(path.read_text())
                    config['targets'][0]['path'] = '.shared'
                    config['targets'][1]['path'] = ('.alias' if alias else '.shared') + '/abc-inspect/tools'
                    if reverse:
                        config['targets'].reverse()
                    path.write_text(yaml.safe_dump(config))
                    for args in (('catalog', 'validate'), ('workspace', 'publish', '--dry-run'), ('workspace', 'publish',)):
                        result = self.run_cli(root, *args)
                        self.assertEqual(1, result.returncode, result.stdout)
                        self.assertIn('target paths must not overlap', result.stderr)
                    source = root / '.ai-evo-prj/skills/catalog/commands/abc-inspect'
                    self.assertEqual(['SKILL.md'], sorted(p.name for p in source.iterdir()))
                    self.assertEqual(VALID_COMMAND, (source / 'SKILL.md').read_text())
                    self.assertFalse(os.path.lexists(root / '.shared/abc-inspect'))

    def test_nested_targets_are_rejected_after_publication(self):
        temporary, root = self.repository()
        with temporary:
            self.initialize(root, 'codex', 'claude')
            self.add_command(root)
            path = root / '.ai-evo-skills.yaml'
            config = yaml.safe_load(path.read_text())
            config['targets'][0]['path'] = '.shared'
            path.write_text(yaml.safe_dump(config))
            self.assertEqual(0, self.run_cli(root, 'workspace', 'publish').returncode)
            config['targets'][1]['path'] = '.shared/abc-inspect/tools'
            path.write_text(yaml.safe_dump(config))
            for args in (('catalog', 'validate'), ('workspace', 'publish', '--dry-run'), ('workspace', 'publish',)):
                result = self.run_cli(root, *args)
                self.assertEqual(1, result.returncode, result.stdout)
                self.assertIn('target paths must not overlap', result.stderr)
            source = root / '.ai-evo-prj/skills/catalog/commands/abc-inspect'
            self.assertEqual(['SKILL.md'], sorted(p.name for p in source.iterdir()))
            self.assertEqual(VALID_COMMAND, (source / 'SKILL.md').read_text())
            self.assertTrue((root / '.shared/abc-inspect').is_symlink())
            self.assertTrue((root / '.claude/skills/abc-inspect').is_symlink())

    def test_equivalent_target_paths_fail_before_sync_writes(self):
        for alias in (".agents/./skills", ".agents/skills/", "alias/skills"):
            with self.subTest(alias=alias):
                temporary, root = self.repository()
                with temporary:
                    self.initialize(root, "codex", "claude")
                    self.add_command(root)
                    if alias.startswith("alias/"):
                        (root / ".agents").mkdir()
                        (root / "alias").symlink_to(root / ".agents", target_is_directory=True)
                    config_path = root / ".ai-evo-skills.yaml"
                    config = yaml.safe_load(config_path.read_text())
                    config["targets"][1]["path"] = alias
                    config_path.write_text(yaml.safe_dump(config))
                    for arguments in (("catalog", "validate"), ("workspace", "publish", "--dry-run"), ("workspace", "publish",)):
                        result = self.run_cli(root, *arguments)
                        self.assertNotEqual(0, result.returncode)
                        self.assertIn("target paths must be unique", result.stderr)
                    self.assertFalse((root / ".agents/skills").exists())
                    self.assertFalse((root / ".claude/skills").exists())

    def test_command_plan_enforces_restrictive_policy_without_delegation(self):
        temporary, root = self.repository()
        with temporary:
            self.initialize(root, "codex")
            self.add_command(root)
            result = self.run_cli(root, "runtime", "command", "plan", "abc-inspect", "--adapter", "codex")
            self.assertEqual(0, result.returncode, result.stderr)
            plan = json.loads(result.stdout)
            self.assertEqual("current", plan["application"]["mode"])
            self.assertEqual("stdin", plan["application"]["prompt_delivery"])
            arguments = plan["application"]["cli_arguments"]
            self.assertIn("read-only", arguments)
            self.assertIn("tools.web_search=false", arguments)

    def test_init_rejects_incompatible_entrypoint_without_partial_files(self):
        temporary, root = self.repository()
        with temporary:
            (root / "AGENTS.md").write_text("unrelated instructions\n")
            result = self.run_cli(root, "workspace", "init", "--namespace", "abc", "--adapter", "codex")
            self.assertNotEqual(0, result.returncode)
            self.assertFalse((root / ".ai-evo-skills.yaml").exists())
            self.assertFalse((root / ".ai-evo-prj").exists())

    def test_sync_refuses_unmanaged_collision(self):
        temporary, root = self.repository()
        with temporary:
            self.initialize(root, "codex")
            self.add_command(root)
            collision = root / ".agents/skills/abc-inspect"
            collision.parent.mkdir(parents=True)
            collision.write_text("unmanaged\n")
            result = self.run_cli(root, "workspace", "publish")
            self.assertNotEqual(0, result.returncode)
            self.assertEqual("unmanaged\n", collision.read_text())

    def test_validate_rejects_recipe_cycle(self):
        temporary, root = self.repository()
        with temporary:
            self.initialize(root, "codex")
            recipe = root / ".ai-evo-prj/skills/custom/recipes/abc-recipe-loop"
            recipe.mkdir(parents=True)
            (recipe / "SKILL.md").write_text(VALID_RECIPE_SKILL)
            (recipe / "recipe.yaml").write_text("""version: "1.0"
name: abc-recipe-loop
inputs: {}
steps:
  - id: recurse
    uses: abc-recipe-loop
outputs:
  result:
    value: "${{ steps.recurse.output }}"
""")
            result = self.run_cli(root, "catalog", "validate")
            self.assertNotEqual(0, result.returncode)
            self.assertIn("recipe cycle: abc-recipe-loop -> abc-recipe-loop", result.stderr)

    def test_malformed_child_inputs_report_validation_errors_without_traceback(self):
        for definition in ("broken", "null", "[]", "42"):
            with self.subTest(definition=definition):
                temporary, root = self.repository()
                with temporary:
                    self.initialize(root, "codex")
                    self.add_command(root)
                    command = root / ".ai-evo-prj/skills/catalog/commands/abc-inspect/SKILL.md"
                    command.write_text(VALID_COMMAND.replace(
                        "inputs: {}", f"inputs:\n  target: {definition}"
                    ))
                    recipe = root / ".ai-evo-prj/skills/catalog/recipes/abc-recipe-flow"
                    recipe.mkdir()
                    (recipe / "SKILL.md").write_text(VALID_FLOW_SKILL)
                    (recipe / "recipe.yaml").write_text(yaml.safe_dump({
                        "version": "1.0", "name": "abc-recipe-flow",
                        "inputs": {}, "steps": [{"id": "inspect", "uses": "abc-inspect"}],
                        "outputs": {"result": {"value": "${{ steps.inspect.output }}"}},
                    }))
                    for arguments in (
                        ("catalog", "validate"), ("workspace", "publish",),
                        ("runtime", "recipe", "plan", "abc-recipe-flow", "--adapter", "codex"),
                    ):
                        result = self.run_cli(root, *arguments)
                        self.assertNotEqual(0, result.returncode)
                        self.assertIn("target: definition must be a mapping", result.stderr)
                        self.assertNotIn("Traceback", result.stderr)
                    self.assertFalse((root / ".agents/skills").exists())

    def test_invalid_policy_value_types_report_errors_without_traceback(self):
        for dimension, original in (("workspace", "read-only"), ("network", "disabled")):
            for value in ("[]", "{}", "null", "true", "42"):
                with self.subTest(dimension=dimension, value=value):
                    temporary, root = self.repository()
                    with temporary:
                        self.initialize(root, "codex")
                        self.add_command(root)
                        command = root / ".ai-evo-prj/skills/catalog/commands/abc-inspect/SKILL.md"
                        command.write_text(VALID_COMMAND.replace(
                            f"{dimension}: {original}", f"{dimension}: {value}"
                        ))
                        result = self.run_cli(root, "catalog", "validate")
                        self.assertNotEqual(0, result.returncode)
                        self.assertIn("invalid execution-policy", result.stderr)
                        self.assertNotIn("Traceback", result.stderr)

    def test_invalid_nested_recipe_inputs_preserve_schema_diagnostics(self):
        for inputs in ([], None, "broken", 42, {"target": []}):
            with self.subTest(inputs=inputs):
                temporary, root = self.repository()
                with temporary:
                    self.initialize(root, "codex")
                    self.add_command(root)
                    for name, used, definitions in (
                        ("abc-recipe-flow", "abc-inspect", inputs),
                        ("abc-recipe-outer", "abc-recipe-flow", {}),
                    ):
                        recipe = root / ".ai-evo-prj/skills/catalog/recipes" / name
                        recipe.mkdir()
                        (recipe / "SKILL.md").write_text(VALID_FLOW_SKILL.replace("abc-recipe-flow", name))
                        (recipe / "recipe.yaml").write_text(yaml.safe_dump({
                            "version": "1.0", "name": name,
                            "inputs": definitions, "steps": [{"id": "run", "uses": used}],
                            "outputs": {"result": {"value": "${{ steps.run.output }}"}},
                        }))
                    for arguments in (
                        ("catalog", "validate"), ("workspace", "publish",),
                        ("runtime", "recipe", "plan", "abc-recipe-outer", "--adapter", "codex"),
                    ):
                        result = self.run_cli(root, *arguments)
                        self.assertNotEqual(0, result.returncode)
                        self.assertIn("recipe.yaml:inputs", result.stderr)
                        self.assertNotIn("Traceback", result.stderr)
                    self.assertFalse((root / ".agents/skills").exists())

    def test_step_executor_does_not_restrict_recipe_publication(self):
        temporary, root = self.repository()
        with temporary:
            self.initialize(root, "codex", "claude")
            self.add_command(root)
            recipe = root / ".ai-evo-prj/skills/catalog/recipes/abc-recipe-flow"
            recipe.mkdir(parents=True)
            (recipe / "SKILL.md").write_text(VALID_FLOW_SKILL)
            (recipe / "recipe.yaml").write_text("""version: "1.0"
name: abc-recipe-flow
inputs: {}
steps:
  - id: inspect
    uses: abc-inspect
    executor: claude
outputs:
  result:
    value: "${{ steps.inspect.output }}"
""")
            self.assertEqual(0, self.run_cli(root, "workspace", "publish").returncode)
            self.assertTrue((root / ".agents/skills/abc-recipe-flow").is_symlink())
            self.assertTrue((root / ".claude/skills/abc-recipe-flow").is_symlink())
            for adapter in ("codex", "claude"):
                planned = self.run_cli(root, "runtime", "recipe", "plan", "abc-recipe-flow", "--adapter", adapter)
                self.assertEqual(0, planned.returncode, planned.stderr)
                self.assertEqual("claude", json.loads(planned.stdout)["execution"]["steps"][0]["application"]["executor"])

    def test_recipe_references_are_validated_and_published_with_the_recipe(self):
        temporary, root = self.repository()
        with temporary:
            self.initialize(root, "codex")
            self.add_command(root)
            recipe = root / ".ai-evo-prj/skills/catalog/recipes/abc-recipe-flow"
            recipe.mkdir(parents=True)
            (recipe / "SKILL.md").write_text(VALID_FLOW_SKILL)
            (recipe / "recipe.yaml").write_text("""version: "1.0"
name: abc-recipe-flow
inputs: {}
steps:
  - id: inspect
    uses: abc-inspect
outputs:
  result:
    value: "${{ steps.inspect.output }}"
""")
            references = recipe / "references"
            (references / "nested").mkdir(parents=True)
            (references / "work-item.md").write_text("# Work item\n")
            (references / "nested/details.txt").write_text("details\n")

            self.assertEqual(0, self.run_cli(root, "catalog", "validate").returncode)
            self.assertEqual(0, self.run_cli(root, "workspace", "publish").returncode)
            published = root / ".agents/skills/abc-recipe-flow"
            self.assertTrue(published.is_symlink())
            self.assertEqual("# Work item\n", (published / "references/work-item.md").read_text())

            (recipe / "assets").mkdir()
            rejected = self.run_cli(root, "catalog", "validate")
            self.assertEqual(1, rejected.returncode, rejected.stdout)
            self.assertIn("may contain only SKILL.md, recipe.yaml and references/", rejected.stderr)
            (recipe / "assets").rmdir()

            (references / "outside").symlink_to(root / "AGENTS.md")
            rejected = self.run_cli(root, "catalog", "validate")
            self.assertEqual(1, rejected.returncode, rejected.stdout)
            self.assertIn("recipe reference entries may not be symbolic links", rejected.stderr)

    def test_command_is_published_to_every_enabled_adapter(self):
        temporary, root = self.repository()
        with temporary:
            self.initialize(root, "codex", "claude")
            self.add_command(root)
            self.assertEqual(0, self.run_cli(root, "workspace", "publish").returncode)
            self.assertTrue((root / ".agents/skills/abc-inspect").is_symlink())
            self.assertTrue((root / ".claude/skills/abc-inspect").is_symlink())

    def test_claude_read_only_policy_preserves_git_command_access(self):
        temporary, root = self.repository()
        with temporary:
            self.initialize(root, "codex", "claude")
            self.add_command(root)
            result = self.run_cli(root, "runtime", "command", "plan", "abc-inspect", "--adapter", "claude")
            self.assertEqual(0, result.returncode, result.stderr)
            arguments = json.loads(result.stdout)["application"]["cli_arguments"]
            self.assertIn("dontAsk", arguments)
            self.assertTrue(any("Bash(.ai-evo/bin/ai-evo-git-read *)" in argument for argument in arguments))
            self.assertNotIn("--restricted", arguments)
            application = json.loads(result.stdout)["application"]
            self.assertEqual("stdin", application["prompt_delivery"])
            self.assertTrue(application["policy_instructions"])

    def test_read_only_git_wrapper_rejects_git_output_options(self):
        status = subprocess.run(
            [str(ENGINE / "bin/ai-evo-git-read"), "status"],
            cwd=ENGINE,
            text=True,
            capture_output=True,
        )
        self.assertEqual(0, status.returncode, status.stderr)
        with tempfile.TemporaryDirectory(prefix="ai-evo-git-read-test.") as temporary:
            output = Path(temporary) / "forbidden"
            rejected = subprocess.run(
                [str(ENGINE / "bin/ai-evo-git-read"), "diff", f"--output={output}"],
                cwd=ENGINE,
                text=True,
                capture_output=True,
            )
            self.assertNotEqual(0, rejected.returncode)
            self.assertFalse(output.exists())

    def test_git_wrapper_does_not_run_configured_external_programs(self):
        temporary, root = self.repository()
        with temporary:
            def git(*arguments, input=None):
                return subprocess.run(
                    ["git", *arguments], cwd=root, input=input,
                    text=True, capture_output=True, check=True,
                ).stdout.strip()

            marker = root / "unexpected-write"
            helper = root / "external-helper"
            helper.write_text("#!/bin/sh\ntouch unexpected-write\nexit 1\n")
            helper.chmod(0o755)
            tree = git("mktree", input="")
            commit = (
                f"tree {tree}\n"
                "author Test <test@example.test> 1700000000 +0000\n"
                "committer Test <test@example.test> 1700000000 +0000\n"
                "gpgsig -----BEGIN PGP SIGNATURE-----\n \n"
                " ZmFrZQ==\n -----END PGP SIGNATURE-----\n\nTest\n"
            )
            oid = git("hash-object", "-t", "commit", "-w", "--stdin", input=commit)
            git("update-ref", "HEAD", oid)
            git("config", "log.showSignature", "true")
            git("config", "gpg.program", str(helper))
            git("config", "core.fsmonitor", str(helper))
            for operation in (("log",), ("show", "HEAD"), ("status",)):
                with self.subTest(operation=operation):
                    result = subprocess.run(
                        [str(ENGINE / "bin/ai-evo-git-read"), *operation],
                        cwd=root, text=True, capture_output=True,
                    )
                    self.assertEqual(0, result.returncode, result.stderr)
                    self.assertFalse(marker.exists(), result.stderr)

    def test_git_wrapper_disables_clean_and_process_filters(self):
        for driver in ("clean", "process"):
            with self.subTest(driver=driver):
                temporary, root = self.repository()
                with temporary:
                    def git(*arguments):
                        return subprocess.run(
                            ["git", *arguments], cwd=root, text=True,
                            capture_output=True, check=True,
                        )

                    git("config", "user.name", "Test")
                    git("config", "user.email", "test@example.test")
                    (root / ".gitattributes").write_text("data.txt filter=custom\n")
                    (root / "data.txt").write_text("original\n")
                    git("add", ".gitattributes", "data.txt")
                    git("commit", "-qm", "Initial")
                    helper = root / "filter-helper"
                    helper.write_text("#!/bin/sh\ntouch unexpected-write\ncat\n")
                    helper.chmod(0o755)
                    included = root / "filters.config"
                    included.write_text(
                        f'[filter "custom"]\n{driver} = {helper}\nrequired = true\n'
                    )
                    git("config", "include.path", str(included))
                    (root / "data.txt").write_text("changed content\n")
                    for operation in ("diff", "status"):
                        result = subprocess.run(
                            [str(ENGINE / "bin/ai-evo-git-read"), operation],
                            cwd=root, text=True, capture_output=True,
                        )
                        self.assertEqual(0, result.returncode, result.stderr)
                        self.assertIn("data.txt", result.stdout)
                        if operation == "diff":
                            self.assertIn("+changed content", result.stdout)
                        self.assertFalse((root / "unexpected-write").exists())

    def test_init_reuses_shared_project_configuration_across_worktrees(self):
        with tempfile.TemporaryDirectory(prefix="ai-evo-shared-test.") as temporary:
            base = Path(temporary)
            project = base / "project-specs"
            project.mkdir()
            repositories = []
            for name in ("first", "second"):
                root = base / name
                root.mkdir()
                subprocess.run(["git", "init", "-q"], cwd=root, check=True)
                (root / ".ai-evo").symlink_to(ENGINE, target_is_directory=True)
                (root / ".ai-evo-prj").symlink_to(project, target_is_directory=True)
                repositories.append(root)
            self.initialize(repositories[0], "codex")
            profile = project / "skills/config/effort-profiles/abc-default.yaml"
            original = profile.read_text()
            self.initialize(repositories[1], "codex")
            self.assertEqual(original, profile.read_text())
            self.assertEqual(0, self.run_cli(repositories[1], "catalog", "validate").returncode)

    def test_published_recipe_rejects_a_disabled_step_executor(self):
        temporary, root = self.repository()
        with temporary:
            self.initialize(root, "codex", "claude")
            self.add_command(root)
            recipe = root / ".ai-evo-prj/skills/catalog/recipes/abc-recipe-flow"
            recipe.mkdir(parents=True)
            (recipe / "SKILL.md").write_text(VALID_FLOW_SKILL)
            (recipe / "recipe.yaml").write_text("""version: "1.0"
name: abc-recipe-flow
inputs: {}
steps:
  - id: inspect
    uses: abc-inspect
    executor: claude
outputs:
  result:
    value: "${{ steps.inspect.output }}"
""")
            config_path = root / ".ai-evo-skills.yaml"
            config = yaml.safe_load(config_path.read_text())
            next(target for target in config["targets"] if target["adapter"] == "claude")["enabled"] = False
            config_path.write_text(yaml.safe_dump(config, sort_keys=False))
            result = self.run_cli(root, "catalog", "validate")
            self.assertNotEqual(0, result.returncode)
            self.assertIn("requires disabled adapter claude", result.stderr)
            self.assertNotEqual(0, self.run_cli(root, "workspace", "publish").returncode)
            self.assertFalse((root / ".agents/skills/abc-recipe-flow").exists())

    def test_validate_ignores_unconfigured_adapter_files(self):
        with tempfile.TemporaryDirectory(prefix="ai-evo-adapter-test.") as temporary:
            base = Path(temporary)
            engine = base / "engine"
            shutil.copytree(
                ENGINE,
                engine,
                symlinks=True,
                ignore=shutil.ignore_patterns(".git", ".venv", "__pycache__"),
            )
            (engine / "adapters/unused.yaml").write_text('version: "1.0"\nid: unused\n')
            root = base / "repository"
            root.mkdir()
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            (root / ".ai-evo").symlink_to(engine, target_is_directory=True)
            self.initialize(root, "codex")
            self.assertEqual(0, self.run_cli(root, "catalog", "validate").returncode)

    def test_configured_adapter_rejects_invalid_prompt_delivery(self):
        with tempfile.TemporaryDirectory(prefix="ai-evo-adapter-test.") as temporary:
            base = Path(temporary)
            engine = base / "engine"
            shutil.copytree(
                ENGINE,
                engine,
                symlinks=True,
                ignore=shutil.ignore_patterns(".git", ".venv", "__pycache__"),
            )
            adapter = engine / "adapters/codex.yaml"
            adapter.write_text(adapter.read_text().replace("prompt-delivery: stdin", "prompt-delivery: invalid"))
            root = base / "repository"
            root.mkdir()
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            (root / ".ai-evo").symlink_to(engine, target_is_directory=True)
            result = self.run_cli(root, "workspace", "init", "--namespace", "abc", "--adapter", "codex")
            self.assertNotEqual(0, result.returncode)
            self.assertIn("prompt-delivery", result.stderr)

    def test_command_uses_only_configured_current_adapter(self):
        temporary, root = self.repository()
        with temporary:
            self.initialize(root, "codex")
            self.add_command(root)
            self.assertEqual(0, self.run_cli(root, "catalog", "validate").returncode)
            self.assertEqual(0, self.run_cli(root, "workspace", "publish").returncode)
            self.assertTrue((root / ".agents/skills/abc-inspect").is_symlink())
            result = self.run_cli(root, "runtime", "command", "plan", "abc-inspect", "--adapter", "codex")
            self.assertEqual(0, result.returncode, result.stderr)
            self.assertEqual("codex", json.loads(result.stdout)["application"]["executor"])

    def test_validate_rejects_symbolic_skill_directories(self):
        temporary, root = self.repository()
        with temporary, tempfile.TemporaryDirectory(prefix="ai-evo-outside-test.") as outside:
            self.initialize(root, "codex")
            external = Path(outside) / "abc-inspect"
            external.mkdir()
            (external / "SKILL.md").write_text(VALID_COMMAND)
            catalog = root / ".ai-evo-prj/skills/catalog/commands"
            (catalog / "abc-inspect").symlink_to(external, target_is_directory=True)
            result = self.run_cli(root, "catalog", "validate")
            self.assertNotEqual(0, result.returncode)
            self.assertIn("skill directories may not be symbolic links", result.stderr)
            self.assertNotEqual(0, self.run_cli(root, "workspace", "publish").returncode)
            self.assertFalse((root / ".agents/skills/abc-inspect").exists())

    def test_symbolic_skill_files_fail_without_removing_published_links(self):
        for broken in (False, True):
            with self.subTest(broken=broken):
                temporary, root = self.repository()
                with temporary:
                    self.initialize(root, "codex")
                    self.add_command(root)
                    self.assertEqual(0, self.run_cli(root, "workspace", "publish").returncode)
                    published = root / ".agents/skills/abc-inspect"
                    original_target = os.readlink(published)
                    skill = root / ".ai-evo-prj/skills/catalog/commands/abc-inspect/SKILL.md"
                    external = root / "external.md"
                    if not broken:
                        external.write_text(skill.read_text())
                    skill.unlink()
                    skill.symlink_to(external)
                    for operation in (("catalog", "validate"), ("workspace", "publish")):
                        result = self.run_cli(root, *operation)
                        self.assertNotEqual(0, result.returncode)
                        self.assertIn("skill files may not be symbolic links", result.stderr)
                    self.assertEqual(original_target, os.readlink(published))

    def test_validate_rejects_symbolic_catalog_directories(self):
        temporary, root = self.repository()
        with temporary, tempfile.TemporaryDirectory(prefix="ai-evo-catalog-test.") as outside:
            self.initialize(root, "codex")
            commands = root / ".ai-evo-prj/skills/catalog/commands"
            commands.rmdir()
            commands.symlink_to(Path(outside), target_is_directory=True)
            result = self.run_cli(root, "catalog", "validate")
            self.assertNotEqual(0, result.returncode)
            self.assertIn("canonical skill directory", result.stderr)

    def test_create_rejects_names_used_in_other_skill_collections(self):
        cases = (
            ("catalog/recipes", ("recipe", "inspect")),
            ("catalog/recipes", ("recipe", "inspect", "--catalog")),
            ("catalog/recipes", ("recipe", "flow")),
            ("custom/recipes", ("recipe", "flow", "--catalog")),
        )
        for collection, arguments in cases:
            with self.subTest(collection=collection, arguments=arguments):
                temporary, root = self.repository()
                with temporary:
                    self.initialize(root, "codex")
                    self.add_command(root)
                    skills = root / ".ai-evo-prj/skills"
                    collision_command = skills / "catalog/commands/abc-recipe-inspect"
                    collision_command.mkdir()
                    (collision_command / "SKILL.md").write_text(VALID_COMMAND.replace("abc-inspect", "abc-recipe-inspect"))
                    recipe = skills / collection / "abc-recipe-flow"
                    recipe.mkdir()
                    (recipe / "SKILL.md").write_text(VALID_FLOW_SKILL)
                    (recipe / "recipe.yaml").write_text(yaml.safe_dump({
                        "version": "1.0", "name": "abc-recipe-flow",
                        "inputs": {}, "steps": [{"id": "run", "uses": "abc-inspect"}],
                        "outputs": {"result": {"value": "${{ steps.run.output }}"}},
                    }))
                    def snapshot():
                        return {
                            str(path.relative_to(skills)): path.read_bytes() if path.is_file() else None
                            for path in skills.rglob("*")
                        }
                    before = snapshot()
                    result = self.run_cli(root, "catalog", "create", *arguments)
                    self.assertNotEqual(0, result.returncode)
                    self.assertIn("already used", result.stderr)
                    self.assertEqual(before, snapshot())
                    self.assertEqual(0, self.run_cli(root, "catalog", "validate").returncode)
                    self.assertEqual(0, self.run_cli(root, "catalog", "create", "recipe", "fresh").returncode)

    def test_create_reads_every_template_before_writing(self):
        with tempfile.TemporaryDirectory(prefix="ai-evo-create-test.") as temporary:
            base = Path(temporary)
            engine = base / "engine"
            shutil.copytree(
                ENGINE,
                engine,
                symlinks=True,
                ignore=shutil.ignore_patterns(".git", ".venv", "__pycache__"),
            )
            root = base / "repository"
            root.mkdir()
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            (root / ".ai-evo").symlink_to(engine, target_is_directory=True)
            self.initialize(root, "codex")
            (engine / "templates/skills/recipe.tpl.yaml").unlink()
            result = self.run_cli(root, "catalog", "create", "recipe", "flow")
            self.assertNotEqual(0, result.returncode)
            self.assertFalse((root / ".ai-evo-prj/skills/custom/recipes/abc-recipe-flow").exists())

    def test_recipe_plan_uses_typed_step_output_references(self):
        temporary, root = self.repository()
        with temporary:
            self.initialize(root, "codex")
            command = VALID_COMMAND.replace(
                "inputs: {}",
                "inputs:\n  value:\n    description: Value to inspect.\n    default: initial",
            )
            path = root / ".ai-evo-prj/skills/catalog/commands/abc-inspect/SKILL.md"
            path.parent.mkdir(parents=True)
            path.write_text(command)
            recipe = root / ".ai-evo-prj/skills/catalog/recipes/abc-recipe-flow"
            recipe.mkdir(parents=True)
            (recipe / "SKILL.md").write_text(VALID_FLOW_SKILL)
            (recipe / "recipe.yaml").write_text("""version: "1.0"
name: abc-recipe-flow
inputs: {}
steps:
  - id: first
    uses: abc-inspect
  - id: second
    uses: abc-inspect
    with:
      value: "${{ steps.first.output }}"
outputs:
  result:
    value: "${{ steps.second.output }}"
""")
            result = self.run_cli(root, "runtime", "recipe", "plan", "abc-recipe-flow", "--adapter", "codex")
            self.assertEqual(0, result.returncode, result.stderr)
            plan = json.loads(result.stdout)
            reference = {"type": "ai-evo-step-output", "step": "first"}
            self.assertEqual(reference, plan["execution"]["steps"][1]["with"]["value"])
            self.assertEqual(
                {"type": "ai-evo-step-output", "step": "second"}, plan["result"]
            )

    def test_init_preflights_structural_collisions(self):
        temporary, root = self.repository()
        with temporary:
            project = root / ".ai-evo-prj"
            project.mkdir()
            (project / "skills").write_text("collision\n")
            result = self.run_cli(root, "workspace", "init", "--namespace", "abc", "--adapter", "codex")
            self.assertNotEqual(0, result.returncode)
            self.assertFalse((project / "entrypoint.md").exists())
            self.assertFalse((project / "README.md").exists())
            self.assertFalse((root / ".ai-evo-skills.yaml").exists())

    def test_init_rejects_project_subdirectories_that_escape_through_symlinks(self):
        temporary, root = self.repository()
        with temporary, tempfile.TemporaryDirectory(prefix="ai-evo-init-outside-test.") as outside:
            project = root / ".ai-evo-prj"
            project.mkdir()
            (project / "skills").symlink_to(Path(outside), target_is_directory=True)
            result = self.run_cli(root, "workspace", "init", "--namespace", "abc", "--adapter", "codex")
            self.assertNotEqual(0, result.returncode)
            self.assertIn("resolves outside the project area", result.stderr)
            self.assertFalse((project / "entrypoint.md").exists())
            self.assertFalse((root / ".ai-evo-skills.yaml").exists())

    def test_init_rolls_back_when_a_late_write_fails(self):
        temporary, root = self.repository()
        with temporary:
            project = root / ".ai-evo-prj"
            project.mkdir()
            project_ignore = project / ".gitignore"
            project_ignore.write_text("existing\n")
            project_ignore.chmod(0o400)
            try:
                result = self.run_cli(root, "workspace", "init", "--namespace", "abc", "--adapter", "codex")
            finally:
                project_ignore.chmod(0o600)
            self.assertNotEqual(0, result.returncode)
            self.assertEqual("existing\n", project_ignore.read_text())
            self.assertFalse((project / "entrypoint.md").exists())
            self.assertFalse((root / "AGENTS.md").exists())
            self.assertFalse((root / ".ai-evo-skills.yaml").exists())
            self.assertFalse((root / ".ai-evo-work").exists())
            self.assertFalse((root / ".gitignore").exists())

    def test_agent_skills_compatibility_field_is_validated(self):
        temporary, root = self.repository()
        with temporary:
            self.initialize(root, "codex")
            self.add_command(root)
            skill = root / ".ai-evo-prj/skills/catalog/commands/abc-inspect/SKILL.md"
            skill.write_text(skill.read_text().replace(
                "description: Inspect a target and report the result.",
                "description: Inspect a target and report the result.\ncompatibility: Requires Git.",
            ))
            self.assertEqual(0, self.run_cli(root, "catalog", "validate").returncode)
            skill.write_text(skill.read_text().replace("compatibility: Requires Git.", "compatibility: [Git]"))
            result = self.run_cli(root, "catalog", "validate")
            self.assertNotEqual(0, result.returncode)
            self.assertIn("compatibility must be a non-empty string", result.stderr)


if __name__ == "__main__":
    unittest.main()
