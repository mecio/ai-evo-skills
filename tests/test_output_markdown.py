import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from ai_evo_skills.execution import ExecutionError
from ai_evo_skills.output_markdown import parse, render


class MarkdownTest(unittest.TestCase):
    def test_sections_lists_tables_and_markdown(self):
        template = '# Report\n{{#has /jobs}}\n{{ table /jobs | Job=/name | Esito=/ok }}\n{{/has}}{{#has /missing}}Never {{ /unknown }}{{/has}}\n{{ list /notes }}\n{{ markdown /report }}'
        result = render(template, {'jobs':[{'name':'a|b\nc','ok':False}], 'notes':['one','two'], 'report':'## Verified\n- Finding'})
        self.assertIn('| a\\|b<br>c | No |',result)
        self.assertIn('- one\n- two',result)
        self.assertIn('## Verified\n- Finding',result)
        self.assertNotIn('Never',result)

    def test_empty_missing_false_and_invalid_templates(self):
        self.assertEqual('Nessuno.',render('{{ list /items }}',{'items':[]}))
        self.assertEqual('No',render('{{#has /flag}}{{ /flag }}{{/has}}',{'flag':False}))
        for template in ['{{#has /x}}', '{{/has}}', '{{ unknown /x }}', '{{ table /x }}']:
            with self.assertRaises(ExecutionError):parse(template)
        with self.assertRaises(ExecutionError):render('{{ /missing }}',{})
        with self.assertRaises(ExecutionError):render('{{ list /x }}',{'x':{}})
        self.assertEqual('- **Nested**:\n  - value',render('{{ fields /x }}',{'x':{'nested':['value']}}))

    def test_script_validates_before_writing_stdout(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            (root/'data.json').write_text('{"count":2}')
            (root/'schema.json').write_text('{"type":"object","required":["count"],"properties":{"count":{"type":"integer"}}}')
            (root/'out.tpl').write_text('Count: {{ /count }}')
            command=[sys.executable,'-m','ai_evo_skills.output_markdown','--json',str(root/'data.json'),'--schema',str(root/'schema.json'),'--template',str(root/'out.tpl')]
            result=subprocess.run(command,capture_output=True,text=True)
            self.assertEqual(0,result.returncode,result.stderr)
            self.assertEqual('Count: 2',result.stdout)
            (root/'data.json').write_text('{"count":"bad"}')
            result=subprocess.run(command,capture_output=True,text=True)
            self.assertNotEqual(0,result.returncode)
            self.assertEqual('',result.stdout)

    def test_discord_tables_are_labeled_records(self):
        template = '{{ table /rows | Nome=/name | Esito=/ok }}'
        value = {'rows': [{'name': 'A|B', 'ok': False}, {'name': 'C', 'ok': True}]}
        result = render(template, value, format='discord')
        self.assertIn('**Nome**: A\\|B', result)
        self.assertIn('**Esito**: No', result)
        self.assertIn('**Esito**: Sì', result)
        self.assertNotIn('| ---', result)
        self.assertIn('| Nome | Esito |', render(template, value))

    def test_discord_converts_authored_tables_but_preserves_code(self):
        table = '| Campo | Valore |\n| --- | --- |\n| Branch | feature |\n'
        text = render('{{ markdown /report }}', {'report': table + '\n```text\n' + table + '```'}, format='discord')
        self.assertIn('**Campo**: Branch', text)
        self.assertIn('```text\n' + table + '```', text)
