import contextlib
import copy
import importlib.machinery
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

loader = importlib.machinery.SourceFileLoader('billing_archive', str(Path(__file__).resolve().parents[1] / 'ccfleet'))
spec = importlib.util.spec_from_loader(loader.name, loader)
app = importlib.util.module_from_spec(spec)
loader.exec_module(app)


def records():
    def rec(kind, second, payload):
        return {'type': kind, 'timestamp': '2026-10-01T00:00:%02dZ' % second, 'payload': payload}
    usage = {'input_tokens': 1000, 'cached_input_tokens': 200, 'output_tokens': 100, 'total_tokens': 1100}
    return [rec('session_meta', 0, {'id': 'session-1', 'timestamp': '2026-10-01T00:00:00Z', 'cwd': 'SECRET'}),
            rec('turn_context', 0, {'model': 'gpt-6-astra', 'turn_id': 'turn-1', 'instructions': 'SECRET'}),
            rec('event_msg', 0, {'type': 'thread_settings_applied', 'thread_settings': {'service_tier': 'priority', 'cwd': 'SECRET'}}),
            rec('event_msg', 1, {'type': 'token_count', 'info': {'total_token_usage': usage, 'last_token_usage': usage, 'secret': 'SECRET'}}),
            rec('token_usage_record', 2, {'response_id': 'response-2', 'model': 'gpt-6-astra', 'usage': usage, 'text': 'SECRET'}),
            rec('compacted', 3, {'compaction_response_id': 'response-2', 'message': 'SECRET', 'replacement_history': ['SECRET']})]


class BillingArchiveTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.src = self.root / 'source' / 'sessions' / 'session.jsonl'
        self.dst = self.root / 'data' / 'codex' / 'sessions' / 'session.jsonl'
        self.src.parent.mkdir(parents=True)
        self.src.write_bytes(app.mirror_bytes(records()))
        self.state = {}

    def mirror(self, source=None):
        return app.mirror_file(str(source or self.src), str(self.dst), self.state,
                               app.strip_codex_record, app.collapse_codex)

    def test_compaction_tiers_and_fork_metadata_are_private_and_idempotent(self):
        self.mirror()
        content = self.dst.read_text()
        self.assertNotIn('SECRET', content)
        kept = app.read_mirror(str(self.dst))
        self.assertEqual(len(kept), 6)
        self.assertEqual(kept, [app.strip_codex_record(r) for r in kept])
        fork = {'type': 'session_meta', 'payload': {'forked_from_id': 'parent', 'source': {
            'subagent': {'thread_spawn': {'parent_thread_id': 'parent', 'prompt': 'SECRET'}}}}}
        result = app.strip_codex_record(fork)
        self.assertNotIn('SECRET', json.dumps(result))
        self.assertEqual(result['payload']['forked_from_id'], 'parent')
        self.assertEqual(result['payload']['source']['subagent']['thread_spawn']['parent_thread_id'], 'parent')

    def test_native_costs_and_tokens_match_original_including_compaction_and_tier(self):
        if not shutil.which('ccusage'):
            self.skipTest('native engine unavailable')
        self.mirror()
        reports = []
        for home in [self.src.parent.parent, self.dst.parent.parent]:
            result = subprocess.run(['ccusage', 'codex', 'daily', '--json', '--offline', '-z', 'UTC'],
                                    env=dict(os.environ, CODEX_HOME=str(home)), capture_output=True, text=True, check=True)
            reports.append(json.loads(result.stdout))
        self.assertEqual(reports[0], reports[1])
        self.assertEqual(reports[0]['totals']['totalTokens'], 2200)

    def test_schema_upgrade_recovers_fields_without_erasing_missing_sources(self):
        self.dst.parent.mkdir(parents=True)
        legacy = [app.strip_codex_record(r) for r in records()[:2]]
        self.dst.write_bytes(app.mirror_bytes(legacy))
        self.state[str(self.src)] = {'offset': self.src.stat().st_size, 'dst': str(self.dst)}
        self.mirror()
        self.assertEqual(len(app.read_mirror(str(self.dst))), 6)
        old = self.dst.read_bytes()
        self.src.unlink()
        self.assertEqual(self.mirror(), (0, 0, True))
        self.assertEqual(old, self.dst.read_bytes())

    def test_truncated_and_replaced_sources_never_erase_prior_usage(self):
        self.mirror()
        old = self.dst.read_bytes()
        self.src.write_bytes(app.mirror_bytes(records()[:2]))
        self.mirror()
        self.assertEqual(old, self.dst.read_bytes())
        replacement = records()
        replacement[-1]['payload']['compaction_response_id'] = 'new-id'
        self.src.write_bytes(app.mirror_bytes(replacement))
        self.mirror()
        self.assertIn('response-2', self.dst.read_text())
        self.assertIn('new-id', self.dst.read_text())

    def test_invalid_json_preserves_previous_mirror_and_offsets(self):
        self.mirror()
        old = self.dst.read_bytes()
        state = copy.deepcopy(self.state)
        with self.src.open('ab') as fh:
            fh.write(b'bad json\n')
        with self.assertRaisesRegex(ValueError, 'Invalid transcript'):
            self.mirror()
        self.assertEqual(old, self.dst.read_bytes())
        self.assertEqual(state, self.state)

    def test_compressed_sources_are_backfilled_and_not_reread(self):
        if not shutil.which('zstd'):
            self.skipTest('zstd unavailable')
        compressed = self.src.with_suffix('.jsonl.zst')
        subprocess.run(['zstd', '-q', str(self.src), '-o', str(compressed)], check=True)
        self.src.unlink()
        result = self.mirror(compressed)
        self.assertTrue(result[2])
        self.assertEqual(len(app.read_mirror(str(self.dst))), 6)
        with patch.object(app, 'transcript_stream', side_effect=AssertionError('unchanged source reread')):
            self.assertEqual(self.mirror(compressed), (0, 0, True))
        compressed.write_bytes(b'corrupt')
        original = self.dst.read_bytes()
        with self.assertRaises(Exception):
            self.mirror(compressed)
        self.assertEqual(original, self.dst.read_bytes())

    def test_mirror_tree_compressed_and_plain_copies_share_one_destination(self):
        if not shutil.which('zstd'):
            self.skipTest('zstd unavailable')
        subprocess.run(['zstd', '-q', str(self.src), '-o', str(self.src) + '.zst'], check=True)
        app.mirror_tree({}, self.state, [], str(self.src.parent.parent), str(self.root / 'data'))
        self.assertEqual(len(list((self.root / 'data' / 'codex').rglob('*.jsonl'))), 1)
        self.assertEqual(len(app.read_mirror(str(self.dst))), 6)

    def test_coverage_reports_unrecoverable_legacy_files(self):
        self.mirror()
        other = self.dst.parent / 'legacy.jsonl'
        other.write_bytes(self.dst.read_bytes())
        result = app.codex_coverage(str(self.root / 'data'), self.state)
        self.assertEqual(result['codexLegacyFiles'], 1)
        self.assertEqual(result['codexBillingFiles'], ['codex/sessions/session.jsonl'])

    def test_snapshot_cannot_be_overwritten_and_detects_tampering(self):
        path = self.root / 'report.json'
        payload = {'report': {'totalTokens': 123}, 'sourceCommit': 'abc'}
        app.save_snapshot(payload, str(path))
        self.assertEqual(app.verify_snapshot(str(path))['snapshot'], payload)
        with self.assertRaises(FileExistsError):
            app.save_snapshot({'report': {}}, str(path))
        self.assertEqual(app.verify_snapshot(str(path))['snapshot'], payload)
        path.chmod(0o600)
        doc = json.loads(path.read_text()); doc['snapshot']['report']['totalTokens'] = 999
        path.write_text(json.dumps(doc))
        with self.assertRaisesRegex(ValueError, 'integrity check failed'):
            app.verify_snapshot(str(path))

    def test_doctor_fails_on_mirror_engine_error(self):
        self.dst.parent.mkdir(parents=True)
        with patch.object(app, '_daily_map', side_effect=[({'2026-10-01': (1, 1)}, ''), ({}, 'broken')]), contextlib.redirect_stdout(io.StringIO()):
            self.assertFalse(app.doctor_account([], str(self.src.parent.parent), str(self.root / 'data')))

    def test_snapshot_capture_has_commit_rates_and_source_hashes(self):
        if not shutil.which('ccusage'):
            self.skipTest('native engine unavailable')
        data = self.root / 'repo'
        device = data / 'devices' / 'test'
        source = device / 'codex' / 'sessions' / 'test.jsonl'
        source.parent.mkdir(parents=True)
        source.write_bytes(app.mirror_bytes([app.strip_codex_record(r) for r in records()]))
        (device / 'meta.json').write_text(json.dumps({'schemaVersion': 3, 'codexLegacyFiles': 0}))
        subprocess.run(['git', 'init', '-q', str(data)], check=True)
        subprocess.run(['git', '-C', str(data), 'add', '.'], check=True)
        subprocess.run(['git', '-C', str(data), '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid',
                        'commit', '-qm', 'fixture'], check=True)
        cfg = {'dataDir': str(data), 'currency': 'AUD', 'exchangeRate': 1.5, 'reportTimezone': 'UTC'}
        output = self.root / 'frozen.json'
        with patch.object(app, 'load_config', return_value=cfg), \
                patch.object(app, 'STATE_PATH', str(self.root / 'state/sync.json')), \
                contextlib.redirect_stdout(io.StringIO()):
            app.cmd_snapshot(['--output', str(output), 'codex', 'daily', '--offline', '--no-pull'])
        snapshot = app.verify_snapshot(str(output))['snapshot']
        self.assertEqual(snapshot['currency']['unitsPerUSD'], 1.5)
        self.assertEqual(snapshot['report']['totals']['totalTokens'], 2200)
        self.assertEqual(snapshot['sourceFiles']['devices/test/codex/sessions/test.jsonl'], app.file_sha256(str(source)))
        self.assertEqual(snapshot['pricingMode'], 'embedded')
        self.assertEqual(snapshot['sourceWarnings'], [])
        self.assertEqual(len(snapshot['sourceCommit']), 40)
        source.write_text('changed')
        self.assertEqual(app.verify_snapshot(str(output))['snapshot'], snapshot, 'report must stay frozen as sources change')
        with patch.object(app, 'load_config', return_value=cfg), \
                patch.object(app, 'STATE_PATH', str(self.root / 'state/sync.json')), \
                self.assertRaisesRegex(ValueError, 'clean committed'):
            app.cmd_snapshot(['codex', 'daily', '--offline', '--no-pull'])

    def test_corrected_request_replaces_previous_count_without_double_counting(self):
        self.mirror()
        updated = records()
        updated[4]['payload']['usage']['output_tokens'] = 200
        self.src.write_bytes(app.mirror_bytes(updated))
        os.utime(str(self.src), (1, 1))         # same size, and perhaps the same clock tick
        self.mirror()
        requests = [r for r in app.read_mirror(str(self.dst)) if r['type'] == 'token_usage_record']
        self.assertEqual(len(requests), 1)
        self.assertEqual(requests[0]['payload']['usage']['output_tokens'], 200)

    def test_equal_last_counts_without_cumulative_totals_are_distinct_requests(self):
        event = {'type': 'event_msg', 'payload': {'type': 'token_count', 'info': {
            'last_token_usage': {'input_tokens': 100, 'output_tokens': 10}}}}
        self.assertEqual(len(app.collapse_codex([copy.deepcopy(event), copy.deepcopy(event)])), 2)

    def test_corrupt_archive_is_not_replaced_by_partial_recovery(self):
        self.mirror()
        with self.dst.open('ab') as fh:
            fh.write(b'corrupt archive\n')
        old = self.dst.read_bytes()
        self.src.touch()
        with self.assertRaisesRegex(ValueError, 'Invalid archive'):
            self.mirror()
        self.assertEqual(self.dst.read_bytes(), old)
        with self.assertRaisesRegex(ValueError, 'Invalid archive'):
            app.compact_mirror(str(self.root / 'data'))
        self.assertEqual(self.dst.read_bytes(), old)

    def test_claude_requests_with_equal_timestamps_remain_distinct_after_rotation(self):
        first = {'type': 'assistant', 'timestamp': '2026-10-01T00:00:00Z', 'requestId': 'req1',
                 'message': {'id': 'msg1', 'usage': {'input_tokens': 100, 'output_tokens': 10}}}
        second = copy.deepcopy(first)
        second['requestId'] = 'req2'
        second['message']['id'] = 'msg2'
        merged = app.merge_archive_records([first, second], [copy.deepcopy(second)])
        self.assertEqual({r['requestId'] for r in merged}, {'req1', 'req2'})

    def test_complete_final_line_without_newline_is_counted_and_partial_waits(self):
        self.src.write_bytes(app.mirror_bytes(records()).rstrip(b'\n'))
        self.mirror()
        self.assertEqual(len(app.read_mirror(str(self.dst))), 6)
        old = self.dst.read_bytes()
        with self.src.open('ab') as fh:
            fh.write(b'\n{"type":')
        self.mirror()
        self.assertEqual(self.dst.read_bytes(), old)
        self.assertLess(self.state[str(self.src)]['offset'], self.src.stat().st_size)
