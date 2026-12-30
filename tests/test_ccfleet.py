import contextlib
import copy
import importlib.machinery
import importlib.util
import io
import json
import os
import re
import subprocess
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch


loader = importlib.machinery.SourceFileLoader('ccfleet', str(Path(__file__).resolve().parents[1] / 'ccfleet'))
spec = importlib.util.spec_from_loader(loader.name, loader)
app = importlib.util.module_from_spec(spec)
loader.exec_module(app)


def wait_for_terminal_exit(process, master, timeout=20):
    """Keep consuming screen output while the child restores its terminal.

    macOS TCSADRAIN waits for the PTY output to be read. Waiting for process
    exit without reading can deadlock the test even after Esc was handled.
    """
    import select
    deadline = time.monotonic() + timeout
    while process.poll() is None and time.monotonic() < deadline:
        if select.select([master], [], [], min(0.1, max(0, deadline - time.monotonic())))[0]:
            os.read(master, 65536)
    return process.wait(timeout=max(0, deadline - time.monotonic()))


def terminal_settings(fd):
    import termios
    settings = termios.tcgetattr(fd)
    # PENDIN is the kernel's pending-input reprocessing state, not an app
    # setting. macOS may set it when canonical mode is restored.
    settings[3] &= ~getattr(termios, 'PENDIN', 0)
    return settings


