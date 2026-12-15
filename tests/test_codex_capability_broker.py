from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from ai_evo_skills.codex_capability_broker import CodexCapabilityBroker
from ai_evo_skills.cli import EvoError, read_only_broker_argv


CLIENT = Path(__file__).resolve().parents[1] / "bin/ai-evo-capability"


class CodexCapabilityBrokerTest(unittest.TestCase):
    def test_read_only_broker_uses_scratch_as_only_codex_workspace(self) -> None:
        command = ["codex", "exec"]
        options = ["--sandbox", "read-only", "--ignore-user-config"]
        result = read_only_broker_argv(command, options, [*command, *options],
                                       Path("/tmp/private-broker"))
        self.assertEqual(["codex", "exec", "--sandbox", "workspace-write",
                          "--ignore-user-config", "-C", "/tmp/private-broker",
                          "--skip-git-repo-check"], result)
        with self.assertRaises(EvoError):
            read_only_broker_argv(command, options, [*command, "--sandbox", "workspace-write"],
                                  Path("/tmp/private-broker"))

    def test_project_capability_runs_only_in_assigned_worktree(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            worktree = root / "issue-worktree"
            worktree.mkdir()
            runner = root / "project-tool"
            runner.write_text("#!/bin/sh\nprintf '%s' \"$1\"\n")
            runner.chmod(0o755)
            with CodexCapabilityBroker(
                allowed={"demo.project-tool": (runner, "check", True)},
                roots=[root, worktree],
                capability_roots={"demo.project-tool": {worktree}},
                capability_timeouts={"demo.project-tool": 600},
            ) as broker:
                denied = broker._invoke({"capability": "demo.project-tool",
                                         "arguments": [], "cwd": str(root)})
                accepted = broker._invoke({"capability": "demo.project-tool",
                                           "arguments": [], "cwd": str(worktree)})
            self.assertEqual(2, denied["returncode"])
            self.assertEqual(0, accepted["returncode"])
            self.assertEqual("check", accepted["stdout"])

    def test_project_capability_requires_bound_issue(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            program = root / "project-tool"
            program.write_text("#!/bin/sh\nprintf '%s' \"$2\"\n")
            program.chmod(0o755)
            with CodexCapabilityBroker(
                allowed={"demo.project-tool": (program, "check", True)},
                roots=[root], bound_issue="42",
                capability_issue_options={"demo.project-tool": "--issue"},
            ) as broker:
                missing = broker._invoke({"capability": "demo.project-tool",
                                          "arguments": [], "cwd": str(root)})
                other = broker._invoke({"capability": "demo.project-tool",
                                        "arguments": ["--issue", "43"], "cwd": str(root)})
                accepted = broker._invoke({"capability": "demo.project-tool",
                                           "arguments": ["--issue", "42"], "cwd": str(root)})
            self.assertEqual(2, missing["returncode"])
            self.assertEqual(2, other["returncode"])
            self.assertEqual(0, accepted["returncode"])
            self.assertEqual("--issue", accepted["stdout"])

    def test_remote_effects_use_guarded_operations_and_bound_issue(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            effect = root / "effect"
            effect.write_text("#!/usr/bin/env python3\nimport sys\nprint(sys.argv[1])\n")
            effect.chmod(0o755)
            with CodexCapabilityBroker(
                allowed={"git.remote-write": (effect, "push-stack-branch", True),
                         "github.remote-write": (effect, "pr-effect", True)},
                roots=[root], bound_issue="42",
            ) as broker:
                env = {**os.environ, "AI_EVO_CAPABILITY_DIRECTORY": str(broker.directory)}

                def request(*arguments: str) -> subprocess.CompletedProcess[str]:
                    return subprocess.run([str(CLIENT), *arguments], cwd=root, env=env,
                                          text=True, capture_output=True, timeout=5)

                self.assertEqual("push-stack-branch", request(
                    "git.remote-write", '{"issue":42}').stdout.strip())
                self.assertEqual("pr-create", request(
                    "github.remote-write", "pr-create", '{"issue":42}').stdout.strip())
                self.assertEqual("pr-stack-link", request(
                    "github.remote-write", "pr-stack-link", '{"issue":42}').stdout.strip())
                self.assertEqual(2, request("github.remote-write", "pr-create", '{"issue":43}').returncode)
                self.assertEqual(2, request("github.remote-write", "pr-delete", '{"issue":42}').returncode)

    def test_recorded_decision_is_the_only_recipe_executable_from_discord_turn(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            decision = {"action": "execute-recipe", "issue": 42, "profile": "supervised-local",
                        "recipe": "abc-recipe", "inputs": {"issue": "42"}}
            decide = root / "decide"
            decide.write_text("#!/usr/bin/env python3\nimport json\nprint(json.dumps(" + repr(decision) + "))\n")
            decide.chmod(0o755)
            record = root / "record"
            record.write_text("#!/usr/bin/env python3\nimport json, sys\nfrom pathlib import Path\n"
                              "path = Path(sys.argv[sys.argv.index('--event') + 1])\n"
                              "event = json.loads(path.read_text())\npath.unlink()\n"
                              "print(json.dumps({'schema_version': 1, 'sequence': 1, "
                              "'recorded_at': '2026-12-07T23:25:41Z', 'event': event}))\n")
            record.chmod(0o755)
            event = root / "event.json"
            event.write_text(json.dumps(decision))
            calls = []
            with CodexCapabilityBroker(
                allowed={"demo.workflow-supervisor-decide": (decide, "decide", True),
                         "demo.workflow-supervisor-record": (record, "record", True)},
                roots=[root], bound_issue="42", bound_profile="supervised-local",
                capability_roles={"workflow_supervisor_decide": "demo.workflow-supervisor-decide",
                                  "workflow_supervisor_record": "demo.workflow-supervisor-record"},
                recipe_executor=lambda name, inputs: (calls.append((name, inputs)) or "done"),
            ) as broker:
                env = {**os.environ, "AI_EVO_CAPABILITY_DIRECTORY": str(broker.directory)}

                def request(*arguments: str) -> subprocess.CompletedProcess[str]:
                    return subprocess.run([str(CLIENT), *arguments], cwd=root, env=env,
                                          text=True, capture_output=True, timeout=5)

                unavailable = request("ai-evo.recipe-execute")
                self.assertEqual(2, unavailable.returncode)
                self.assertIn("no supervisor recipe decision was verified", unavailable.stderr)
                self.assertEqual(2, request("demo.git-prepare-branch", "{}").returncode)
                self.assertEqual(2, request("demo.workflow-supervisor-decide", "--issue", "43").returncode)
                self.assertEqual(0, request("demo.workflow-supervisor-decide", "--issue", "42",
                                            "--profile", "supervised-local").returncode)
                self.assertEqual(0, request("demo.workflow-supervisor-record", "--issue", "42",
                                            "--event", str(event)).returncode)
                result = request("ai-evo.recipe-execute")
                self.assertEqual(0, result.returncode, result.stderr)
                self.assertEqual("done", result.stdout)
                self.assertEqual([("abc-recipe", {"issue": "42"})], calls)
                rejected = request("ai-evo.recipe-execute")
                self.assertEqual(2, rejected.returncode)
                self.assertIn("no matching record receipt", rejected.stderr)

    def test_unrelated_record_receipt_cannot_authorize_recipe(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            decision = {"action": "execute-recipe", "issue": 42, "profile": "supervised-local",
                        "recipe": "abc-recipe", "inputs": {"issue": "42"}}
            decide = root / "decide"
            decide.write_text("#!/usr/bin/env python3\nimport json\nprint(json.dumps(" + repr(decision) + "))\n")
            decide.chmod(0o755)
            record = root / "record"
            record.write_text("#!/usr/bin/env python3\nimport json\n"
                              "print(json.dumps({'schema_version': 1, 'sequence': 1, "
                              "'recorded_at': '2026-12-07T23:25:41Z', "
                              "'event': {'action': 'execute-recipe', 'recipe': 'other'}}))\n")
            record.chmod(0o755)
            event = root / "event.json"
            event.write_text(json.dumps(decision))
            with CodexCapabilityBroker(
                allowed={"demo.workflow-supervisor-decide": (decide, "decide", True),
                         "demo.workflow-supervisor-record": (record, "record", True)},
                roots=[root], bound_issue="42", bound_profile="supervised-local",
                capability_roles={"workflow_supervisor_decide": "demo.workflow-supervisor-decide",
                                  "workflow_supervisor_record": "demo.workflow-supervisor-record"},
                recipe_executor=lambda name, inputs: "unexpected",
            ) as broker:
                env = {**os.environ, "AI_EVO_CAPABILITY_DIRECTORY": str(broker.directory)}

                def request(*arguments: str) -> subprocess.CompletedProcess[str]:
                    return subprocess.run([str(CLIENT), *arguments], cwd=root, env=env,
                                          text=True, capture_output=True, timeout=5)

                self.assertEqual(0, request("demo.workflow-supervisor-decide", "--issue", "42").returncode)
                self.assertEqual(0, request("demo.workflow-supervisor-record", "--issue", "42",
                                            "--event", str(event)).returncode)
                rejected = request("ai-evo.recipe-execute")
                self.assertEqual(2, rejected.returncode)
                self.assertIn("no matching record receipt", rejected.stderr)

    def test_project_prerequisite_role_checks_bound_issue(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            program = root / "record"
            program.write_text("#!/bin/sh\necho accepted\n")
            program.chmod(0o755)
            with CodexCapabilityBroker(
                allowed={"demo.issue-base-record": (program, "record", True)},
                roots=[root], bound_issue="42",
                capability_roles={"issue_base_record": "demo.issue-base-record"},
            ) as broker:
                rejected = broker._invoke({"capability": "demo.issue-base-record",
                                           "arguments": ['{"issue":43}'], "cwd": str(root)})
                accepted = broker._invoke({"capability": "demo.issue-base-record",
                                           "arguments": ['{"issue":42}'], "cwd": str(root)})
            self.assertEqual(2, rejected["returncode"])
            self.assertEqual(0, accepted["returncode"])


class PreparedSupervisorTransitionTest(unittest.TestCase):
    def test_combined_receipt_is_bound_single_use_and_never_replayed_after_pause(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);program=root/'prepare';payload=root/'result.json'
            decision={'action':'execute-recipe','issue':42,'profile':'local','recipe':'demo-recipe','inputs':{'issue':'42'}}
            value={'schema_version':1,'decision':decision,'result':None,'receipt':{
                'schema_version':1,'sequence':1,'recorded_at':'2026-12-15T12:00:00Z',
                'event':{'decision':decision,'assignment_id':'run-001','owner':'owner'}}}
            payload.write_text(json.dumps(value))
            program.write_text('#!/usr/bin/env python3\nfrom pathlib import Path\nprint(Path('+repr(str(payload))+').read_text())\n');program.chmod(0o755)
            calls=[]
            with CodexCapabilityBroker(allowed={'demo.prepare':(program,'prepare',True)},roots=[root],
                bound_issue='42',bound_profile='local',bound_owner='owner',
                capability_roles={'workflow_supervisor_prepare':'demo.prepare'},
                recipe_executor=lambda name,inputs:(calls.append(name) or '{"status":"paused","exit_code":3}')) as broker:
                args=['--issue','42','--profile','local','--owner','owner','--assignment-id','run-001']
                invoke=lambda name,arguments:broker._invoke({'capability':name,'arguments':arguments,'cwd':str(root)})
                self.assertEqual(0,invoke('demo.prepare',args)['returncode'])
                self.assertEqual(0,invoke('ai-evo.recipe-execute',[])['returncode'])
                self.assertEqual(2,invoke('ai-evo.recipe-execute',[])['returncode'])
                self.assertEqual(2,invoke('demo.prepare',args)['returncode'])
                self.assertEqual(['demo-recipe'],calls)
                value['receipt']['sequence']=2;value['receipt']['event']['owner']='foreign';payload.write_text(json.dumps(value))
                self.assertEqual(2,invoke('demo.prepare',args)['returncode'])
                self.assertEqual(2,invoke('ai-evo.recipe-execute',[])['returncode'])
                self.assertEqual(2,invoke('demo.prepare',[*args,'--owner','owner'])['returncode'])

    def test_host_exception_consumes_prepared_receipt(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary)
            def fail(*args):raise RuntimeError('uncertain remote effect')
            with CodexCapabilityBroker(allowed={},roots=[root],bound_issue='42',bound_profile='local',recipe_executor=fail) as broker:
                broker._decision={'action':'execute-recipe','issue':42,'profile':'local','recipe':'demo-recipe','inputs':{}}
                broker._decision_recorded=True
                self.assertEqual(2,broker._recipe([],root)['returncode'])
                self.assertIn('no matching record receipt',broker._recipe([],root)['stderr'])
