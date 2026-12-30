import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch


loader = importlib.machinery.SourceFileLoader('ccfleet_archive_tests', str(Path(__file__).resolve().parents[1] / 'ccfleet'))
spec = importlib.util.spec_from_loader(loader.name, loader)
app = importlib.util.module_from_spec(spec)
loader.exec_module(app)

SESSION_ID = '00000000-0000-7000-8000-000000000001'
FILENAME = 'rollout-2026-01-05T00-00-00-' + SESSION_ID + '.jsonl'


def usage_record(second=False):
    total = {'input_tokens': 1500 if second else 1000,
             'cached_input_tokens': 300 if second else 200,
             'output_tokens': 160 if second else 100,
             'reasoning_output_tokens': 80 if second else 50,
             'total_tokens': 1660 if second else 1100}
    last = {'input_tokens': 500, 'cached_input_tokens': 100, 'output_tokens': 60,
            'reasoning_output_tokens': 30, 'total_tokens': 560} if second else dict(total)
    return {'type': 'event_msg', 'timestamp': '2026-01-05T00:00:02Z' if second else '2026-01-05T00:00:01Z',
            'payload': {'type': 'token_count', 'info': {'last_token_usage': last,
                         'total_token_usage': total, 'model_context_window': 272000},
                        'rate_limits': {'private': 'never-upload'}}}


def session_records():
    return [{'type': 'session_meta', 'timestamp': '2026-01-05T00:00:00Z',
             'payload': {'id': SESSION_ID, 'timestamp': '2026-01-05T00:00:00Z',
                         'originator': 'codex_cli_rs', 'source': 'cli', 'cwd': '/private/project'}},
            {'type': 'turn_context', 'timestamp': '2026-01-05T00:00:00Z',
             'payload': {'turn_id': 'turn-1', 'model': 'gpt-5.3-codex', 'instructions': 'never-upload'}},
            {'type': 'response_item', 'timestamp': '2026-01-05T00:00:00Z',
             'payload': {'type': 'message', 'content': 'never-upload'}}, usage_record()]


class ArchivedCodexTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='ccfleet-archives-')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / 'source'
        self.data = self.root / 'data'
        self.device = self.data / 'devices' / 'laptop'
        self.state = {}

    def write_source(self, archived=False):
        path = self.source / ('archived_sessions' if archived else 'sessions/2026/01') / FILENAME
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(app.mirror_bytes(session_records()))
        return path

    def mirror(self):
        return app.mirror_tree({}, self.state, [], str(self.source), str(self.device))

    def native_report(self, codex_home):
        engine = shutil.which('ccusage')
        if not engine:
            self.skipTest('ccusage is not installed')
        result = subprocess.run([engine, 'codex', 'daily', '--json', '--offline', '-z', 'UTC'],
                                env=dict(os.environ, HOME=str(self.root), CODEX_HOME=str(codex_home)),
                                capture_output=True, text=True, check=True)
        return json.loads(result.stdout)

    def test_archive_only_mirror_is_discovered_private_and_incremental(self):
        source = self.write_source(archived=True)
        records, files, consumed, denied = self.mirror()
        self.assertEqual((records, files, denied), (3, 1, 0))
        self.assertEqual(consumed, source.stat().st_size)
        mirror = self.device / 'codex' / 'archived_sessions' / FILENAME
        self.assertTrue(mirror.exists())
        self.assertNotIn('never-upload', mirror.read_text())
        self.assertNotIn('/private/project', mirror.read_text())
        self.assertFalse((self.device / 'codex' / 'sessions').exists())
        self.assertEqual(app.device_roots(str(self.data)), ([], [str(self.device / 'codex')]))
        self.assertEqual(app.fleet_env({}, str(self.data))['CODEX_HOME'], str(self.device / 'codex'))
        with patch('builtins.open', side_effect=AssertionError('unchanged archive reread')):
            self.assertEqual(self.mirror(), (0, 0, 0, 0))
        self.assertEqual(self.native_report(self.source), self.native_report(self.device / 'codex'))
        self.assertEqual(self.native_report(self.device / 'codex')['totals']['totalTokens'], 1100)

    def test_moved_and_extended_source_retains_live_archive_without_double_counting(self):
        source = self.write_source()
        self.mirror()
        live_mirror = self.device / 'codex' / 'sessions' / '2026' / '01' / FILENAME
        original = live_mirror.read_bytes()
        archived = self.source / 'archived_sessions' / FILENAME
        archived.parent.mkdir()
        source.rename(archived)
        with archived.open('ab') as fh:
            fh.write(app.mirror_bytes([usage_record(second=True)]))
        self.mirror()
        self.assertEqual(live_mirror.read_bytes(), original, 'mirrors retain older source data')
        self.assertTrue((self.device / 'codex' / 'archived_sessions' / FILENAME).exists())
        local = self.native_report(self.source)
        self.assertEqual(local['totals']['totalTokens'], 1660)
        self.assertEqual(self.native_report(self.device / 'codex'), local)
        self.assertEqual(self.mirror(), (0, 0, 0, 0))

    def test_compaction_already_covers_archived_files(self):
        self.write_source(archived=True)
        self.mirror()
        mirror = self.device / 'codex' / 'archived_sessions' / FILENAME
        with mirror.open('ab') as fh:
            fh.write(app.mirror_bytes([usage_record()]))
        self.assertEqual(app.compact_mirror(str(self.device))[0], 1)
        self.assertEqual(app.compact_mirror(str(self.device))[0], 0)
        self.assertEqual(self.native_report(self.source), self.native_report(self.device / 'codex'))

    def test_archive_only_other_account_is_eligible_and_users_counts_both_folders(self):
        if app.pwd is None:
            self.skipTest('account database unavailable')
        home = self.root / 'peer'
        archive = home / '.codex' / 'archived_sessions'
        archive.mkdir(parents=True)
        (archive / 'old.jsonl').write_text('{}\n')
        peer = SimpleNamespace(pw_name='archive-user', pw_uid=os.getuid() + 1000,
                               pw_dir=str(home), pw_shell='/bin/zsh')
        with patch.object(app, 'passwd_entries', return_value=[peer]), \
                patch.object(app, 'owned_by', return_value=True):
            candidates = app.local_user_candidates({})
        self.assertEqual(len(candidates), 1)
        self.assertTrue(candidates[0]['eligible'])
        self.assertEqual(candidates[0]['codexDir'], os.path.realpath(home / '.codex'))
        live = home / '.codex' / 'sessions'
        live.mkdir()
        (live / 'new.jsonl').write_text('{}\n')
        with patch.object(app, 'local_user_candidates', return_value=candidates), \
                patch.object(app, 'load_config', return_value={'collectOtherUsers': False}), \
                contextlib.redirect_stdout(io.StringIO()) as output:
            app.cmd_users([])
        self.assertIn('2 files', output.getvalue())
