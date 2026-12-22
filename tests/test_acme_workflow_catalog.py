from __future__ import annotations

import hashlib
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import test_cli as fixtures
import jsonschema
import yaml
from ai_evo_skills.conversation_context import ConversationContexts
from ai_evo_skills.conversation_setup import _catalog_commands
from ai_evo_skills.conversation_skill_catalog import project_handoff_skill
from ai_evo_skills.conversation_workflow_actions import inspect as inspect_workflow_actions, revalidate as revalidate_workflow_actions
from ai_evo_skills.conversation_models import ConversationError


EXAMPLE = fixtures.ENGINE / "examples/acme"
CATALOG = EXAMPLE / "catalog"
SCRIPTS = EXAMPLE / "scripts"


def load_extensionless(name: str, path: Path):
    loader = SourceFileLoader(name, str(path))
    spec = spec_from_loader(loader.name, loader)
    assert spec is not None
    module = module_from_spec(spec)
    loader.exec_module(module)
    return module


class AcmeWorkflowCatalogTest(unittest.TestCase):
    def test_conversation_starter_maps_existing_catalog_roles(self) -> None:
        index = yaml.safe_load((EXAMPLE / "conversation-routing.example.yaml").read_text())
        self.assertEqual(1, index["schema_version"])
        # The bundled 00 has no managed dialogue/create/recover phases. Keep
        # it off the conversational route until its project contract exists.
        self.assertNotIn("issue_creation", index["handoffs"])
        for name in index["commands"].values():
            self.assertTrue((CATALOG / "commands" / name / "SKILL.md").is_file(), name)
        self.assertTrue((EXAMPLE / index["supervisor_control_script"]).is_file())
        self.assertEqual(1, index["context_probe_protocol"])
        probe = EXAMPLE / index["context_probe_script"]
        self.assertTrue(probe.is_file())
        self.assertTrue(os.access(probe, os.X_OK))
        handoff = index["handoffs"]["implementation_plan"]
        self.assertEqual("cmd", handoff["kind"])
        self.assertTrue((CATALOG / "commands" / handoff["name"] / "SKILL.md").is_file())
        base = index["handoffs"]["issue_base_record"]
        self.assertEqual("cmd", base["kind"])
        self.assertTrue((CATALOG / "commands" / base["name"] / "SKILL.md").is_file())
        plan_skill = (CATALOG / "commands/acme-cmd-report-github-issue-implementation-plan/SKILL.md").read_text()
        self.assertIn("literal `not set`", plan_skill)
        self.assertNotIn("`da definire`", plan_skill)

    def test_codex_role_targets_exist_and_remote_example_fails_closed(self) -> None:
        config = yaml.safe_load((EXAMPLE / "config/execution-capabilities.yaml").read_text())
        recovery = config["skill_roles"]["recover_interrupted_implementation"]
        self.assertTrue((CATALOG / "commands" / recovery / "SKILL.md").is_file())
        script = SCRIPTS / config["script_roles"]["gated_github_effect"]
        self.assertTrue(script.is_file())
        self.assertTrue(os.access(script, os.X_OK))
        for operation in ("push-branch", "push-stack-branch", "pr-create", "pr-update", "pr-draft"):
            with self.subTest(operation=operation):
                result = subprocess.run((str(script), operation, '{"issue":42}'),
                                        text=True, capture_output=True, check=False)
                self.assertEqual(2, result.returncode)
                self.assertIn("before publication", result.stderr)

    def test_conversation_probe_requires_primary_configured_trunk_and_explicit_issue_choice(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            project = base / "project"
            project.mkdir()
            subprocess.run(("git", "init", "-q", "-b", "main", str(project)), check=True)
            subprocess.run(("git", "-C", str(project), "-c", "user.name=Test",
                            "-c", "user.email=test@example.test", "commit", "-q",
                            "--allow-empty", "-m", "initial"), check=True)
            catalog = base / "catalog"
            shutil.copytree(SCRIPTS, catalog / "scripts")
            shutil.copytree(CATALOG, catalog / "skills/catalog")
            config = catalog / "skills/config"
            config.mkdir(parents=True)
            (config / "acme-worktrees.yaml").write_text("current_trunk: main\n")
            (config / "conversation-routing.yaml").write_text((EXAMPLE / "conversation-routing.example.yaml").read_text())
            (config / "progression.yaml").write_text((EXAMPLE / "progression.example.yaml").read_text())
            worklog = base / "worklog"
            issue = worklog / "issue-42"
            issue.mkdir(parents=True)
            (issue / "issue-metadata.json").write_text(json.dumps({
                "schema_version": 1, "issue": 42, "repository": "owner/repo", "assignees": ["dev"]}))
            (project / ".ai-evo-prj").symlink_to(catalog, target_is_directory=True)
            (project / ".ai-evo-work").symlink_to(worklog, target_is_directory=True)
            self.assertEqual(("acme-cmd-discuss-github-issue",
                              "acme-cmd-supervise-github-issue-workflow",
                              "scripts/acme-supervisor-github-issue-workflow"),
                             _catalog_commands(project))
            self.assertEqual(("cmd", "acme-cmd-report-github-issue-implementation-plan"),
                             project_handoff_skill(project, "implementation_plan"))
            self.assertEqual(("cmd", "acme-cmd-record-github-issue-base"),
                             project_handoff_skill(project, "issue_base_record"))
            action = inspect_workflow_actions(project, project, 42)
            self.assertEqual("none", action["status"])
            self.assertEqual([], action["actions"])
            self.assertEqual(action, revalidate_workflow_actions(project, project, 42, action))
            with self.assertRaises(ConversationError):
                revalidate_workflow_actions(project, project, 42, {**action, "fingerprint": "0" * 64})
            contexts = ConversationContexts(project, worklog)
            self.assertEqual([{"context_id": "primary", "trunk_ref": "refs/heads/main",
                               "coordinator_root": str(project)}], contexts.candidates())
            self.assertEqual("none", contexts.evidence(42)["status"])
            self.assertIsNone(contexts.bound_issue(42))
            contexts.choose_issue(42, "primary", "dev", "cli")
            self.assertEqual(str(project), contexts.bound_issue(42)["coordinator_root"])
            subprocess.run(("git", "-C", str(project), "checkout", "-q", "-b", "feature"), check=True)
            self.assertEqual([], contexts.candidates())
            subprocess.run(("git", "-C", str(project), "checkout", "-q", "main"), check=True)
            self.assertEqual(str(project), contexts.bound_issue(42)["coordinator_root"])
            subprocess.run(("git", "-C", str(project), "checkout", "-q", "--detach"), check=True)
            self.assertEqual([], contexts.candidates())

    def test_catalog_validates_and_syncs_with_scripts_and_capabilities(self) -> None:
        case = fixtures.CliIntegrationTest()
        temporary, root = case.repository()
        with temporary:
            initialized = case.run_cli(
                root, "workspace", "init", "--namespace", "acme", "--adapter", "codex", "--adapter", "claude"
            )
            self.assertEqual(0, initialized.returncode, initialized.stderr)
            project = root / ".ai-evo-prj"
            shutil.copytree(CATALOG, project / "skills/catalog", dirs_exist_ok=True)
            shutil.copytree(SCRIPTS, project / "scripts", dirs_exist_ok=True)
            shutil.copytree(EXAMPLE / "config", project / "skills/config", dirs_exist_ok=True)
            for arguments in (("catalog", "validate"), ("workspace", "publish", "--dry-run"), ("workspace", "publish",)):
                result = case.run_cli(root, *arguments)
                self.assertEqual(0, result.returncode, result.stdout + result.stderr)
            plan_info = case.run_cli(root, "runtime", "command", "plan",
                                     "acme-cmd-report-github-issue-implementation-plan",
                                     "--adapter", "codex", "--conversation-origin", "--input", "issue=42")
            self.assertEqual(0, plan_info.returncode, plan_info.stderr)
            self.assertEqual("delegated", json.loads(plan_info.stdout)["application"]["mode"])
            delegated = case.run_cli(
                root, "runtime", "recipe", "plan", "acme-recipe-00-design-github-issue", "--adapter", "codex",
                "--input", "command_executor=claude", "--input", "problem_description=Test delegation",
                "--input", "worklog_session_name=issue-pending/attempt-01/00-design-attempt-01",
                "--input", 'worklog_session_input={"problem_description":"Test delegation"}',
            )
            self.assertEqual(0, delegated.returncode, delegated.stderr)
            plan = json.loads(delegated.stdout)
            self.assertEqual({'analysis', 'creation', 'closure'}, set(plan['flow']['areas']))
            self.assertEqual({'design_issue', 'create_issue', 'checkpoint_creation', 'save_result'},
                             {step for members in plan['flow']['areas'].values() for step in members})
            self.assertEqual(["claude"] * len(plan["execution"]["steps"]), [
                step["application"]["executor"] for step in plan["execution"]["steps"]
            ])

    def test_recipe_instructions_always_select_the_current_adapter(self) -> None:
        for path in (CATALOG / "recipes").glob("*/SKILL.md"):
            lines = [line for line in path.read_text(encoding="utf-8").splitlines() if "recipe plan" in line]
            for line in lines:
                with self.subTest(recipe=path.parent.name):
                    self.assertIn("--adapter <current-adapter>", line)

    def test_pr_submit_command_records_new_pull_request_activity(self) -> None:
        skill = (CATALOG / "commands/acme-cmd-submit-github-stack-prs/SKILL.md").read_text(encoding="utf-8")
        self.assertIn("--pull-request-url 'https://github.com/<owner>/<repo>/pull/<number>'", skill)
        self.assertIn("--note-id 'pull-request-<number>-published'", skill)
        self.assertIn("--status completed", skill)
        self.assertIn("Do not emit this note for an existing PR that was only updated", skill)

    def test_recipes_default_to_a_parameterized_executor(self) -> None:
        local_script_commands = {
            path.parent.name
            for path in (CATALOG / "commands").glob("*/SKILL.md")
            if yaml.safe_load(path.read_text().split("```yaml ai-evo-interface\n")[1].split("```")[0]).get("execution-policy", {}).get("capabilities", [""])[0].startswith("acme.")
        }
        for path in (CATALOG / "recipes").glob("*/recipe.yaml"):
            recipe = yaml.safe_load(path.read_text(encoding="utf-8"))
            with self.subTest(recipe=path.parent.name):
                self.assertEqual("current", json.loads((path.parent / recipe["input-schema"]).read_text())["properties"]["command_executor"]["default"])
                self.assertTrue(recipe["steps"])
                for step in recipe["steps"]:
                    kind = json.loads((CATALOG / "commands" / step["uses"] / "references/execution.json").read_text())["kind"]
                    expected = "claude" if step["uses"] in local_script_commands and kind == "ai" else "${{ inputs.command_executor }}"
                    self.assertEqual(expected, step["executor"], step["id"])

    def test_pending_worklog_roots_support_shared_worklog_symlinks(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory) / "application"
            shared_worklog = Path(directory) / "shared-worklog"
            workspace.mkdir()
            (workspace / ".ai-evo").mkdir()
            shared_worklog.mkdir()
            (workspace / ".ai-evo-work").symlink_to(shared_worklog, target_is_directory=True)
            session = shared_worklog / "issue-pending-2/attempt-01/00-design-attempt-01"
            session.mkdir(parents=True)
            (session / "create.json").write_text(
                json.dumps({"outcome": "succeeded", "output": '{"number":12603}'}), encoding="utf-8"
            )
            (session / "session.json").write_text(json.dumps({
                "recipe_name": "acme-recipe-00-design-github-issue", "status": "completed",
                "session_name": "issue-pending-2/attempt-01/00-design-attempt-01",
                "session_slug": "issue-pending-2/attempt-01/00-design-attempt-01",
                "entries": [{"step_name": "create_issue", "file": "create.json"}],
            }), encoding="utf-8")
            sys.path.insert(0, str(SCRIPTS))
            try:
                report = load_extensionless("acme_report_workflow", SCRIPTS / "acme-report-github-issue-workflow")
            finally:
                sys.path.pop(0)
            found = report.pending_creation_sessions(workspace, 12603)
            self.assertEqual([workspace / ".ai-evo-work/issue-pending-2/attempt-01/00-design-attempt-01"],
                             [item["path"] for item in found])
            promoted = report.promote_pending_creation(workspace, 12603, found[0])
            destination = workspace / ".ai-evo-work/issue-12603/attempt-01/00-design-attempt-01"
            self.assertEqual(destination, promoted["path"])
            self.assertEqual('{"number":12603}', json.loads((destination / "create.json").read_text())["output"])

    def test_pending_worklog_rejects_an_internal_symlink(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory) / "application"
            workspace.mkdir()
            (workspace / ".ai-evo").mkdir()
            pending = workspace / ".ai-evo-work/issue-pending"
            pending.mkdir(parents=True)
            (pending / "unexpected-link").symlink_to(Path(directory), target_is_directory=True)
            sys.path.insert(0, str(SCRIPTS))
            try:
                report = load_extensionless("acme_report_workflow_symlink", SCRIPTS / "acme-report-github-issue-workflow")
            finally:
                sys.path.pop(0)
            with self.assertRaisesRegex(SystemExit, "internal worklog parents cannot be a symbolic link"):
                report.pending_creation_sessions(workspace, 12603)

    def test_declared_project_capabilities_are_registered(self) -> None:
        capabilities = yaml.safe_load((EXAMPLE / "config/execution-capabilities.yaml").read_text(encoding="utf-8"))
        registered = set(capabilities["capabilities"])
        for path in (CATALOG / "commands").glob("*/SKILL.md"):
            text = path.read_text(encoding="utf-8")
            match = re.search(r"^  capabilities: \[([^]]*)\]$", text, flags=re.MULTILINE)
            if not match:
                continue
            for capability in (item.strip() for item in match.group(1).split(",")):
                if capability.startswith("acme."):
                    self.assertIn(capability, registered, path.parent.name)

    def test_resume_accepts_runtime_scalar_forms(self) -> None:
        sys.path.insert(0, str(SCRIPTS))
        try:
            resume = load_extensionless("acme_resume_workflow", SCRIPTS / "acme-resume-github-issue-workflow")
        finally:
            sys.path.pop(0)
        self.assertEqual((12603, False), resume.request('{"issue":"12603","publication_authorized":"false"}'))
        self.assertEqual((12603, True), resume.request('{"issue":12603,"publication_authorized":"true"}'))

    def test_ready_transition_is_recorded_without_rewriting_output(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / ".ai-evo").mkdir()
            output = '{"status":"ready"}\n'
            transition = {
                "status": "ready",
                "step": {
                    "uses": "acme-cmd-save-worklog-output",
                    "with": {
                        "session_name": "issue-12603/attempt-01/02-analyze-attempt-01",
                        "recipe_name": "acme-recipe-02-analyze-github-issue-code",
                        "session_input": '{"issue":"12603"}',
                        "step_name": "analyze_issue",
                        "source_name": "acme-cmd-analyze-github-issue-code",
                        "outcome": "succeeded",
                        "output": output,
                        "expected_output_sha256": hashlib.sha256(output.encode()).hexdigest(),
                        "error": "null",
                        "complete": "true",
                    },
                },
            }
            result = subprocess.run(
                [str(SCRIPTS / "acme-operation-output-worklog"), "record-from-transition"],
                cwd=root,
                input=json.dumps(transition),
                capture_output=True,
                text=True,
            )
            self.assertEqual(0, result.returncode, result.stderr)
            self.assertEqual(output, result.stdout)
            session = root / ".ai-evo-work/issue-12603/attempt-01/02-analyze-attempt-01"
            record = next(session.glob("[0-9]*.json"))
            self.assertEqual(output, json.loads(record.read_text(encoding="utf-8"))["output"])
            self.assertEqual("completed", json.loads((session / "session.json").read_text())["status"])

    def test_push_branch_helper_publishes_the_exact_implementation_commit(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            remote = base / "remote.git"
            root = base / "application"
            subprocess.run(["git", "init", "--bare", "-q", str(remote)], check=True)
            root.mkdir()
            subprocess.run(["git", "init", "-q", "-b", "main"], cwd=root, check=True)
            subprocess.run(["git", "config", "user.name", "Fixture"], cwd=root, check=True)
            subprocess.run(["git", "config", "user.email", "fixture@example.test"], cwd=root, check=True)
            (root / "file.txt").write_text("main\n", encoding="utf-8")
            (root / ".gitignore").write_text(".ai-evo-prj/\n", encoding="utf-8")
            subprocess.run(["git", "add", "file.txt", ".gitignore"], cwd=root, check=True)
            subprocess.run(["git", "commit", "-qm", "initial"], cwd=root, check=True)
            subprocess.run(["git", "remote", "add", "origin", str(remote)], cwd=root, check=True)
            project = root / ".ai-evo-prj"
            shutil.copytree(SCRIPTS, project / "scripts")
            shutil.copytree(EXAMPLE / "config", project / "skills/config")
            subprocess.run(["git", "switch", "-qc", "feature/layer"], cwd=root, check=True)
            (root / "file.txt").write_text("layer\n", encoding="utf-8")
            subprocess.run(["git", "commit", "-qam", "#12603 layer"], cwd=root, check=True)
            oid = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
            report = {
                "branch": "feature/layer",
                "parent_branch": "main",
                "base_branch": "main",
                "sequence": 0,
                "commits": [{"sha": oid, "subject": "#12603 layer"}],
            }
            result = subprocess.run(
                [str(project / "scripts/acme-git-local"), "push-branch", json.dumps({"implementation_report": report})],
                cwd=root,
                capture_output=True,
                text=True,
            )
            self.assertEqual(0, result.returncode, result.stderr)
            receipt = json.loads(result.stdout)
            schema_path = CATALOG / "commands/acme-cmd-push-git-stacked-branch/references/output.schema.json"
            jsonschema.Draft202012Validator(json.loads(schema_path.read_text())).validate(receipt)
            self.assertEqual(oid, receipt["local_oid"])
            self.assertEqual(oid, receipt["remote_oid"])
            remote_oid = subprocess.check_output(
                ["git", "--git-dir", str(remote), "rev-parse", "refs/heads/feature/layer"], text=True
            ).strip()
            self.assertEqual(oid, remote_oid)

    def test_commit_helper_can_commit_one_planned_subset(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            subprocess.run(["git", "init", "-q", "-b", "main"], cwd=root, check=True)
            subprocess.run(["git", "config", "user.name", "Fixture"], cwd=root, check=True)
            subprocess.run(["git", "config", "user.email", "fixture@example.test"], cwd=root, check=True)
            for name in ("first.txt", "second.txt"):
                (root / name).write_text("before\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=root, check=True)
            subprocess.run(["git", "commit", "-qm", "initial"], cwd=root, check=True)
            for name in ("first.txt", "second.txt"):
                (root / name).write_text("after\n", encoding="utf-8")
            inspected = subprocess.run(
                [str(SCRIPTS / "acme-git-local"), "inspect"], cwd=root, capture_output=True, text=True
            )
            self.assertEqual(0, inspected.returncode, inspected.stderr)
            plan = json.loads(inspected.stdout)
            plan.update({
                "status": "ready",
                "issue": 12603,
                "summary": "Commit first file",
                "risks": [],
                "missing_verifications": [],
                "message": "#12603 Commit first file\n\nKeep the second change for another commit.\n",
                "paths": ["first.txt"],
                "files": [item for item in plan["files"] if item["path"] == "first.txt"],
            })
            result = subprocess.run(
                [str(SCRIPTS / "acme-git-local"), "commit", json.dumps(plan)],
                cwd=root,
                capture_output=True,
                text=True,
            )
            self.assertEqual(0, result.returncode, result.stderr)
            changed = subprocess.check_output(["git", "status", "--short"], cwd=root, text=True)
            self.assertEqual(" M second.txt\n", changed)

    def test_commit_message_rejects_lines_stripped_by_git_comment_char(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            subprocess.run(["git", "init", "-q", "-b", "main"], cwd=root, check=True)
            subprocess.run(["git", "config", "core.commentChar", ";"], cwd=root, check=True)
            message = root / "message.txt"
            message.write_text(
                "#12603 Preserve commit title\n\nA valid line; with punctuation.\n; stripped by Git\n",
                encoding="utf-8",
            )
            rejected = subprocess.run(
                [str(SCRIPTS / "acme-git-commit-check"), "--message-file", str(message),
                 "--issue-number", "12603"],
                cwd=root,
                capture_output=True,
                text=True,
            )
            self.assertEqual(1, rejected.returncode)
            self.assertIn("Git comment character ';'", rejected.stdout)

            message.write_text(
                "#12603 Preserve commit title\n\nA valid line; with punctuation.\n",
                encoding="utf-8",
            )
            accepted = subprocess.run(
                [str(SCRIPTS / "acme-git-commit-check"), "--message-file", str(message),
                 "--issue-number", "12603"],
                cwd=root,
                capture_output=True,
                text=True,
            )
            self.assertEqual(0, accepted.returncode, accepted.stdout + accepted.stderr)

    def test_local_worktree_configuration_overrides_shared_roots(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "vms/application"
            root.mkdir(parents=True)
            subprocess.run(["git", "init", "-q", root], check=True)
            project = root / ".ai-evo-prj"
            shutil.copytree(SCRIPTS, project / "scripts")
            shutil.copytree(EXAMPLE / "config", project / "skills/config")
            (project / "acme-worktrees.local.yaml").write_text(
                'legacy_root: "./vms/application"\n', encoding="utf-8"
            )
            result = subprocess.run(
                [str(project / "scripts/acme-worktree-context"), "--field", "context"],
                cwd=root,
                capture_output=True,
                text=True,
            )
            self.assertEqual(0, result.returncode, result.stderr)
            self.assertEqual("legacy\n", result.stdout)


if __name__ == "__main__":
    unittest.main()
