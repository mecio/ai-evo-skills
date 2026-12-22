"""Execute a named project skill in one isolated conversation process."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

from .conversation_store import _write_json


CLI = (sys.executable, "-m", "ai_evo_skills.cli")


def _call(arguments: tuple[str, ...], *, supplied: Any = None, timeout: float = 30, preserve_output: bool = False) -> str:
    payload = json.dumps(supplied, ensure_ascii=False) if supplied is not None else None
    result = subprocess.run(
        [*CLI, *arguments], input=payload.encode('utf-8') if preserve_output and payload is not None else payload,
        capture_output=True, text=not preserve_output, timeout=timeout, check=False,
    )
    if preserve_output:
        result.stdout = result.stdout.decode('utf-8')
        result.stderr = result.stderr.decode('utf-8', errors='replace')
    if result.returncode:
        detail = result.stderr.strip().splitlines()[-1] if result.stderr.strip() else "unknown error"
        raise RuntimeError(f"{arguments[0]} {arguments[1]} failed: {detail[:500]}")
    return result.stdout if preserve_output else result.stdout.strip()


def _execute_step(step: dict[str, Any], directory: Path, index: int, timeout: float,
                  *, allow_current: bool = False) -> str:
    if step.get("application", {}).get("mode") not in ({"delegated", "current"} if allow_current else {"delegated"}):
        raise RuntimeError("recipe step is not delegated to the selected AI adapter")
    arguments = ("runtime", "command", "execute", "--conversation-origin", "--timeout", str(timeout))
    if "output_contract" in step["application"]:
        arguments += ("--artifacts-dir", str(directory / f"step-{index:03d}"))
    try:
        definition = step['application'].get('execution', {})
        options = {'preserve_output': True} if definition.get('kind') == 'host' and definition.get('handler') == 'save_worklog_output' else {}
        output = _call(arguments, supplied=step, timeout=timeout + 45, **options)
    except RuntimeError:
        diagnostic = directory / f"step-{index:03d}" / "diagnostic.json"
        if not diagnostic.is_file():
            raise
        try:
            code = json.loads(diagnostic.read_text(encoding="utf-8")).get("code")
        except (OSError, ValueError, AttributeError):
            raise
        if code == "command-paused":
            raise RuntimeError("command paused")
        if code != "output-delivery-failed":
            raise  # Only a successful native command with lost delivery can be recovered.
        contract = step["application"].get("output_contract")
        if not isinstance(contract, dict) or not isinstance(contract.get("schema"), dict):
            raise
        from .execution import ExecutionError
        from .output_contract import recover_failed_delivery
        try:
            value = recover_failed_delivery(directory / f"step-{index:03d}", contract["schema"], contract=contract)
        except ExecutionError:
            raise
        output = value if contract['schema'].get('x-ai-evo-output-format') == 'text' else json.dumps(value, ensure_ascii=False, allow_nan=False)
    if len(output) > 512 * 1024:
        raise RuntimeError("skill output exceeds 512 KiB; inspect private conversation artifacts")
    return output


def _record_worklog_transition(transition: dict[str, Any], timeout: float) -> str:
    """Record an already resolved worklog step through its project capability."""
    from .cli import catalog_capability_role, catalog_skill_role, validated_context

    context = validated_context()
    step = transition["step"]
    if step.get("uses") != catalog_skill_role(context, "save_worklog_output"):
        raise RuntimeError("worklog transition does not use the mapped save command")
    capability = catalog_capability_role(context, "worklog_record")
    policy = step.get("application", {}).get("execution_policy", {})
    if (capability not in policy.get("capabilities", [])
            or policy.get("workspace") != "read-write"
            or policy.get("network") != "disabled"):
        raise RuntimeError("worklog transition does not grant the mapped local capability")
    definition = context.capabilities[capability]
    if definition.get("operation") != "record" or not definition.get("arguments"):
        raise RuntimeError("mapped worklog capability cannot record a transition")
    script = context.project / "scripts" / definition["script"]
    if not script.is_file() or not os.access(script, os.X_OK):
        raise RuntimeError(f"mapped worklog script is missing or not executable: {script}")
    result = subprocess.run([str(script), "record-from-transition"],
                            input=json.dumps(transition, ensure_ascii=False).encode("utf-8"),
                            cwd=step["application"]["working_directory"],
                            capture_output=True, timeout=timeout, check=False)
    if result.returncode:
        detail = result.stderr.decode("utf-8", errors="replace").strip().splitlines()[-1] if result.stderr.strip() else "unknown error"
        raise RuntimeError(f"worklog transition failed: {detail[:500]}")
    return result.stdout.decode("utf-8")


def _record_analysis_transition(transition: dict[str, Any], timeout: float) -> str:
    """Run the mapped ready-analysis writer directly, without a delegated Bash interpretation."""
    from .cli import catalog_capability_role, catalog_skill_role, validated_context
    from .output_contract import decode_result, strict_json

    context = validated_context()
    step = transition["step"]
    if step.get("uses") != catalog_skill_role(context, "issue_analysis_record"):
        raise RuntimeError("analysis transition does not use the mapped record command")
    capability = catalog_capability_role(context, "issue_analysis_record")
    application = step.get("application", {})
    policy = application.get("execution_policy", {})
    if (capability not in policy.get("capabilities", [])
            or policy.get("workspace") != "read-write" or policy.get("network") != "disabled"):
        raise RuntimeError("analysis transition does not grant the mapped local capability")
    definition = context.capabilities[capability]
    if definition.get("operation") != "record" or not definition.get("arguments"):
        raise RuntimeError("mapped analysis capability cannot record a transition")
    values = step.get("with", {})
    if set(values) != {"session_name", "analysis"} or not all(isinstance(item, str) for item in values.values()):
        raise RuntimeError("invalid mapped analysis inputs")
    analysis = strict_json(values["analysis"])
    if not isinstance(analysis, dict) or analysis.get("status") != "ready":
        raise RuntimeError("only a ready analysis may be recorded")
    script = context.project / "scripts" / definition["script"]
    if not script.is_file() or not os.access(script, os.X_OK):
        raise RuntimeError(f"mapped analysis script is missing or not executable: {script}")
    schema = application.get("output_contract", {}).get("schema")
    if not isinstance(schema, dict):
        raise RuntimeError("mapped analysis output schema is missing")
    result = subprocess.run([str(script), "record", "--session-name", values["session_name"],
                             "--analysis", "-"], input=values["analysis"],
                            cwd=application["working_directory"], capture_output=True, text=True,
                            timeout=timeout, check=False)
    if result.returncode:
        detail = result.stderr.strip().splitlines()[-1] if result.stderr.strip() else "unknown error"
        raise RuntimeError(f"analysis record failed: {detail[:500]}")
    return json.dumps(decode_result(result.stdout.encode("utf-8"), schema), ensure_ascii=False)


def execute_resolved_recipe(name: str, adapter: str, inputs: dict[str, str],
                            directory: Path, timeout: float, *, recovery=None, verify_recovery=None,
                            post_step_guard: dict[str, Any] | None = None,
                            resume_source: dict[str, Any] | None = None) -> str:
    """Advance a selected recipe in the host process, outside an AI tool sandbox."""
    arguments = ("runtime", "recipe", "plan", name, "--adapter", adapter,
                 "--conversation-origin")
    arguments += tuple(item for key, value in inputs.items() for item in ("--input", f"{key}={value}"))
    if resume_source is not None and (recovery is not None or post_step_guard is not None):
        raise RuntimeError('recipe suffix resume cannot combine with another recovery')
    preserved = recovery is not None and recovery.get('suffix_policy') == 'guarded-script'
    if resume_source is not None:
        if (not isinstance(resume_source, dict) or set(resume_source) != {'artifacts', 'issue'}
                or not isinstance(resume_source['artifacts'], str)):
            raise RuntimeError('invalid recipe suffix resume source')
        from .recipe_suffix_resume import load
        plan, results, _ = load(Path.cwd(), Path(resume_source['artifacts']),
                                issue=resume_source['issue'], recipe=name, adapter=adapter)
    else:
        plan = recovery['source']['plan'] if preserved else json.loads(_call(arguments))
        results = []
    if preserved:
        from .recipe_runtime import validate_recipe_snapshot
        validate_recipe_snapshot(plan)
        if plan.get('recipe') != name:
            raise RuntimeError('preserved recipe plan names another recipe')
    guard_step = None
    if post_step_guard is not None:
        if (not isinstance(post_step_guard, dict)
                or set(post_step_guard) != {'kind', 'area', 'prior', 'message'}
                or post_step_guard['kind'] != 'issue-creation-dialogue'
                or post_step_guard['area'] != 'dialogue'
                or not isinstance(post_step_guard['prior'], dict)
                or set(post_step_guard['prior']) != {
                    'context', 'draft_id', 'repository', 'session_name'}
                or post_step_guard['prior']['context'] is not None
                and not isinstance(post_step_guard['prior']['context'], dict)
                or not isinstance(post_step_guard['prior']['draft_id'], str)
                or not re.fullmatch(r'[0-9a-f]{32}', post_step_guard['prior']['draft_id'])
                or not all(isinstance(post_step_guard['prior'][key], str)
                           and post_step_guard['prior'][key]
                           for key in ('repository', 'session_name'))
                or not isinstance(post_step_guard['message'], str)
                or not post_step_guard['message']):
            raise RuntimeError('invalid pending dialogue guard')
        area_steps = plan.get('flow', {}).get('areas', {}).get(post_step_guard['area'])
        if not isinstance(area_steps, list) or len(area_steps) != 1:
            raise RuntimeError('pending dialogue guard requires one mapped recipe step')
        guard_step = area_steps[0]
        if not any(step['id'] == guard_step for step in plan['execution']['steps']):
            raise RuntimeError('pending dialogue guard step is absent from the recipe plan')
    _write_json(directory / "plan.json", plan)
    if recovery is not None:
        from .recovery import evidence_template, recover_prefix
        source = recovery['source']
        evidence = evidence_template(source, plan)
        for check in evidence['checks']:
            check.update(valid=True, reason='Project verified worklog checkpoints, source journal and unchanged dependencies',
                         source_dependencies=recovery['dependencies'], current_dependencies=recovery['dependencies'])
        state, report = recover_prefix(source, plan, evidence)
        if ([entry['step'] for entry in state['results']] != recovery['expected_steps']
                or report['next_step'] != recovery['next_step']):
            raise RuntimeError('journal recovery cannot reuse the exact verified prefix: '+report['stop_reason'])
        from .cli import catalog_skill_role, validated_context
        worklog_command = catalog_skill_role(validated_context(), 'save_worklog_output')
        pending = plan['execution']['steps'][len(state['results']):]
        if not pending or any('for_each' in step or (
                'script_execution' not in step.get('application', {}) and step.get('uses') != worklog_command)
                or (not preserved and step['application']['execution_policy']['network'] != 'disabled')
                for step in pending):
            raise RuntimeError('journal recovery suffix must contain only permitted direct commands or host worklog checkpoints')
        # Never retry AI or silently accept a shorter prefix.
        if verify_recovery is None or verify_recovery().get('ready') is not True:
            raise RuntimeError('project must reverify recovery dependencies before execution')
        results = state['results']
        _write_json(directory / 'recovery.json', report)
        _write_json(directory / 'results.json', {'results': results})
    for index in range(len(results) + 1, 1001):
        transition = json.loads(_call(("runtime", "recipe", "advance"),
                                      supplied={"plan": plan, "results": results}))
        if transition["status"] == "complete":
            if guard_step is not None and not any(entry['step'] == guard_step and
                    entry['status'] == 'succeeded' for entry in results):
                raise RuntimeError('pending dialogue guard was not applied')
            _write_json(directory / "complete.json", transition)
            if transition.get('resolution') is not None:
                _write_json(directory / 'resolution.json', transition['resolution'])
            if transition.get("presentations", {}).get("markdown") is not None:
                (directory / "output.md").write_text(transition["presentations"]["markdown"], encoding="utf-8")
            if transition.get('presentations', {}).get('discord') is not None:
                (directory / 'output.discord.md').write_text(transition['presentations']['discord'], encoding='utf-8')
            value = transition["output"]
            return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        if transition["status"] == "skipped":
            results.append(transition["result"])
        elif transition["status"] == "ready":
            step = transition["step"]
            try:
                save_command = None
                if "application" in step:
                    from .cli import catalog_skill_role, validated_context
                    save_command = catalog_skill_role(validated_context(), "save_worklog_output")
                result = (_record_worklog_transition(transition, timeout)
                          if save_command is not None and step.get("uses") == save_command
                          else _execute_step(step, directory, index, timeout,
                                             allow_current=resume_source is not None
                                             and os.environ.get('AI_EVO_HUMAN_ADAPTER') in {'codex', 'claude'}))
                if step['id'] == guard_step:
                    from .issue_creation import IssueCreationService
                    try:
                        IssueCreationService._validate_step(
                            json.loads(result), post_step_guard['prior'], post_step_guard['message'])
                    except (ValueError, KeyError, TypeError) as exc:
                        raise RuntimeError('pending dialogue gate rejected step output: ' + str(exc)) from exc
            except RuntimeError:
                step_directory = directory / f'step-{index:03d}'
                diagnostic = step_directory / 'diagnostic.json'
                pause = step_directory / 'pause.json'
                if (not pause.is_file() or not diagnostic.is_file()
                        or json.loads(diagnostic.read_text()).get('code') != 'command-paused'):
                    raise
                output = json.loads(pause.read_text())
                results.append({'step': step['id'], 'status': 'failed',
                                'exit_code': 3})
                _write_json(directory / 'results.json', {'results': results})
                # This is a suspended recipe, never a successful implementation checkpoint.
                return json.dumps({'status': 'paused', 'step': step['id'], 'output': output,
                                   'artifacts': str(step_directory)}, ensure_ascii=False)
            results.append({"step": step["id"], "status": "succeeded", "output": result})
        else:
            raise RuntimeError(f"recipe stopped with status {transition['status']}")
        _write_json(directory / "results.json", {"results": results})
    raise RuntimeError("recipe exceeded the conversation transition limit")


def invoke(request: dict[str, Any]) -> dict[str, str]:
    name, kind, issue, adapter = (request[key] for key in ("name", "kind", "issue", "adapter"))
    directory = Path(request["artifacts"])
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    timeout = float(request.get("timeout", 900))
    extra = request.get("inputs", {})
    pending = request.get("pending", False)
    if type(pending) is not bool:
        raise RuntimeError("invalid pending recipe flag")
    post_step_guard = request.get('post_step_guard')
    resume_source = request.get('resume_source')
    if resume_source is not None and (pending or kind != 'recipe' or issue < 1):
        raise RuntimeError('recipe suffix resume requires an existing issue recipe')
    if resume_source is not None and (not isinstance(resume_source, dict)
                                      or resume_source.get('issue') != issue):
        raise RuntimeError('recipe suffix resume issue differs from the requested issue')
    if post_step_guard is not None and (not pending or kind != 'recipe'):
        raise RuntimeError('step guard requires a pending recipe')
    if pending:
        if (kind != "recipe" or issue != 0 or request.get("draft_id") is None
                or not isinstance(request["draft_id"], str)
                or not re.fullmatch(r"[0-9a-f]{32}", request["draft_id"])):
            raise RuntimeError("invalid pending recipe binding")
        allowed = set(extra) if isinstance(extra, dict) and len(extra) <= 32 else set()
    else:
        allowed = {"expected_sha256", "context", "execution_mode", "workspace_mode", "base_branch", "developer_instructions"}
    if (not isinstance(extra, dict) or set(extra) - allowed
            or any(not isinstance(key, str) or not re.fullmatch(r"[a-z][a-z0-9_]*", key)
                   or not isinstance(value, str) or len(value) > 262144 for key, value in extra.items())):
        raise RuntimeError("invalid project skill inputs")
    inputs = dict(extra) if pending else {"issue": str(issue), **extra}
    if kind == "cmd":
        arguments = ("runtime", "command", "plan", name, "--adapter", adapter,
                     "--conversation-origin", "--inputs-json-stdin")
        try:
            planned = _call(arguments, supplied=inputs)
        except RuntimeError as exc:
            if "unknown input issue" not in str(exc):
                raise
            planned = _call(arguments, supplied={})
        plan = json.loads(planned)
        _write_json(directory / "plan.json", plan)
        output = _execute_step(plan, directory, 1, timeout)
    elif kind == "recipe":
        try:
            output = execute_resolved_recipe(name, adapter, inputs, directory, timeout,
                                             post_step_guard=post_step_guard,
                                             resume_source=resume_source)
        except RuntimeError as exc:
            if pending or "unknown input issue" not in str(exc):
                raise
            output = execute_resolved_recipe(name, adapter, {}, directory, timeout,
                                             post_step_guard=post_step_guard)
    else:
        raise RuntimeError("unknown project skill kind")
    _write_json(directory / "result.json", {"name": name, "kind": kind, "output": output})
    return {"name": name, "kind": kind, "output": output}


def main() -> None:
    try:
        request = json.load(sys.stdin)
        result = invoke(request)
        print(json.dumps(result, ensure_ascii=False))
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired, RuntimeError) as exc:
        print(f"skill execution failed: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()
