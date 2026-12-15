import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from ai_evo_skills.conversation_models import ChannelRef, ConversationError, OutboundMessage
from ai_evo_skills.test_conversation_adapter import TestConversationSink, decode
from ai_evo_skills.service_supervisor import ConversationLifecycle


class TestAdapterTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root/'.ai-evo').symlink_to(Path(__file__).resolve().parents[1], target_is_directory=True)
        subprocess.run(['git', 'init', '-q', str(self.root)], check=True)
        self.work = self.root/'.ai-evo-work'; self.work.mkdir(mode=0o700)
        self.sink = TestConversationSink(self.work)

    def message(self, text='Result\n\n- Done', kind='workflow_result', actions=()):
        return OutboundMessage(ChannelRef('test', 'issue-42'), kind, text, 'attempt-1', 'result-1', actions=actions)

    def cli(self, action, *, value=None, expected=0):
        result = subprocess.run([sys.executable, '-m', 'ai_evo_skills.cli', 'work', 'conversations', action,
                                 '--adapter', 'test'], cwd=self.root, input=json.dumps(value) if value else None,
                                capture_output=True, text=True, timeout=15)
        self.assertEqual(expected, result.returncode, result.stdout+result.stderr)
        return json.loads(result.stdout) if result.returncode == 0 else result

    def wait_delivery(self, identifier):
        path = self.sink.directory/'received'/(identifier+'.md')
        for _ in range(100):
            if path.exists(): return path
            time.sleep(.05)
        self.fail('no delivery from running adapter')

    def test_sink_keeps_structured_actions_without_executing_them(self):
        message = self.message(kind='input_request', actions=({'label':'Approve','command':'!confirm example'},))
        receipt = self.sink.send(message)
        path = self.sink.directory/'received'/(receipt.message_ids[0]+'.json')
        self.assertEqual(message.to_dict()['actions'][0], json.loads(path.read_text())['actions'][0])
        self.assertIn('Actions (not executed)', path.with_suffix('.md').read_text())
        self.assertEqual(0o600, path.stat().st_mode & 0o777)
        self.assertEqual(receipt, self.sink.send(message))
        with self.assertRaises(ConversationError): self.sink.send(self.message('changed'))

    def test_wrong_adapter_and_unknown_fields_are_rejected(self):
        value=self.message().to_dict(); value['channel']['adapter']='discord'
        with self.assertRaises(ConversationError): decode(value)
        value=self.message().to_dict(); value['execute']='anything'
        with self.assertRaises(ConversationError): decode(value)

    def test_queue_replay_repairs_markdown_without_duplicate(self):
        identifier=self.sink.enqueue(self.message()); self.sink.drain()
        path=self.sink.directory/'received'/(identifier+'.md'); path.unlink()
        self.sink.enqueue(self.message()); self.sink.drain()
        self.assertTrue(path.exists())
        self.assertEqual(1,len(list(path.parent.glob('*.json'))))
        with self.assertRaises(ConversationError): self.sink.enqueue(self.message('changed'))

    def test_pending_messages_keep_enqueue_order(self):
        from unittest.mock import patch
        first = self.message()
        second = OutboundMessage(first.channel, 'input_request', 'Choose', 'attempt-1', 'question-2')
        self.sink.enqueue(first); self.sink.enqueue(second)
        seen = []
        original = self.sink.send
        def capture(message):
            seen.append(message.idempotency_key)
            return original(message)
        with patch.object(self.sink, 'send', side_effect=capture): self.sink.drain()
        self.assertEqual(['result-1', 'question-2'], seen)
        self.assertEqual([], list((self.sink.directory/'outbox').iterdir()))

    def test_all_detached_commands_and_output_during_start(self):
        self.assertEqual('stopped',self.cli('status')['status'])
        discord=ConversationLifecycle(self.work)
        discord.directory.mkdir(exist_ok=True)
        sentinel=discord.pid_path; sentinel.write_text('{"fixture":"do not touch"}')
        first=self.cli('start'); self.addCleanup(self.cli,'stop')
        self.assertEqual('running',first['status'])
        self.assertEqual(first['pid'],self.cli('status')['pid'])
        self.cli('start',expected=1)
        queued=self.cli('emit',value=self.message().to_dict())
        path=self.wait_delivery(queued['message_id'])
        self.assertIn('- Done',path.read_text())
        second=self.cli('restart'); self.assertEqual('running',second['status'])
        self.assertNotEqual(first['pid'],second['pid'])
        self.cli('emit',value=self.message().to_dict())
        self.assertEqual('stopped',self.cli('stop')['status'])
        self.assertEqual('stopped',self.cli('stop')['status'])
        self.assertEqual(1,len(list(path.parent.glob('*.json'))))
        self.assertEqual('{"fixture":"do not touch"}',sentinel.read_text())

    def test_foreground_run_delivers_and_stops_on_signal(self):
        process=subprocess.Popen([sys.executable,'-m','ai_evo_skills.cli','work','conversations','run','--adapter','test'],cwd=self.root,
                                 stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,text=True)
        try:
            queued=self.cli('emit',value=self.message().to_dict())
            self.wait_delivery(queued['message_id'])
            process.send_signal(signal.SIGTERM)
            _,err=process.communicate(timeout=10)
            self.assertEqual(0,process.returncode,err)
        finally:
            if process.poll() is None: process.kill(); process.communicate()
        self.assertEqual('stopped',self.cli('status')['status'])
