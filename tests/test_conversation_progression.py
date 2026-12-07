from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import yaml

from ai_evo_skills.conversation_models import ConversationError
from ai_evo_skills.conversation_progress import station_progress
from ai_evo_skills.conversation_progression import load_progression
from ai_evo_skills.cli import EvoError, cmd_validate
from progression_fixture import write_progression


class ProgressionMappingTest(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.project = Path(temporary.name)
        write_progression(self.project)
        self.mapping = self.project / ".ai-evo-prj/skills/config/progression.yaml"

    def test_missing_or_invalid_mapped_recipe_is_explicit(self) -> None:
        self.mapping.unlink()
        with self.assertRaisesRegex(ConversationError, "progression mapping is missing"):
            load_progression(self.project)
        write_progression(self.project)
        recipe = self.project / ".ai-evo-prj/skills/catalog/recipes/demo-recipe-02-station/SKILL.md"
        recipe.unlink()
        with self.assertRaisesRegex(ConversationError, "mapped progression recipe is missing"):
            load_progression(self.project)

    def test_acme_example_maps_existing_catalog_recipes(self) -> None:
        example = Path(__file__).parents[1] / "examples/acme"
        self.mapping.write_text((example / "progression.example.yaml").read_text())
        recipes = self.project / ".ai-evo-prj/skills/catalog/recipes"
        for station in yaml.safe_load(self.mapping.read_text())["stations"]:
            for name in station["recipes"]:
                source = example / "catalog/recipes" / name / "SKILL.md"
                destination = recipes / name / "SKILL.md"
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_text(source.read_text())
        self.assertEqual("08", load_progression(self.project)["profiles"]["supervised-draft-prs"]["target"])

    def test_macro_area_requires_valid_station_reference_and_labels(self) -> None:
        write_progression(self.project, with_macro_areas=True)
        value = yaml.safe_load(self.mapping.read_text())
        value["stations"][4]["macro_area"] = "missing"
        self.mapping.write_text(yaml.safe_dump(value, sort_keys=False))
        with self.assertRaisesRegex(ConversationError, "invalid station"):
            load_progression(self.project)
        value["stations"][4]["macro_area"] = "development"
        value["macro_areas"]["development"]["label_it"] = ""
        self.mapping.write_text(yaml.safe_dump(value, sort_keys=False))
        with self.assertRaisesRegex(ConversationError, "invalid macro area"):
            load_progression(self.project)

    def test_catalog_validate_reports_invalid_progression(self) -> None:
        (self.project / ".ai-evo-prj/skills/catalog/recipes/demo-recipe-02-station/SKILL.md").unlink()
        context = SimpleNamespace(repo=self.project, skills=self.project / ".ai-evo-prj/skills")
        with patch("ai_evo_skills.cli.load_context", return_value=(context, [])):
            with self.assertRaisesRegex(EvoError, "mapped progression recipe is missing"):
                cmd_validate(None)

    def test_catalog_validate_requires_progression_for_conversations(self) -> None:
        self.mapping.unlink()
        (self.mapping.parent / "conversations.yaml").write_text("schema_version: 1\n")
        context = SimpleNamespace(repo=self.project, skills=self.project / ".ai-evo-prj/skills")
        with patch("ai_evo_skills.cli.load_context", return_value=(context, [])):
            with self.assertRaisesRegex(EvoError, "progression mapping is missing"):
                cmd_validate(None)

    def test_station_id_and_order_come_from_project_mapping(self) -> None:
        write_progression(self.project, with_macro_areas=True)
        value = yaml.safe_load(self.mapping.read_text())
        value["stations"][0]["id"] = "design"
        value["stations"][0]["session_prefix"] = "design-"
        value["stations"][1]["id"] = "refine"
        value["stations"][1]["session_prefix"] = "refine-"
        value["stations"][2]["id"] = "analysis"
        value["stations"][2]["session_prefix"] = "analysis-"
        value["stations"][1]["skip_when"]["completed"] = "analysis"
        self.mapping.write_text(yaml.safe_dump(value, sort_keys=False))
        issue = self.project / ".ai-evo-work/issue-42"
        run = issue / "supervisor/runs/run-001"
        run.mkdir(parents=True)
        (issue / "supervisor/state.json").write_text(json.dumps({
            "schema_version": 1, "issue": 42, "current_assignment": "run-001",
            "status": "completed", "profile": "supervised-draft-prs"}))
        (run / "assignment.json").write_text(json.dumps({
            "schema_version": 1, "issue": 42, "assignment_id": "run-001",
            "status": "completed", "profile": "supervised-draft-prs"}))
        (run / "run.json").write_text(json.dumps({
            "schema_version": 1, "assignment_id": "run-001", "status": "completed"}))
        session = issue / "attempt-01/analysis-work-attempt-01"
        session.mkdir(parents=True)
        (session / "session.json").write_text(json.dumps({
            "schema_version": 1, "session_name": "issue-42/attempt-01/analysis-work-attempt-01",
            "status": "completed", "entries": [{"complete": True, "outcome": "succeeded"}]}))
        report = station_progress(issue, 42, "en", project=self.project)
        self.assertIn("design·", report)
        self.assertIn("refine·", report)
        self.assertIn("analysis✓", report)
        self.assertIn("Macro area: design", report)
        self.assertIn("Macroarea: progettazione", station_progress(issue, 42, "it", project=self.project))
        self.assertIn("[█░░░░░░] 1/7 (14%)", report)
        breakdown = issue / "attempt-01/03-breakdown-attempt-01"
        breakdown.mkdir()
        (breakdown / "session.json").write_text(json.dumps({
            "schema_version": 1, "session_name": "issue-42/attempt-01/03-breakdown-attempt-01",
            "status": "completed", "entries": [{"complete": True, "outcome": "succeeded"}]}))
        self.assertIn("Macro area: development", station_progress(issue, 42, "en", project=self.project))


if __name__ == "__main__":
    unittest.main()
