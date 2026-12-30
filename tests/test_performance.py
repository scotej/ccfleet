"""Report reuse must save work without hiding changed billing inputs."""
import contextlib
import copy
import io
import json
import os
import signal
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_ccfleet import app


class ReportCacheTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.source = self.root / 'claude' / 'projects' / 'one.jsonl'
        self.source.parent.mkdir(parents=True)
        self.source.write_text('{"tokens":1}\n')
        (self.root / 'codex' / 'sessions').mkdir(parents=True)
        self.engine = self.root / 'engine'
        self.engine.write_text('engine-v1')
        self.prices = self.root / 'prices.json'
        self.prices.write_text('{}')
        self.env = {'CLAUDE_CONFIG_DIR': str(self.root / 'claude'),
                    'CODEX_HOME': str(self.root / 'codex'), 'HOME': str(self.root)}
        self.cfg = {'currency': 'USD', 'mythosFablePricing': True}
        self.doc = {'daily': [{'date': '2026-11-15', 'totalTokens': 100, 'totalCost': 1.23}],
                    'totals': {'totalTokens': 100, 'totalCost': 1.23}}
        self.calls = []
        self.clock = 100.0
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        for p in (patch.object(app, 'load_config', side_effect=lambda: dict(self.cfg)),
                  patch.object(app, 'which_ccusage', return_value=str(self.engine)),
                  patch.object(app, 'PRICING_PATH', str(self.prices)),
                  patch.object(app.time, 'monotonic', side_effect=lambda: self.clock),
                  patch.object(app.time, 'time', return_value=1800000000),
                  patch.object(app, 'run_report_json', side_effect=self.run_engine),
                  contextlib.redirect_stderr(io.StringIO())):
            self.stack.enter_context(p)
        self.session = self.stack.enter_context(app.report_session())

    def run_engine(self, env, args, labels):
        self.calls.append(list(args))
        labels['claude-fable-5-3'] = 'claude-mythos-5-3'
        print('Pricing assumption: test', file=app.sys.stderr)
        return copy.deepcopy(self.doc), ''

    def report(self, args=None, labels=None):
        return app.report_json(self.env, args or ['daily', '--offline'], labels)

    def test_unchanged_report_reuses_exact_native_document_labels_and_warnings(self):
        labels, output = {}, io.StringIO()
        first, error = self.report()
        first['totals']['totalTokens'] = -1  # A caller cannot mutate the cache.
        with contextlib.redirect_stderr(output):
            second, error = self.report(labels=labels)
        self.assertEqual(second, self.doc)
        self.assertEqual(error, '')
        self.assertEqual(labels, {'claude-fable-5-3': 'claude-mythos-5-3'})
        self.assertIn('Pricing assumption', output.getvalue())
        self.assertEqual(len(self.calls), 1)

    def test_edits_additions_deletions_and_archived_sessions_invalidate(self):
        self.report()
        before = self.source.stat()
        self.source.write_text('{"tokens":2}\n')  # Same length and restored mtime.
        os.utime(self.source, ns=(before.st_atime_ns, before.st_mtime_ns))
        while self.source.stat().st_ctime_ns == before.st_ctime_ns:      # Linux clocks files in ticks of 4 ms
            os.utime(self.source, ns=(before.st_atime_ns, before.st_mtime_ns))
        self.report()
        archive = self.root / 'codex' / 'archived_sessions' / 'old.jsonl'
        archive.parent.mkdir()
        archive.write_text('{}\n')
        self.report()
        archive.unlink()
        self.report()
        # Removing the addition restores a previously cached set of inputs.
        self.assertEqual(len(self.calls), 3)
        self.source.unlink()
        self.report()
        self.assertEqual(len(self.calls), 4)

    def test_arguments_configuration_environment_engine_and_prices_invalidate(self):
        self.report()
        self.report(['daily', '--offline', '--no-cost'])
        self.cfg['freeModels'] = ['test-model']
        self.report()
        self.env['TZ'] = 'Australia/Melbourne'
        self.report()
        self.engine.write_text('engine-v2')
        os.utime(self.engine, (1, 1))           # same size, and perhaps the same clock tick
        self.report()
        self.prices.write_text('{"changed":true}')
        self.report()
        config = self.source.parent.parent / 'ccusage.json'
        config.write_text('{"defaults":{"since":"2026-11-01"}}')
        self.report()
        native_prices = self.root / '.cache' / 'ccusage' / 'http-cache' / 'pricing.cache'
        native_prices.parent.mkdir(parents=True)
        native_prices.write_text('new native prices')
        self.report()
        self.assertEqual(len(self.calls), 8)

    def test_report_is_not_cached_if_sources_change_during_calculation(self):
        def changing(env, args, labels):
            self.source.write_text('{"tokens":999}\n')
            return self.doc, ''
        with patch.object(app, 'run_report_json', side_effect=changing):
            self.report()
        self.assertFalse(self.session.entries)
        self.report()
        self.assertEqual(len(self.calls), 1)

    def test_errors_live_reports_and_blocks_are_never_cached(self):
        with patch.object(app, 'run_report_json', return_value=({}, 'failed')):
            self.assertEqual(self.report(), ({}, 'failed'))
        self.assertFalse(self.session.entries)
        for args in (['blocks'], ['daily', '--live'], ['session']):
            self.report(args)
            self.report(args)
        self.assertEqual(len(self.calls), 6)
        self.assertFalse(self.session.entries)

    def test_ttl_and_minute_boundary_expire_results(self):
        self.report()
        self.clock += 60
        self.report()
        with patch.object(app.time, 'time', return_value=1800000060):
            self.report()
        self.assertEqual(len(self.calls), 3)

    def test_symlinks_and_inaccessible_roots_bypass_reuse(self):
        (self.root / 'claude' / 'linked').symlink_to(self.source.parent, target_is_directory=True)
        self.report()
        self.report()
        self.assertFalse(self.session.entries)
        self.assertEqual(len(self.calls), 2)

    def test_cache_has_a_hard_size_and_entry_limit(self):
        self.session.MAX_BYTES = 512
        for i in range(20):
            self.session.put(str(i), {'data': os.urandom(80).hex()})
        self.assertLessEqual(len(self.session.entries), self.session.MAX_ENTRIES)
        self.assertLessEqual(sum(len(e[1]) for e in self.session.entries.values()), 512)
        self.session.put('huge', {'data': 'x' * (8 * 1024 * 1024)})
        self.assertNotIn('huge', self.session.entries)
        self.session.clear()
        self.assertFalse(self.session.entries)

    def test_successful_pull_is_reused_but_failure_and_manual_refresh_retry(self):
        with patch.object(app, 'has_remote', return_value=True), \
                patch.object(app, 'file_lock', return_value=contextlib.nullcontext()), \
                patch.object(app, 'pull_fleet', return_value=subprocess.CompletedProcess([], 0)) as git:
            self.assertEqual(app.refresh('/data', ['daily']), ['daily'])
            app.refresh('/data', ['daily'])
            self.assertEqual(git.call_count, 1)
            self.clock += 60
            app.refresh('/data', [])
            self.assertEqual(git.call_count, 2)
            self.session.clear()
            git.return_value = subprocess.CompletedProcess([], 1)
            app.refresh('/data', [])
            app.refresh('/data', [])
            self.assertEqual(git.call_count, 4)
            self.assertEqual(app.refresh('/data', ['daily', '--no-pull']), ['daily'])
            self.assertEqual(git.call_count, 4)

    def test_cli_does_not_reuse_tui_results(self):
        with patch.object(app, '_REPORT_SESSION', None):
            self.report()
            self.report()
        self.assertEqual(len(self.calls), 2)


