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
from .conversation_model_routing import MODEL_NAME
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
            project_root: Path | None = None,
            conversation_required: bool = False,
            conversation_draft_id: str | None = None,
            on_start: Callable[[int, int], None] | None = None,
            on_finish: Callable[[int], None] | None = None) -> CommandResult:
        if not turn_id or not command or adapter not in {"codex", "claude"}:
            raise ConversationError("invalid conversation command")
        if model is not None and (not isinstance(model, str) or MODEL_NAME.fullmatch(model) is None):
            raise ConversationError("invalid conversation model")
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
        if model is not None:
            options = application.get("cli_arguments")
            if (not isinstance(options, list) or not all(isinstance(item, str) for item in options)
                    or any(item in {"--model", "-m"} or item.startswith("--model=") for item in options)):
                raise ConversationError("conversation plan cannot accept a model override")
            application["cli_arguments"] = [*options, "--model", model]
        if response_language is not None or output_adapter is not None:
            if not isinstance(plan.get("with"), dict):
                raise ConversationError("conversation command plan lacks inputs")
            if response_language is not None:
                plan["with"]["response_language"] = response_language
            if output_adapter is not None:
                plan["with"]["output_adapter"] = output_adapter
        if read_only:
            policy = application.get("execution_policy")
            if (not isinstance(policy, dict) or policy.get("workspace") != "read-only"
                    or policy.get("network") != "disabled" or policy.get("capabilities")):
                raise ConversationError("chat command must enforce read-only workspace and disabled network")
        artifacts.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        execution_timeout = (max(self.timeout * 8, 3600)
                             if adapter == "codex" and application.get("broker_recipe_execute")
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
                     on_finish: Callable[[int], None] | None = None) -> CommandResult:
        """Run a named catalog entrypoint with the bound issue as its only input."""
        if (not turn_id or not name or kind not in {"cmd", "recipe"}
                or type(issue) is not int or issue < 1 or adapter not in {"codex", "claude"}):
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
        environment.pop("AI_EVO_CONVERSATION_DRAFT_ID", None)
        request = {"name": name, "kind": kind, "issue": issue, "adapter": adapter,
                   "inputs": inputs or {},
                   "artifacts": str(artifacts), "timeout": self.timeout}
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
