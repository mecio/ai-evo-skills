"""Local outbound transport for workflow acceptance; never runs a model or network client."""
from dataclasses import fields
import fcntl
import hashlib
import json
import os
from pathlib import Path
import signal
import threading

from .channel_protocol import DeliveryReceipt
from .conversation_models import ChannelRef, ConversationError, OutboundMessage
from .conversation_store import _private_directory, _read_json, _write_json
from .human_confirmation_setup import atomic_text
from .service_supervisor import ConversationLifecycle


def decode(value):
    try:
        if not isinstance(value, dict) or set(value) - {f.name for f in fields(OutboundMessage)}:
            raise ValueError('unknown outbound fields')
        value = dict(value)
        value['channel'] = ChannelRef(**value['channel'])
        for name in ('links', 'actions'):
            items = value.get(name, [])
            if not isinstance(items, (list, tuple)): raise ValueError('invalid '+name)
            value[name] = tuple(items)
        message = OutboundMessage(**value)
        if message.channel.adapter != 'test': raise ValueError('expected test channel')
        if any(not isinstance(link, str) for link in message.links): raise ValueError('invalid links')
        if any(not isinstance(a, dict) or not isinstance(a.get('label'), str)
               or not isinstance(a.get('command'), str) for a in message.actions):
            raise ValueError('actions require label and command')
        return message
    except (TypeError, KeyError, ValueError) as exc:
        raise ConversationError('invalid test outbound message: '+str(exc)) from exc


def key(message):
    return hashlib.sha256(json.dumps([vars(message.channel), message.idempotency_key], sort_keys=True).encode()).hexdigest()


def markdown(message):
    lines = ['# '+message.kind, '', message.text]
    if message.links: lines += ['', '## Links', '', *['- '+v for v in message.links]]
    if message.actions:
        lines += ['', '## Actions (not executed)', '']
        lines += ['- '+a['label']+': `'+a['command']+'`' for a in message.actions]
    return '\n'.join(lines)+'\n'


class TestConversationSink:
    adapter_id = 'test'

    def __init__(self, worklog_root):
        root = Path(worklog_root)
        _private_directory(root)
        _private_directory(root/'conversations')
        self.directory = root/'conversations/test'
        _private_directory(self.directory)
        for name in ('outbox', 'received'): _private_directory(self.directory/name)

    def _save(self, message, folder):
        message = decode(message.to_dict())
        identifier = key(message)
        path = self.directory/folder/(identifier+'.json')
        value = message.to_dict()
        # JSON serialization canonicalizes tuples before equality checks.
        value = json.loads(json.dumps(value))
        old = _read_json(path)
        if old is not None and old != value:
            raise ConversationError('test delivery idempotency key reused with different content')
        if old is None: _write_json(path, value)
        return identifier

    def _lock(self):
        fd = os.open(self.directory/'delivery.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX)
        return os.fdopen(fd, 'w')

    def enqueue(self, message):
        message = decode(message.to_dict())
        with self._lock():
            # Refuse conflicts with a previously delivered message too.
            identifier = key(message)
            old = _read_json(self.directory/'received'/(identifier+'.json'))
            if old is not None and old != json.loads(json.dumps(message.to_dict())):
                raise ConversationError('test delivery idempotency key reused with different content')
            value = json.loads(json.dumps(message.to_dict()))
            pending = list((self.directory/'outbox').glob('*-'+identifier+'.json'))
            if pending:
                if _read_json(pending[0]) != value:
                    raise ConversationError('test delivery idempotency key reused with different content')
                return identifier
            state = _read_json(self.directory/'sequence.json') or {'next': 1}
            sequence = state['next']
            _write_json(self.directory/'sequence.json', {'next': sequence+1})
            _write_json(self.directory/'outbox'/(f'{sequence:020d}-'+identifier+'.json'), value)
            return identifier

    def send(self, message):
        with self._lock():
            identifier = self._save(message, 'received')
            atomic_text(self.directory/'received'/(identifier+'.md'), markdown(message))
            return DeliveryReceipt((identifier,))

    def drain(self):
        for path in sorted((self.directory/'outbox').glob('*.json')):
            message = decode(_read_json(path))
            self.send(message)
            with self._lock(): path.unlink(missing_ok=True)


def run(root):
    sink = TestConversationSink(root)
    stopped = threading.Event()
    previous = {s: signal.signal(s, lambda *_: stopped.set()) for s in (signal.SIGTERM, signal.SIGINT)}
    try:
        with ConversationLifecycle(root, adapter='test').running():
            while not stopped.is_set():
                sink.drain()
                stopped.wait(0.1)
            sink.drain()
    finally:
        for s, handler in previous.items(): signal.signal(s, handler)
