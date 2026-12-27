"""Core wrapper for direct catalog commands and their structured human requests."""
import json
import os
from pathlib import Path
import subprocess
import uuid
from .conversation_models import ConversationError
from .discord_publisher import resolve_worklog_root


def execute_command(workspace, adapter, session, name, inputs):
    if (not isinstance(name, str) or not name or name.startswith('-')
            or not isinstance(inputs, dict) or any(not isinstance(k, str) or not isinstance(v, str) for k,v in inputs.items())):
        raise ConversationError('catalog command requires a name and a string input object')
    workspace = Path(workspace)
    launcher = str(workspace / '.ai-evo/bin/ai-evo-skills')
    plan = subprocess.run([launcher, 'runtime', 'command', 'plan', name, '--adapter', adapter, '--inputs-json-stdin'],
                          input=json.dumps(inputs), cwd=workspace, capture_output=True, text=True, timeout=30)
    if plan.returncode: raise ConversationError('catalog planning failed: ' + plan.stderr.strip()[:1000])
    snapshot = json.loads(plan.stdout)
    if 'script_execution' not in snapshot.get('application', {}):
        raise ConversationError('native direct-command wrapper requires a script executor; use the core AI/recipe runner otherwise')
    artifacts = resolve_worklog_root(workspace) / 'integrations/human-input' / session / uuid.uuid4().hex
    result = subprocess.run([launcher, 'runtime', 'command', 'execute', '--artifacts-dir', str(artifacts)],
                            input=plan.stdout, cwd=workspace, capture_output=True, text=True, timeout=300,
                            env={**os.environ,'AI_EVO_HUMAN_ADAPTER':adapter})
    if result.returncode not in (0, 3):
        raise ConversationError('catalog execution failed: ' + result.stderr.strip()[:1000])
    output = artifacts / 'output.json'
    if not output.is_file(): raise ConversationError('catalog execution did not produce validated output')
    value = json.loads(output.read_text())
    semantic = value.get('human_request') if isinstance(value, dict) else None
    if isinstance(semantic, dict) and set(semantic) == {'command', 'issue', 'question', 'options', 'snapshot'}:
        from .catalog_confirmation import request
        requested_issue = inputs.get('issue', inputs.get('epic_issue'))
        if requested_issue is not None and str(semantic['issue']) != requested_issue:
            raise ConversationError('catalog question issue differs from the requested issue')
        registered = request(workspace, semantic, adapter=adapter)
        value['human_request'] = {'kind': 'catalog-choice', 'id': registered['id'],
                                  'issue': registered['issue'], 'request_sha256': registered['request_sha256']}
    presentation = artifacts / 'output.md'
    return value, presentation.read_text() if presentation.is_file() else result.stdout
