"""Account analytics fixtures never contact OpenAI or read real credentials."""

import base64
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import contextlib
import copy
import importlib.machinery
import importlib.util
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch


loader = importlib.machinery.SourceFileLoader(
    'ccfleet_analytics_tests', str(Path(__file__).resolve().parents[1] / 'ccfleet'))
spec = importlib.util.spec_from_loader(loader.name, loader)
app = importlib.util.module_from_spec(spec)
loader.exec_module(app)
# These command tests must never pull the user's real fleet repository.
app.CONFIG_PATH = '/nonexistent/ccfleet-test-config.json'
app.DEFAULT_DATA = '/nonexistent/ccfleet-test-data'

ACCOUNT_KEY = 'a' * 64
OTHER_ACCOUNT_KEY = 'b' * 64
OLD = '2026-10-10T12:00:00Z'
MIDDLE = '2026-10-11T12:00:00Z'
NEW = '2026-10-12T12:00:00Z'
SUMMARY = {
    'lifetimeTokens': 1234567,
    'peakDailyTokens': 45678,
    'longestRunningTurnSec': 540,
    'currentStreakDays': 8,
    'longestStreakDays': 14,
}
ACCOUNT = {
    'account': {'type': 'chatgpt', 'email': 'fixture@example.com', 'planType': 'pro'},
    'requiresOpenaiAuth': True,
    'workspaceRouting': {
        'chatgptAccountId': 'fixture-account',
        'backendOrigin': 'https://chatgpt.com',
        'accountRoutingOverride': 'NO_CONSTRAINT',
    },
}


def raw_usage(buckets=None, summary=None):
    return {
        'summary': dict(SUMMARY) if summary is None else summary,
        'dailyUsageBuckets': (
            [{'startDate': '2026-10-10', 'tokens': 1100}]
            if buckets is None else buckets),
        'threadUsage': None,
    }


def snapshot(buckets=None, summary=None, fetched_at=OLD, account_key=ACCOUNT_KEY):
    return app.make_codex_analytics_snapshot(
        raw_usage(buckets, summary), account_key, fetched_at)


def bucket_map(document):
    return {bucket['startDate']: bucket['tokens']
            for bucket in document['dailyUsageBuckets'] or []}


def fake_server(directory, mode='normal'):
    """A real child process checks stdio handshaking and records only requests."""
    server = Path(directory) / 'codex-fixture'
    log = Path(directory) / 'requests.jsonl'
    program = '''
import json, os, sys, time
MODE = %r
LOG = %r
ACCOUNT = %r
USAGE = %r
def reply(obj):
    print(json.dumps(obj), flush=True)
account_reads = 0
for line in sys.stdin:
    request = json.loads(line)
    with open(LOG, 'a', encoding='utf-8') as stream:
        stream.write(json.dumps(dict(request, fixtureCodexHome=os.environ.get('CODEX_HOME'), fixtureArgv=sys.argv[1:])) + '\\n')
    method = request.get('method')
    if method is None:
        continue  # The client's response to an unsolicited server request.
    if method == 'initialized':
        continue
    if MODE == 'eof' and method != 'initialize':
        sys.exit(0)
    if MODE == 'timeout' and method != 'initialize':
        time.sleep(5)
        continue
    if MODE == 'flood' and method != 'initialize':
        while True:
            reply({'method': 'fixture/notice', 'params': {}})
            time.sleep(0.005)
    if MODE == 'error' and method != 'initialize':
        reply({'id': request['id'], 'error': {'code': -32000, 'message': 'private-token-sentinel fixture@example.com'}})
        continue
    if MODE == 'malformed' and method != 'initialize':
        print('private-token-sentinel {bad-json', flush=True)
        sys.exit(0)
    if MODE == 'server-request' and method == 'account/usage/read':
        reply({'id': request['id'], 'method': 'account/chatgptAuthTokens/refresh',
               'params': {'secret': 'private-token-sentinel'}})
    reply({'method': 'fixture/notice', 'params': {'secret': 'private-token-sentinel'}})
    if method == 'initialize':
        reply({'id': request['id'], 'result': {'userAgent': 'fixture-codex'}})
    elif method == 'account/read':
        account_reads += 1
        account = json.loads(json.dumps(ACCOUNT))
        if MODE == 'switch' and account_reads > 1:
            account['workspaceRouting']['chatgptAccountId'] = 'different-account'
        reply({'id': request['id'], 'result': account})
    elif method == 'account/usage/read':
        reply({'id': request['id'], 'result': USAGE})
    else:
        reply({'id': request['id'], 'result': {'ok': True}})
''' % (mode, str(log), ACCOUNT, raw_usage())
    server.write_text('#!' + sys.executable + '\n' + program, encoding='utf-8')
    server.chmod(server.stat().st_mode | stat.S_IXUSR)
    return str(server), log