class CurrencyTests(unittest.TestCase):
    def test_rate_fetch_identifies_application_to_provider(self):
        from urllib.error import HTTPError
        def provider(request, timeout):
            # The live provider rejects the default Python-urllib User-Agent.
            if not hasattr(request, 'get_header') or not request.get_header('User-agent', '').startswith('ccfleet/'):
                raise HTTPError('https://api.frankfurter.dev', 403, 'Forbidden', {}, None)
            return io.StringIO('{"base":"USD","quote":"EUR","date":"2026-09-13","rate":0.9}')
        with tempfile.TemporaryDirectory() as directory, patch.object(app, 'FX_PATH', directory + '/fx.json'), patch.object(app, 'urlopen', side_effect=provider):
            self.assertEqual(app.display_currency({'currency': 'EUR'}).format(10), 'EUR 9.00')

    def test_manual_conversion_and_currency_precision(self):
        self.assertTrue(hasattr(app, 'display_currency'), 'shared currency resolver is missing')
        money = app.display_currency({'currency': 'eur', 'exchangeRate': 0.9})
        self.assertEqual(money.format(12.5), 'EUR 11.25')
        self.assertEqual(app.display_currency({'currency': 'JPY', 'exchangeRate': 150}).format(1.25), 'JPY 188')
        self.assertEqual(app.display_currency({'currency': 'KWD', 'exchangeRate': 0.3}).format(1.25), 'KWD 0.375')

    def test_invalid_rates_never_mislabel_dollars(self):
        self.assertTrue(hasattr(app, 'display_currency'))
        for rate in (0, -1, float('nan'), float('inf'), 'bad', True):
            with self.subTest(rate=rate), self.assertRaises(ValueError):
                app.display_currency({'currency': 'EUR', 'exchangeRate': rate})

    def test_cached_rate_offline_is_dated(self):
        self.assertTrue(hasattr(app, 'display_currency'))
        with tempfile.TemporaryDirectory() as directory, patch.object(app, 'FX_PATH', directory + '/fx.json'):
            app.write_json(app.FX_PATH, {'EUR': {'rate': 0.8, 'date': '2026-09-10', 'fetchedAt': '2026-09-10'}})
            money = app.display_currency({'currency': 'EUR'}, offline=True)
            self.assertEqual(money.format(10), 'EUR 8.00')
            self.assertIn('2026-09-10', money.note)
            self.assertIn('cached', money.note.lower())
            with self.assertRaises(ValueError):
                app.display_currency({'currency': 'GBP'}, offline=True)

    def test_table_converts_breakdowns_and_projections_without_mutating_json(self):
        self.assertTrue(hasattr(app, 'render_report'))
        document = {'blocks': [{'startTime': '2026-09-12T10:00:00Z', 'totalTokens': 1000,
                    'costUSD': 10, 'burnRate': {'costPerHour': 2},
                    'projection': {'totalCost': 15},
                    'modelBreakdowns': [{'modelName': 'test', 'cost': 4}]}],
                    'totals': {'totalTokens': 1000, 'totalCost': 10}}
        original = copy.deepcopy(document)
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            app.render_report(document, app.display_currency({'currency': 'EUR', 'exchangeRate': 0.9}))
        text = output.getvalue()
        for expected in ('EUR 9.00', 'EUR 1.80', 'EUR 13.50', 'EUR 3.60'):
            self.assertIn(expected, text)
        self.assertNotIn('USD', text)
        self.assertEqual(document, original)

    def test_fetched_rate_is_cached_and_invalid_response_cannot_poison_cache(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(app, 'FX_PATH', directory + '/fx.json'):
            with patch.object(app, 'urlopen', return_value=io.StringIO('{"base":"USD","quote":"EUR","date":"2026-09-12","rate":0.9}')):
                self.assertEqual(app.display_currency({'currency': 'EUR'}).format(10), 'EUR 9.00')
            with patch.object(app, 'urlopen', side_effect=AssertionError('fresh cache should prevent a request')):
                self.assertEqual(app.display_currency({'currency': 'EUR'}).format(20), 'EUR 18.00')
            app.write_json(app.FX_PATH, {'EUR': {'rate': 0.8, 'date': '2026-09-10', 'fetchedAt': '2026-09-10'}})
            with patch.object(app, 'urlopen', return_value=io.StringIO('{"base":"GBP","quote":"EUR","date":"2026-09-12","rate":10}')):
                self.assertEqual(app.display_currency({'currency': 'EUR'}).format(10), 'EUR 8.00')
            self.assertEqual(app.read_json(app.FX_PATH)['EUR']['rate'], 0.8)


class InterfaceTests(unittest.TestCase):
    def test_space_selects_and_escape_cancels(self):
        with patch.object(app, 'interactive', return_value=True), patch.object(app, '_getkey', side_effect=['down', ' ']), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(app.menu('Pick', [('one', ''), ('two', '')]), 1)
        with patch.object(app, 'interactive', return_value=True), patch.object(app, '_getkey', return_value='esc'), contextlib.redirect_stdout(io.StringIO()):
            self.assertIsNone(app.menu('Pick', [('one', '')]))

    def test_multiple_selection_is_committed_with_enter(self):
        self.assertTrue(hasattr(app, 'choose_many'))
        with patch.object(app, 'interactive', return_value=True), patch.object(app, '_getkey', side_effect=[' ', 'down', 'down', ' ', '\r']), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(app.choose_many('Accounts', ['alice', 'bob', 'carol'], []), ['alice', 'carol'])

    def test_save_display_name_preserves_storage_identity_and_other_settings(self):
        self.assertTrue(hasattr(app, 'save_settings'))
        original = {'deviceId': 'laptop', 'deviceName': 'laptop', 'currency': 'USD', 'custom': 42}
        changed = dict(original, deviceName='Work laptop', currency='EUR', exchangeRate=0.9)
        with tempfile.TemporaryDirectory() as directory, patch.object(app, 'CONFIG_PATH', directory + '/config.json'):
            app.save_settings(original, changed)
            saved = app.read_json(app.CONFIG_PATH)
            self.assertEqual(saved['deviceId'], 'laptop')
            self.assertEqual(saved['deviceName'], 'Work laptop')
            self.assertEqual(saved['custom'], 42)
            self.assertEqual(saved['currency'], 'EUR')

    def test_invalid_settings_do_not_write(self):
        self.assertTrue(hasattr(app, 'save_settings'))
        with tempfile.TemporaryDirectory() as directory, patch.object(app, 'CONFIG_PATH', directory + '/config.json'):
            app.write_json(app.CONFIG_PATH, {'currency': 'USD'})
            for changed in ({'currency': 'EUR', 'exchangeRate': 0}, {'currency': '!!'}, {'currency': 'USD', 'syncTime': '25:61'}, {'currency': 'USD', 'graphPeriods': -1}):
                with self.subTest(changed=changed), self.assertRaises(ValueError):
                    app.save_settings({'currency': 'USD'}, changed)
                self.assertEqual(app.read_json(app.CONFIG_PATH), {'currency': 'USD'})

    def test_cancel_setup_does_not_create_repo(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(app, 'CONFIG_PATH', directory + '/config.json'), patch.object(app, 'load_config', return_value={'deviceId': 'test', 'dataDir': directory}), patch.object(app.shutil, 'which', return_value='/tool'), patch.object(app, 'gh_login', return_value='test'), patch.object(app, 'ccusage_version', return_value='1'), patch.object(app.subprocess, 'run', return_value=subprocess.CompletedProcess([], 1, '', '')), patch.object(app, 'ask', return_value='test/repo'), patch.object(app, 'menu', return_value=None), patch.object(app, 'cmd_init', side_effect=AssertionError('cancel must not initialize')), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as raised:
                app.cmd_setup([])
            self.assertEqual(raised.exception.code, 0)

    def test_settings_cancel_leaves_config_untouched(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(app, 'CONFIG_PATH', directory + '/config.json'):
            app.write_json(app.CONFIG_PATH, {'currency': 'USD'})
            before = Path(app.CONFIG_PATH).read_bytes()
            with patch.object(app, 'menu', side_effect=[1, 1, None]):
                app.settings_screen()
            self.assertEqual(Path(app.CONFIG_PATH).read_bytes(), before)

    @unittest.skipUnless(os.name == 'posix', 'PTY test requires POSIX')
    def test_real_terminal_settings_save_and_restore_terminal(self):
        import fcntl
        import pty
        import select
        import struct
        import termios
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as directory:
            master, slave = pty.openpty()
            fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack('HHHH', 24, 80, 0, 0))
            original = terminal_settings(slave)
            env = dict(os.environ, HOME=directory, TERM='xterm-256color', NO_COLOR='1')
            process = subprocess.Popen([str(root / 'bin' / 'ccusage')], stdin=slave, stdout=slave, stderr=slave, env=env)
            received = bytearray()

            def expect(marker):
                deadline = time.monotonic() + 5
                while marker not in received:
                    if time.monotonic() > deadline:
                        self.fail('Terminal did not show ' + repr(marker) + ': ' + received.decode(errors='replace'))
                    if select.select([master], [], [], 0.1)[0]:
                        received.extend(os.read(master, 65536))
                received.clear()

            try:
                expect(b'connect this machine to a fleet')
                os.write(master, b'\x1b[A\x1b[A\x1b[A\r')
                expect(b'Device name')
                os.write(master, b'\x1b[B\r')
                expect(b'US dollar')
                os.write(master, b'\x1b[B ')
                expect(b'Settings *')
                os.write(master, b'\x1b[F\x1b[A\r')
                expect(b'Settings saved')
                os.write(master, b'\r')
                expect(b'Dashboard')
                os.write(master, b'\x1b')
                self.assertEqual(wait_for_terminal_exit(process, master), 0)
                self.assertEqual(app.read_json(directory + '/.config/ccfleet/config.json')['currency'], 'EUR')
                self.assertEqual(terminal_settings(slave), original)
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait()
                os.close(master)
                os.close(slave)


class SchedulerTests(unittest.TestCase):
    def test_collection_settings_refresh_existing_timer_privileges(self):
        original = {'currency': 'USD', 'syncMinutes': 60, 'collectOtherUsers': False}
        with tempfile.TemporaryDirectory() as directory, patch.object(app, 'HOME', directory), patch.object(app, 'CONFIG_PATH', directory + '/config.json'), patch.object(app.shutil, 'which', side_effect=lambda name: '/usr/bin/' + name), patch.object(app, 'autosync_target', return_value='/tmp/ccfleet'), patch.object(app, 'local_user_candidates', return_value=[{'claudeState': 'denied', 'codexState': 'absent'}]), patch.object(app.sys, 'platform', 'linux'), patch.object(app.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, 'Linger=yes\n')):
            app.save_settings(original, dict(original, collectOtherUsers=True))
            service = Path(directory) / '.config/systemd/user/ccfleet-sync.service'
            self.assertTrue(service.exists(), 'collection settings must update the existing timer')
            self.assertIn('"/usr/bin/sudo" "-n" "/tmp/ccfleet" sync', service.read_text())

    def test_legacy_collection_change_explains_how_to_refresh_timer(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(app, 'CONFIG_PATH', directory + '/config.json'):
            note = app.save_settings({'currency': 'USD'}, {'currency': 'USD', 'collectOtherUsers': True})
            self.assertIn('autosync', note)

    def test_settings_cannot_disable_a_user_timer_under_sudo(self):
        self.assertTrue(hasattr(app, 'SUDO_OWNER'))
        with patch.object(app, 'SUDO_OWNER', object()), patch.object(app.subprocess, 'run', side_effect=AssertionError('do not change root timers')):
            with self.assertRaises(RuntimeError):
                app.disable_autosync()

    def test_release_preserves_elevated_shared_account_sync(self):
        self.assertTrue(hasattr(app, 'autosync_command'))
        with patch.object(app, 'load_config', return_value={'collectOtherUsers': True}), patch.object(app, 'local_user_candidates', return_value=[{'claudeState': 'denied', 'codexState': 'absent'}]), patch.object(app.shutil, 'which', return_value='/usr/bin/sudo'), patch.object(app, 'autosync_target', return_value='/tmp/my tools/ccfleet'):
            self.assertEqual(app.autosync_command(), ['/usr/bin/sudo', '-n', '/tmp/my tools/ccfleet', 'sync'])

    def test_git_preserves_invoking_users_credentials_under_sudo(self):
        self.assertTrue(hasattr(app, 'as_owner'))
        from types import SimpleNamespace
        with patch.object(app, 'SUDO_OWNER', SimpleNamespace(pw_uid=1001, pw_gid=1001, pw_name='fleet-user')), patch.object(app.os, 'getgrouplist', return_value=[1001, 1002]), patch.object(app.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, '')) as run:
            app.git(['status'], '/tmp')
            self.assertEqual(run.call_args.kwargs['user'], 1001)
            self.assertEqual(run.call_args.kwargs['group'], 1001)
            self.assertEqual(run.call_args.kwargs['extra_groups'], [1001, 1002])

    def test_systemd_installs_daily_time_and_quoted_executable(self):
        def run(args, **kwargs):
            return subprocess.CompletedProcess(args, 0, 'Linger=yes\n')
        with tempfile.TemporaryDirectory() as directory, patch.object(app, 'HOME', directory), patch.object(app.shutil, 'which', return_value='/usr/bin/tool'), patch.object(app, 'autosync_target', return_value='/tmp/my tools/ccfleet'), patch.object(app.sys, 'platform', 'linux'), patch.object(app.subprocess, 'run', side_effect=run):
            note = app.enable_autosync(1440, '09:35')
            units = Path(directory) / '.config/systemd/user'
            self.assertIn('OnCalendar=*-*-* 09:35:00', (units / 'ccfleet-sync.timer').read_text())
            self.assertIn('ExecStart="/tmp/my tools/ccfleet" sync', (units / 'ccfleet-sync.service').read_text())
            self.assertIn('first run ok', note)

    def test_cron_schedule_preserves_unrelated_jobs_and_quotes_paths(self):
        installed = []
        def run(args, **kwargs):
            if args == ['crontab', '-l']:
                return subprocess.CompletedProcess(args, 0, '# ccfleet notes\n0 1 * * * /other/job\n0 3 * * * /old/ccfleet sync >/dev/null 2>&1\n')
            installed.append(kwargs.get('input', ''))
            return subprocess.CompletedProcess(args, 0, '')
        # HOME too: with launchctl this would write to the real ~/Library/LaunchAgents.
        with tempfile.TemporaryDirectory() as directory, patch.object(app, 'HOME', directory), patch.object(app.shutil, 'which', side_effect=lambda name: None if name == 'launchctl' else '/usr/bin/tool'), patch.object(app, 'autosync_target', return_value='/tmp/my tools/ccfleet'), patch.object(app.sys, 'platform', 'darwin'), patch.object(app.subprocess, 'run', side_effect=run):
            app.enable_autosync(1440, '09:35', capture=5)
        self.assertEqual(installed, ["# ccfleet notes\n0 1 * * * /other/job\n35 9 * * * '/tmp/my tools/ccfleet' sync --scheduled >/dev/null 2>&1 # ccfleet-sync\n*/5 * * * * '/tmp/my tools/ccfleet' capture --scheduled >/dev/null 2>&1 # ccfleet-capture\n"])

    def test_systemd_enable_failure_is_not_reported_as_success(self):
        def run(args, **kwargs):
            return subprocess.CompletedProcess(args, 1 if 'enable' in args else 0, '')
        with tempfile.TemporaryDirectory() as directory, patch.object(app, 'HOME', directory), patch.object(app.shutil, 'which', return_value='/usr/bin/tool'), patch.object(app.sys, 'platform', 'linux'), patch.object(app.subprocess, 'run', side_effect=run):
            note = app.enable_autosync(60)
            self.assertTrue(note.startswith('cron, '), note)
            self.assertFalse(os.path.exists(app.unit_path('sync.timer')), 'would look like a working schedule')
    def test_daily_time_is_used_by_both_backends(self):
        self.assertTrue(hasattr(app, 'validate_sync_time'))
        self.assertEqual(app.cron_expr(1440, '09:35'), '35 9 * * *')
        self.assertIn('OnCalendar=*-*-* 09:35:00', app.timer_spec(1440, '09:35'))
        with self.assertRaises(ValueError):
            app.cron_expr(90)

    def test_failed_schedule_does_not_persist_success(self):
        self.assertTrue(hasattr(app, 'save_settings'))
        with tempfile.TemporaryDirectory() as directory, patch.object(app, 'CONFIG_PATH', directory + '/config.json'), patch.object(app, 'enable_autosync', side_effect=RuntimeError('timer failed')):
            app.write_json(app.CONFIG_PATH, {'syncMinutes': 0})
            with self.assertRaises(RuntimeError):
                app.save_settings({'syncMinutes': 0}, {'syncMinutes': 60})
            self.assertEqual(app.read_json(app.CONFIG_PATH), {'syncMinutes': 0})

    def test_daily_time_alone_does_not_disable_legacy_schedule(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(app, 'CONFIG_PATH', directory + '/config.json'), patch.object(app, 'disable_autosync', side_effect=AssertionError('legacy schedule must not be disabled')):
            app.save_settings({'currency': 'USD'}, {'currency': 'USD', 'syncTime': '09:35'})
            self.assertEqual(app.read_json(app.CONFIG_PATH)['syncTime'], '09:35')


class GraphTests(unittest.TestCase):
    now = app.datetime(2026, 9, 30, 12, tzinfo=app.timezone.utc)

    def render(self, rows, period='lifetime', width=80, height=24, money=None, **kwargs):
        output = io.StringIO()
        with patch.object(app.shutil, 'get_terminal_size', return_value=os.terminal_size((width, height))), contextlib.redirect_stdout(output):
            app.render_graph(rows, period, money or app.DisplayCurrency(), now=self.now, **kwargs)
        return output.getvalue()

    def command(self, args, documents, config=None):
        output = io.StringIO()
        cfg = dict(currency='USD', autoPull=False, graphPeriods=14)
        cfg.update(config or {})
        with patch.object(app, 'load_config', return_value=cfg), patch.object(app, 'require_data_repo', return_value='/data'), patch.object(app, 'which_ccusage', return_value='engine'), patch.object(app, 'refresh', side_effect=lambda data, args: args), patch.object(app, 'fleet_env', return_value={}), patch.object(app, 'device_roots', return_value=(['/data/devices/test/claude'], [])), patch.object(app, 'graph_now', return_value=self.now), patch.object(app, 'report_json', side_effect=[(d, '') for d in documents]) as report, contextlib.redirect_stdout(output):
            app.cmd_graph(args)
        return output.getvalue(), [call.args[1] for call in report.call_args_list]

    def test_lifetime_sorts_accumulates_and_keeps_quiet_days_flat_through_now(self):
        rows = [{'period': '2026-09-28', 'totalCost': 7.25, 'totalTokens': 700},
                {'date': '2026-09-01', 'totalCost': 2.25, 'totalTokens': 200},
                {'date': '2026-09-01', 'totalCost': 0.5, 'totalTokens': 50}]
        original = copy.deepcopy(rows)
        points, cost, tokens = app.graph_series(rows, 'lifetime', self.now)
        self.assertEqual(rows, original)
        self.assertEqual((cost, tokens), (10, 950))
        first, later = app.date(2026, 9, 1).toordinal(), app.date(2026, 9, 28).toordinal()
        self.assertEqual(points[0], (first, 0, 0))
        self.assertIn((first + 1, app.Decimal('2.75'), 250), points)
        self.assertIn((later, app.Decimal('2.75'), 250), points)
        self.assertEqual(points[-1], (self.now.toordinal() + 0.5, 10, 950))
        self.assertEqual([p[0] for p in points], sorted(p[0] for p in points))
        self.assertEqual([p[1] for p in points], sorted(p[1] for p in points))

    def test_today_reaches_current_time_and_future_usage_is_excluded(self):
        rows = [{'date': '2026-09-30', 'totalCost': 10, 'totalTokens': 15},
                {'date': '2026-10-01', 'totalCost': 100, 'totalTokens': 100}]
        points, cost, tokens = app.graph_series(rows, 'lifetime', self.now)
        self.assertEqual((cost, tokens), (10, 15))
        self.assertEqual(points[-1][0], self.now.toordinal() + 0.5)
        self.assertTrue(all(p[0] <= points[-1][0] for p in points))

    def test_period_graph_fills_calendar_gaps_and_sorts(self):
        rows = [{'date': '2026-09-12', 'totalCost': 20}, {'date': '2026-09-10', 'totalCost': 10}]
        points, cost, _ = app.graph_series(rows, 'daily', self.now)
        self.assertEqual([p[1] for p in points], [10, 0, 20])
        self.assertEqual(cost, 30)
        self.assertEqual(points[1][0] - points[0][0], 1)

    def test_lifetime_has_no_default_limit_and_footer_has_both_exact_totals(self):
        rows = [{'date': '2020-01-01', 'totalCost': 10, 'totalTokens': 12345678901234567}]
        text, calls = self.command(['lifetime'], [{'daily': rows}], {'graphPeriods': 1})
        self.assertNotIn('--last', calls[0])
        self.assertNotIn('--since', calls[0])
        self.assertEqual(calls[0][0], 'daily')
        self.assertIn('2020-01-01', text)
        self.assertIn('2026-09-30 12:00 UTC', text)
        self.assertIn('Total cost: USD 10.00', text)
        self.assertIn('Total tokens: 12,345,678,901,234,567', text)
        self.assertGreater(text.index('Total cost:'), text.index('└'))

    def test_lifetime_can_be_the_default_without_breaking_ranges_or_tables(self):
        rows = [{'date': '2026-09-01', 'totalCost': 10, 'totalTokens': 5}]
        default = {'reportPeriod': 'lifetime'}
        app.validate_settings(default)
        with self.assertRaisesRegex(ValueError, 'monthly or lifetime'):
            app.validate_settings({'reportPeriod': 'yearly'})
        text, calls = self.command([], [{'daily': rows}], default)
        self.assertIn('Cumulative', text)
        self.assertNotIn('--since', calls[0])
        # A range asks for periods, so it must not fail on a view that was only the default.
        text, calls = self.command(['--last', '30'], [{'daily': rows}], default)
        self.assertNotIn('Cumulative', text)
        self.assertIn('2026-09-01', calls[0])
        for args in (['lifetime', '--last', '30'], ['--lifetime', '--since', '2026-09-01']):
            with self.assertRaisesRegex(ValueError, 'Lifetime shows all history'):
                self.command(args, [], default)
        # Tables have no lifetime period; their menu starts at the first one instead.
        asked = []
        def menu(title, options, default=0, selected=None):
            asked.append((title, [name for name, _ in options], default))
            return 0 if len(asked) == 1 else None if title == 'Table period' else 7
        cfg = dict(app.load_config(), dataDir='/data', **default)
        with patch.object(app, 'load_config', return_value=cfg), patch.object(app, 'menu', side_effect=menu), \
                patch.object(app, 'dashboard_supported', return_value=False), patch.object(app.os.path, 'isdir', return_value=True):
            self.assertFalse(app.home_menu({'session': True}))
        self.assertEqual(asked[1], ('Table period', ['Daily', 'Weekly', 'Monthly', 'Session', 'Blocks'], 0))

    def test_empty_default_window_falls_back_but_explicit_filters_do_not(self):
        rows = [{'period': '2026-01-01', 'totalCost': 100}, {'period': '2026-09-01', 'totalCost': 10}]
        text, calls = self.command([], [{'daily': []}, {'daily': rows}])
        self.assertEqual(len(calls), 2)
        self.assertIn('2026-09-17', calls[0])
        self.assertNotIn('--since', calls[1])
        self.assertIn('latest recorded periods', text)
        self.assertIn('Total cost: USD 10.00', text)
        text, calls = self.command(['--last=1'], [{'daily': []}])
        self.assertEqual(len(calls), 1)
        self.assertIn('No usage in this range', text)

    def test_ranges_translate_without_forwarding_last_to_engine(self):
        for period, expected in [('daily', '2026-09-29'), ('weekly', '2026-09-21'), ('monthly', '2026-08-01')]:
            with self.subTest(period=period):
                _, calls = self.command([period, '--last', '2'], [{period: []}])
                self.assertNotIn('--last', calls[0])
                self.assertIn(expected, calls[0])
                self.assertIn('2026-09-30', calls[0])
        _, calls = self.command(['-s', '20260901', '--until=2026-09-12'], [{'daily': []}])
        self.assertIn('2026-09-01', calls[0])
        self.assertIn('2026-09-12', calls[0])

    def test_invalid_filters_fail_before_reading_data(self):
        for args in (['--last'], ['--last', '-1'], ['--last=0'], ['--last=x'], ['--since=bad'],
                     ['--since=2026-09-30', '--until=2026-09-01'], ['lifetime', '--last=1'],
                     ['lifetime', '--since', '2026-01-01'], ['lifetime', '--until=2026-09-01']):
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.command(args, [])

    def test_malformed_report_is_an_error_not_an_empty_graph(self):
        for doc in ({}, {'daily': None}, {'daily': {}}, {'daily': [None]}):
            with self.subTest(doc=doc), self.assertRaises(ValueError):
                self.command([], [doc])

    def test_graph_date_schemas_and_timezone(self):
        for row, period, expected in [({'month': '2026-09'}, 'monthly', app.date(2026, 9, 1)),
                                      ({'week': '2026-09-28'}, 'weekly', app.date(2026, 9, 28)),
                                      ({'period': '2026-09-30'}, 'daily', self.now.date())]:
            self.assertEqual(app.graph_day(row, period), expected)
        self.assertEqual(str(app.graph_now(['--timezone', 'Pacific/Auckland']).tzinfo), 'Pacific/Auckland')
        self.assertEqual(str(app.graph_now(['--timezone=UTC']).tzinfo), 'UTC')
        with self.assertRaisesRegex(ValueError, 'Unknown graph timezone'):
            app.graph_now(['--timezone=invalid/timezone'])

    def test_graph_converts_cost_axis_and_fits_narrow_terminal(self):
        rows = [{'date': '2026-09-11', 'totalCost': 10, 'totalTokens': 100},
                {'date': '2026-09-12', 'totalCost': 20, 'totalTokens': 200}]
        text = self.render(rows, width=40, money=app.DisplayCurrency('EUR', 0.9))
        self.assertIn('Total cost: EUR 27.00', text)
        self.assertIn('Total tokens: 300', text)
        self.assertIn('Cost (EUR)', text)
        self.assertIn('30 ┤', text)
        self.assertTrue(all(len(line) <= 40 for line in text.splitlines()), text)

    def test_empty_zero_single_day_and_tiny_terminal(self):
        self.assertIn('No usage', self.render([]))
        for period in app.GRAPH_VIEWS:
            text = self.render([{'date': '2026-09-30', 'totalCost': 0}], period)
            self.assertIn('USD 0.00', text)
            self.assertRegex(text, r'(?m)^\s+0 ┤─+$')
        text = self.render([{'date': '2026-09-30', 'totalCost': 10}], width=20)
        self.assertIn('Widen', text)
        self.assertTrue(all(len(line) <= 20 for line in text.splitlines()), text)

    def test_invalid_values_and_dates_fail_cleanly(self):
        for field, value in [('totalCost', 'NaN'), ('totalCost', -1), ('totalCost', 'oops'),
                             ('totalCost', float('inf')), ('totalTokens', 0.5), ('date', 'unknown')]:
            row = dict(date='2026-09-30', totalCost=0, totalTokens=0)
            row[field] = value
            with self.subTest(row=row), self.assertRaises(ValueError):
                self.render([row])

    def test_sparse_adaptive_axes_and_connected_line_for_long_histories(self):
        for cost in (0.000001, 20, 12000, 1e12):
            rows = [{'date': '2000-01-01', 'totalCost': cost / 2},
                    {'date': '2026-09-12', 'totalCost': cost / 2}]
            text = self.render(rows, width=60)
            ticks = re.findall(r'^\s+(\S+) ┤', text, flags=re.M)
            self.assertLessEqual(len(ticks), 5)
            self.assertEqual(len(ticks), len(set(ticks)), text)
            self.assertTrue(all(len(line) <= 60 for line in text.splitlines()), text)
            lines = text.splitlines()
            grid = [re.split('[│┤]', line, maxsplit=1)[1]
                    for line in lines if '│' in line or '┤' in line]
            self.assertTrue(grid, text)
            self.assertTrue(all(len(row) == len(grid[0]) for row in grid), text)
            self.assertTrue(all(any(row[x] != ' ' for row in grid)
                                for x in range(len(grid[0]))), text)
            axis_index = next(i for i, line in enumerate(lines)
                              if re.fullmatch(r'\s+└─+', line))
            axis = lines[axis_index + 1]
            self.assertLessEqual(len(re.findall(r'\d{4}', axis)), 5)

    def test_ascii_graph_output(self):
        root = Path(__file__).resolve().parents[1]
        code = 'import runpy; a=runpy.run_path(' + repr(str(root / 'ccfleet')) + '); a["render_graph"]([{"date":"2026-09-12","totalCost":10}],"lifetime",a["DisplayCurrency"]("EUR",0.9))'
        result = subprocess.run(['python3', '-c', code], env=dict(os.environ, PYTHONIOENCODING='ascii', COLUMNS='40'), text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('EUR 9.00', result.stdout)
        self.assertRegex(result.stdout, r'(?m)^\s*\|[ |+]*-{2,}\s*$')
        self.assertNotIn('\x1b', result.stdout)

    def test_graph_viewer_redraws_after_resize_without_wrapping_plot(self):
        size = [80]
        captures = []
        rows = [{'date': '2026-09-01', 'totalCost': 10, 'totalTokens': 50}]
        def render():
            captures.append(size[0])
            app.render_graph(rows, 'lifetime', app.DisplayCurrency(), now=self.now)
        def key(**kwargs):
            if size[0] == 80:
                size[0] = 40
                return ''
            return 'esc'
        output = io.StringIO()
        with patch.object(app, 'interactive', return_value=True), patch.object(app, 'clear_screen'), patch.object(app, '_getkey', side_effect=key), patch.object(app.shutil, 'get_terminal_size', side_effect=lambda *a: os.terminal_size((size[0], 30))), contextlib.redirect_stdout(output):
            app.view_text('Graph', '', render=render)
        self.assertEqual(captures, [80, 40])
        for line in output.getvalue().splitlines():
            if '┤' in line or '│' in line:
                self.assertIn(len(line), (78, 38), line)

class ReportTests(unittest.TestCase):
    def test_grid_survives_details_long_labels_and_ascii_output(self):
        document = {'session': [{'sessionId': 'long-project-name-' * 4,
                    'totalTokens': 1234, 'costUSD': 10,
                    'projection': {'totalCost': 15},
                    'modelBreakdowns': [{'modelName': 'sonnet', 'cost': 4}]}]}
        for encoding, vertical in (('utf-8', '│'), ('ascii', '|')):
            buffer = io.BytesIO()
            with io.TextIOWrapper(buffer, encoding=encoding) as output:
                with patch.object(app, 'COLOR', False), patch.object(app.shutil, 'get_terminal_size', return_value=os.terminal_size((40, 24))), contextlib.redirect_stdout(output):
                    app.render_report(document, app.DisplayCurrency('EUR', 0.9))
                output.flush()
                text = buffer.getvalue().decode(encoding)
            grid = [line for line in text.splitlines() if vertical in line]
            self.assertTrue(grid, text)
            self.assertEqual(len({len(line) for line in grid}), 1, text)
            content = ' '.join(re.sub(r'[│|]', ' ', text).split())
            for amount in ('EUR 9.00', 'EUR 13.50', 'EUR 3.60'):
                self.assertIn(amount, content)
            self.assertTrue(all(len(line) <= 40 for line in text.splitlines()), text)

    def test_viewer_scrolls_wide_tables_without_wrapping_grid_rows(self):
        table = '  ┌' + '─' * 60 + '┐\n  │' + 'x' * 60 + '│\n  └' + '─' * 60 + '┘'
        output = io.StringIO()
        with patch.object(app, 'interactive', return_value=True), patch.object(app, 'clear_screen'), patch.object(app.shutil, 'get_terminal_size', return_value=os.terminal_size((40, 24))), patch.object(app, '_getkey', side_effect=['right', 'left', 'esc']), contextlib.redirect_stdout(output):
            app.view_text('Usage tables', table)
        text = re.sub(r'\x1b\[[0-9;]*m', '', output.getvalue())
        self.assertIn('Left/Right', text)
        self.assertEqual(sum('xxx' in line for line in text.splitlines()), 3, text)
        self.assertTrue(all(len(line) <= 40 for line in text.splitlines()), text)

    def test_usage_tables_keep_aligned_grid_and_totals_for_every_period(self):
        for period in ('daily', 'weekly', 'monthly', 'session', 'blocks'):
            for width in (40, 80, 160):
                with self.subTest(period=period, width=width):
                    document = {'totals': {'totalTokens': 2468, 'totalCost': 20}, period: [
                        {'period': '2026-09-11', 'totalTokens': 1234, 'totalCost': 10},
                        {'period': '2026-09-12', 'totalTokens': 1234, 'totalCost': 10}]}
                    output = io.StringIO()
                    with patch.object(app, 'COLOR', False), patch.object(app.shutil, 'get_terminal_size', return_value=os.terminal_size((width, 24))), contextlib.redirect_stdout(output):
                        app.render_report(document, app.DisplayCurrency('EUR', 0.9), breakdown=False)
                    lines = output.getvalue().splitlines()
                    grid = [line.strip() for line in lines if line.strip().startswith(('┌', '│', '├', '└'))]
                    self.assertTrue(grid, output.getvalue())
                    self.assertTrue(grid[0].startswith('┌') and grid[-1].endswith('┘'))
                    self.assertEqual(len({len(line) for line in grid}), 1, output.getvalue())
                    self.assertTrue(all(len(line) <= width for line in lines), output.getvalue())
                    self.assertGreaterEqual(sum(line.startswith('├') for line in grid), 3)
                    total = next(line for line in grid if 'Total' in line and '18.00' in line)
                    self.assertIn('2,468', total)
                    self.assertLess(output.getvalue().index('2026-09-12'), output.getvalue().index(total))

    def test_only_bottom_totals_abbreviate_when_space_is_tight(self):
        document = {'daily': [{'date': '2026-09-12', 'inputTokens': 1222222,
                    'outputTokens': 1234567, 'cacheCreationTokens': 1234567,
                    'cacheReadTokens': 1234567, 'totalTokens': 4925923, 'totalCost': 10}],
                    'totals': {'inputTokens': 1111111111, 'outputTokens': 1111111111,
                    'cacheCreationTokens': 1111111111, 'cacheReadTokens': 1111111111,
                    'totalTokens': 4444444444, 'totalCost': 900}}
        original = copy.deepcopy(document)
        for width, compact in ((70, True), (160, False)):
            with self.subTest(width=width):
                output = io.StringIO()
                with patch.object(app, 'COLOR', False), patch.object(app.shutil, 'get_terminal_size', return_value=os.terminal_size((width, 24))), contextlib.redirect_stdout(output):
                    app.render_report(document, app.DisplayCurrency(), breakdown=False)
                text = output.getvalue()
                self.assertIn('1,222,222', text)
                self.assertIn('1.11b' if compact else '1,111,111,111', text)
                if compact:
                    total_row = next(line for line in text.splitlines() if 'Total' in line and '900.00' in line)
                    self.assertNotIn('1,111,111,111', total_row)
                self.assertEqual(document, original)

    def test_grid_lines_are_white_and_no_color_keeps_the_grid(self):
        document = {'daily': [{'date': '2026-09-12', 'totalTokens': 1234}]}
        for color in (True, False):
            output = io.StringIO()
            with patch.object(app, 'COLOR', color), contextlib.redirect_stdout(output):
                app.render_report(document, app.DisplayCurrency())
            self.assertIn('│', output.getvalue())
            self.assertEqual('\x1b[37m' in output.getvalue(), color)
            if not color:
                self.assertNotIn('\x1b', output.getvalue())

    def test_total_details_keep_exact_counts_when_the_spanning_cell_has_room(self):
        counts = {'inputTokens': 1, 'outputTokens': 1, 'cacheReadTokens': 12345678,
                  'totalTokens': 12345680, 'totalCost': 1}
        output = io.StringIO()
        with patch.object(app, 'COLOR', False), patch.object(app.shutil, 'get_terminal_size', return_value=os.terminal_size((100, 24))), contextlib.redirect_stdout(output):
            app.render_report({'daily': [dict(counts, date='2026-09-12')], 'totals': counts}, app.DisplayCurrency())
        self.assertEqual(output.getvalue().count('Cache read tokens: 12,345,678'), 2)

    def test_statusline_hook_remains_passthrough_with_local_currency(self):
        with patch.object(app, 'load_config', return_value={'currency': 'EUR', 'exchangeRate': 0.9, 'reportTimezone': 'Europe/London'}), patch.object(app, 'require_data_repo', return_value='/data'), patch.object(app, 'which_ccusage', return_value='engine'), patch.object(app, 'ccusage_version', return_value='20.0.48'), patch.object(app, 'refresh', side_effect=lambda data, args: args), patch.object(app, 'fleet_env', return_value={}), patch.object(app.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0)) as run, patch.object(app, 'report_json', side_effect=AssertionError('statusline is not a table')):
            app.cmd_report(['statusline'])
            self.assertEqual(run.call_args.args[0], ['engine', 'statusline'])

    def test_explicit_no_color_disables_wrapper_styling(self):
        class TerminalOutput(io.StringIO):
            def isatty(self):
                return True
        output = TerminalOutput()
        cfg = {'currency': 'EUR', 'exchangeRate': 0.9}
        with patch.dict(os.environ, {}, clear=True), patch.multiple(app, COLOR=True, BOLD='\x1b[1m', DIM='\x1b[2m', RESET='\x1b[0m', CYAN='\x1b[36m', GREEN='\x1b[32m', RED='\x1b[31m'), patch.object(app, 'load_config', return_value=cfg), patch.object(app, 'require_data_repo', return_value='/data'), patch.object(app, 'which_ccusage', return_value='engine'), patch.object(app, 'refresh', side_effect=lambda data, args: args), patch.object(app, 'fleet_env', return_value={}), patch.object(app, 'report_json', return_value=({'daily': [{'date': '2026-09-12', 'totalCost': 10}]}, '')), contextlib.redirect_stdout(output):
            app.cmd_report(['daily', '--no-color'])
        self.assertIn('EUR 9.00', output.getvalue())
        self.assertNotIn('\x1b', output.getvalue())
    def test_color_preference_reaches_upstream_reports(self):
        _, args = app.report_options({'color': False}, ['daily'])
        self.assertIn('--no-color', args)
    def test_nonzero_upstream_exit_is_an_error_even_with_json(self):
        import subprocess
        with patch.object(app, 'load_config', return_value={}), patch.object(app, 'which_ccusage', return_value='engine'), patch.object(app.subprocess, 'run', return_value=subprocess.CompletedProcess([], 2, '{}', 'bad filter')):
            self.assertEqual(app.report_json({}, ['daily']), ({}, 'bad filter'))

    def test_empty_upstream_output_is_reported_as_an_error(self):
        with patch.object(app, 'load_config', return_value={}), patch.object(app, 'which_ccusage', return_value='engine'), patch.object(app.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, '', '')):
            self.assertEqual(app.report_json({}, ['daily']), ({}, 'ccusage returned no JSON output'))

    def test_currency_and_rate_override_are_order_independent(self):
        for args in (['--currency', 'EUR', '--exchange-rate', '0.9'], ['--exchange-rate=0.9', '--currency=EUR']):
            cfg, remaining = app.report_options({'currency': 'GBP', 'exchangeRate': 0.7}, ['daily'] + args)
            self.assertEqual(app.display_currency(cfg).format(10), 'EUR 9.00')
            self.assertEqual(remaining, ['daily'])

    def test_raw_json_passes_through_without_conversion_or_rate_lookup(self):
        import subprocess
        with patch.object(app, 'load_config', return_value={'currency': 'EUR'}), patch.object(app, 'require_data_repo', return_value='/data'), patch.object(app, 'which_ccusage', return_value='engine'), patch.object(app, 'ccusage_version', return_value='20.0.48'), patch.object(app, 'refresh', side_effect=lambda data, args: args), patch.object(app, 'fleet_env', return_value={}), patch.object(app.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0)) as run, patch.object(app, 'display_currency', side_effect=AssertionError('raw JSON must not fetch rates')):
            app.cmd_report(['daily', '--json'])
            self.assertEqual(run.call_args.args[0], ['engine', 'daily', '--json'])

    def test_launcher_finds_engine_without_recursion(self):
        root = Path(__file__).resolve().parents[1]
        self.assertTrue((root / 'bin' / 'ccusage').exists())
        import subprocess
        with tempfile.TemporaryDirectory() as directory:
            engine = Path(directory) / 'ccusage'
            engine.write_text('#!/bin/sh\nprintf "engine reached\\n"\n')
            engine.chmod(0o755)
            env = dict(os.environ, HOME=directory, PATH=str(root / 'bin') + os.pathsep + directory + os.pathsep + os.environ['PATH'])
            env.pop('CCFLEET_CCUSAGE', None)
            code = 'import runpy,os; os.environ["CCFLEET_LAUNCHER"]=' + repr(str(root / 'bin' / 'ccusage')) + '; print(runpy.run_path(' + repr(str(root / 'ccfleet')) + ')["which_ccusage"]())'
            result = subprocess.run(['python3', '-c', code], env=env, text=True, capture_output=True)
            self.assertEqual(result.stdout.strip(), str(engine))
            with patch.dict(os.environ, env, clear=True), patch.object(app, 'STATE_PATH', directory + '/state.json'), \
                    patch.object(app.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, '2.0\n')) as run:
                self.assertEqual(app.ccusage_version(), '2.0')
                self.assertEqual(run.call_args.args[0], [str(engine), '--version'])
            code = 'import runpy; print(runpy.run_path(' + repr(str(root / 'ccfleet')) + ')["which_ccusage"]())'
            result = subprocess.run(['python3', '-c', code], env=env, text=True, capture_output=True)
            self.assertEqual(result.stdout.strip(), str(engine))


