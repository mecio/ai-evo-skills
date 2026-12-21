"""The shared recipe entry validates project-owned inputs for both AI adapters."""
from __future__ import annotations

import json
import unittest

import yaml

import test_cli as fixtures
from ai_evo_skills.conversation_skill_runner import execute_resolved_recipe
from unittest.mock import patch
from pathlib import Path
from tempfile import TemporaryDirectory


class RecipeEntryTest(unittest.TestCase):
    repository = fixtures.CliIntegrationTest.repository
    initialize = fixtures.CliIntegrationTest.initialize
    run_cli = fixtures.CliIntegrationTest.run_cli
    add_command = fixtures.CliIntegrationTest.add_command

    def test_project_schema_applies_to_direct_and_conversation_plans(self):
        temporary, root = self.repository()
        with temporary:
            self.initialize(root, "codex", "claude")
            self.add_command(root)
            recipe = root / ".ai-evo-prj/skills/catalog/recipes/abc-recipe-flow"
            recipe.mkdir(parents=True)
            (recipe / "SKILL.md").write_text(fixtures.VALID_FLOW_SKILL)
            (recipe / "recipe.yaml").write_text(yaml.safe_dump({
                "version": "1.0", "name": "abc-recipe-flow",
                "input-schema": "references/input.schema.json",
                "steps": [{"id": "inspect", "uses": "abc-inspect"}],
                "outputs": {"result": {"value": "${{ steps.inspect.output }}"}},
            }), encoding="utf-8")
            (recipe / "references").mkdir()
            (recipe / "references/input.schema.json").write_text(json.dumps({
                "$schema": "https://json-schema.org/draft/2020-12/schema",
                "type": "object", "additionalProperties": False,
                "properties": {"mode": {"type": "string", "description": "Selected mode.", "enum": ["ready"]}},
                "required": ["mode"],
            }), encoding="utf-8")
            glossary = root / ".ai-evo-prj/skills/catalog/recipe-input-glossary.yaml"
            glossary.write_text(yaml.safe_dump({"version": "1.0", "inputs": {
                "mode": {"type": "string", "description": "Selected mode."}}}), encoding="utf-8")
            for adapter in ("codex", "claude"):
                for conversation in (False, True):
                    with self.subTest(adapter=adapter, conversation=conversation):
                        args = ("runtime", "recipe", "plan", "abc-recipe-flow", "--adapter", adapter)
                        if conversation:
                            args += ("--conversation-origin",)
                        accepted = self.run_cli(root, *args, "--input", "mode=ready")
                        self.assertEqual(0, accepted.returncode, accepted.stderr)
                        self.assertEqual("ready", json.loads(accepted.stdout)["execution"]["steps"][0]["input_checks"][0]["with"]["mode"])
                        rejected = self.run_cli(root, *args, "--input", "mode=unknown")
                        self.assertNotEqual(0, rejected.returncode)
                        self.assertIn("input schema violation", rejected.stderr)

    def test_conversation_runner_enters_the_same_planner(self):
        with TemporaryDirectory() as directory:
            def capture(arguments, **kwargs):
                self.assertEqual(("runtime", "recipe", "plan", "abc-recipe-flow",
                                  "--adapter", "claude", "--conversation-origin"), arguments[:7])
                self.assertEqual(("--input", "mode=ready"), arguments[7:])
                raise RuntimeError("plan entry observed")
            with patch("ai_evo_skills.conversation_skill_runner._call", side_effect=capture):
                with self.assertRaisesRegex(RuntimeError, "plan entry observed"):
                    execute_resolved_recipe("abc-recipe-flow", "claude", {"mode": "ready"},
                                            Path(directory), 10)