class LightweightInterfaceTests(unittest.TestCase):
    def test_newest_period_first_without_changing_native_document_or_totals(self):
        for section, field in [('daily', 'date'), ('weekly', 'week'), ('monthly', 'month')]:
            doc = {section: [{field: '2026-09-01', 'totalTokens': 10},
                             {field: '2026-11-01', 'totalTokens': 20}],
                   'totals': {'totalTokens': 30}}
            original = copy.deepcopy(doc)
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                app.render_report(doc, app.DisplayCurrency())
            self.assertLess(output.getvalue().index('2026-11-01'), output.getvalue().index('2026-09-01'))
            self.assertIn('Total', output.getvalue())
            self.assertEqual(doc, original)

    def test_engine_version_reused_until_executable_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            engine = Path(tmp) / 'engine'
            engine.write_text('v1')
            with patch.object(app, '_ENGINE_VERSION', None), \
                    patch.object(app, 'which_ccusage', return_value=str(engine)), \
                    patch.object(app.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, 'ccusage 20.0.48')) as run:
                self.assertEqual(app.ccusage_version(), '20.0.48')
                self.assertEqual(app.ccusage_version(), '20.0.48')
                self.assertEqual(run.call_count, 1)
                engine.write_text('v2')
                os.utime(engine, (1, 1))        # same size, and perhaps the same clock tick
                run.return_value.stdout = 'ccusage 20.0.49'
                self.assertEqual(app.ccusage_version(), '20.0.49')
                self.assertEqual(run.call_count, 2)

    @unittest.skipIf(os.name == 'nt', 'POSIX resize signals')
    def test_graph_waits_without_polling_and_scrolling_does_not_redraw_plot(self):
        previous = signal.getsignal(signal.SIGWINCH)
        with patch.object(app, 'interactive', return_value=True), patch.object(app, 'clear_screen'), \
                patch.object(app, '_getkey', side_effect=['down', 'up', 'esc']) as key, \
                patch.object(app.shutil, 'get_terminal_size', return_value=os.terminal_size((80, 24))), \
                contextlib.redirect_stdout(io.StringIO()):
            rendered = []
            def draw():
                rendered.append(True)
                print('graph')
            app.view_text('Graph', '', render=draw)
        self.assertEqual(len(rendered), 1)
        self.assertTrue(all(not call.kwargs for call in key.call_args_list))
        self.assertIsNone(app._RESIZE_FD)
        self.assertEqual(signal.getsignal(signal.SIGWINCH), previous)

    def test_manual_refresh_clears_both_caches_and_reloads(self):
        session = app.ReportSession()
        session.pulls['/data'] = 100
        session.put('report', {'document': {}})
        with patch.object(app, 'view_text', side_effect=['refresh', None]), \
                patch.object(app, 'clear_screen'), contextlib.redirect_stdout(io.StringIO()):
            states = []
            app.view_report('Daily', lambda: states.append(bool(session.entries or session.pulls)), session)
        self.assertEqual(states, [True, False])


if __name__ == '__main__':
    unittest.main()
