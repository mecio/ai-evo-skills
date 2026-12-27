"""Run trusted catalog commands as short, isolated native AI turns."""
from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping

from .conversation_models import ConversationError
from .conversation_model_routing import MODEL_NAME, REASONING_LEVELS
from .process_tree import _birth


@dataclass(frozen=True)
class CommandResult:
    value: dict[str, Any]
    diagnostics: str


_USAGE_LIMIT = re.compile(
    r"(?:you(?:'|’)?ve (?:hit|reached) (?:your |the )?(?:usage |rate )?limit|"
    r"(?:usage|spending|credit|token) (?:limit|quota|cap) (?:has been )?(?:reached|exceeded)|"
    r"(?:exceeded|reached) (?:your |the )?(?:current )?(?:usage |rate )?quota|"
    r"(?:insufficient|out of|no more) credits|credit balance is too low)", re.I)


def _usage_limit_in_artifacts(artifacts: Path) -> bool:
    """Use native CLI evidence, never the generic wrapper error, to identify exhaustion."""
    for path in (artifacts / "native.stderr", artifacts / "native.stdout",
                 *artifacts.glob("step-*/native.stderr"), *artifacts.glob("step-*/native.stdout")):
        try:
            evidence = path.read_bytes()[-64 * 1024:].decode("utf-8", errors="replace")
        except OSError:
            continue
        if _USAGE_LIMIT.search(evidence):
            return True
    return False


def _completed_supervisor_result(root: Path, artifacts: Path, plan: dict[str, Any],
                                 inputs: Mapping[str, str], turn_id: str) -> dict[str, Any] | None:
    """Recover presentation only when this turn durably completed its supervisor run."""
    if not plan.get("handoff", {}).get("recipe_coordinator"):
        return None
    issue, profile, owner = inputs.get("issue"), inputs.get("profile"), inputs.get("owner")
    if (not isinstance(issue, str) or re.fullmatch(r"[1-9][0-9]*", issue) is None
            or not profile or not owner or inputs.get("turn_id") != turn_id
            or not owner.endswith(f":{turn_id}")):
        return None
    diagnostic_path = artifacts / "diagnostic.json"
    try:
        if diagnostic_path.is_symlink() or diagnostic_path.stat().st_size > 64 * 1024:
            return None
        diagnostic = json.loads(diagnostic_path.read_text(encoding="utf-8"))
        if diagnostic.get("code") != "invalid-output" or diagnostic.get("native_exit_code") != 0:
            return None
        issue_root = root / ".ai-evo-work" / f"issue-{issue}"
        supervisor = issue_root / "supervisor"
        if issue_root.is_symlink() or supervisor.is_symlink() or (supervisor / "runs").is_symlink():
            return None
        state_path = supervisor / "state.json"
        if state_path.is_symlink() or state_path.stat().st_size > 64 * 1024:
            return None
        state = json.loads(state_path.read_text(encoding="utf-8"))
        run_id = state.get("current_assignment")
        if (state.get("schema_version") != 1 or state.get("issue") != int(issue)
                or state.get("status") != "completed" or state.get("profile") != profile
                or state.get("supervisor") != owner or not isinstance(run_id, str)
                or re.fullmatch(r"run-[0-9]{3,}", run_id) is None):
            return None
        run_dir = supervisor / "runs" / run_id
        if run_dir.is_symlink():
            return None
        def receipt(name: str) -> dict[str, Any] | None:
            path = run_dir / name
            if path.is_symlink() or path.stat().st_size > 1024 * 1024:
                return None
            value = json.loads(path.read_text(encoding="utf-8"))
            return value if isinstance(value, dict) else None
        assignment, run, summary = (receipt(name) for name in
                                    ("assignment.json", "run.json", "final-summary.json"))
        if not assignment or not run or not summary:
            return None
        outcome = assignment.get("outcome")
        if (assignment.get("schema_version") != 1 or assignment.get("assignment_id") != run_id
                or assignment.get("issue") != int(issue) or assignment.get("profile") != profile
                or assignment.get("supervisor") != owner or assignment.get("turn_id") != turn_id
                or assignment.get("status") != "completed"
                or outcome not in {"completed-local", "completed-branch-only", "completed-draft-prs"}
                or run.get("schema_version") != 1 or run.get("assignment_id") != run_id
                or run.get("status") != "completed" or run.get("final_summary") != "final-summary.json"
                or summary.get("schema_version") != 1 or summary.get("issue") != int(issue)
                or summary.get("profile") != profile or summary.get("status") != outcome):
            return None
        completed_at = run.get("completed_at")
        if not isinstance(completed_at, str) or re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T.*Z", completed_at) is None:
            return None
        day = completed_at[:10]
        daily = root / ".ai-evo-work" / "daily-activities" / f"{day}.md"
        if daily.is_symlink() or not daily.is_file():
            return None
    except (OSError, ValueError, TypeError):
        return None
    language = inputs.get("response_language")
    reason = (f"Workflow issue #{issue} completed ({outcome})." if language == "en" else
              f"Workflow della issue #{issue} completato ({outcome}).")
    pull_requests = summary.get("pull_requests")
    if isinstance(pull_requests, list):
        references = [f"#{pr['number']} ({pr['url']})" for pr in pull_requests
                      if isinstance(pr, dict) and type(pr.get("number")) is int
                      and isinstance(pr.get("url"), str) and pr["url"].startswith("https://")]
        if references:
            reason += " PR draft: " + ", ".join(references) + "."
    return {"schema_version": 1, "status": outcome, "issue": int(issue), "profile": profile,
            "reason": reason, "missing_inputs": [], "resume": None, "summary": summary,
            "daily_activity": {"status": "unchanged", "path": f".ai-evo-work/daily-activities/{day}.md",
                               "reason": "Existing activity retained after output recovery."}}