class AnalyticsNormalizationTests(unittest.TestCase):
    def test_dates_are_sorted_duplicates_collapse_and_private_fields_are_removed(self):
        result = raw_usage([
            {'startDate': '2026-10-11', 'tokens': 0, 'email': 'fixture@example.com'},
            {'startDate': '2026-10-10', 'tokens': 1100},
            {'startDate': '2026-10-10', 'tokens': 1100},
        ])
        result['summary']['accessToken'] = 'private-token-sentinel'
        result['conversation'] = 'private-prompt-sentinel'
        original = copy.deepcopy(result)
        normalized = app.normalize_codex_analytics(result)
        self.assertEqual(normalized['summary'], SUMMARY)
        self.assertEqual(normalized['dailyUsageBuckets'], [
            {'startDate': '2026-10-10', 'tokens': 1100},
            {'startDate': '2026-10-11', 'tokens': 0},
        ])
        serialized = json.dumps(normalized)
        for private in ('accessToken', 'conversation', 'fixture@example.com', 'private-token-sentinel'):
            self.assertNotIn(private, serialized)
        self.assertEqual(result, original)

    def test_conflicting_duplicate_dates_are_rejected(self):
        with self.assertRaises(ValueError):
            app.normalize_codex_analytics(raw_usage([
                {'startDate': '2026-10-10', 'tokens': 100},
                {'startDate': '2026-10-10', 'tokens': 101},
            ]))

    def test_dates_must_be_exact_calendar_dates(self):
        for value in ('20261010', '2026-1-1', '2026-02-30', '2026-10-10T00:00:00Z',
                      ' 2026-10-10', '', None, 20261010):
            with self.subTest(value=value), self.assertRaises(ValueError):
                app.normalize_codex_analytics(raw_usage([{'startDate': value, 'tokens': 1}]))

    def test_counts_are_nonnegative_int64_and_never_boolean(self):
        for value in (-1, True, False, 1.5, '100', None, 2 ** 63):
            with self.subTest(value=value), self.assertRaises(ValueError):
                app.normalize_codex_analytics(raw_usage([{'startDate': '2026-10-10', 'tokens': value}]))
        normalized = app.normalize_codex_analytics(
            raw_usage([{'startDate': '2026-10-10', 'tokens': 2 ** 63 - 1}]))
        self.assertEqual(normalized['dailyUsageBuckets'][0]['tokens'], 2 ** 63 - 1)

    def test_summary_uses_same_integer_validation_but_preserves_null(self):
        self.assertIsNone(app.normalize_codex_analytics(
            raw_usage(summary={'lifetimeTokens': None}))['summary']['lifetimeTokens'])
        for field in SUMMARY:
            for value in (-1, True, 1.5, '100', 2 ** 63):
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    app.normalize_codex_analytics(raw_usage(summary={field: value}))

    def test_null_daily_history_is_unavailable_and_empty_history_is_empty(self):
        result = raw_usage()
        result['dailyUsageBuckets'] = None
        self.assertIsNone(app.normalize_codex_analytics(result)['dailyUsageBuckets'])
        result['dailyUsageBuckets'] = []
        self.assertEqual(app.normalize_codex_analytics(result)['dailyUsageBuckets'], [])

    def test_thread_estimates_are_not_imported_as_account_history(self):
        result = raw_usage()
        result['threadUsage'] = {'threadId': 'thread-fixture', 'estimatedUsageCreditsMicros': 123, 'groups': []}
        with self.assertRaises(ValueError):
            app.normalize_codex_analytics(result)

    def test_malformed_payloads_are_rejected(self):
        for result in ([], None, {'summary': []}, {'summary': {}, 'dailyUsageBuckets': {}},
                       {'summary': {}, 'dailyUsageBuckets': [None]},
                       {'summary': {}, 'dailyUsageBuckets': [{'startDate': '2026-10-10'}]}):
            with self.subTest(result=result), self.assertRaises(ValueError):
                app.normalize_codex_analytics(result)


