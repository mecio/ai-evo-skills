"""Permanent acceptance of the copyable ACME catalog through public core entrypoints."""
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
import yaml

CORE=Path(__file__).resolve().parents[1]
EXAMPLE=CORE/'examples/acme'

class AcmeAcceptanceTest(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory(prefix='acme-acceptance-');self.addCleanup(temp.cleanup)
        self.base=Path(temp.name);self.root=self.base/'application';self.root.mkdir()
        self.git('init','-q','-b','main');self.git('config','user.name','Local fixture');self.git('config','user.email','fixture@example.invalid')
        (self.root/'app.txt').write_text('local application\n')
        self.git('add','app.txt');self.git('commit','-qm','initial')

    def git(self,*args):
        p=subprocess.run(['git',*args],cwd=self.root,capture_output=True,text=True,timeout=15)
        self.assertEqual(0,p.returncode,p.stderr);return p.stdout.strip()

    def install(self,expected=0):
        p=subprocess.run([str(EXAMPLE/'install'),'--project-root',str(self.root)],capture_output=True,text=True,timeout=90)
        print(p.stdout,p.stderr,flush=True);self.assertEqual(expected,p.returncode,p.stdout+p.stderr)
        return p.stdout+p.stderr

    def cli(self,*args,supplied=None,expected=0):
        p=subprocess.run([str(CORE/'bin/ai-evo-skills'),*args],cwd=self.root,input=json.dumps(supplied) if supplied is not None else None,
                         capture_output=True,text=True,timeout=60)
        self.assertEqual(expected,p.returncode,p.stdout+p.stderr);return p.stdout

    @staticmethod
    def snapshot(root):
        return {str(p.relative_to(root)):p.read_bytes() for p in root.rglob('*') if p.is_file() and not p.is_symlink() and '.git' not in p.parts}

    def test_install_repeatability_and_custom_file_preservation(self):
        self.install();before=self.snapshot(self.root)
        self.assertIn('0 example files installed',self.install())
        self.assertEqual(before,self.snapshot(self.root));self.assertEqual('',self.git('remote'))
        for target in ('.agents/skills','.claude/skills'):
            self.assertTrue((self.root/target/'acme-recipe-local-inspection').is_symlink())
        custom=self.root/'.ai-evo-prj/skills/catalog/commands/acme-cmd-inspect-local-worktree/SKILL.md'
        custom.write_text(custom.read_text()+'\nCustom change\n');before=self.snapshot(self.root)
        self.assertIn('custom file would be replaced',self.install(expected=1))
        self.assertEqual(before,self.snapshot(self.root))

    def test_first_skill_walkthrough_uses_scaffold_contracts(self):
        import re
        (self.root/'.ai-evo').symlink_to(CORE,target_is_directory=True)
        self.cli('workspace','init','--namespace','acme','--adapter','codex','--adapter','claude')
        self.cli('catalog','create','command','review')
        doc=(CORE/'docs/first-skill.md').read_text()
        folder=self.root/'.ai-evo-prj/skills/catalog/commands/acme-cmd-review'
        (folder/'SKILL.md').write_text(re.search(r'````markdown\n(.*?)\n````',doc,re.S)[1]+'\n')
        for name, body in re.findall(r'<!-- first-skill-file: (.*?) -->.*?```(?:json|text)\n(.*?)\n```',doc,re.S):
            (folder/name).write_text(body+'\n')
        glossary=self.root/'.ai-evo-prj/skills/catalog/recipe-input-glossary.yaml'
        glossary.write_text(yaml.safe_dump({'version':'1.0','inputs':{key:{'type':'string','description':key} for key in ('target','focus')}}))
        self.cli('catalog','validate')
        plan=json.loads(self.cli('runtime','command','plan','acme-cmd-review','--adapter','codex','--input','target=HEAD'))
        self.assertEqual('ai',plan['application']['execution']['kind'])
        self.assertEqual('text',plan['application']['output_contract']['format'])

    def test_external_contracts_and_direct_planning(self):
        self.install()
        for path in (EXAMPLE/'catalog/commands').glob('*/SKILL.md'):
            text=path.read_text();interface=yaml.safe_load(text.split('```yaml ai-evo-interface\n')[1].split('```')[0])
            self.assertNotIn('inputs',interface)
            for key in ('input-schema','output-schema','execution'):
                self.assertTrue((path.parent/interface[key]).is_file())
        for path in (EXAMPLE/'catalog/recipes').glob('*/recipe.yaml'):
            recipe=yaml.safe_load(path.read_text());self.assertNotIn('inputs',recipe)
            self.assertTrue((path.parent/recipe['input-schema']).is_file())
            self.assertIn('schema',recipe['outputs']['result'])
        for adapter in ('codex','claude'):
            plan=json.loads(self.cli('runtime','command','plan','acme-cmd-inspect-local-worktree','--adapter',adapter))
            self.assertEqual('script',plan['application']['execution']['kind'])
        self.cli('runtime','command','plan','acme-cmd-inspect-local-worktree','--adapter','codex','--input','unexpected=value',expected=1)
        report_plan=json.loads(self.cli('runtime','command','plan','acme-cmd-report-github-issue-workflow',
            '--adapter','codex','--input','issue=42','--input','requested_recipe=acme-recipe-02-analyze-github-issue-code'))
        report=json.loads(self.cli('runtime','command','execute','--artifacts-dir',str(self.base/'report'),supplied=report_plan))
        self.assertEqual('ready',report['status'])
        self.assertEqual('acme-recipe-02-analyze-github-issue-code',report['recommended_recipe'])


    def test_script_host_recipe_and_active_output_adapter(self):
        self.install();self.git('add','.');self.git('commit','-qm','local setup')
        conv=lambda action, supplied=None:json.loads(self.cli('work','conversations',action,'--adapter','test',supplied=supplied))
        self.assertEqual('running',conv('start')['status']);self.addCleanup(conv,'stop')
        for adapter in ('codex','claude'):
            session=f'issue-42/attempt-01/99-local-inspection-{adapter}'
            plan=json.loads(self.cli('runtime','recipe','plan','acme-recipe-local-inspection','--adapter',adapter,'--input','worklog_session_name='+session))
            results=[];complete=None
            for index in range(3):
                transition=json.loads(self.cli('runtime','recipe','advance',supplied={'plan':plan,'results':results}))
                if transition['status']=='complete':complete=transition;break
                self.assertEqual('ready',transition['status']);step=transition['step']
                self.assertEqual(('script','host')[index],step['application']['execution']['kind'])
                step['application']['command']=['/model-must-not-start']
                output=self.cli('runtime','command','execute','--artifacts-dir',str(self.base/f'{adapter}-{index}'),supplied=step)
                results.append({'step':step['id'],'status':'succeeded','output':output})
            self.assertIsNotNone(complete)
            self.assertEqual(results[0]['output'],results[1]['output'])
            checkpoint=self.root/'.ai-evo-work'/session/'session.json'
            state=json.loads(checkpoint.read_text());self.assertEqual('completed',state['status'])
            entry=json.loads((checkpoint.parent/state['entries'][0]['file']).read_text())
            self.assertEqual(hashlib.sha256(results[0]['output'].encode()).hexdigest(),state['entries'][0]['output_sha256'])
            self.assertEqual(results[0]['output'], entry['output'])
            for fmt in ('markdown','discord'):self.assertIn('Local worktree',complete['presentations'][fmt])
            msg={'channel':{'adapter':'test','conversation_id':'acme-local'},'kind':'workflow_result','text':complete['presentations']['markdown'],
                 'correlation_id':adapter+'-attempt','idempotency_key':adapter+'-result'}
            queued=conv('emit',msg);path=self.root/'.ai-evo-work/conversations/test/received'/(queued['message_id']+'.md')
            for _ in range(100):
                if path.exists():break
                time.sleep(.05)
            self.assertTrue(path.exists());self.assertIn('Local worktree',path.read_text())
        self.assertEqual('running',conv('restart')['status']);conv('emit',msg)
        self.assertEqual('stopped',conv('stop')['status'])
        self.assertEqual(2,len(list(path.parent.glob('*.json'))))
        self.assertEqual('',self.git('remote'))