class CatalogAgentRunner:
    def __init__(self, project_root: Path, *, executable: tuple[str, ...] | None = None,
                 timeout: float = 900.0,
                 on_usage_exhausted: Callable[[str, str], None] | None = None):
        self.project_root = project_root.resolve(strict=True)
        self.executable = executable or (sys.executable, "-m", "ai_evo_skills.cli")
        self.timeout = timeout
        self.on_usage_exhausted = on_usage_exhausted
        self._running: dict[str, subprocess.Popen[str]] = {}
        self._lock = threading.Lock()
        self._usage_lock = threading.Lock()
        self._exhausted_adapters: set[str] = set()

    def _report_usage_exhausted(self, adapter: str, turn_id: str, artifacts: Path) -> None:
        if self.on_usage_exhausted is not None and _usage_limit_in_artifacts(artifacts):
            with self._usage_lock:
                if adapter in self._exhausted_adapters:
                    return
                try:
                    self.on_usage_exhausted(adapter, turn_id)
                except Exception as exc:
                    print(f"AI usage notification failed: {str(exc)[:200]}", file=sys.stderr)
                else:
                    self._exhausted_adapters.add(adapter)

    def _mark_usage_available(self, adapter: str) -> None:
        with self._usage_lock:
            self._exhausted_adapters.discard(adapter)

    def running_count(self) -> int:
        """Count live native AI executions owned by this bridge process."""
        with self._lock:
            return sum(process.poll() is None for process in self._running.values())

    def run(self, turn_id: str, command: str, adapter: str, inputs: Mapping[str, str],
            artifacts: Path, *, read_only: bool = False,
            model: str | None = None,
            reasoning: str | None = None,
            catalog_adapter: str | None = None,
            project_root: Path | None = None,
            conversation_required: bool = False,
            conversation_draft_id: str | None = None,
            on_start: Callable[[int, int], None] | None = None,
            on_finish: Callable[[int], None] | None = None) -> CommandResult:
        if not turn_id or not command or adapter not in {"codex", "claude"}:
            raise ConversationError("invalid conversation command")
        if model is not None and (not isinstance(model, str) or MODEL_NAME.fullmatch(model) is None):
            raise ConversationError("invalid conversation model")
        if reasoning is not None and reasoning not in REASONING_LEVELS:
            raise ConversationError("invalid conversation reasoning")
        if catalog_adapter is not None and catalog_adapter not in {"codex", "claude"}:
            raise ConversationError("invalid catalog adapter")
        if any(not isinstance(k, str) or not isinstance(v, str) for k, v in inputs.items()):
            raise ConversationError("invalid command inputs")
        execution_root = project_root.resolve(strict=True) if project_root is not None else self.project_root
        if project_root is not None:
            original = subprocess.run(("git", "-C", str(self.project_root), "rev-parse", "--path-format=absolute",
                                       "--git-common-dir"), capture_output=True, text=True, check=False)
            selected = subprocess.run(("git", "-C", str(execution_root), "rev-parse", "--path-format=absolute",
                                       "--git-common-dir"), capture_output=True, text=True, check=False)
            if (original.returncode or selected.returncode
                    or Path(original.stdout.strip()).resolve() != Path(selected.stdout.strip()).resolve()):
                raise ConversationError("conversation checkout belongs to another repository")
        if conversation_draft_id is not None and not conversation_required:
            raise ConversationError("draft context requires a managed conversation")
        environment = dict(os.environ)
        environment.pop("AI_EVO_CONVERSATION_REQUIRED", None)
        environment.pop("AI_EVO_CONVERSATION_DRAFT_ID", None)
        environment.pop("AI_EVO_CATALOG_ADAPTER", None)
        environment.pop("AI_EVO_HUMAN_ADAPTER", None)
        if catalog_adapter is not None:
            environment["AI_EVO_CATALOG_ADAPTER"] = catalog_adapter
        if conversation_required:
            environment["AI_EVO_CONVERSATION_REQUIRED"] = "1"
        if conversation_draft_id is not None:
            environment["AI_EVO_CONVERSATION_DRAFT_ID"] = conversation_draft_id
        supplied = dict(inputs)
        response_language = supplied.pop("response_language", None)
        if response_language is not None and response_language not in {"en", "it"}:
            raise ConversationError("unsupported conversation language")
        output_adapter = supplied.pop("output_adapter", None)
        if output_adapter is not None and output_adapter not in {"discord", "cli"}:
            raise ConversationError("unsupported conversation output adapter")
        if output_adapter is not None:
            environment["AI_EVO_HUMAN_ADAPTER"] = output_adapter
        argv = [*self.executable, "runtime", "command", "plan", command,
                "--adapter", adapter, "--conversation-origin", "--inputs-json-stdin"]
        try:
            planned = subprocess.run(argv, cwd=execution_root, env=environment,
                                     capture_output=True, text=True,
                                     input=json.dumps(supplied, ensure_ascii=False),
                                     timeout=30, check=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ConversationError("catalog command planning failed") from exc
        if planned.returncode:
            raise ConversationError("catalog command planning failed; inspect local configuration")
        try:
            plan = json.loads(planned.stdout)
        except ValueError as exc:
            raise ConversationError("catalog command returned an invalid plan") from exc
        application = plan.get("application", {})
        if (not isinstance(application, dict) or application.get("mode") != "delegated"
                or "output_contract" not in application or application.get("executor") != adapter):
            raise ConversationError("conversation command needs a delegated structured output contract")
        if model is not None or reasoning is not None:
            options = application.get("cli_arguments")
            if not isinstance(options, list) or not all(isinstance(item, str) for item in options):
                raise ConversationError("conversation plan has invalid model arguments")
            # A catalog-enforced command route takes precedence over the generic
            # conversation role route. The planner, not the incoming message,
            # supplies the catalog model.
            catalog_model = any(item in {"--model", "-m"} or item.startswith("--model=")
                                for item in options)
            if not catalog_model:
                options = list(options)
                if model is not None:
                    options.extend(["--model", model])
                if reasoning is not None:
                    if adapter == "claude":
                        if "--effort" in options:
                            index = options.index("--effort")
                            if index + 1 >= len(options):
                                raise ConversationError("conversation plan has invalid effort arguments")
                            options[index + 1] = reasoning
                        else:
                            options.extend(["--effort", reasoning])
                    else:
                        effort_option = 'model_reasoning_effort='
                        if not any(item.startswith(effort_option) for item in options):
                            options.extend(["-c", f'model_reasoning_effort="{reasoning}"'])
                    profile = application.get("profile")
                    if isinstance(profile, dict):
                        instructions = profile.get("instructions")
                        if isinstance(instructions, list) and instructions and isinstance(instructions[0], str):
                            instructions[0] = f"Use {reasoning} reasoning effort."
                        delegated = profile.get("delegated_cli_arguments")
                        if adapter == "claude" and isinstance(delegated, list) and "--effort" in delegated:
                            index = delegated.index("--effort")
                            if index + 1 < len(delegated):
                                delegated[index + 1] = reasoning
                application["cli_arguments"] = options
        if response_language is not None or output_adapter is not None:
            from .conversation_presentation import attach_presentation
            attach_presentation(plan, response_language, output_adapter)
        if read_only:
            policy = application.get("execution_policy")
            if (not isinstance(policy, dict) or policy.get("workspace") != "read-only"
                    or policy.get("network") != "disabled" or policy.get("capabilities")):
                raise ConversationError("chat command must enforce read-only workspace and disabled network")
        artifacts.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        execution_timeout = (max(self.timeout * 8, 3600)
                             if plan.get("handoff", {}).get("recipe_coordinator")
                             else self.timeout)
        execute = [*self.executable, "runtime", "command", "execute", "--conversation-origin",
                   "--timeout", str(execution_timeout), "--artifacts-dir", str(artifacts)]
        with self._lock:
            if turn_id in self._running:
                raise ConversationError("turn is already running")
            process = subprocess.Popen(execute, cwd=execution_root, env=environment,
                                       stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                       text=True, start_new_session=True)
            self._running[turn_id] = process
        birth = None
        if on_start is not None:
            birth = _birth(process.pid)
            if birth is None and process.poll() is None:
                process.terminate()
                process.wait()
                raise ConversationError("cannot identify conversation execution process")
            if birth is not None:
                try:
                    on_start(process.pid, int(birth))
                except Exception:
                    process.terminate()
                    process.wait()
                    with self._lock:
                        self._running.pop(turn_id, None)
                    raise
        try:
            try:
                stdout, stderr = process.communicate(json.dumps(plan, ensure_ascii=False),
                                                     timeout=execution_timeout + 30)
            except subprocess.TimeoutExpired as exc:
                os.killpg(process.pid, signal.SIGTERM)
                try:
                    process.communicate(timeout=5)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.communicate()
                raise ConversationError("conversation turn timed out") from exc
        finally:
            with self._lock:
                self._running.pop(turn_id, None)
        if on_finish is not None and process.returncode is not None and process.returncode >= 0 and birth is not None:
            on_finish(process.returncode)
        if process.returncode:
            from .conversation_store import _write_json
            artifacts.mkdir(mode=0o700, parents=True, exist_ok=True)
            _write_json(artifacts / "runner-failure.json", {
                "exit_code": process.returncode, "stderr": stderr[-16000:]})
            recovered = _completed_supervisor_result(execution_root, artifacts, plan, inputs, turn_id)
            if recovered is not None:
                self._mark_usage_available(adapter)
                return CommandResult(recovered, stderr[-1000:])
            self._report_usage_exhausted(adapter, turn_id, artifacts)
            raise ConversationError("conversation command failed; inspect private execution artifacts")
        try:
            value = json.loads(stdout)
        except ValueError as exc:
            raise ConversationError("conversation command returned invalid structured output") from exc
        if not isinstance(value, dict):
            raise ConversationError("conversation command output must be an object")
        self._mark_usage_available(adapter)
        return CommandResult(value, stderr[-1000:])

    def invoke_skill(self, turn_id: str, name: str, kind: str, issue: int, adapter: str,
                     artifacts: Path, *, project_root: Path,
                     inputs: dict[str, str] | None = None,
                     on_start: Callable[[int, int], None] | None = None,
                     on_finish: Callable[[int], None] | None = None,
                     pending_draft_id: str | None = None,
                     post_step_guard: dict[str, Any] | None = None,
                     resume_source: dict[str, Any] | None = None,
                     human_adapter: str | None = None) -> CommandResult:
        """Run a named catalog entrypoint with a verified issue or pending draft."""
        pending = pending_draft_id is not None
        if (not turn_id or not name or kind not in {"cmd", "recipe"}
                or type(issue) is not int or (issue < 1 and not (pending and kind == "recipe" and issue == 0))
                or pending and not re.fullmatch(r"[0-9a-f]{32}", pending_draft_id)
                or adapter not in {"codex", "claude"}):
            raise ConversationError("invalid project skill invocation")
        execution_root = project_root.resolve(strict=True)
        original = subprocess.run(("git", "-C", str(self.project_root), "rev-parse", "--path-format=absolute",
                                   "--git-common-dir"), capture_output=True, text=True, check=False)
        selected = subprocess.run(("git", "-C", str(execution_root), "rev-parse", "--path-format=absolute",
                                   "--git-common-dir"), capture_output=True, text=True, check=False)
        if (original.returncode or selected.returncode
                or Path(original.stdout.strip()).resolve() != Path(selected.stdout.strip()).resolve()):
            raise ConversationError("conversation checkout belongs to another repository")
        environment = dict(os.environ)
        environment["AI_EVO_CONVERSATION_REQUIRED"] = "1"
        if human_adapter is not None:
            if human_adapter not in {"discord", "cli"}:
                raise ConversationError("invalid conversation human adapter")
            environment["AI_EVO_HUMAN_ADAPTER"] = human_adapter
        else:
            environment.pop("AI_EVO_HUMAN_ADAPTER", None)
        environment.pop("AI_EVO_CONVERSATION_DRAFT_ID", None)
        environment.pop("AI_EVO_CATALOG_ADAPTER", None)
        if pending:
            environment["AI_EVO_CONVERSATION_DRAFT_ID"] = pending_draft_id
        request = {"name": name, "kind": kind, "issue": issue, "adapter": adapter,
                   "inputs": inputs or {}, "pending": pending, "draft_id": pending_draft_id,
                   "artifacts": str(artifacts), "timeout": self.timeout,
                   "post_step_guard": post_step_guard, "resume_source": resume_source}
        artifacts.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with self._lock:
            if turn_id in self._running:
                raise ConversationError("turn is already running")
            process = subprocess.Popen(
                [sys.executable, "-m", "ai_evo_skills.conversation_skill_runner"],
                cwd=execution_root, env=environment, stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
            self._running[turn_id] = process
        birth = _birth(process.pid)
        if birth is None and process.poll() is None:
            process.terminate()
            process.wait()
            with self._lock:
                self._running.pop(turn_id, None)
            raise ConversationError("cannot identify skill execution process")
        if on_start is not None and birth is not None:
            try:
                on_start(process.pid, int(birth))
            except Exception:
                process.terminate()
                process.wait()
                with self._lock:
                    self._running.pop(turn_id, None)
                raise
        try:
            try:
                stdout, stderr = process.communicate(json.dumps(request), timeout=max(self.timeout + 60, 3600))
            except subprocess.TimeoutExpired as exc:
                os.killpg(process.pid, signal.SIGTERM)
                try:
                    process.communicate(timeout=10)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.communicate()
                raise ConversationError("project skill execution timed out") from exc
        finally:
            with self._lock:
                self._running.pop(turn_id, None)
        if on_finish is not None and process.returncode is not None and process.returncode >= 0 and birth is not None:
            on_finish(process.returncode)
        if process.returncode:
            self._report_usage_exhausted(adapter, turn_id, artifacts)
            raise ConversationError(stderr[-500:].strip() or "project skill execution failed")
        try:
            value = json.loads(stdout)
        except ValueError as exc:
            raise ConversationError("project skill returned invalid execution output") from exc
        if not isinstance(value, dict) or value.get("name") != name or value.get("kind") != kind:
            raise ConversationError("project skill returned another entrypoint")
        self._mark_usage_available(adapter)
        return CommandResult(value, stderr[-1000:])

    def stop(self, turn_id: str) -> bool:
        with self._lock:
            process = self._running.get(turn_id)
            if process is None or process.poll() is not None:
                return False
            os.killpg(process.pid, signal.SIGTERM)
            return True

    def stop_all(self) -> None:
        with self._lock:
            processes = list(self._running.values())
        for process in processes:
            if process.poll() is None:
                try:
                    os.killpg(process.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