class AnalyticsSnapshotTests(unittest.TestCase):
    def test_snapshot_storage_and_import_support_pre_311_utc_parsing(self):
        class OffsetOnlyDateTime(datetime):
            @classmethod
            def fromisoformat(cls, value):
                # Python 3.7-3.10 requires +00:00 rather than a trailing Z.
                if value.endswith('Z'):
                    raise ValueError('Invalid isoformat string: ' + repr(value))
                return super().fromisoformat(value)

        with tempfile.TemporaryDirectory() as directory, \
             patch.object(app, 'ANALYTICS_DIR', directory + '/cache'), \
             patch.object(app, 'datetime', OffsetOnlyDateTime):
            first = snapshot([
                {'startDate': '2026-10-09', 'tokens': 500},
                {'startDate': '2026-10-10', 'tokens': 1100},
            ])
            app.save_codex_analytics(first)
            corrected = snapshot([{'startDate': '2026-10-10', 'tokens': 1000}],
                                 summary={'lifetimeTokens': 9000},
                                 fetched_at='2026-10-12T14:00:00+02:00')
            self.assertEqual(corrected['fetchedAt'], NEW)
            app.save_codex_analytics(corrected)
            older = snapshot([
                {'startDate': '2026-10-09', 'tokens': 550},
                {'startDate': '2026-10-10', 'tokens': 1150},
            ], summary={'lifetimeTokens': 8000}, fetched_at=MIDDLE)
            saved = app.save_codex_analytics(older)
            self.assertEqual(bucket_map(saved), {'2026-10-09': 550, '2026-10-10': 1000})
            self.assertEqual(saved['summary']['lifetimeTokens'], 9000)
            self.assertEqual(saved['bucketFetchedAt']['2026-10-09'], MIDDLE)
            self.assertEqual(saved['bucketFetchedAt']['2026-10-10'], NEW)

            exported = Path(directory) / 'portable.json'
            exported.write_text(json.dumps(saved), encoding='utf-8')
            for _ in range(2):
                with contextlib.redirect_stdout(io.StringIO()):
                    app.cmd_analytics(['import', str(exported), '--json'])
            loaded = app.load_codex_analytics(ACCOUNT_KEY)
            self.assertEqual(loaded, saved)
            self.assertEqual(app.codex_analytics_report(loaded)['historyTotalTokens'], 1550)

            for conflicting in (
                    snapshot([{'startDate': '2026-10-10', 'tokens': 999}], fetched_at=NEW),
                    snapshot([], summary={'lifetimeTokens': 9999}, fetched_at=NEW)):
                with self.assertRaisesRegex(ValueError, 'same timestamp'):
                    app.save_codex_analytics(conflicting)
            future = copy.deepcopy(saved)
            future['bucketFetchedAt']['2026-10-09'] = '2026-10-13T00:00:00Z'
            with self.assertRaisesRegex(ValueError, 'exceeds snapshot time'):
                app.save_codex_analytics(future)
            self.assertEqual(app.load_codex_analytics(ACCOUNT_KEY), saved)

    def test_snapshot_metadata_is_validated(self):
        result = snapshot()
        self.assertEqual(result['schemaVersion'], 1)
        self.assertEqual(result['source'], 'codex-account-usage')
        self.assertEqual(result['accountKey'], ACCOUNT_KEY)
        self.assertEqual(result['fetchedAt'], OLD)
        for key in ('', 'fixture@example.com', '../unsafe', 'x' * 64):
            with self.subTest(key=key), self.assertRaises(ValueError):
                snapshot(account_key=key)
        for fetched in ('bad', '2026-10-10', '2026-02-30T00:00:00Z'):
            with self.subTest(fetched=fetched), self.assertRaises(ValueError):
                snapshot(fetched_at=fetched)

    def test_repeated_pull_or_export_import_does_not_add_counts(self):
        first = snapshot()
        merged = app.merge_codex_analytics(first, copy.deepcopy(first))
        roundtripped = json.loads(json.dumps(merged))
        merged = app.merge_codex_analytics(merged, roundtripped)
        self.assertEqual(bucket_map(merged), {'2026-10-10': 1100})
        self.assertEqual(merged['summary']['lifetimeTokens'], SUMMARY['lifetimeTokens'])

    def test_newer_snapshot_replaces_counts_even_when_they_decrease_to_zero(self):
        first = snapshot([
            {'startDate': '2026-10-09', 'tokens': 500},
            {'startDate': '2026-10-10', 'tokens': 1100},
        ])
        incoming = snapshot([
            {'startDate': '2026-10-10', 'tokens': 0},
            {'startDate': '2026-10-11', 'tokens': 300},
        ], summary={'lifetimeTokens': 1000}, fetched_at=NEW)
        merged = app.merge_codex_analytics(first, incoming)
        self.assertEqual(bucket_map(merged), {
            '2026-10-09': 500, '2026-10-10': 0, '2026-10-11': 300})
        self.assertEqual(merged['summary']['lifetimeTokens'], 1000)

    def test_same_second_corrections_use_microsecond_observation_precision(self):
        first = snapshot(fetched_at='2026-10-12T12:00:00.100000Z')
        corrected = snapshot([{'startDate': '2026-10-10', 'tokens': 1000}],
                             summary={'lifetimeTokens': 999999},
                             fetched_at='2026-10-12T12:00:00.200000Z')
        merged = app.merge_codex_analytics(first, corrected)
        self.assertEqual(bucket_map(merged), {'2026-10-10': 1000})
        self.assertEqual(merged['summary']['lifetimeTokens'], 999999)
        self.assertEqual(merged['fetchedAt'], '2026-10-12T12:00:00.200000Z')
        replayed_old = app.merge_codex_analytics(json.loads(json.dumps(merged)), first)
        self.assertEqual(bucket_map(replayed_old), {'2026-10-10': 1000})

    def test_out_of_order_device_snapshots_use_each_bucket_original_freshness(self):
        existing = snapshot([
            {'startDate': '2026-10-09', 'tokens': 500},
            {'startDate': '2026-10-10', 'tokens': 1100},
        ])
        newest = snapshot([{'startDate': '2026-10-10', 'tokens': 1200}], fetched_at=NEW)
        merged = json.loads(json.dumps(app.merge_codex_analytics(existing, newest)))
        intermediate = snapshot([
            {'startDate': '2026-10-09', 'tokens': 550},
            {'startDate': '2026-10-10', 'tokens': 1150},
        ], summary={'lifetimeTokens': 999}, fetched_at=MIDDLE)
        merged = app.merge_codex_analytics(merged, intermediate)
        self.assertEqual(bucket_map(merged), {'2026-10-09': 550, '2026-10-10': 1200})
        self.assertEqual(merged['summary']['lifetimeTokens'], SUMMARY['lifetimeTokens'])

    def test_null_history_and_summary_do_not_erase_known_values_or_promote_freshness(self):
        first = snapshot(summary={'lifetimeTokens': 1000, 'peakDailyTokens': 1100})
        unavailable = raw_usage(summary={'lifetimeTokens': None})
        unavailable['dailyUsageBuckets'] = None
        latest = app.make_codex_analytics_snapshot(unavailable, ACCOUNT_KEY, NEW)
        merged = json.loads(json.dumps(app.merge_codex_analytics(first, latest)))
        middle = snapshot([{'startDate': '2026-10-10', 'tokens': 1200}],
                          summary={'lifetimeTokens': 1200}, fetched_at=MIDDLE)
        merged = app.merge_codex_analytics(merged, middle)
        self.assertEqual(bucket_map(merged), {'2026-10-10': 1200})
        self.assertEqual(merged['summary']['lifetimeTokens'], 1200)
        self.assertEqual(merged['summary']['peakDailyTokens'], 1100)

    def test_merging_different_accounts_is_rejected(self):
        with self.assertRaises(ValueError):
            app.merge_codex_analytics(snapshot(), snapshot(account_key=OTHER_ACCOUNT_KEY))

    def test_tampered_snapshot_cannot_bypass_validation(self):
        for field, value in (('schemaVersion', 2), ('schemaVersion', True),
                             ('schemaVersion', 1.0), ('source', 'local-transcript'),
                             ('accountKey', '../unsafe'), ('fetchedAt', 'bad')):
            incoming = snapshot()
            incoming[field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                app.merge_codex_analytics(snapshot(), incoming)

    def test_conflicting_values_at_equal_observation_time_are_rejected(self):
        for incoming in (snapshot([{'startDate': '2026-10-10', 'tokens': 999}]),
                         snapshot(summary={'lifetimeTokens': 999})):
            with self.subTest(incoming=incoming), self.assertRaises(ValueError):
                app.merge_codex_analytics(snapshot(), incoming)

    def test_imported_observation_timestamps_must_be_valid_and_not_in_the_future(self):
        for field, key in (('bucketFetchedAt', '2026-10-10'),
                           ('summaryFetchedAt', 'lifetimeTokens')):
            for stamp in ('bad', '2026-10-10', NEW):
                incoming = snapshot()
                incoming[field] = {key: stamp}
                with self.subTest(field=field, stamp=stamp), self.assertRaises(ValueError):
                    app.merge_codex_analytics(snapshot(), incoming)
            incoming = snapshot()
            incoming[field] = []
            with self.subTest(field=field), self.assertRaises(ValueError):
                app.merge_codex_analytics(snapshot(), incoming)

    def test_cache_is_idempotent_and_requires_account_selection_when_ambiguous(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(app, 'ANALYTICS_DIR', directory):
            app.save_codex_analytics(snapshot())
            app.save_codex_analytics(snapshot())
            self.assertEqual(bucket_map(app.load_codex_analytics()), {'2026-10-10': 1100})
            app.save_codex_analytics(snapshot(account_key=OTHER_ACCOUNT_KEY))
            with self.assertRaises(ValueError):
                app.load_codex_analytics()
            self.assertEqual(app.load_codex_analytics(ACCOUNT_KEY)['accountKey'], ACCOUNT_KEY)
            self.assertEqual(app.load_codex_analytics(OTHER_ACCOUNT_KEY)['accountKey'], OTHER_ACCOUNT_KEY)

    def test_concurrent_cache_updates_preserve_all_observed_dates(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(app, 'ANALYTICS_DIR', directory):
            observations = [snapshot([{'startDate': '2026-10-%02d' % day, 'tokens': day}],
                                     fetched_at=NEW) for day in range(1, 13)]
            with ThreadPoolExecutor(max_workers=6) as executor:
                list(executor.map(app.save_codex_analytics, observations))
            result = app.load_codex_analytics(ACCOUNT_KEY)
            self.assertEqual(bucket_map(result), {'2026-10-%02d' % day: day for day in range(1, 13)})
            self.assertEqual(sum(bucket_map(result).values()), 78)

    def test_invalid_import_does_not_replace_good_cache(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(app, 'ANALYTICS_DIR', directory):
            good = app.save_codex_analytics(snapshot())
            cached = Path(directory) / (ACCOUNT_KEY + '.json')
            before = cached.read_bytes()
            invalid = snapshot(fetched_at=NEW)
            invalid['dailyUsageBuckets'][0]['tokens'] = -1
            imported = Path(directory) / 'invalid-export.json'
            imported.write_text(json.dumps(invalid))
            with self.assertRaises(ValueError), contextlib.redirect_stdout(io.StringIO()):
                app.cmd_analytics(['import', str(imported), '--json'])
            self.assertEqual(cached.read_bytes(), before)
            self.assertEqual(app.load_codex_analytics(ACCOUNT_KEY), good)


class AnalyticsIdentityAndProtocolTests(unittest.TestCase):
    def test_identity_is_stable_across_devices_and_scoped_to_workspace(self):
        with tempfile.TemporaryDirectory() as directory:
            first = app.codex_analytics_account_key(ACCOUNT, directory + '/one')
            second = app.codex_analytics_account_key(copy.deepcopy(ACCOUNT), directory + '/two')
            self.assertEqual(first, second)
            self.assertRegex(first, r'^[a-f0-9]{64}$')
            changed = copy.deepcopy(ACCOUNT)
            changed['workspaceRouting']['chatgptAccountId'] = 'other-workspace'
            self.assertNotEqual(first, app.codex_analytics_account_key(changed, directory + '/two'))
            with self.assertRaises(ValueError):
                app.codex_analytics_account_key({'account': None}, directory)

    def test_explicit_account_selector_hashes_labels_and_preserves_exported_keys(self):
        with tempfile.TemporaryDirectory() as directory:
            label_key = app.codex_analytics_account_key(ACCOUNT, directory, explicit='personal-account')
            self.assertRegex(label_key, r'^[a-f0-9]{64}$')
            self.assertEqual(label_key, app.codex_analytics_account_key(
                ACCOUNT, directory + '/another', explicit='personal-account'))
            self.assertEqual(app.codex_analytics_account_key(
                ACCOUNT, directory, explicit=ACCOUNT_KEY), ACCOUNT_KEY)

    def test_auth_claim_identity_fallback_does_not_depend_on_codex_home(self):
        claim = {'https://api.openai.com/auth': {
            'chatgpt_user_id': 'fixture-user', 'chatgpt_account_id': 'fixture-account'}}
        encoded = base64.urlsafe_b64encode(json.dumps(claim).encode()).rstrip(b'=').decode()
        token = 'header.' + encoded + '.fixture-signature'
        with tempfile.TemporaryDirectory() as directory:
            homes = [Path(directory) / 'one', Path(directory) / 'two']
            for home in homes:
                home.mkdir()
                (home / 'auth.json').write_text(json.dumps({
                    'tokens': {'id_token': token, 'account_id': 'fixture-account',
                               'access_token': 'private-token-sentinel'}}))
            response = copy.deepcopy(ACCOUNT)
            response['account']['email'] = None
            first = app.codex_analytics_account_key(response, str(homes[0]))
            second = app.codex_analytics_account_key(response, str(homes[1]))
            self.assertEqual(first, second)

    def test_file_auth_and_keychain_public_identity_resolve_to_the_same_account(self):
        claim = {'https://api.openai.com/auth': {
            'chatgpt_user_id': 'fixture-user', 'chatgpt_account_id': 'fixture-account'}}
        encoded = base64.urlsafe_b64encode(json.dumps(claim).encode()).rstrip(b'=').decode()
        with tempfile.TemporaryDirectory() as directory:
            file_home = Path(directory) / 'file-auth'
            file_home.mkdir()
            (file_home / 'auth.json').write_text(json.dumps({'tokens': {
                'id_token': 'header.' + encoded + '.fixture-signature',
                'account_id': 'fixture-account', 'access_token': 'private-token-sentinel'}}))
            first = app.codex_analytics_account_key(ACCOUNT, str(file_home))
            second = app.codex_analytics_account_key(ACCOUNT, directory + '/keychain-auth')
            self.assertEqual(first, second)
            uppercase = copy.deepcopy(ACCOUNT)
            uppercase['account']['email'] = 'FIXTURE@EXAMPLE.COM'
            self.assertEqual(first, app.codex_analytics_account_key(uppercase, directory + '/keychain-auth'))
            other_workspace = copy.deepcopy(ACCOUNT)
            other_workspace['workspaceRouting']['chatgptAccountId'] = 'other-workspace'
            self.assertNotEqual(first, app.codex_analytics_account_key(other_workspace, str(file_home)))

    def test_real_stdio_protocol_initializes_experimental_api_and_ignores_notices(self):
        with tempfile.TemporaryDirectory() as directory:
            executable, log = fake_server(directory)
            home = str(Path(directory) / 'codex-home')
            with app.CodexAnalyticsClient(executable, home, timeout=2) as client:
                self.assertEqual(client.call('account/usage/read', {}), raw_usage())
            requests = [json.loads(line) for line in log.read_text().splitlines()]
            self.assertEqual([request['method'] for request in requests],
                             ['initialize', 'initialized', 'account/usage/read'])
            initialize = requests[0]['params']
            self.assertEqual(initialize['clientInfo']['name'], 'ccfleet')
            self.assertTrue(initialize['capabilities']['experimentalApi'])
            self.assertTrue(all(request['fixtureCodexHome'] == home for request in requests))
            self.assertTrue(all(request['fixtureArgv'] == ['app-server', '--stdio'] for request in requests))

    def test_same_id_server_refresh_request_is_rejected_before_matching_usage_response(self):
        with tempfile.TemporaryDirectory() as directory:
            executable, log = fake_server(directory, 'server-request')
            output = io.StringIO()
            with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
                with app.CodexAnalyticsClient(executable, directory, timeout=2) as client:
                    result = client.call('account/usage/read', {})
            self.assertEqual(result, raw_usage())
            requests = [json.loads(line) for line in log.read_text().splitlines()]
            usage_request = next(request for request in requests
                                 if request.get('method') == 'account/usage/read')
            rejection = next(request for request in requests if 'error' in request)
            self.assertEqual(rejection['id'], usage_request['id'])
            self.assertEqual(rejection['error']['code'], -32601)
            diagnostic = output.getvalue() + json.dumps(rejection)
            self.assertNotIn('private-token-sentinel', diagnostic)
            self.assertNotIn('fixture@example.com', diagnostic)

    def test_fetch_uses_account_history_without_thread_id_and_keeps_no_credentials(self):
        with tempfile.TemporaryDirectory() as directory:
            executable, log = fake_server(directory)
            result = app.fetch_codex_analytics(directory, executable=executable, timeout=2)
            self.assertEqual(result['source'], 'codex-account-usage')
            self.assertEqual(bucket_map(result), {'2026-10-10': 1100})
            requests = [json.loads(line) for line in log.read_text().splitlines()]
            methods = [request['method'] for request in requests]
            self.assertLess(methods.index('account/read'), methods.index('account/usage/read'))
            usage_request = next(request for request in requests if request['method'] == 'account/usage/read')
            self.assertEqual(usage_request['params'], {})
            exported = json.dumps(result)
            for private in ('fixture@example.com', 'private-token-sentinel', 'fixture-account', directory):
                self.assertNotIn(private, exported)

    def test_account_switch_during_fetch_is_rejected_even_with_explicit_selector(self):
        for explicit in (None, ACCOUNT_KEY):
            with self.subTest(explicit=explicit), tempfile.TemporaryDirectory() as directory:
                executable, _ = fake_server(directory, 'switch')
                with self.assertRaises(ValueError):
                    app.fetch_codex_analytics(directory, executable=executable,
                                             timeout=2, account_key=explicit)

    def test_fetch_dates_the_usage_observation_before_postcheck_and_process_teardown(self):
        events = []

        class ObservationClock(datetime):
            @classmethod
            def now(cls, tz=None):
                events.append('observation-time')
                return datetime(2026, 10, 12, 12, 0, 0, 123456, tzinfo=timezone.utc)

        class Client:
            reads = 0

            def __enter__(self):
                return self

            def __exit__(self, *args):
                events.append('process-teardown')

            def call(self, method, params):
                if method == 'account/read':
                    self.reads += 1
                    events.append('account-before' if self.reads == 1 else 'account-after')
                    return copy.deepcopy(ACCOUNT)
                events.append('usage-read')
                return raw_usage()

        with tempfile.TemporaryDirectory() as directory, \
             patch.object(app, 'CodexAnalyticsClient', return_value=Client()), \
             patch.object(app, 'datetime', ObservationClock):
            result = app.fetch_codex_analytics(directory, executable='fixture-codex')
        self.assertEqual(events, ['account-before', 'usage-read', 'observation-time',
                                  'account-after', 'process-teardown'])
        self.assertEqual(result['fetchedAt'], '2026-10-12T12:00:00.123456Z')

    def test_protocol_error_eof_malformed_output_and_timeout_are_sanitized(self):
        for mode in ('error', 'eof', 'malformed', 'timeout', 'flood'):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as directory:
                executable, _ = fake_server(directory, mode)
                started = time.monotonic()
                output = io.StringIO()
                with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
                    with self.assertRaises((ValueError, RuntimeError, TimeoutError)) as caught:
                        with app.CodexAnalyticsClient(executable, directory, timeout=0.3) as client:
                            client.call('account/usage/read', {})
                self.assertLess(time.monotonic() - started, 3.5, 'failed process must be stopped promptly')
                diagnostic = str(caught.exception) + output.getvalue()
                self.assertNotIn('private-token-sentinel', diagnostic)
                self.assertNotIn('fixture@example.com', diagnostic)

    def test_analytics_cache_never_becomes_a_fleet_transcript_root(self):
        with tempfile.TemporaryDirectory() as directory:
            data = Path(directory) / 'data'
            sessions = data / 'devices' / 'local' / 'codex' / 'sessions'
            sessions.mkdir(parents=True)
            analytics = Path(directory) / 'analytics'
            with patch.object(app, 'ANALYTICS_DIR', str(analytics)):
                app.save_codex_analytics(snapshot())
            _, roots = app.device_roots(str(data))
            self.assertEqual(roots, [str(sessions.parent)])
            env = app.fleet_env({}, str(data))
            self.assertEqual(env['CODEX_HOME'], str(sessions.parent))
            self.assertNotIn(str(analytics), env['CODEX_HOME'])
            self.assertEqual(list(sessions.iterdir()), [])


class FleetAnalyticsTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.cache = self.root / 'cache'
        self.data = self.root / 'data'
        self.cfg = {'codexDir': str(self.root / 'codex'), 'dataDir': str(self.data),
                    'deviceId': 'alpha', 'claudeDirs': [], 'autoPush': True,
                    'autoUpdate': False, 'collectOtherUsers': False}
        for field, value in (
                ('ANALYTICS_DIR', str(self.cache)),
                ('CONFIG_PATH', str(self.root / 'config.json')),
                ('STATE_PATH', str(self.root / 'state' / 'sync.json')),
                ('PUSH_STATE_PATH', str(self.root / 'state' / 'push.json'))):
            patcher = patch.object(app, field, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        app.write_json(app.CONFIG_PATH, self.cfg)

    def run_git(self, directory, *args):
        return subprocess.run(['git', '-C', str(directory), *args], check=True,
                              text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout

    def share(self, device, result):
        root = self.data / 'devices' / device
        with patch.object(app, 'which_codex', return_value='fixture-codex'), \
             patch.object(app, 'fetch_codex_analytics', return_value=result), \
             contextlib.redirect_stdout(io.StringIO()):
            app.sync_codex_analytics(self.cfg, str(root))
        return root / 'codex-analytics' / (result['accountKey'] + '.json')

    def test_shared_account_replaces_counts_retains_old_days_and_never_adds_copies(self):
        first = snapshot([{'startDate': '2026-10-09', 'tokens': 500},
                          {'startDate': '2026-10-10', 'tokens': 1100}])
        self.share('alpha', first)
        self.share('beta', snapshot([{'startDate': '2026-10-10', 'tokens': 1000}],
                                   summary={'lifetimeTokens': 9000}, fetched_at=NEW))
        # A new machine can read fleet history with no local cache or CLI.
        with patch.object(app, 'ANALYTICS_DIR', str(self.root / 'empty-cache')):
            result = app.load_codex_analytics(data=str(self.data))
        self.assertEqual(bucket_map(result), {'2026-10-09': 500, '2026-10-10': 1000})
        self.assertEqual(result['summary']['lifetimeTokens'], 9000)
        self.assertEqual(result['bucketFetchedAt']['2026-10-09'], OLD)
        self.assertEqual(result['bucketFetchedAt']['2026-10-10'], NEW)
        self.assertEqual(app.codex_analytics_report(result)['historyTotalTokens'], 1500)
        self.assertEqual(len(app.available_codex_analytics(str(self.data))), 1)
        with patch.object(app, 'load_config', return_value=self.cfg), \
             contextlib.redirect_stdout(io.StringIO()) as output:
            # Shared reports also work before a Git remote is configured.
            (self.data / '.git').mkdir()
            app.cmd_analytics(['list', '--no-pull', '--json'])
        self.assertEqual(len(json.loads(output.getvalue())), 1)

    def test_missing_cli_and_failed_refresh_still_share_safe_cached_history(self):
        cached = app.save_codex_analytics(snapshot())
        path = self.cache / (ACCOUNT_KEY + '.json')
        path.write_text(json.dumps(dict(cached, email='private@example.com',
                                       authToken='PRIVATE_TOKEN', message='PRIVATE_PROMPT')))
        for device, executable, failure in (
                ('no-cli', None, None),
                ('offline', 'fixture-codex', RuntimeError('PRIVATE_BACKEND_ERROR'))):
            with patch.object(app, 'which_codex', return_value=executable), \
                 patch.object(app, 'fetch_codex_analytics', side_effect=failure) as fetch, \
                 contextlib.redirect_stdout(io.StringIO()) as output:
                app.sync_codex_analytics(self.cfg, str(self.data / 'devices' / device))
            remote = self.data / 'devices' / device / 'codex-analytics' / path.name
            self.assertEqual(json.loads(remote.read_text()), cached)
            self.assertNotIn('PRIVATE', remote.read_text() + output.getvalue())
            self.assertNotIn('private@example.com', remote.read_text())
            self.assertEqual(fetch.call_count, int(executable is not None))

    def test_corrupt_or_mismatched_snapshot_does_not_replace_shared_history(self):
        target = self.share('alpha', snapshot())
        previous = target.read_bytes()
        path = self.cache / (ACCOUNT_KEY + '.json')
        for content in ('{', json.dumps(snapshot(account_key=OTHER_ACCOUNT_KEY))):
            path.write_text(content)
            with patch.object(app, 'which_codex', return_value=None), \
                 contextlib.redirect_stdout(io.StringIO()) as output:
                app.sync_codex_analytics(self.cfg, str(target.parent.parent))
            self.assertEqual(target.read_bytes(), previous)
            self.assertIn('previous fleet copy', output.getvalue())

    def test_reports_pull_shared_history_but_honor_offline_preference(self):
        self.share('alpha', snapshot())
        (self.data / '.git').mkdir()
        for args, auto_pull, calls in ((['daily', '--json'], True, 1),
                                      (['daily', '--no-pull', '--json'], True, 0),
                                      (['list', '--json'], False, 0)):
            with patch.object(app, 'load_config', return_value=dict(self.cfg, autoPull=auto_pull)), \
                 patch.object(app, 'refresh') as refresh, \
                 contextlib.redirect_stdout(io.StringIO()) as output:
                app.cmd_analytics(args)
            self.assertEqual(refresh.call_count, calls)
            json.loads(output.getvalue())

    def test_account_selection_ignores_unrelated_corrupt_account_and_rejects_conflicts(self):
        target = self.share('alpha', snapshot())
        bad = target.parent / (OTHER_ACCOUNT_KEY + '.json')
        bad.write_text('{')
        self.assertEqual(app.load_codex_analytics(ACCOUNT_KEY, str(self.data))['accountKey'], ACCOUNT_KEY)
        bad.unlink()
        other = self.data / 'devices' / 'beta' / 'codex-analytics' / target.name
        app.write_json(str(other), snapshot([{'startDate': '2026-10-10', 'tokens': 999}]))
        with self.assertRaisesRegex(ValueError, 'same timestamp'):
            app.load_codex_analytics(ACCOUNT_KEY, str(self.data))

    def test_timed_sync_round_trip_between_two_git_clones_and_offline_refresh(self):
        remote = self.root / 'remote.git'
        remote.mkdir()
        self.run_git(remote, 'init', '--bare', '--initial-branch=main')
        self.data.mkdir()
        self.run_git(self.data, 'init', '--initial-branch=main')
        self.run_git(self.data, 'config', 'user.name', 'Fixture')
        self.run_git(self.data, 'config', 'user.email', 'fixture@example.com')
        app.write_json(str(self.data / 'fleet.json'), {'schemaVersion': 1})
        self.run_git(self.data, 'add', 'fleet.json')
        self.run_git(self.data, 'commit', '-m', 'fixture fleet')
        self.run_git(self.data, 'remote', 'add', 'origin', str(remote))
        self.run_git(self.data, 'push', '-u', 'origin', 'main')
        beta = self.root / 'beta'
        self.run_git(self.root, 'clone', str(remote), str(beta))
        self.run_git(beta, 'config', 'user.name', 'Fixture')
        self.run_git(beta, 'config', 'user.email', 'fixture@example.com')
        fetches = [snapshot(), snapshot([{'startDate': '2026-10-10', 'tokens': 1000}], fetched_at=NEW),
                   RuntimeError('PRIVATE_BACKEND_ERROR')]
        for index, (device, data) in enumerate((('alpha', self.data), ('beta', beta), ('alpha', self.data))):
            # beta banks a commit on an older branch while alpha has pushed.
            cfg = dict(self.cfg, dataDir=str(data), deviceId=device, autoPush=index != 1)
            with patch.object(app, 'load_config', return_value=cfg), \
                 patch.object(app, 'STATE_PATH', str(self.root / 'local-state' / device / 'sync.json')), \
                 patch.object(app, 'ANALYTICS_DIR', str(self.root / 'local-state' / device / 'cache')), \
                 patch.object(app, 'which_codex', return_value='fixture-codex'), \
                 patch.object(app, 'base_meta', return_value={'ccfleet': app.__version__}), \
                 patch.object(app, 'fetch_codex_analytics', side_effect=fetches[index] if index == 2 else None,
                              return_value=fetches[index]) as fetch, \
                 contextlib.redirect_stdout(io.StringIO()) as output:
                app.cmd_sync([])
            self.assertEqual(fetch.call_count, 1)
            self.assertEqual(fetch.call_args.kwargs['timeout'], 15)
            self.assertNotIn('PRIVATE_BACKEND_ERROR', output.getvalue())
            self.assertEqual(self.run_git(data, 'status', '--porcelain'), '')
        # The normal push retry rebases independent device snapshots cleanly.
        ok, kind, _ = app.push_repo(str(beta))
        self.assertTrue(ok, kind)
        self.assertEqual(self.run_git(beta, 'status', '--porcelain'), '')
        reader = self.root / 'reader'
        self.run_git(self.root, 'clone', str(remote), str(reader))
        with patch.object(app, 'ANALYTICS_DIR', str(self.root / 'reader-empty-cache')), \
             patch.object(app, 'load_config', return_value=dict(self.cfg, dataDir=str(reader))), \
             contextlib.redirect_stdout(io.StringIO()) as output:
            app.cmd_analytics(['daily', '--json'])
        report = json.loads(output.getvalue())
        self.assertEqual(report['historyTotalTokens'], 1000)
        self.assertEqual(len(list((reader / 'devices').glob('*/codex-analytics/*.json'))), 2)
        self.assertEqual(app.device_roots(str(reader)), ([], []))
        shared_files = self.run_git(reader, 'ls-files')
        self.assertNotIn('.lock', shared_files)
        self.assertNotIn('auth.json', shared_files)

    def test_disabled_sync_skips_account_fetch_and_snapshot_upload(self):
        self.data.mkdir()
        self.run_git(self.data, 'init', '--initial-branch=main')
        self.run_git(self.data, 'config', 'user.name', 'Fixture')
        self.run_git(self.data, 'config', 'user.email', 'fixture@example.com')
        app.save_codex_analytics(snapshot())
        cfg = dict(self.cfg, syncCodexAnalytics=False, autoPush=False)
        with patch.object(app, 'load_config', return_value=cfg), \
             patch.object(app, 'base_meta', return_value={'ccfleet': app.__version__}), \
             patch.object(app, 'fetch_codex_analytics', side_effect=AssertionError('disabled')) as fetch, \
             contextlib.redirect_stdout(io.StringIO()):
            app.cmd_sync([])
        self.assertEqual(fetch.call_count, 0)
        self.assertFalse((self.data / 'devices' / 'alpha' / 'codex-analytics').exists())

    def test_timer_finds_codex_in_user_bin_without_interactive_path(self):
        executable = self.root / '.local' / 'bin' / 'codex'
        executable.parent.mkdir(parents=True)
        executable.write_text('#!/bin/sh\nexit 0\n')
        executable.chmod(0o755)
        with patch.object(app, 'HOME', str(self.root)), \
             patch.dict(os.environ, {'PATH': str(self.root / 'empty-bin')}):
            self.assertEqual(app.which_codex(), str(executable))


class AnalyticsCommandTests(unittest.TestCase):
    def test_fetch_export_repeat_import_and_reports_never_add_lifetime_to_history(self):
        with tempfile.TemporaryDirectory() as directory:
            cache = str(Path(directory) / 'cache')
            exported = Path(directory) / 'portable.json'
            result = snapshot([
                {'startDate': '2026-10-09', 'tokens': 500},
                {'startDate': '2026-10-10', 'tokens': 1100},
                {'startDate': '2026-10-12', 'tokens': 300},
                {'startDate': '2026-11-01', 'tokens': 400},
            ], summary={'lifetimeTokens': 999999}, fetched_at=NEW)
            with patch.object(app, 'ANALYTICS_DIR', cache), \
                 patch.object(app, 'load_config', return_value={'codexDir': directory}), \
                 patch.object(app, 'fetch_codex_analytics', return_value=result) as fetch:
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    app.cmd_analytics(['fetch', '--json', '--export', str(exported)])
                fetched = json.loads(output.getvalue())
                self.assertEqual(json.loads(exported.read_text()), fetched)
                self.assertEqual(fetch.call_args.args, (directory,))
                self.assertEqual(fetched['summary']['lifetimeTokens'], 999999)
                for _ in range(2):
                    with contextlib.redirect_stdout(io.StringIO()):
                        app.cmd_analytics(['import', str(exported), '--json'])
                expected = {
                    'daily': [('2026-10-09', 500), ('2026-10-10', 1100),
                              ('2026-10-12', 300), ('2026-11-01', 400)],
                    'weekly': [('2026-10-05', 1600), ('2026-10-12', 300), ('2026-10-26', 400)],
                    'monthly': [('2026-10', 1900), ('2026-11', 400)],
                }
                for period, rows in expected.items():
                    output = io.StringIO()
                    with contextlib.redirect_stdout(output):
                        app.cmd_analytics([period, '--json'])
                    report = json.loads(output.getvalue())
                    self.assertEqual([(row['startDate'], row['tokens']) for row in report['rows']], rows)
                    self.assertEqual(report['historyTotalTokens'], 2300)
                    self.assertEqual(report['summary']['lifetimeTokens'], 999999)
                    self.assertNotIn('costUSD', report)
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    app.cmd_analytics(['lifetime', '--json'])
                lifetime = json.loads(output.getvalue())
                self.assertEqual(lifetime['historyTotalTokens'], 2300)
                self.assertEqual(lifetime['summary']['lifetimeTokens'], 999999)

    def test_date_filters_are_inclusive_before_weekly_and_monthly_grouping(self):
        result = snapshot([
            {'startDate': '2026-10-09', 'tokens': 500},
            {'startDate': '2026-10-10', 'tokens': 1100},
            {'startDate': '2026-10-12', 'tokens': 300},
            {'startDate': '2026-10-13', 'tokens': 400},
        ])
        for period in ('daily', 'weekly', 'monthly'):
            with self.subTest(period=period):
                report = app.codex_analytics_report(result, period, '2026-10-10', '2026-10-12')
                self.assertEqual(report['historyTotalTokens'], 1400)
        for period, since, until in (('lifetime', '2026-10-10', None),
                                     ('daily', '2026-10-12', '2026-10-10'),
                                     ('daily', '20261010', None)):
            with self.subTest(period=period, since=since), self.assertRaises(ValueError):
                app.codex_analytics_report(result, period, since, until)

    def test_unavailable_history_is_never_reported_as_confirmed_zero(self):
        raw = raw_usage(summary={'lifetimeTokens': 12345})
        raw['dailyUsageBuckets'] = None
        result = app.make_codex_analytics_snapshot(raw, ACCOUNT_KEY, NEW)
        report = app.codex_analytics_report(result)
        self.assertFalse(report['dailyHistoryAvailable'])
        self.assertEqual(report['summary']['lifetimeTokens'], 12345)
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            app.render_codex_analytics(report)
        self.assertIn('unavailable', output.getvalue().lower())

    def test_command_rejects_relabeling_import_and_invalid_timeouts(self):
        with tempfile.TemporaryDirectory() as directory:
            exported = Path(directory) / 'portable.json'
            exported.write_text(json.dumps(snapshot()))
            for args in (['import', str(exported), '--account-key', OTHER_ACCOUNT_KEY],
                         ['daily', '--timeout', '0'], ['daily', '--timeout', 'nan'],
                         ['daily', '--timeout', '301'], ['fetch', '--since', '2026-10-10']):
                with self.subTest(args=args), self.assertRaises(ValueError):
                    app.cmd_analytics(args)

    def test_cli_list_selects_each_account_without_combining_them(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(app, 'ANALYTICS_DIR', directory):
            app.save_codex_analytics(snapshot())
            app.save_codex_analytics(snapshot([{'startDate': '2026-10-10', 'tokens': 500}],
                                            account_key=OTHER_ACCOUNT_KEY))
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                app.cmd_analytics(['list', '--json'])
            self.assertEqual({row['accountKey'] for row in json.loads(output.getvalue())},
                             {ACCOUNT_KEY, OTHER_ACCOUNT_KEY})
            with self.assertRaises(ValueError):
                app.cmd_analytics(['daily', '--json'])
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                app.cmd_analytics(['daily', '--account-key', OTHER_ACCOUNT_KEY, '--json'])
            self.assertEqual(json.loads(output.getvalue())['historyTotalTokens'], 500)


if __name__ == '__main__':
    unittest.main()
