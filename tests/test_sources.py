import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch


loader = importlib.machinery.SourceFileLoader('ccfleet_source_tests', str(Path(__file__).resolve().parents[1] / 'ccfleet'))
spec = importlib.util.spec_from_loader(loader.name, loader)
app = importlib.util.module_from_spec(spec)
loader.exec_module(app)

ENGINE = shutil.which('ccusage')
QUIET = {'CCUSAGE_TELEMETRY_DISABLED': '1', 'DO_NOT_TRACK': '1', 'CCUSAGE_OFFLINE': '1', 'TZ': 'UTC'}

class SourceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='ccfleet-sources-')
        self.addCleanup(temp.cleanup)
        self.root = Path(os.path.realpath(temp.name))
        self.data = self.root / 'data'
        self.device = self.data / 'devices' / 'laptop'
        self.codex = self.root / 'codex'
        self.zcode = self.root / 'zcode'
        self.db = self.zcode / 'cli' / 'db' / 'db.sqlite'
        self.state = {}
        self.output = io.StringIO()
        for item in (patch.object(app, 'ZCODE_CACHE', str(self.root / 'cache')),
                     patch.object(app, 'STATE_PATH', str(self.root / 'state' / 'sync.json')),
                     patch.object(app, 'CONFIG_PATH', str(self.root / 'config.json')),
                     patch.dict(os.environ, dict(QUIET, HOME=str(self.root))),
                     contextlib.redirect_stdout(self.output)):
            item.__enter__()
            self.addCleanup(item.__exit__, None, None, None)
        if ENGINE:
            patcher = patch.object(app, 'which_ccusage', return_value=ENGINE)
            patcher.start()
            self.addCleanup(patcher.stop)

    def sync(self, **options):
        return app.mirror_tree({}, self.state, [], str(self.codex), str(self.device),
                               zcode_dir=str(self.zcode), **options)

    def engine(self, *args, **env):
        if not ENGINE:
            self.skipTest('ccusage is not installed')
        # Combined reports refuse a Claude folder that does not exist.
        (self.root / 'none' / 'projects').mkdir(parents=True, exist_ok=True)
        base = {'CODEX_HOME': str(self.root / 'none'), 'ZCODE_HOME': str(self.root / 'none'),
                'CLAUDE_CONFIG_DIR': str(self.root / 'none')}
        result = subprocess.run([ENGINE] + list(args) + ['--json', '--offline', '-z', 'UTC'],
                                env=dict(os.environ, **dict(base, **env)),
                                capture_output=True, text=True, check=True)
        return json.loads(result.stdout)


SCHEMA = '''create table session(id text primary key, directory text not null, title text);
create table model_usage(id text primary key, session_id text not null references session(id) on delete cascade,
 provider_id text, model_id text, status text, started_at integer, input_tokens integer, output_tokens integer,
 reasoning_tokens integer, cache_creation_input_tokens integer, cache_read_input_tokens integer,
 computed_total_tokens integer, error_message text, raw_usage_json text)'''


def request(name, number=1, **changes):
    return dict({'id': name, 'session_id': 'sess_1', 'provider_id': 'account:zai-individual-coding-plan',
                 'model_id': 'GLM-5.4', 'status': 'completed', 'started_at': 1796388684897 + number * 86400000,
                 'input_tokens': 1000 * number, 'output_tokens': 10, 'reasoning_tokens': 5,
                 'cache_creation_input_tokens': 0, 'cache_read_input_tokens': 400,
                 'computed_total_tokens': 1000 * number + 10, 'error_message': 'SENTINEL',
                 'raw_usage_json': '{"prompt":"SENTINEL"}'}, **changes)


