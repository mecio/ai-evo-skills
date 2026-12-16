"""Deterministic catalog wording, frozen with the exact core effect request."""
import hashlib
import json
from pathlib import Path
from string import Template
from jsonschema import Draft202012Validator
from .conversation_models import ConversationError
from .output_contract import strict_json
from .yaml_loading import load_strict_yaml

TEMPLATE_SCHEMA = strict_json(Path(__file__).with_name('remote-effect-questions.schema.json').read_text())
SCHEMA = strict_json(Path(__file__).with_name('remote-effect-presentation.schema.json').read_text())


def validate(value):
    error = next(Draft202012Validator(SCHEMA).iter_errors(value), None)
    if error: raise ConversationError('invalid remote-effect presentation: '+error.message)
    for message in value['messages'].values():
        if message['approve_label'] == message['decline_label']:
            raise ConversationError('remote-effect choices must be distinct')


def from_catalog(workspace, request):
    catalog = Path(workspace)/'.ai-evo-prj'
    index = catalog/'skills/config/conversations.yaml'
    if not index.exists(): return None  # Older catalogs retain the core fallback.
    if index.is_symlink(): raise ConversationError('unsafe conversation configuration')
    config = load_strict_yaml(index.read_text())
    if not isinstance(config,dict) or not isinstance(config.get('handoffs',{}),dict):
        raise ConversationError('invalid conversation configuration')
    entry = config.get('handoffs', {}).get('remote_effect_questions')
    if entry is None: return None
    if (not isinstance(entry, dict) or set(entry) != {'kind','path','protocol'}
            or entry['kind'] != 'json-template' or type(entry['protocol']) is not int or entry['protocol'] != 1):
        raise ConversationError('invalid remote-effect template mapping')
    relative = Path(entry['path']) if isinstance(entry['path'],str) else Path('/')
    if relative.is_absolute() or '..' in relative.parts or relative.suffix != '.json':
        raise ConversationError('unsafe remote-effect template path')
    path = catalog.resolve(strict=True)
    for part in relative.parts:
        path = path/part
        if path.is_symlink(): raise ConversationError('remote-effect template must not traverse symlinks')
    raw = path.read_bytes()
    if len(raw) > 128*1024: raise ConversationError('remote-effect template is too large')
    template = strict_json(raw.decode('utf-8'))
    error = next(Draft202012Validator(TEMPLATE_SCHEMA).iter_errors(template), None)
    if error:
        raise ConversationError('missing or invalid catalog remote-effect template')
    if request is None: return template
    if request['effect'] not in template['effects']:
        raise ConversationError('missing catalog remote-effect template')
    values = {k:str(request[k]) for k in ('issue','attempt','effect','target')}
    values['repository'] = request['target'].split(':',1)[0]
    def render(value):
        if isinstance(value,str):
            try: return Template(value).substitute(values)
            except (KeyError,ValueError) as exc: raise ConversationError('invalid remote-effect placeholder') from exc
        if isinstance(value,dict): return {k:render(v) for k,v in value.items()}
        raise ConversationError('remote-effect message fields must be strings')
    result = {'schema_version':1,'default_language':template['default_language'],
              'messages':render(template['effects'][request['effect']]),
              'template_sha256':hashlib.sha256(raw).hexdigest()}
    validate(result)
    return result


def present(request, language=None):
    frozen = request.get('presentation')
    if frozen is not None:
        validate(frozen)
        language = language if language in frozen['messages'] else frozen['default_language']
        message = frozen['messages'][language]
    else:
        language = language or 'en'
        message = {'question':f"Authorize remote effect: {request['effect']}?",
                   'description':f"Target: {request['target']}",
                   'scope':'Approval applies only to this version; resume through the recipe runtime.',
                   'approve_label':'Approve','decline_label':'Decline'}
    labels = ('Destinazione','Versione contenuto','Riferimento','Scadenza') if language=='it' else ('Target','Content version','Reference','Expires')
    details = (f"Issue #{request['issue']} · {request['attempt']}\n"
               f"{labels[0]}: {request['target']}\n{labels[1]}: {request['resource_version']}\n"
               f"{labels[2]}: {request['request_id']}\n{labels[3]}: {request['expires_at']}")
    return {**message,'language':language,'text':'\n\n'.join([message['question'],message['description'],message['scope'],details])}
