"""Public transformer APIs are usable without templates or the CLI."""
import unittest
from ai_evo_skills.execution import ExecutionError
from ai_evo_skills.output_markdown import render
from ai_evo_skills.output_transformers import MarkdownTransformer, DiscordTransformer, get_transformer


class TransformerTest(unittest.TestCase):
    def test_direct_tables_and_scalars(self):
        rows = [['A|B\nC', False, None], ['D', True, {'files': ['a.py']}]]
        markdown = MarkdownTransformer()
        discord = DiscordTransformer()
        self.assertIn('| A\\|B<br>C | No | — |', markdown.table(['Name', 'OK', 'Detail'], rows))
        self.assertIn('**Name**: A\\|B\n    C', discord.table(['Name', 'OK', 'Detail'], rows))
        for transformer in [markdown, discord]:
            self.assertEqual('Sì', transformer.value(True))
            self.assertEqual('Nessuno.', transformer.table(['Name'], []))
            self.assertEqual('- one\n- two', transformer.list(['one', 'two']))
            self.assertEqual('- **Count**: 0', transformer.fields({'count': 0}))
            with self.assertRaises(ExecutionError):transformer.table(['Name'], [[1, 2]])
            with self.assertRaises(ExecutionError):transformer.list({})

    def test_injected_transformer_receives_resolved_data(self):
        class RecordingTransformer(MarkdownTransformer):
            def table(self, headers, rows):
                self.received = (headers, rows)
                return 'custom result'
        transformer = RecordingTransformer()
        result = render('{{#has /items}}{{ table /items | Value=/x | Optional=/y }}{{/has}}',
                        {'items': [{'x': 7}]}, transformer=transformer)
        self.assertEqual('custom result', result)
        self.assertEqual((['Value', 'Optional'], [[7, None]]), transformer.received)

    def test_factory_and_authored_markdown(self):
        self.assertIsInstance(get_transformer(), MarkdownTransformer)
        self.assertIsInstance(get_transformer('discord'), DiscordTransformer)
        with self.assertRaises(ExecutionError):get_transformer('unknown')
        source = '| Field | Value |\n| --- | --- |\n| Branch | main |\n'
        self.assertEqual(source, MarkdownTransformer().markdown(source))
        self.assertIn('**Field**: Branch', DiscordTransformer().markdown(source))
        code = '```text\n' + source + '```'
        self.assertEqual(code, DiscordTransformer().markdown(code))