class ZCodeTests(SourceTests):
    def open(self, wal=False):
        fresh = not self.db.exists()
        self.db.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(str(self.db))
        db.execute('pragma foreign_keys = on')
        if wal:
            db.execute('pragma journal_mode = wal')
        if fresh:
            db.executescript(SCHEMA)
        return db

    def add(self, db, *rows):
        for row in rows:
            db.execute('insert or ignore into session values (?, ?, ?)', (row['session_id'], '/SENTINEL/path', 'SENTINEL'))
            db.execute('insert or replace into model_usage (%s) values (%s)'
                       % (','.join(row), ','.join('?' * len(row))), list(row.values()))
        db.commit()

    def fill(self, *rows):
        db = self.open()
        self.add(db, *rows)
        db.close()

    def mirror(self):
        return app.mirror_zcode(str(self.zcode), str(self.device))

    def rows(self):
        return app.read_mirror(app.zcode_mirror(str(self.device)))

    def listing(self):
        return sorted(os.listdir(self.db.parent))

    def test_only_allowlisted_fields_of_completed_requests_are_mirrored(self):
        self.fill(request('b', 2), request('a', 1), request('c', status='error'), request('d', status='running'),
                  request('path', 3, model_id='/Users/SENTINEL/model.gguf', provider_id='https://SENTINEL@host/v1'),
                  request('drive', 4, model_id='C:/SENTINEL/x'))
        self.assertEqual(self.sync()[:2], (4, 1))
        text = Path(app.zcode_mirror(str(self.device))).read_text()
        self.assertNotIn('SENTINEL', text)
        self.assertEqual([row['id'] for row in self.rows()], ['a', 'b', 'path', 'drive'])
        self.assertLessEqual(set().union(*self.rows()), set(app.ZCODE_ID_FIELDS + app.ZCODE_COUNT_FIELDS))
        self.assertRegex(self.rows()[2]['model_id'], r'^id-[0-9a-f]{16}$')
        self.assertEqual([app.strip_zcode_row(row) for row in self.rows()], self.rows())
        self.assertEqual(self.sync()[:2], (0, 0))

    def test_deleted_rows_stay_and_corrected_rows_converge(self):
        self.fill(request('a', 1), request('b', 2, session_id='sess_2'))
        self.assertEqual(self.mirror(), 2)
        db = self.open()
        db.execute("delete from session where id = 'sess_2'")
        self.add(db, request('a', 1, output_tokens=99), request('c', 3))
        self.assertEqual(db.execute('select count(*) from model_usage').fetchone()[0], 2)
        db.close()
        self.assertEqual(self.mirror(), 2)
        self.assertEqual([(row['id'], row['output_tokens']) for row in self.rows()], [('a', 99), ('b', 10), ('c', 10)])
        stamp = app.file_stamp(app.zcode_mirror(str(self.device)))
        self.assertEqual(self.mirror(), 0)
        self.assertEqual(app.file_stamp(app.zcode_mirror(str(self.device))), stamp)

    def test_live_database_is_read_without_creating_files(self):
        db = self.open(wal=True)
        self.addCleanup(db.close)
        self.add(db, request('a'))
        with self.subTest('writer open, rows still in the log'):
            before = self.listing()
            self.assertIn('db.sqlite-wal', before)
            self.assertEqual(self.mirror(), 1)
            self.assertEqual(self.listing(), before)
            self.add(db, request('b', 2))  # and ZCode can still write
            self.assertEqual(self.mirror(), 1)
        with self.subTest('log without its index'):
            other = self.root / 'copied' / 'cli' / 'db'
            other.mkdir(parents=True)
            for name in ('db.sqlite', 'db.sqlite-wal'):
                shutil.copy(self.db.parent / name, other)
            self.assertEqual(len(app.read_zcode(str(self.root / 'copied'))), 2)
            self.assertEqual(sorted(os.listdir(other)), ['db.sqlite', 'db.sqlite-wal'])
        db.close()
        for name in self.listing()[1:]:
            (self.db.parent / name).unlink()
        with self.subTest('closed cleanly'):
            self.assertEqual(len(app.read_zcode(str(self.zcode))), 2)
            self.assertEqual(self.listing(), ['db.sqlite'])

    def test_a_read_that_raced_a_checkpoint_is_repeated(self):
        self.open(wal=True).close()
        self.fill(request('a'))
        for name in self.listing()[1:]:
            (self.db.parent / name).unlink()
        query, calls = app.query_zcode, []

        def racing(uri):
            calls.append(uri)
            if len(calls) < limit:
                os.utime(self.db, ns=(len(calls), len(calls)))
            return query(uri)
        with patch.object(app, 'query_zcode', racing):
            limit = 2
            self.assertEqual(len(app.read_zcode(str(self.zcode))), 1)
            self.assertEqual(len(calls), 2)
            limit = 99
            with self.assertRaisesRegex(RuntimeError, 'kept changing'):
                app.read_zcode(str(self.zcode))
        # The log disappears between looking and copying: ZCode just closed.
        (self.db.parent / 'db.sqlite-wal').write_bytes(b'x')

        def closing(source, target):
            os.unlink(self.db.parent / 'db.sqlite-wal')
            raise FileNotFoundError(source)
        with patch.object(app.shutil, 'copyfile', closing):
            self.assertEqual(len(app.read_zcode(str(self.zcode))), 1)

    def test_unusable_databases_never_fail_a_sync_or_touch_the_archive(self):
        self.fill(request('a'))
        self.mirror()
        archive = Path(app.zcode_mirror(str(self.device))).read_bytes()
        good = self.db.read_bytes()

        def changed(sql):
            db = self.open()
            db.execute(sql)
            db.commit()
            db.close()
        for name, damage in (('missing', self.db.unlink), ('garbage', lambda: self.db.write_bytes(b'not a database' * 99)),
                             ('empty', lambda: self.db.write_bytes(b'')), ('truncated', lambda: self.db.write_bytes(good[:5000])),
                             ('column gone', lambda: changed('alter table model_usage rename column input_tokens to tokens_in')),
                             ('table gone', lambda: changed('drop table model_usage'))):
            with self.subTest(name):
                self.db.write_bytes(good)
                damage()
                self.assertEqual(self.sync(), (0, 0, 0, 0))
                self.assertEqual(Path(app.zcode_mirror(str(self.device))).read_bytes(), archive)
        self.assertIn('archived usage is kept', self.output.getvalue())

    def test_locked_database_is_left_for_the_next_sync(self):
        self.fill(request('a'))
        db = self.open()
        self.addCleanup(db.close)
        db.execute('begin exclusive')
        connect = sqlite3.connect
        with patch.object(sqlite3, 'connect', lambda *args, **options: connect(*args, **dict(options, timeout=0.05))):
            self.assertEqual(self.mirror(), 0)
        self.assertIn('locked', self.output.getvalue())
        self.assertFalse(os.path.exists(app.zcode_mirror(str(self.device))))
        db.rollback()
        self.assertEqual(self.mirror(), 1)

    def test_older_databases_without_optional_columns(self):
        self.fill(request('a'))
        db = self.open()
        for column in ('provider_id', 'computed_total_tokens', 'reasoning_tokens'):
            db.execute('alter table model_usage drop column ' + column)
        db.close()
        self.assertEqual(self.mirror(), 1)
        self.assertNotIn('provider_id', self.rows()[0])

    def test_reports_from_split_mirrors_equal_the_original(self):
        self.fill(*[request('r%d' % n, n % 5 + 1, model_id=('GLM-5.4', 'GLM-5.3-Flash')[n % 2],
                            provider_id=(None, 'x', 'account:zai-individual-coding-plan')[n % 3]) for n in range(40)])
        rows = app.read_zcode(str(self.zcode))
        for device, part in (('one', rows[:20]), ('two', rows[15:])):  # five rows reach both
            path = Path(app.zcode_mirror(str(self.data / 'devices' / device)))
            path.parent.mkdir(parents=True)
            path.write_bytes(app.mirror_bytes(part))
        env = app.fleet_env({}, str(self.data))
        self.assertEqual(len(env['ZCODE_HOME'].split(',')), 2)
        for command in (['zcode', 'daily'], ['zcode', 'weekly'], ['zcode', 'monthly'], ['daily'], ['session']):
            with self.subTest(command):
                original = self.engine(*command, ZCODE_HOME=str(self.zcode))
                self.assertGreater(original['totals']['totalTokens'], 0)
                self.assertEqual(self.engine(*command, ZCODE_HOME=env['ZCODE_HOME']), original)

    def test_totals_do_not_dip_before_or_double_after_the_first_sync(self):
        self.fill(request('a'), request('b', 2))
        (self.device / 'claude' / 'projects').mkdir(parents=True)  # synced by an older ccfleet
        cfg = {'deviceId': 'laptop', 'zcodeDir': str(self.zcode)}
        before = app.fleet_env(cfg, str(self.data))
        self.assertEqual(before['ZCODE_HOME'], str(self.zcode))
        self.mirror()
        after = app.fleet_env(cfg, str(self.data))
        self.assertNotIn(str(self.zcode), after['ZCODE_HOME'].split(','))
        self.assertEqual(self.engine('zcode', 'daily', ZCODE_HOME=before['ZCODE_HOME']),
                         self.engine('zcode', 'daily', ZCODE_HOME=after['ZCODE_HOME']))

    def test_a_used_but_empty_database_counts_as_mirrored(self):
        self.fill()
        self.assertEqual(self.mirror(), 0)
        self.assertEqual(self.rows(), [])
        self.assertEqual(app.unmirrored_zcode({'deviceId': 'laptop', 'zcodeDir': str(self.zcode)}, str(self.data)), [])

    def test_without_any_zcode_usage_reports_never_look_at_the_live_folder(self):
        (self.device / 'claude' / 'projects').mkdir(parents=True)
        with patch.dict(os.environ, {'ZCODE_HOME': '/live'}):
            home = app.fleet_env({'deviceId': 'laptop', 'zcodeDir': str(self.zcode)}, str(self.data))['ZCODE_HOME']
        self.assertEqual(home, str(self.data / '.empty' / 'zcode'))
        self.assertEqual(os.listdir(home), [])

    def test_cached_database_is_rebuilt_only_when_the_mirror_changes(self):
        self.fill(request('a'))
        self.mirror()
        home = app.fleet_env({}, str(self.data))['ZCODE_HOME']
        cached = os.path.join(home, 'cli', 'db', 'db.sqlite')
        stamp = app.file_stamp(cached)
        app.fleet_env({}, str(self.data))
        self.assertEqual(app.file_stamp(cached), stamp)
        self.fill(request('b', 2))
        self.mirror()
        app.fleet_env({}, str(self.data))
        self.assertNotEqual(app.file_stamp(cached), stamp)
        Path(cached).write_bytes(b'damaged')
        app.fleet_env({}, str(self.data))
        self.assertEqual(len(app.read_zcode(home)), 2)
        self.assertEqual(os.listdir(os.path.dirname(cached)), ['db.sqlite'])

    def test_two_reports_at_once_always_see_a_whole_database(self):
        mirror = Path(app.zcode_mirror(str(self.device)))
        mirror.parent.mkdir(parents=True)
        versions = [app.mirror_bytes([app.strip_zcode_row(request('r%d' % n, n + 1)) for n in range(size)])
                    for size in (50, 80)]
        mirror.write_bytes(versions[0])
        failures, counts = [], set()

        def report():
            try:
                for _ in range(25):
                    counts.add(len(app.read_zcode(app.zcode_report_home(str(mirror.parent)))))
            except Exception as exc:  # noqa: BLE001 -- any failure is the finding
                failures.append(repr(exc))
        threads = [threading.Thread(target=report) for _ in range(4)]
        for thread in threads:
            thread.start()
        for number in range(40):
            app.write_mirror(str(mirror), versions[number % 2])
        for thread in threads:
            thread.join()
        self.assertEqual(failures, [])
        self.assertLessEqual(counts, {50, 80})

    def test_a_damaged_mirror_is_named_and_the_others_still_count(self):
        self.fill(request('a'))
        self.mirror()
        bad = Path(app.zcode_mirror(str(self.data / 'devices' / 'broken')))
        bad.parent.mkdir(parents=True)
        bad.write_text('<<<<<<< HEAD\n')
        with contextlib.redirect_stderr(io.StringIO()) as errors:
            env = app.fleet_env({}, str(self.data))
        self.assertIn('ZCode usage of broken is missing', errors.getvalue())
        self.assertEqual([os.path.basename(home) for home in env['ZCODE_HOME'].split(',')], ['laptop'])

    def test_report_cache_notices_zcode_changes(self):
        self.fill(request('a'))
        self.mirror()
        with patch.object(app, 'load_config', return_value={}), patch.object(app.time, 'time', return_value=0), \
                patch.object(app, 'which_ccusage', return_value=sys.executable):
            env = dict(app.fleet_env({}, str(self.data)), CLAUDE_CONFIG_DIR=str(self.root / 'none'))
            key = app.report_cache_key(env, ['zcode', 'daily'])
            self.assertIsNotNone(key)
            self.assertEqual(app.report_cache_key(env, ['zcode', 'daily']), key)
            self.fill(request('b', 2))
            self.mirror()
            app.fleet_env({}, str(self.data))
            self.assertNotEqual(app.report_cache_key(env, ['zcode', 'daily']), key)

    def test_doctor_checks_what_zcode_still_has(self):
        if not ENGINE:
            self.skipTest('ccusage is not installed')
        self.fill(request('a'), request('b', session_id='sess_2'))
        self.mirror()
        db = self.open()
        db.execute("delete from session where id = 'sess_2'")
        self.add(db, request('c'))
        db.close()
        self.assertTrue(app.doctor_zcode(str(self.zcode), str(self.device)))
        self.assertIn('1 request not mirrored yet', self.output.getvalue())
        self.assertIn('+ 1 request archived in repo', self.output.getvalue())
        path = Path(app.zcode_mirror(str(self.device)))
        path.write_text(path.read_text().replace('"input_tokens":1000', '"input_tokens":900'))
        self.assertFalse(app.doctor_zcode(str(self.zcode), str(self.device)))
        self.assertTrue(app.doctor_zcode(str(self.root / 'none'), str(self.device)), 'nothing to compare with')
        self.assertTrue(app.doctor_zcode(str(self.zcode), str(self.root / 'none')), 'never mirrored')

    def git_data(self):
        for args in (['init', '-q', '-b', 'main'], ['config', 'user.email', 't@example.com'],
                     ['config', 'user.name', 't'], ['add', '-A'], ['commit', '-qm', 'base', '--allow-empty']):
            subprocess.run(['git'] + args, cwd=str(self.data), check=True, capture_output=True)

    def test_sync_commits_the_mirror_and_reports_accept_zcode(self):
        if not ENGINE:
            self.skipTest('ccusage is not installed')
        self.fill(request('a'))
        self.data.mkdir()
        self.git_data()
        cfg = {'dataDir': str(self.data), 'deviceId': 'laptop', 'claudeDirs': [], 'codexDir': str(self.codex),
               'zcodeDir': str(self.zcode), 'autoPush': False, 'autoUpdate': False, 'autoUpdateCcusage': False,
               'syncCodexAnalytics': False, 'collectOtherUsers': False, 'reportTimezone': 'UTC'}
        app.write_json(app.CONFIG_PATH, cfg)
        app.sync_device([])
        meta = app.read_json(str(self.device / 'meta.json'))
        self.assertEqual((meta['zcodeRecords'], meta['schemaVersion']), (1, app.SCHEMA_VERSION))
        tracked = subprocess.run(['git', 'ls-files'], cwd=str(self.data), capture_output=True, text=True).stdout
        self.assertIn('devices/laptop/zcode/usage.jsonl', tracked)
        self.output.truncate(0)
        app.cmd_report(['zcode', 'daily', '--no-pull', '--offline'])
        self.assertIn('GLM-5.4', self.output.getvalue())
        saved = self.root / 'report.json'
        app.cmd_snapshot(['--output', str(saved), 'zcode', 'daily', '--offline', '--no-pull'])
        payload = app.verify_snapshot(str(saved))['snapshot']
        self.assertEqual(payload['report']['totals']['totalTokens'], 1010)
        self.assertIn('devices/laptop/zcode/usage.jsonl', payload['sourceFiles'])

    def test_snapshot_leaves_out_and_mentions_an_unmirrored_database(self):
        if not ENGINE:
            self.skipTest('ccusage is not installed')
        self.fill(request('a'))
        projects = self.device / 'claude' / 'projects' / 'p'
        projects.mkdir(parents=True)
        (projects / 'a.jsonl').write_text('')
        self.git_data()
        app.write_json(app.CONFIG_PATH, {'dataDir': str(self.data), 'deviceId': 'laptop', 'zcodeDir': str(self.zcode)})
        saved = self.root / 'report.json'
        with contextlib.redirect_stderr(io.StringIO()) as errors:
            app.cmd_snapshot(['--output', str(saved), 'daily', '--offline', '--no-pull'])
        payload = app.verify_snapshot(str(saved))['snapshot']
        self.assertEqual(payload['report']['totals']['totalTokens'], 0)
        self.assertIn('ZCode usage is not in the data repo', payload['sourceWarnings'][0])
        self.assertIn('ZCode usage is not in the data repo', errors.getvalue())

    def test_source_folder_setting(self):
        with patch.dict(os.environ, {'ZCODE_HOME': '/elsewhere'}):
            self.assertEqual(app.load_config()['zcodeDir'], '/elsewhere')
            app.write_json(app.CONFIG_PATH, {'zcodeDir': '~/z'})
            self.assertEqual(app.load_config()['zcodeDir'], '~/z')
        os.environ.pop('ZCODE_HOME', None)
        app.write_json(app.CONFIG_PATH, {})
        self.assertEqual(app.load_config()['zcodeDir'], os.path.join(app.HOME, '.zcode'))
        with self.assertRaises(ValueError):
            app.validate_settings({'zcodeDir': ' '})
        self.fill()
        self.assertEqual(app.zcode_homes(' %s , /none' % self.zcode), [str(self.zcode)])
        shutil.copytree(self.zcode, self.root / 'z')
        self.assertEqual(app.zcode_homes('~/z'), [str(self.root / 'z')])

    def test_another_account_with_only_zcode_is_found_and_collected_as_itself(self):
        if app.pwd is None:
            self.skipTest('account database unavailable')
        self.fill(request('a'))
        home = self.root / 'peer'
        home.mkdir()
        self.zcode.rename(home / '.zcode')
        peer = SimpleNamespace(pw_name='zuser', pw_uid=os.getuid() + 1000, pw_dir=str(home), pw_shell='/bin/zsh')
        with patch.object(app, 'passwd_entries', return_value=[peer]), patch.object(app, 'owned_by', return_value=True):
            found = app.local_user_candidates({})
            self.assertEqual([c['zcodeDir'] for c in found if c['eligible']], [str(home / '.zcode')])
            peers = app.collect_other_users({'zcodeDir': '/not/this/one'}, str(self.data), 'laptop', {}, {'platform': 'test'})
            with patch.object(app, 'load_config', return_value={}):
                app.cmd_users([])
        self.assertEqual([p['records'] for p in peers], [1])
        self.assertEqual(app.read_json(str(self.data / 'devices' / 'laptop.zuser' / 'meta.json'))['zcodeRecords'], 1)
        self.assertRegex(self.output.getvalue(), r'zuser +\d+ +- +- +1 file +eligible')


if __name__ == '__main__':
    unittest.main()
