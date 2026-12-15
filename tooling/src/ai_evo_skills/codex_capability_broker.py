"""One host-side capability boundary for a sandboxed Codex turn."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import threading
from typing import Callable, Mapping


READS = {
    "github.auth-status": "auth-status",
    "github.repo-view": "repo-view",
    "github.issue-view": "issue-view",
    "github.pr-list": "pr-list",
}
RECIPE_EXECUTE = "ai-evo.recipe-execute"
IDENTIFIER = re.compile(r"[0-9a-f]{32}\.json\Z")


class CodexCapabilityBroker:
    def __init__(self, *, allowed: Mapping[str, tuple[Path, str, bool]],
                 roots: list[Path], capability_roots: Mapping[str, set[Path]] | None = None,
                 capability_timeouts: Mapping[str, int] | None = None,
                 capability_issue_options: Mapping[str, str] | None = None,
                 recipe_executor: Callable[[str, dict[str, str]], str] | None = None,
                 bound_issue: str | None = None, bound_profile: str | None = None,
                 bound_owner: str | None = None,
                 capability_roles: Mapping[str, str] | None = None):
        self.allowed = dict(allowed)
        self.roots = {root.resolve(strict=True) for root in roots}
        self.capability_roots = {name: {root.resolve(strict=True) for root in paths}
                                 for name, paths in (capability_roots or {}).items()}
        self.capability_timeouts = dict(capability_timeouts or {})
        self.capability_issue_options = dict(capability_issue_options or {})
        self.recipe_executor = recipe_executor
        self.bound_issue = bound_issue
        self.bound_profile = bound_profile
        self.bound_owner = bound_owner
        self.capability_roles = dict(capability_roles or {})
        self._decision: dict | None = None
        self._decision_recorded = False
        self._prepared_receipts: set[tuple[str, int]] = set()
        self._temporary = tempfile.TemporaryDirectory(prefix="ai-evo-codex-cap-", dir="/tmp")
        self.directory = Path(self._temporary.name)
        (self.directory / "requests").mkdir(mode=0o700)
        (self.directory / "responses").mkdir(mode=0o700)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)

    def __enter__(self) -> "CodexCapabilityBroker":
        self._thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._stop.set()
        self._thread.join(timeout=3)
        self._temporary.cleanup()

    @staticmethod
    def _error(message: str) -> dict[str, object]:
        return {"returncode": 2, "stdout": "", "stderr": f"error: {message}\n"}

    def _recipe(self, arguments: list[str], cwd: Path) -> dict[str, object]:
        if arguments or self.recipe_executor is None or cwd not in self.roots:
            return self._error("recipe execution is not available in this context")
        if not isinstance(self._decision, dict):
            return self._error("no supervisor recipe decision was verified")
        if not self._decision_recorded:
            return self._error("supervisor recipe decision has no matching record receipt")
        decision = self._decision
        name, inputs = decision.get("recipe"), decision.get("inputs")
        if (decision.get("action") != "execute-recipe" or not isinstance(name, str)
                or str(decision.get("issue")) != self.bound_issue
                or decision.get("profile") != self.bound_profile
                or not isinstance(inputs, dict) or any(not isinstance(key, str)
                or not isinstance(value, str) for key, value in inputs.items())):
            return self._error("recorded decision is not an executable recipe")
        self._decision_recorded = False
        try:
            output = self.recipe_executor(name, inputs)
            return {"returncode": 0, "stdout": output, "stderr": ""}
        except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
            return self._error(f"recipe execution failed: {exc}")

    def _invoke(self, request: object) -> dict[str, object]:
        if not isinstance(request, dict) or set(request) != {"capability", "arguments", "cwd"}:
            return self._error("invalid capability request")
        name, arguments, raw_cwd = (request[key] for key in ("capability", "arguments", "cwd"))
        if (not isinstance(name, str) or not isinstance(raw_cwd, str)
                or not isinstance(arguments, list) or len(arguments) > 32
                or any(not isinstance(value, str) or len(value) > 65536 for value in arguments)):
            return self._error("invalid capability request")
        try:
            cwd = Path(raw_cwd).resolve(strict=True)
            if cwd not in self.roots:
                return self._error("cwd is not an assigned checkout")
            if name == RECIPE_EXECUTE:
                return self._recipe(arguments, cwd)
            if name not in self.allowed:
                return self._error("capability not granted")
            if name in self.capability_roots and cwd not in self.capability_roots[name]:
                return self._error("capability cwd differs from its assigned worktree")
            issue_option = self.capability_issue_options.get(name)
            if issue_option is not None and self.bound_issue is not None:
                if arguments.count(issue_option) != 1:
                    return self._error("capability requires one bound issue option")
                position = arguments.index(issue_option) + 1
                if position >= len(arguments) or arguments[position] != self.bound_issue:
                    return self._error("capability issue differs from the active turn")
            guarded_suffixes = (".workflow-supervisor-decide", ".workflow-supervisor-record",
                                ".workflow-supervisor-claim", ".workflow-supervisor-release",
                                ".workflow-supervisor-prepare", ".workflow-supervisor-inspect-transition",
                                ".issue-base-record", ".implementation-readiness-record")
            if name.endswith(guarded_suffixes) and name not in self.capability_roles.values():
                return self._error(f"project capability role mapping is missing for {name}")
            workflow_roles = {self.capability_roles.get(role) for role in
                              ("workflow_supervisor_decide", "workflow_supervisor_record",
                               "workflow_supervisor_claim", "workflow_supervisor_release",
                               "workflow_supervisor_prepare", "workflow_supervisor_inspect_transition")}
            if name in workflow_roles and self.bound_issue is not None:
                try:
                    if arguments[arguments.index("--issue") + 1] != self.bound_issue:
                        return self._error("capability issue differs from the active turn")
                except (ValueError, IndexError):
                    return self._error("capability requires the active issue")
                for option, expected in (("--profile", self.bound_profile), ("--owner", self.bound_owner)):
                    if expected is not None and option in arguments:
                        try:
                            if arguments[arguments.index(option) + 1] != expected:
                                return self._error("capability identity differs from the active turn")
                        except IndexError:
                            return self._error("invalid capability identity")
            if name == self.capability_roles.get("workflow_supervisor_prepare"):
                self._decision = None
                self._decision_recorded = False
                for option, expected in (("--issue", self.bound_issue), ("--profile", self.bound_profile),
                                         ("--owner", self.bound_owner)):
                    if (arguments.count(option) != 1 or arguments.index(option) + 1 >= len(arguments)
                            or expected is not None and arguments[arguments.index(option) + 1] != expected):
                        return self._error("prepared transition requires the bound identity")
                if (arguments.count("--assignment-id") != 1
                        or arguments.index("--assignment-id") + 1 >= len(arguments)):
                    return self._error("prepared transition requires one assignment")
            program, operation, permits_arguments = self.allowed[name]
            if name in {self.capability_roles.get("issue_base_record"),
                        self.capability_roles.get("implementation_readiness_record")}:
                try:
                    payload = json.loads(arguments[0]) if len(arguments) == 1 else None
                except ValueError:
                    payload = None
                if (not isinstance(payload, dict) or
                        str(payload.get('issue')) != self.bound_issue):
                    return self._error('prerequisite review differs from the active issue')
            if not permits_arguments and arguments:
                return self._error("capability takes no arguments")
            if name in {"git.remote-write", "github.remote-write"}:
                if operation == "pr-effect":
                    if len(arguments) != 2 or arguments[0] not in {
                            "pr-create", "pr-update", "pr-draft", "pr-stack-link"}:
                        return self._error("PR effect must use a declared guarded operation")
                    operation, arguments = arguments[0], arguments[1:]
                if len(arguments) != 1:
                    return self._error("remote effect requires one JSON request")
                try:
                    effect = json.loads(arguments[0])
                except ValueError:
                    return self._error("remote effect request is invalid JSON")
                if (not isinstance(effect, dict) or
                        str(effect.get("issue")) != self.bound_issue):
                    return self._error("remote effect differs from the active issue")
            if name == "github.issue-view" and (len(arguments) != 1 or
                    not re.fullmatch(r"[1-9][0-9]*", arguments[0])):
                return self._error("issue-view requires one positive issue number")
            if name == "github.issue-view" and self.bound_issue is not None and arguments[0] != self.bound_issue:
                return self._error("issue-view differs from the assigned issue")
            timeout = self.capability_timeouts.get(name, 150)
            result = subprocess.run([str(program), operation, *arguments], cwd=cwd,
                                    capture_output=True, text=True, timeout=timeout, check=False)
            if result.returncode == 0 and name == self.capability_roles.get("workflow_supervisor_prepare"):
                value = json.loads(result.stdout)
                decision = value.get("decision") if isinstance(value, dict) else None
                receipt = value.get("receipt") if isinstance(value, dict) else None
                event = receipt.get("event") if isinstance(receipt, dict) else None
                assignment = arguments[arguments.index("--assignment-id") + 1]
                if (not isinstance(decision, dict) or not isinstance(receipt, dict)
                        or receipt.get("schema_version") != 1 or type(receipt.get("sequence")) is not int
                        or receipt["sequence"] < 1 or not isinstance(receipt.get("recorded_at"), str)
                        or not isinstance(event, dict) or event.get("decision") != decision
                        or event.get("assignment_id") != assignment
                        or event.get("owner") != arguments[arguments.index("--owner") + 1]
                        or str(decision.get("issue")) != self.bound_issue
                        or decision.get("profile") != self.bound_profile):
                    return self._error("prepared transition has no matching bound receipt")
                key = (assignment, receipt["sequence"])
                if key in self._prepared_receipts:
                    return self._error("prepared transition receipt has already been consumed")
                self._prepared_receipts.add(key)
                self._decision = decision
                self._decision_recorded = (decision.get("action") == "execute-recipe"
                                           and value.get("result") is None)
            if result.returncode == 0 and name == self.capability_roles.get("workflow_supervisor_decide"):
                value = json.loads(result.stdout)
                self._decision = value if isinstance(value, dict) else None
                self._decision_recorded = False
            if result.returncode == 0 and name == self.capability_roles.get("workflow_supervisor_record") and self._decision:
                try:
                    receipt = json.loads(result.stdout)
                    body = receipt.get("event") if isinstance(receipt, dict) else None
                    self._decision_recorded = (isinstance(receipt, dict)
                                               and receipt.get("schema_version") == 1
                                               and type(receipt.get("sequence")) is int
                                               and receipt["sequence"] > 0
                                               and isinstance(receipt.get("recorded_at"), str)
                                               and isinstance(body, dict)
                                               and (body == self._decision or
                                                    body.get("decision") == self._decision))
                except (ValueError, KeyError, TypeError):
                    self._decision_recorded = False
            return {"returncode": result.returncode, "stdout": result.stdout[-1048576:],
                    "stderr": result.stderr[-1048576:]}
        except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
            return self._error(str(exc))

    def _serve(self) -> None:
        while not self._stop.is_set():
            for path in (self.directory / "requests").glob("*.json"):
                if not IDENTIFIER.fullmatch(path.name) or path.is_symlink():
                    continue
                try:
                    raw = path.read_bytes()
                    path.unlink()
                    request = json.loads(raw) if len(raw) <= 1024 * 1024 else None
                    result = self._invoke(request)
                    target = self.directory / "responses" / path.name
                    temporary = target.with_suffix(".tmp")
                    temporary.write_text(json.dumps(result), encoding="utf-8")
                    os.replace(temporary, target)
                except (OSError, ValueError):
                    continue
            self._stop.wait(0.05)
