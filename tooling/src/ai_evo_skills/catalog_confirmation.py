"""Catalog-owned questions, with answers accepted only by the active human adapter."""
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import uuid
from .conversation_models import ConversationError
from .conversation_store import IssueConversationStore, _private_directory, _read_json, _write_json
from .discord_publisher import resolve_worklog_root


class DraftConfirmationStore(IssueConversationStore):
    def __init__(self, worklog_root):
        self.issue=0
        self.worklog_root=worklog_root
        self.issue_root=worklog_root
        self.state_dir=worklog_root/'conversations/catalog-draft'
        self.lock_dir=worklog_root/'conversations'
        self.lock_path=self.lock_dir/'catalog-draft.lock'


def store_for(workspace, issue):
    root=resolve_worklog_root(Path(workspace))
    return DraftConfirmationStore(root) if issue==0 else IssueConversationStore(root,issue)


def validate(value):
    if (not isinstance(value, dict) or set(value) != {'command', 'issue', 'question', 'options', 'snapshot'}
            or type(value['issue']) is not int or value['issue']<0
            or not isinstance(value['command'], str) or not re.fullmatch(r'[a-z][a-z0-9-]+', value['command'])
            or not isinstance(value['question'], str) or not 1<=len(value['question'])<=16000
            or not isinstance(value['snapshot'], dict)
            or not isinstance(value['options'], list) or not 2<=len(value['options'])<=5):
        raise ConversationError('invalid catalog human request')
    ids=set()
    for item in value['options']:
        if (not isinstance(item,dict) or set(item)!={'id','label','description'}
                or any(not isinstance(v,str) or not v or len(v)>1000 for v in item.values())
                or not re.fullmatch(r'[a-z][a-z0-9_-]{0,31}',item['id']) or item['id'] in ids):
            raise ConversationError('invalid catalog question options')
        ids.add(item['id'])
    raw=json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False)
    if len(raw)>100000: raise ConversationError('catalog question is too large')
    return hashlib.sha256(raw.encode()).hexdigest()


def _path(store): return store.state_dir/'catalog-confirmation.json'


def _read(store):
    value=_read_json(_path(store))
    if value is None: return None
    if (value.get('schema_version')!=1 or value.get('kind')!='catalog-choice'
            or value.get('issue')!=store.issue or validate(value.get('semantic'))!=value.get('request_sha256')
            or not re.fullmatch(r'[0-9a-f]{32}',value.get('id',''))
            or value.get('status') not in {'pending','answered'}):
        raise ConversationError('invalid catalog confirmation state')
    expires=datetime.fromisoformat(value['expires_at'])
    if expires.tzinfo is None: raise ConversationError('invalid confirmation expiry')
    if datetime.now(timezone.utc)>expires: return None
    return value


def request(workspace, semantic, *, adapter=None):
    if adapter is not None and adapter not in {'discord', 'cli', 'codex', 'claude'}:
        raise ConversationError('invalid catalog question delivery adapter')
    digest=validate(semantic);store=store_for(workspace,semantic['issue'])
    with store.locked():
        value=_read(store)
        if value is None or value['request_sha256']!=digest:
            now=datetime.now(timezone.utc)
            value={'schema_version':1,'kind':'catalog-choice','id':uuid.uuid4().hex,'issue':semantic['issue'],
                'request_sha256':digest,'semantic':semantic,'status':'pending','origin':None,
                'delivery_adapter':(adapter or os.environ.get('AI_EVO_HUMAN_ADAPTER') or
                                    ('discord' if os.environ.get('AI_EVO_CONVERSATION_REQUIRED')=='1' else
                                     os.environ.get('AI_EVO_ADAPTER') if os.environ.get('AI_EVO_ADAPTER') in {'codex','claude'} else 'cli')),
                'created_at':now.isoformat(),'expires_at':(now+timedelta(minutes=30)).isoformat()}
            _private_directory(store.state_dir);_write_json(_path(store),value)
        return value


def pending(workspace,issue):
    store=store_for(workspace,issue)
    with store.locked():
        value=_read(store)
        return value if value and value['status']=='pending' else None


def recorded(workspace, issue):
    """Return the unexpired request, including an answered one, for adapter checks."""
    store = store_for(workspace, issue)
    with store.locked():
        return _read(store)


def answered(workspace, issue, identity, *, adapter, session, actor):
    store = store_for(workspace, issue)
    with store.locked():
        value = _read(store)
        origin = value.get('origin') if value else None
        return (value if value and value['id'] == identity and value['status'] == 'answered'
                and origin == {'adapter': adapter, 'session': session, 'actor': actor}
                and value.get('answered_by') == actor else None)


def claim_native(workspace, issue, identity, *, adapter):
    """Route an unpresented native question to the verified recipe coordinator."""
    if adapter not in {'codex', 'claude'}:
        raise ConversationError('invalid native question adapter')
    store = store_for(workspace, issue)
    with store.locked():
        value = _read(store)
        if (value is None or value['id'] != identity or value['status'] != 'pending'
                or value['origin'] is not None
                or value['delivery_adapter'] not in {'cli', 'codex', 'claude'}):
            raise ConversationError('native catalog question is already presented or belongs to another adapter')
        value['delivery_adapter'] = adapter
        _write_json(_path(store), value)
        return value