def claude_line(msg_id, request_id, output, timestamp='2026-11-01T00:00:00.000Z', **usage):
    usage = dict({'input_tokens': 2, 'cache_creation_input_tokens': 10, 'cache_read_input_tokens': 20,
                  'output_tokens': output}, **usage)
    return {'type': 'assistant', 'timestamp': timestamp, 'requestId': request_id, 'sessionId': 's1',
            'version': '2.1.0', 'isSidechain': False, 'uuid': 'u-%s-%s' % (msg_id, output), 'cwd': '/home/me/secret',
            'message': {'id': msg_id, 'role': 'assistant', 'model': 'claude-opus-5', 'usage': usage,
                        'content': [{'type': 'text', 'text': 'hello'}]}}


def token_count(total, last=None):
    info = None if total is None else {'total_token_usage': {'input_tokens': total, 'output_tokens': 1},
                                       'last_token_usage': {'input_tokens': last or total, 'output_tokens': 1},
                                       'model_context_window': 272000}
    return {'timestamp': '2026-11-01T00:00:00.000Z', 'ordinal': 3, 'type': 'event_msg',
            'payload': {'type': 'token_count', 'info': info, 'rate_limits': {'primary': {'used_percent': 9}}}}


class MirrorFormatTests(unittest.TestCase):
    def test_claude_strip_drops_only_what_cannot_change_a_price(self):
        rec = claude_line('m1', 'r1', 5, speed='standard', service_tier='standard', inference_geo='not_available',
                          output_tokens_details={'thinking_tokens': 3},
                          server_tool_use={'web_search_requests': 0, 'web_fetch_requests': 0},
                          cache_creation={'ephemeral_1h_input_tokens': 10, 'ephemeral_5m_input_tokens': 0},
                          iterations=[{'input_tokens': 2, 'output_tokens': 5, 'type': 'message'}])
        out = app.strip_claude_record(rec)
        self.assertEqual(set(out), {'type', 'timestamp', 'requestId', 'sessionId', 'isSidechain', 'message'})
        self.assertEqual(set(out['message']), {'id', 'model', 'usage'})
        self.assertEqual(set(out['message']['usage']),
                         {'input_tokens', 'cache_creation_input_tokens', 'cache_read_input_tokens', 'output_tokens',
                          'cache_creation', 'iterations'})
        priced = claude_line('m1', 'r1', 5, speed='fast', service_tier='priority', future_tokens=7,
                             output_tokens_details={'thinking_tokens': 3, 'audio_tokens': 1},
                             server_tool_use={'web_search_requests': 2, 'web_fetch_requests': 0})
        usage = app.strip_claude_record(priced)['message']['usage']
        for key in ('speed', 'service_tier', 'future_tokens', 'output_tokens_details', 'server_tool_use'):
            self.assertIn(key, usage)
        self.assertEqual(app.strip_claude_record(out), out, 'stripping a stripped record must keep it')

    def test_collapse_keeps_earliest_record_with_most_output(self):
        recs = [app.strip_claude_record(r) for r in (
            claude_line('m1', 'r1', 2, '2026-11-01T00:00:01Z'),
            claude_line('m2', 'r2', 9, '2026-11-01T00:00:02Z'),
            claude_line('m1', 'r1', 40, '2026-11-01T00:00:03Z'),
            claude_line('m1', 'r1', 40, '2026-11-01T00:00:04Z'),
            claude_line(None, 'r3', 1, '2026-11-01T00:00:05Z'),
            claude_line(None, 'r3', 1, '2026-11-01T00:00:06Z'))]
        kept = app.collapse_claude(recs)
        self.assertEqual([(r['message']['id'], r['timestamp']) for r in kept],
                         [('m2', '2026-11-01T00:00:02Z'), ('m1', '2026-11-01T00:00:03Z'),
                          (None, '2026-11-01T00:00:05Z'), (None, '2026-11-01T00:00:06Z')])
        self.assertEqual(app.collapse_claude(kept), kept)

    def test_codex_strip_and_collapse(self):
        usage_record = {'timestamp': 't', 'type': 'token_usage_record', 'payload': {'usage': {'input_tokens': 1}}}
        self.assertIsNone(app.strip_codex_record(usage_record))
        self.assertIsNone(app.strip_codex_record(token_count(None)))
        out = app.strip_codex_record(token_count(5))
        self.assertEqual(out['payload'], {'type': 'token_count', 'info': {
            'total_token_usage': {'input_tokens': 5, 'output_tokens': 1},
            'last_token_usage': {'input_tokens': 5, 'output_tokens': 1}}})
        self.assertNotIn('ordinal', out)
        turn = {'timestamp': 't', 'type': 'turn_context',
                'payload': {'turn_id': 'a', 'model': 'gpt-6', 'cwd': '/x', 'timezone': 'UTC'}}
        self.assertEqual(app.strip_codex_record(turn)['payload'], {'turn_id': 'a', 'model': 'gpt-6'})
        recs = [app.strip_codex_record(r) for r in (token_count(5), token_count(5), token_count(9, 4), token_count(5))]
        self.assertEqual([r['payload']['info']['total_token_usage']['input_tokens'] for r in app.collapse_codex(recs)],
                         [5, 9, 5])

    def test_incremental_mirror_matches_one_pass_when_a_response_spans_syncs(self):
        lines = [claude_line('m1', 'r1', 2, '2026-11-01T00:00:01Z'), claude_line('m2', 'r2', 9, '2026-11-01T00:00:02Z'),
                 claude_line('m1', 'r1', 40, '2026-11-01T00:00:03Z'), claude_line('m3', 'r3', 1, '2026-11-01T00:00:04Z')]
        text = ''.join(json.dumps(r) + '\n' for r in lines)
        with tempfile.TemporaryDirectory() as directory:
            src, once, twice = (os.path.join(directory, n) for n in ('src.jsonl', 'once/a.jsonl', 'twice/a.jsonl'))
            Path(src).write_text(text)
            app.mirror_file(src, once, {}, app.strip_claude_record, app.collapse_claude)
            state = {}
            Path(src).write_text(''.join(json.dumps(r) + '\n' for r in lines[:2]) + '{"partial')
            self.assertEqual(app.mirror_file(src, twice, state, app.strip_claude_record, app.collapse_claude)[0], 2)
            Path(src).write_text(text)
            self.assertEqual(app.mirror_file(src, twice, state, app.strip_claude_record, app.collapse_claude)[0], 2)
            self.assertEqual(Path(once).read_text(), Path(twice).read_text())
            self.assertEqual(len(Path(once).read_text().splitlines()), 3)
            self.assertNotIn('secret', Path(once).read_text())
            self.assertNotIn('hello', Path(once).read_text())

    def test_old_folder_is_compacted_once_in_place(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'devices' / 'old'
            claude = root / 'claude' / 'projects' / 'p' / 's.jsonl'
            codex = root / 'codex' / 'sessions' / '2026' / 'r.jsonl'
            claude.parent.mkdir(parents=True)
            codex.parent.mkdir(parents=True)
            # What ccfleet 1.6 wrote: everything stripped, nothing collapsed.
            v1_claude = [dict(claude_line('m1', 'r1', n, speed='standard'), message=dict(
                claude_line('m1', 'r1', n)['message'], content=None)) for n in (2, 40)]
            for rec in v1_claude:
                del rec['cwd'], rec['message']['content']
            claude.write_text(''.join(json.dumps(r, separators=(',', ':')) + '\n' for r in v1_claude))
            v1_codex = [token_count(5), token_count(5), {'timestamp': 't', 'type': 'token_usage_record', 'payload': {}}]
            codex.write_text(''.join(json.dumps(r, separators=(',', ':')) + '\n' for r in v1_codex))
            app.write_json(str(root / 'meta.json'), {'schemaVersion': 1})
            with contextlib.redirect_stdout(io.StringIO()) as out:
                app.compact_if_old(str(root), 'old')
            self.assertIn('compacted old', out.getvalue())
            self.assertEqual(len(claude.read_text().splitlines()), 1)
            self.assertIn('"output_tokens":40', claude.read_text())
            self.assertNotIn('speed', claude.read_text())
            self.assertEqual(len(codex.read_text().splitlines()), 1)
            self.assertEqual(app.compact_mirror(str(root))[0], 0, 'a second pass must change nothing')
            app.write_json(str(root / 'meta.json'), {'schemaVersion': app.SCHEMA_VERSION})
            with contextlib.redirect_stdout(io.StringIO()) as out:
                app.compact_if_old(str(root), 'old')
            self.assertEqual(out.getvalue(), '')

    def test_compact_command_leaves_active_devices_to_themselves(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            data = home / 'data'
            subprocess.run(['git', 'init', '-q', str(data)], check=True)
            for name, synced in (('gone', '2026-01-01T00:00:00Z'), ('busy', app.now_iso())):
                folder = data / 'devices' / name / 'codex' / 'sessions'
                folder.mkdir(parents=True)
                (folder / 'r.jsonl').write_text(json.dumps(token_count(5)) + '\n' + json.dumps(token_count(5)) + '\n')
                app.write_json(str(data / 'devices' / name / 'meta.json'), {'schemaVersion': 1, 'lastSync': synced})
            config = {'dataDir': str(data), 'deviceId': 'here', 'edition': 'full', 'autoPush': False}
            env = {'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@t', 'GIT_COMMITTER_NAME': 't', 'GIT_COMMITTER_EMAIL': 't@t'}
            with patch.object(app, 'load_config', return_value=dict(app.load_config(), **config)), \
                    patch.object(app, 'STATE_PATH', str(home / 'state' / 'sync-state.json')), \
                    patch.dict(os.environ, env), contextlib.redirect_stdout(io.StringIO()) as out:
                app.cmd_compact([])
            self.assertIn('busy: synced 0 days ago', out.getvalue())
            self.assertEqual(len((data / 'devices' / 'gone' / 'codex' / 'sessions' / 'r.jsonl').read_text().splitlines()), 1)
            self.assertEqual(len((data / 'devices' / 'busy' / 'codex' / 'sessions' / 'r.jsonl').read_text().splitlines()), 2)
            self.assertEqual(app.read_json(str(data / 'devices' / 'gone' / 'meta.json'))['schemaVersion'], app.SCHEMA_VERSION)
            log = subprocess.run(['git', 'log', '--oneline'], cwd=data, capture_output=True, text=True).stdout
            self.assertIn('compact gone', log)


class RealEngineTests(unittest.TestCase):
    def test_init_device_name_matches_selected_id(self):
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as directory:
            result = subprocess.run([str(root / 'ccfleet'), 'init', '--device', 'test-laptop'], env=dict(os.environ, HOME=directory), text=True, capture_output=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            config = app.read_json(directory + '/.config/ccfleet/config.json')
            self.assertEqual(config['deviceName'], 'test-laptop')

    def test_real_reports_and_graph_share_converted_cost_and_keep_json_usd(self):
        engine = app.shutil.which('ccusage')
        if not engine:
            self.skipTest('ccusage engine is not installed')
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            data = home / 'data'
            (data / '.git').mkdir(parents=True)
            project = data / 'devices' / 'test' / 'claude' / 'projects' / 'test'
            project.mkdir(parents=True)
            record = {'type': 'assistant', 'timestamp': '2026-09-12T10:00:00Z', 'requestId': 'req-test', 'sessionId': 'test', 'costUSD': 12.5,
                      'message': {'id': 'msg-test', 'role': 'assistant', 'model': 'claude-sonnet-4-20250514',
                                  'usage': {'input_tokens': 1000, 'output_tokens': 100, 'cache_creation_input_tokens': 0, 'cache_read_input_tokens': 0}}}
            (project / 'test.jsonl').write_text(json.dumps(record, separators=(',', ':')) + '\n')
            config = home / '.config' / 'ccfleet' / 'config.json'
            app.write_json(str(config), {'dataDir': str(data), 'deviceId': 'test', 'edition': 'full', 'currency': 'EUR', 'exchangeRate': 0.9, 'autoPull': False})
            env = dict(os.environ, HOME=str(home), CCFLEET_CCUSAGE=engine, NO_COLOR='1')
            outputs = {}
            for command in (['daily'], ['weekly'], ['monthly'], ['session'], ['blocks'], ['claude', 'daily'], ['--since', '20260901'], ['claude'], ['graph', '--since', '2026-09-01'], ['graph'], ['graph', 'weekly'], ['graph', 'monthly'], ['graph', 'lifetime'], ['daily', '--json']):
                result = subprocess.run([str(root / 'bin' / 'ccusage')] + command + ['--offline'], env=env, text=True, capture_output=True, timeout=30)
                self.assertEqual(result.returncode, 0, result.stderr)
                outputs[' '.join(command)] = result.stdout
            self.assertEqual(json.loads(outputs['daily --json'])['totals']['totalCost'], 12.5)
            self.assertIn('Total tokens: 1,100', outputs['graph lifetime'])
            self.assertIn('Total cost: EUR 11.25', outputs['graph lifetime'])
            for command, output in outputs.items():
                if command != 'daily --json':
                    self.assertIn('EUR 11.25', output, command + ': ' + output)
                if command != 'daily --json' and not command.startswith('graph'):
                    for border in ('┌', '┬', '│', '├', '┼', '└', '┴', '┘'):
                        self.assertIn(border, output, command + ': ' + output)
            result = subprocess.run([str(root / 'bin' / 'ccusage'), 'daily', '--currency', 'USD', '--offline'], env=env, text=True, capture_output=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('│ Total', result.stdout)
            self.assertIn('USD 12.50', result.stdout)
            for command in (['daily', '--no-cost'], ['graph', '--tokens', '--since', '2026-09-01']):
                result = subprocess.run([str(root / 'bin' / 'ccusage')] + command + ['--currency', 'XYZ', '--offline'], env=env, text=True, capture_output=True, timeout=30)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertNotIn('XYZ', result.stdout)
            if os.name == 'posix':
                self.check_graph_terminal(root, env)

    def check_graph_terminal(self, root, env):
        import fcntl
        import pty
        import select
        import signal
        import struct
        import termios
        master, slave = pty.openpty()
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack('HHHH', 30, 80, 0, 0))
        original = terminal_settings(slave)
        process = subprocess.Popen([str(root / 'ccfleet')], stdin=slave, stdout=slave, stderr=slave,
                                   env=dict(env, TERM='xterm-256color'))
        received = bytearray()

        def expect(marker):
            deadline = time.monotonic() + 15
            while marker not in received:
                if time.monotonic() > deadline:
                    self.fail('Terminal did not show ' + repr(marker) + ': ' + received.decode(errors='replace'))
                if select.select([master], [], [], 0.1)[0]:
                    received.extend(os.read(master, 65536))
            text = received.decode(errors='replace')
            received.clear()
            return text

        try:
            expect(b'Devices')
            os.write(master, b'm')
            expect(b'Usage graphs')
            os.write(master, b'\x1b[B\r')
            expect(b'Lifetime')
            os.write(master, b'\x1b[F\r')
            text = expect(b'Enter/Esc back')
            self.assertIn('Lifetime spend', text)
            self.assertIn('Total cost: EUR 11.25', text)
            self.assertIn('Total tokens: 1,100', text)
            fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack('HHHH', 30, 40, 0, 0))
            # This test's unowned PTY has no foreground process group. Deliver
            # the signal a real terminal sends automatically when resized.
            os.kill(process.pid, signal.SIGWINCH)
            # No keypress: resizing alone must cause the graph to redraw.
            text = expect(b'Enter/Esc back')
            graph_lines = [line for line in text.splitlines() if '┤' in line or '│' in line]
            self.assertTrue(graph_lines, text)
            self.assertTrue(all(len(line) == 38 for line in graph_lines), text)
            self.assertIn('Total cost: EUR 11.25', text)
            os.write(master, b'\x1b')
            expect(b'Dashboard')
            os.write(master, b'\x1b')
            expect(b'Lif\x1b')                   # narrow windows shorten the tabs
            os.write(master, b'q')
            self.assertEqual(wait_for_terminal_exit(process, master), 0)
            self.assertEqual(terminal_settings(slave), original)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
            os.close(master)
            os.close(slave)



@unittest.skipUnless(os.name == 'posix', 'timer PATH fallback is POSIX-only')
class GhLookupTests(unittest.TestCase):
    """Timers and cron run with a PATH that lacks ~/.local/bin and Homebrew."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.gh = self.home / '.local' / 'bin' / 'gh'
        self.gh.parent.mkdir(parents=True)
        self.gh.write_text('#!/bin/sh\nexit 0\n')
        self.gh.chmod(0o755)
        bare = self.home / 'bare-path'
        bare.mkdir()
        self.env = patch.dict(os.environ, {'PATH': str(bare)})

    def test_finds_gh_outside_a_minimal_path(self):
        with self.env, patch.object(app, 'HOME', str(self.home)):
            self.assertIsNone(app.shutil.which('gh'))
            self.assertEqual(app.which_gh(), str(self.gh))
            self.assertEqual(app.gh_cmd(), str(self.gh))

    def test_missing_gh_keeps_the_plain_name(self):
        self.gh.unlink()
        with self.env, patch.object(app, 'HOME', str(self.home)), \
                patch.object(app, 'owner_bins', return_value=[str(self.gh.parent)]), \
                patch.object(app.os.path, 'isfile', side_effect=lambda p: False):
            self.assertIsNone(app.which_gh())
            self.assertEqual(app.gh_cmd(), 'gh')

    def test_publication_api_runs_the_resolved_gh(self):
        done = subprocess.CompletedProcess([], 0, b'{}', b'')
        with self.env, patch.object(app, 'HOME', str(self.home)), \
                patch.object(app.subprocess, 'run', return_value=done) as run:
            app.publication_api('owner/repo', 'git/ref/heads/main')
        self.assertEqual(run.call_args[0][0][0], str(self.gh))


if __name__ == '__main__':
    unittest.main()
