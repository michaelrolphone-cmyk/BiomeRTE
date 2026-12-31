"""Prove read-only commit pinning, moving-head pagination and contextual evidence with real Git."""
import contextlib
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import github_provider
import source_inspection as source


class SourceInspection(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name)
        self.repo = self.folder / 'upstream'
        self.cache = self.folder / 'cache'
        self.repo.mkdir()
        self.git('init', '-q', '-b', 'main')
        self.git('config', 'user.name', 'Fixture')
        self.git('config', 'user.email', 'fixture@example.test')
        for path, text in {
            'src/report.py': 'def make_report(items):\n    return list(items)\n' + '# context\n'*130,
            'tests/test_report.py': 'from report import make_report\nassert make_report([]) == []\n',
            'docs/REPORT.md': 'Call make_report() to get a new list.\n',
            'vendor/unrelated.py': 'must not return',
            'src/tokenAuthorization.cc': 'make_report()',
            'src/credentials/helpers.py': 'make_report()',
            '.settings/private.py': 'must not return',
        }.items():
            file = self.repo / path
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(text)
        (self.repo / 'src/redirect.py').symlink_to('../.settings/private.py')
        (self.repo / 'src/blob.py').write_bytes(b'\0not source')
        self.git('add', '.')
        self.git('commit', '-qm', 'initial source')
        self.pin = self.git('rev-parse', 'HEAD')
        self.addCleanup(patch.stopall)
        patch.object(source, 'source_url', side_effect=lambda project: self.repo.as_uri()).start()
        patch.object(source, 'git_config', side_effect=lambda project: contextlib.nullcontext([])).start()

    def git(self, *args):
        return subprocess.check_output(['git', '-C', str(self.repo), *args]).decode().strip()

    def inspect(self, mode, **kwargs):
        args = dict(mode=mode, project='owner/example', base_branch='main', **kwargs)
        return source.inspect_source(args, self.cache)

    def test_scan_pages_and_context_keep_original_source_identity(self):
        cursor = {}
        pages = []
        for _ in range(8):
            result = self.inspect('scan', cursor=cursor)
            self.assertEqual(result['commit'], self.pin)
            pages.extend(result['excerpts'])
            cursor = result['next_cursor']
            if not cursor:
                break
        self.assertFalse(cursor)
        self.assertEqual({e['path'] for e in pages}, {'src/report.py','tests/test_report.py','docs/REPORT.md'})
        counts = [e for e in pages if e['path']=='src/report.py']
        self.assertEqual(counts[0]['start_line'], 1)
        self.assertEqual(counts[-1]['end_line'], 132)
        self.assertGreater(len(counts), 1)
        (self.repo / 'src/report.py').write_text('def make_report(items): return None\n')
        self.git('add','.')
        self.git('commit','-qm','changed')
        self.assertNotEqual(self.inspect('scan')['commit'], self.pin)
        context = self.inspect('context', commit=self.pin, path='src/report.py', line=2, symbol='make_report')
        e = context['excerpts'][0]
        self.assertEqual(e['blob'], self.git('rev-parse', self.pin+':src/report.py'))
        self.assertIn('return list(items)', e['text'])
        self.assertLessEqual(e['start_line'], 2)
        self.assertGreaterEqual(e['end_line'], 2)
        peers = {x['path']:x for x in context['excerpts'][1:]}
        self.assertIn('assert make_report', peers['tests/test_report.py']['text'])
        self.assertIn('new list', peers['docs/REPORT.md']['text'])
        self.assertTrue(all(x['relationship']=='symbol reference' for x in peers.values()))

    def test_restrictions_are_enforced_before_reading_source(self):
        src = dict(mode='context', project='owner/example', base_branch='main', commit=self.pin,
                   path='src/report.py', line=1)
        for change in [dict(project='x/../bad'), dict(base_branch='--unsafe'), dict(commit='main'),
                       dict(path='../outside'), dict(path='.git/config'), dict(related_paths=['a/../../other']),
                       dict(argv=['command']), dict(line=True)]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                source.validate(dict(src, **change))
        for path in ('src/redirect.py','vendor/unrelated.py','.settings/private.py','src/blob.py','src/tokenAuthorization.cc','src/credentials/helpers.py'):
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.inspect('context', commit=self.pin, path=path, line=1)
        self.assertEqual(github_provider.TOOLS[-1]['inputSchema'], source.SCHEMA)

    def test_proof_search_is_literal_and_pinned_and_reports_its_scope(self):
        focal = dict(commit=self.pin, path='src/report.py', line=2)
        changed = self.repo / 'src/report.py'
        changed.write_text('def replaced(): return None\n')
        self.git('add', '.')
        self.git('commit', '-qm', 'replace implementation')
        result = self.inspect('proof', **focal, query='make_report(', inspect_path='tests/test_report.py')
        search = result['proof_search']
        self.assertEqual(result['commit'], self.pin)
        self.assertEqual(search['matching_files'], 3)
        self.assertEqual(set(search['example_paths']), {'docs/REPORT.md', 'src/report.py', 'tests/test_report.py'})
        self.assertTrue(search['path_tracked'])
        self.assertGreaterEqual(search['eligible_files'], search['matching_files'])
        self.assertIn('return list(items)', result['excerpts'][0]['text'])
        absent = self.inspect('proof', **focal, query='make_report.*', inspect_path='tests/missing.py')
        self.assertEqual(absent['proof_search']['matching_files'], 0)
        self.assertFalse(absent['proof_search']['path_tracked'])
        for change in ({'query': 'a\nb'}, {'query': 'x'}, {'query': 'ok', 'inspect_path': '../elsewhere'},
                       {'query': 'ok', 'inspect_path': 'src/credentials/helpers.py'}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.inspect('proof', **focal, **change)

    def test_document_checks_are_pinned_and_alternate_with_ordinary_source(self):
        doc = 'docs/REPORT.md'
        (self.repo / doc).write_text('Run from the checkout:\npython tools/first.py\n'
                                    'python scripts/missing.py\npython scripts/second.py\n')
        (self.repo / 'tools').symlink_to('src')
        self.git('add', '.')
        self.git('commit', '-qm', 'Document the commands')
        page = self.inspect('scan', probe={})
        check = page['checkout_check']
        self.assertEqual((check['line'], check['absent_at']),
                         (3, ['scripts/missing.py', 'docs/scripts/missing.py']))
        self.assertEqual(page['next_cursor'], {})
        ordinary = self.inspect('scan', probe=page['next_probe'], cursor=page['next_cursor'])
        self.assertNotIn('checkout_check', ordinary)
        second = self.inspect('scan', probe=ordinary['next_probe'], cursor=ordinary['next_cursor'])
        self.assertEqual(second['checkout_check']['script'], 'scripts/second.py')
        (self.repo / 'scripts').mkdir()
        (self.repo / 'scripts/missing.py').write_text('print(1)\n')
        (self.repo / 'docs/scripts').mkdir()
        (self.repo / 'docs/scripts/second.py').write_text('print(2)\n')
        self.git('add', '.')
        self.git('commit', '-qm', 'Supply both scripts')
        new = self.inspect('scan', probe=ordinary['next_probe'])
        self.assertTrue(new['next_probe']['complete'])
        self.assertNotIn('checkout_check', new)
        old = self.inspect('context', commit=page['commit'], path=doc, line=3)
        self.assertEqual(old['checkout_check'], check)
        proof = self.inspect('proof', commit=page['commit'], path=doc, line=3, query='git ls-files')
        self.assertEqual(proof['checkout_check'], check)
        self.assertEqual(proof['proof_search']['matching_files'], 0)
        self.assertEqual(proof['proof_search']['documented_script'],
                         {'literal': 'missing.py', 'matching_files': 1, 'example_paths': [doc]})

    def test_distant_same_file_definition_precedes_unrelated_identically_named_function(self):
        path = 'src/dashboard.c'
        (self.repo / path).write_text('static bool publish(App *a){ return render(a); }\n' +
                                     '// intervening code\n' * 100 + 'if(!publish(a)) return false;\n')
        (self.repo / 'src/radio.c').write_text('bool publish(Radio *r){ return broadcast(r); }\n')
        self.git('add', '.')
        self.git('commit', '-qm', 'Two unrelated functions named publish')
        page = self.inspect('context', commit=self.git('rev-parse', 'HEAD'), path=path, line=102)
        definition = page['excerpts'][1]
        self.assertEqual((definition['path'], definition['start_line']), (path, 1))
        self.assertIn('return render(a)', definition['text'])

    def test_behavior_and_callers_outrank_hints_and_benchmark_fixtures(self):
        focus = 'docs/report_totals.md'
        implementation = 'src/CountRows.inc'
        caller = 'src/Table.cpp'
        test = 'tests/test_rows.cpp'
        lead = '// countRowsIgnored is a different symbol\n' + '// context\n' * 45
        files = {
            focus: 'A new table starts empty.\n`countRows` returns the visible total.\n'
                   'A failed `read_total` keeps the previous count.\n',
            implementation: lead + 'int countRows(Table t){ return read_total(t); }\n',
            caller: lead + 'int display(Table t){ return countRows(t); }\n',
            test: lead + 'void testTotals(){ assert(countRows(one) == 1); }\n',
            'tests/test_report_totals.cpp': 'void unrelated(){ }\n',
            'docs/report_examples.md': 'Different report options.\n',
            'tests/report_totals_benchmark.cpp': 'int measured(){ return countRows(table); }\n',
            'tests/fixtures/report_totals.cpp': 'int countRows(Table ignored){ return 0; }\n',
        }
        for path, content in files.items():
            dest = self.repo / path
            dest.parent.mkdir(exist_ok=True, parents=True)
            dest.write_text(content)
        self.git('add', '.')
        self.git('commit', '-qm', 'Confusing names and source-backed checks')
        pin = self.git('rev-parse', 'HEAD')
        for symbol in ('countRows', ''):
            with self.subTest(symbol=symbol):
                page = self.inspect('context', commit=pin, path=focus, line=3, symbol=symbol,
                                    related_paths=['tests/test_report_totals.cpp', 'docs/report_examples.md'])
                self.assertEqual([e['path'] for e in page['excerpts']], [focus, implementation, test, caller])
                for e in page['excerpts'][1:]:
                    self.assertIn('countRows(', e['text'])
                    self.assertNotIn('countRowsIgnored', e['text'])
                    self.assertEqual(e['relationship'], 'symbol reference')

    def test_context_handles_long_lines_without_losing_the_pinned_anchor(self):
        lines = ['a'*300]*100 + ['return selected'] + ['b'*300]*100
        e = source.around('a.py', 'a'*40, lines, 101, 45, 5200)
        self.assertIn('return selected', e['text'])
        self.assertEqual(e['text'].splitlines()[101-e['start_line']], 'return selected')
        self.assertLess(len(json.dumps(e)), 6500)

    def test_focal_helpers_and_shared_condition_survive_shortlist_before_generic_neighbors(self):
        focus = 'service/batch.h'
        canonical = 'src/projection.h'
        helpers = 'src/rules.h'
        test = 'tests/projection_test.cpp'
        predicate = 'valid_entry(row) && item_count(row) >= MIN_VISIBLE_ROWS'
        files = {
            focus: 'wipe_buffers(rows);\nif (' + predicate + ') emit(row);\n'
                   'if (valid_entry(row) && item_count(row) >= 3) emit(row);\n',
            canonical: '#define MIN_VISIBLE_ROWS 3\n' + '// setup\n' * 45 + 'if (' + predicate + ') deliver(row);\n',
            helpers: 'bool valid_entry(Row row){ return row.ready; }\nint item_count(Row row){ return row.size; }\n',
            test: '#include "../src/projection.h"\nvoid example(){ assert(valid_entry(row)); }\n',
            'tests/test_rules.cpp': 'void other(){ assert(valid_entry(row)); }\n',
        }
        for n in range(5):
            for area in ('src', 'tests'):
                files[f'{area}/a{n}_wipe_buffers.cpp'] = 'void reset(){ wipe_buffers(rows); }\n'
        for path, content in files.items():
            dest = self.repo / path
            dest.parent.mkdir(exist_ok=True, parents=True)
            dest.write_text(content)
        self.git('add', '.')
        self.git('commit', '-qm', 'Shared condition and many unrelated generic calls')
        pin = self.git('rev-parse', 'HEAD')
        for line in (2, 3):
            with self.subTest(line=line), patch.object(source, 'read_lines', wraps=source.read_lines) as reads:
                page = self.inspect('context', commit=pin, path=focus, line=line, symbol='',
                                    related_paths=['src/a0_wipe_buffers.cpp', 'tests/a0_wipe_buffers.cpp'])
                self.assertEqual([e['path'] for e in page['excerpts']], [focus, canonical, test, helpers])
                self.assertIn(predicate, page['excerpts'][1]['text'])
                self.assertLessEqual(reads.call_count, 9)