def present(workspace,issue,identity,*,adapter,session,actor=''):
    if adapter not in {'codex','claude','discord','cli'} or not session:
        raise ConversationError('invalid human adapter origin')
    store=store_for(workspace,issue)
    with store.locked():
        value=_read(store)
        if value is None or value['id']!=identity or value['status']!='pending':
            raise ConversationError('catalog question is no longer pending')
        if value.get('delivery_adapter')!=adapter: raise ConversationError('question belongs to another delivery adapter')
        origin={'adapter':adapter,'session':session,'actor':actor}
        if value['origin'] is not None and value['origin']!=origin:
            raise ConversationError('catalog question belongs to another human adapter session')
        value['origin']=origin
        # Only answers received after delivery can authorize the snapshot.
        if 'presented_at' not in value: value['presented_at']=datetime.now(timezone.utc).isoformat()
        _write_json(_path(store),value)
        return value


def answer(workspace,issue,identity,choice,*,adapter,session,actor,received_at=None):
    store=store_for(workspace,issue)
    with store.locked():
        value=_read(store)
        if value is None or value['id']!=identity or value['status']!='pending':
            raise ConversationError('catalog question expired, changed or was already answered')
        origin=value['origin']
        if (not actor or not origin or origin['adapter']!=adapter or origin['session']!=session
                or origin['actor'] and origin['actor']!=actor):
            raise ConversationError('answer belongs to another adapter, actor or session')
        if received_at:
            received=datetime.fromisoformat(received_at)
            if received.tzinfo is None or received<datetime.fromisoformat(value['presented_at']):
                raise ConversationError('answer predates the displayed question')
        if choice not in {o['id'] for o in value['semantic']['options']}:
            raise ConversationError('invalid selection')
        value.update(status='answered',choice=choice,answered_by=actor,answered_at=datetime.now(timezone.utc).isoformat())
        _write_json(_path(store),value)
        return value


def text(value):
    semantic=value['semantic']
    return semantic['question']+'\n\n'+'\n'.join(o['id']+': '+o['label']+' — '+o['description'] for o in semantic['options'])


def terminal_answer(workspace, value):
    import getpass
    if os.environ.get('AI_EVO_CAPABILITY_DIRECTORY') or os.environ.get('AI_EVO_CONVERSATION_REQUIRED') == '1': return False
    semantic=value.get('human_request') if isinstance(value,dict) else None
    if isinstance(semantic,dict) and set(semantic)=={'command','issue','question','options','snapshot'}:
        registered=request(workspace,semantic)
        semantic={'kind':'catalog-choice','id':registered['id'],'issue':registered['issue'],
                  'request_sha256':registered['request_sha256']}
    if not isinstance(semantic,dict) or semantic.get('kind')!='catalog-choice': return False
    current=pending(workspace,semantic['issue'])
    if not current or current['id']!=semantic.get('id') or current.get('delivery_adapter')!='cli': return False
    session='terminal-'+uuid.uuid4().hex;actor=f'local:{os.getuid()}:{getpass.getuser()}'
    with open('/dev/tty','r+') as terminal:
        current=present(workspace,current['issue'],current['id'],adapter='cli',session=session,actor=actor)
        terminal.write(text(current)+'\nSelection (empty cancels): ');terminal.flush()
        selected=terminal.readline().strip()
    if selected not in {o['id'] for o in current['semantic']['options']}: return False
    answer(workspace,current['issue'],current['id'],selected,adapter='cli',session=session,actor=actor)
    return True


def creation_authorization(workspace, draft, repository, draft_id):
    """Read proof already validated by IssueCreationService; never infer consent."""
    if not draft_id or not re.fullmatch(r'[0-9a-f]{32}',draft_id):
        raise ConversationError('managed creation needs a core draft identity')
    directory=resolve_worklog_root(Path(workspace))/'conversations/creation'
    found=[]
    for path in directory.glob('*.json'):
        value=_read_json(path)
        if not value or value.get('draft_id')!=draft_id: continue
        context=value.get('context')
        if (value.get('repository')!=repository or value.get('status') not in {'creating','created'}
                or not value.get('actor') or not value.get('last_event')
                or not isinstance(context,dict) or context.get('stage')!='ready' or context.get('text_approved') is not True
                or not isinstance(draft,dict) or draft.get('creation_authorized') is not True
                or any(context.get(k)!=draft.get(k) for k in ('title','body','assignees'))):
            raise ConversationError('draft differs from the human-authorized creation dialogue')
        found.append(value)
    if len(found)!=1: raise ConversationError('human-authorized creation dialogue is missing or ambiguous')
    return {'authorized':True,'draft_id':draft_id,'actor':found[0]['actor'],'repository':repository}
