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
import unittest
from unittest.mock import patch


loader = importlib.machinery.SourceFileLoader('ccfleet_pricing_tests', str(Path(__file__).resolve().parents[1] / 'ccfleet'))
spec = importlib.util.spec_from_loader(loader.name, loader)
app = importlib.util.module_from_spec(spec)
loader.exec_module(app)

RATES = {'inputCostPerToken': 0.000008, 'outputCostPerToken': 0.00004,
         'cacheCreationInputTokenCost': 0.00001, 'cacheReadInputTokenCost': 0.0000002}


class MythosPricingTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix='ccfleet-pricing-test-')
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.claude = self.root / 'claude'
        self.project = self.claude / 'projects' / 'test'
        self.project.mkdir(parents=True)
        self.env = dict(os.environ, HOME=str(self.root), CLAUDE_CONFIG_DIR=str(self.claude),
                        CODEX_HOME=str(self.root / 'empty'), CCUSAGE_MODEL_ALIASES='')
        for name, value in [('PRICING_PATH', str(self.root / 'cache.json')),
                            ('MODEL_CACHE_DIR', str(self.root / 'model-names')),
                            ('CONFIG_PATH', str(self.root / 'config.json'))]:
            patcher = patch.object(app, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        app.write_json(app.CONFIG_PATH, {'mythosFablePricing': True})
        app.write_json(app.PRICING_PATH, {'fetchedAt': '2026-11-15',
                                        'models': {'claude-fable-5-3': RATES}})
        self.record()

    def record(self, model='claude-mythos-5-3'):
        usage = {'input_tokens': 1000000, 'output_tokens': 1000000,
                 'cache_creation_input_tokens': 1000000, 'cache_read_input_tokens': 1000000,
                 'cache_creation': {'ephemeral_5m_input_tokens': 500000,
                                    'ephemeral_1h_input_tokens': 500000}}
        record = {'type': 'assistant', 'timestamp': '2026-11-14T00:00:00Z',
                  'requestId': 'request', 'message': {'id': 'message', 'model': model, 'usage': usage}}
        self.source = self.project / 'session.jsonl'
        self.source.write_text(json.dumps(record, separators=(',', ':')) + '\n')

    def pricing(self, args=None, env=None, labels=None):
        return app.priced_report(env or self.env, args or ['claude', 'daily', '--offline'], labels)

    def test_human_report_restores_mythos_without_changing_engine_data_or_cost(self):
        if not shutil.which('ccusage'):
            self.skipTest('ccusage is not installed')
        original = self.source.read_bytes()
        labels = {}
        with patch.object(app, 'ccusage_version', return_value='20.0.48'), \
                contextlib.redirect_stderr(io.StringIO()):
            document, error = app.report_json(self.env, ['claude', 'daily', '--offline'], labels)
        self.assertEqual(error, '')
        before = json.dumps(document, sort_keys=True)
        displayed = app.display_report_models(document, labels)
        self.assertEqual(document['daily'][0]['modelsUsed'], ['claude-fable-5-3'])
        self.assertEqual(displayed['daily'][0]['modelsUsed'], ['claude-mythos-5-3'])
        self.assertEqual(displayed['totals'], document['totals'])
        self.assertEqual(displayed['totals']['totalCost'], 61.2)
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            app.render_report(displayed, app.DisplayCurrency())
        self.assertIn('claude-mythos-5-3', output.getvalue())
        self.assertNotIn('claude-fable-5-3', output.getvalue())
        self.assertEqual(json.dumps(document, sort_keys=True), before)
        self.assertEqual(self.source.read_bytes(), original)

    def test_real_fable_is_not_relabelled_as_mythos(self):
        original = self.source.read_bytes()
        self.record('claude-fable-5-1')
        (self.project / 'fable.jsonl').write_bytes(self.source.read_bytes())
        self.source.write_bytes(original)
        labels = {}
        with patch.object(app, 'ccusage_version', return_value='20.0.48'), \
                contextlib.redirect_stderr(io.StringIO()):
            with self.pricing(labels=labels):
                pass
        self.assertEqual(labels, {'claude-fable-5-3': 'claude-mythos-5-3'})
        self.record('claude-fable-5-3')
        (self.project / 'fable.jsonl').write_bytes(self.source.read_bytes())
        self.source.write_bytes(original)
        with patch.object(app, 'ccusage_version', return_value='20.0.48'), \
                contextlib.redirect_stderr(io.StringIO()):
            with self.pricing(labels=labels):
                pass
        self.assertEqual(labels['claude-fable-5-3'], 'claude-fable-5-3 / claude-mythos-5-3')
        observed = set()
        real_open = open
        def cached_open(path, *args, **kwargs):
            if str(path).endswith('.jsonl'):
                self.fail('unchanged transcript reread for display names')
            return real_open(path, *args, **kwargs)
        with patch('builtins.open', side_effect=cached_open):
            self.assertEqual(app.mythos_models(self.env, observed), {'claude-mythos-5-3'})
        self.assertEqual(observed, {'claude-mythos-5-3', 'claude-fable-5-3'})

    def test_display_names_preserve_suffixes_and_explicit_alias_choices(self):
        for suffix in ('99-9', '5-3-fast', '5-3-20261115'):
            self.record('claude-mythos-' + suffix)
            labels = {}
            with patch.object(app, 'ccusage_version', return_value='20.0.48'), \
                    contextlib.redirect_stderr(io.StringIO()):
                with self.pricing(labels=labels):
                    pass
            self.assertEqual(labels, {'claude-fable-' + suffix: 'claude-mythos-' + suffix})
        self.record()
        for alias in ('claude-mythos-5-3=custom-model',
                      'claude-mythos-5-3=claude-fable-5-3',
                      'private=claude-fable-5-3',
                      'claude-fable-5-3=custom-model'):
            labels = {}
            with patch.object(app, 'ccusage_version', return_value='20.0.48'), \
                    contextlib.redirect_stderr(io.StringIO()):
                with self.pricing(env=dict(self.env, CCUSAGE_MODEL_ALIASES=alias), labels=labels):
                    pass
            self.assertEqual(labels, {})

    def test_display_changes_only_model_fields_and_keeps_missing_prices_visible(self):
        fable, mythos = 'claude-fable-99-9', 'claude-mythos-99-9'
        doc = {'daily': [{'sessionId': fable, 'modelsUsed': [fable, 'claude-fable-5-1'],
                         'models': {fable: {'totalTokens': 123}},
                         'modelBreakdowns': [{'modelName': fable, 'missingPricing': True}]}],
               'totals': {'totalTokens': 123, 'unpricedModels': [fable]}}
        result = app.display_report_models(doc, {fable: mythos})
        self.assertEqual(result['daily'][0]['sessionId'], fable)
        self.assertEqual(result['daily'][0]['modelsUsed'], [mythos, 'claude-fable-5-1'])
        self.assertEqual(result['daily'][0]['models'], {mythos: {'totalTokens': 123}})
        self.assertEqual(result['totals']['totalTokens'], 123)
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            app.warn_unpriced_models(result)
        self.assertIn('no price for ' + mythos, output.getvalue())

    def test_app_table_receives_display_names(self):
        with patch.object(app, 'require_data_repo', return_value='/fixture'), \
                patch.object(app, 'refresh', side_effect=lambda data, args: args), \
                patch.object(app, 'fleet_env', return_value=self.env), \
                patch.object(app, 'which_ccusage', return_value='engine'), \
                patch.object(app, 'ccusage_version', return_value='20.0.48'), \
                patch.object(app, 'render_report') as render, \
                patch.object(app.subprocess, 'run', return_value=subprocess.CompletedProcess(
                    [], 0, '{"daily":[{"modelsUsed":["claude-fable-5-3"]}]}', '')), \
                contextlib.redirect_stderr(io.StringIO()):
            app.cmd_report(['claude', 'daily', '--offline'], styled=True)
        self.assertEqual(render.call_args.args[0]['daily'][0]['modelsUsed'], ['claude-mythos-5-3'])

    def test_future_suffix_native_engine_parity_and_no_transcript_changes(self):
        exe = shutil.which('ccusage')
        if not exe:
            self.skipTest('ccusage is not installed')
        version = subprocess.run([exe, '--version'], capture_output=True, text=True).stdout
        match = app.re.search(r'(\d+)\.(\d+)\.(\d+)', version)
        if not match or tuple(map(int, match.groups())) < (20, 0, 48):
            self.skipTest('ccusage 20.0.48 required')
        original = self.source.read_bytes()
        with patch.object(app, 'ccusage_version', return_value='20.0.48'), contextlib.redirect_stderr(io.StringIO()):
            with self.pricing(['claude', 'daily', '--offline', '--json']) as (env, args):
                config_path = Path(args[-1])
                result = subprocess.run([exe] + args, env=env, capture_output=True, text=True, check=True)
                aliased = json.loads(result.stdout)
                self.record('claude-fable-5-3')
                direct = json.loads(subprocess.run([exe] + args, env=self.env,
                                    capture_output=True, text=True, check=True).stdout)
                self.source.write_bytes(original)
        self.assertFalse(config_path.exists())
        self.assertEqual(aliased, direct)
        self.assertEqual(aliased['totals']['totalCost'], 61.2)
        self.assertEqual(aliased['daily'][0]['modelsUsed'], ['claude-fable-5-3'])
        self.assertEqual(self.source.read_bytes(), original)

    def test_explicit_config_preserves_nested_options_and_custom_prices(self):
        path = self.root / 'custom.json'
        document = {'defaults': {'timezone': 'Australia/Melbourne', 'pricingOverrides': {
                       'claude-fable-5-3': {'outputCostPerToken': 0.00005}}},
                    'claude': {'commands': {'daily': {'since': '20260101'}}},
                    'codex': {'defaults': {'offline': True}}}
        path.write_text(json.dumps(document))
        args = ['daily', '--offline', '--config=' + str(path)]
        with patch.object(app, 'ccusage_version', return_value='20.0.48'), contextlib.redirect_stderr(io.StringIO()):
            with self.pricing(args) as (_env, transformed):
                actual = json.loads(Path(transformed[-1]).read_text())
                self.assertEqual(actual['claude'], document['claude'])
                self.assertEqual(actual['codex'], document['codex'])
                self.assertEqual(actual['defaults']['timezone'], 'Australia/Melbourne')
                rates = actual['defaults']['pricingOverrides']['claude-fable-5-3']
                self.assertEqual(rates['inputCostPerToken'], RATES['inputCostPerToken'])
                self.assertEqual(rates['outputCostPerToken'], 0.00005)
                self.assertEqual(transformed.count('--config'), 1)
        self.assertEqual(json.loads(path.read_text()), document)

    def test_offline_and_existing_aliases(self):
        env = dict(self.env, CCUSAGE_MODEL_ALIASES='private=gpt-5.5; claude-mythos-5-3=custom-model')
        with patch.object(app, 'ccusage_version', return_value='20.0.48'), \
                patch.object(app, 'urlopen', side_effect=AssertionError('offline called network')), \
                contextlib.redirect_stderr(io.StringIO()):
            with self.pricing(env=env) as (child, _args):
                aliases = json.loads(child['CCUSAGE_MODEL_ALIASES'])
                self.assertEqual(aliases['private'], 'gpt-5.5')
                self.assertEqual(aliases['claude-mythos-5-3'], 'custom-model')

    def test_old_engine_fails_instead_of_silent_zero(self):
        with patch.object(app, 'ccusage_version', return_value='20.0.20'):
            with self.assertRaisesRegex(ValueError, '20.0.48'):
                with self.pricing():
                    self.fail('unsupported engine ran')

    def test_free_model_needs_no_discovery_or_catalogue(self):
        app.write_json(app.CONFIG_PATH, {'freeModels': ['vendor/free-model']})
        with patch.object(app, 'mythos_models', side_effect=AssertionError('free model scanned')), \
                patch.object(app, 'fable_pricing_catalogue', side_effect=AssertionError('free model fetched')), \
                patch.object(app, 'ccusage_version', return_value='20.0.48'):
            with self.pricing(['codex', 'daily', '--offline']) as (_env, args):
                prices = json.loads(Path(args[-1]).read_text())['defaults']['pricingOverrides']
                self.assertEqual(prices['vendor/free-model']['inputCostPerToken'], 0)
                self.assertTrue(all(value == 0 for value in prices['vendor/free-model'].values()))

    def test_free_model_is_priced_zero_with_native_engine(self):
        exe = shutil.which('ccusage')
        if not exe:
            self.skipTest('ccusage is not installed')
        app.write_json(app.CONFIG_PATH, {'freeModels': ['vendor/free-model']})
        self.record('vendor/free-model')
        with patch.object(app, 'ccusage_version', return_value='20.0.48'):
            with self.pricing(['claude', 'daily', '--offline', '--json']) as (env, args):
                actual = json.loads(subprocess.run([exe] + args, env=env, capture_output=True,
                                                  text=True, check=True).stdout)
        self.assertEqual(actual['totals']['totalCost'], 0)
        self.assertEqual(actual['totals']['totalTokens'], 4000000)
        self.assertNotIn('unpricedModels', actual['totals'])

    def test_opt_out_does_not_read_or_fetch_pricing(self):
        app.write_json(app.CONFIG_PATH, {'mythosFablePricing': False})
        with patch.object(app, 'mythos_models', side_effect=AssertionError('opt out scanned')):
            with self.pricing() as (env, args):
                self.assertEqual(env, self.env)
                self.assertEqual(args, ['claude', 'daily', '--offline'])

    def test_original_model_partial_override_stays_in_its_selected_layer(self):
        app.write_json(str(self.claude / 'ccusage.json'), {
            'claude': {'commands': {'monthly': {'pricingOverrides': {
                'claude-mythos-5-3': {'inputCostPerToken': 0.0001}}}}}})
        with patch.object(app, 'ccusage_version', return_value='20.0.48'), contextlib.redirect_stderr(io.StringIO()):
            with self.pricing() as (env, args):
                self.assertEqual(json.loads(env['CCUSAGE_MODEL_ALIASES'])['claude-mythos-5-3'], 'claude-fable-5-3')
                actual = json.loads(Path(args[-1]).read_text())
                self.assertEqual(actual['defaults']['pricingOverrides']['claude-fable-5-3'], RATES)
                self.assertEqual(actual['claude']['commands']['monthly']['pricingOverrides']['claude-fable-5-3'],
                                 {'inputCostPerToken': 0.0001})

    def test_refresh_caches_supported_fields_and_failure_keeps_cache(self):
        payload = {'claude-fable-9': {'input_cost_per_token': 0.00001,
                   'output_cost_per_token': 0.00005, 'max_input_tokens': 1000000,
                   'unsupported': 'ignored'}, 'bedrock/claude-fable-9': {'input_cost_per_token': 12}}
        app.write_json(app.PRICING_PATH, {})
        with patch.object(app, 'urlopen', return_value=io.StringIO(json.dumps(payload))):
            result = app.fable_pricing_catalogue()
        self.assertEqual(set(result['models']), {'claude-fable-9'})
        self.assertEqual(result['models']['claude-fable-9']['inputCostPerToken'], 0.00001)
        result['fetchedAt'] = '2020-01-01'
        app.write_json(app.PRICING_PATH, result)
        with patch.object(app, 'urlopen', side_effect=OSError('offline')), \
                contextlib.redirect_stderr(io.StringIO()) as out:
            fallback = app.fable_pricing_catalogue()
        self.assertEqual(fallback['models'], result['models'])
        self.assertEqual(fallback['fetchedAt'], result['fetchedAt'])
        with patch.object(app, 'urlopen', side_effect=AssertionError('retry was not throttled')):
            self.assertEqual(app.fable_pricing_catalogue(), fallback)
        self.assertIn('2020-01-01', out.getvalue())

    def test_discovery_uses_first_valid_object_and_explicit_does_not_fallback(self):
        app.write_json(str(self.claude / 'ccusage.json'), {'defaults': {'timezone': 'UTC'}})
        document, _args = app.native_report_config(self.env, ['daily'])
        self.assertEqual(document['defaults']['timezone'], 'UTC')
        document, _args = app.native_report_config(self.env, ['daily', '--config', str(self.root / 'missing')])
        self.assertEqual(document, {})

    def test_native_ignored_null_defaults_and_overrides(self):
        for document in ({'defaults': None}, {'defaults': {'pricingOverrides': None}}):
            app.write_json(str(self.claude / 'ccusage.json'), document)
            with patch.object(app, 'ccusage_version', return_value='20.0.48'), contextlib.redirect_stderr(io.StringIO()):
                with self.pricing() as (_env, args):
                    actual = json.loads(Path(args[-1]).read_text())
                    self.assertEqual(actual['defaults']['pricingOverrides']['claude-fable-5-3'], RATES)

    def test_unknown_future_price_remains_unpriced_offline(self):
        self.record('claude-mythos-99-9')
        with patch.object(app, 'ccusage_version', return_value='20.0.48'), \
                patch.object(app, 'urlopen', side_effect=AssertionError('offline called network')), \
                contextlib.redirect_stderr(io.StringIO()):
            with self.pricing() as (env, args):
                actual = json.loads(Path(args[-1]).read_text())
                self.assertEqual(json.loads(env['CCUSAGE_MODEL_ALIASES'])['claude-mythos-99-9'], 'claude-fable-99-9')
                self.assertNotIn('claude-fable-99-9', actual['defaults']['pricingOverrides'])

    def test_fast_model_uses_base_catalogue_and_keeps_tier_fields(self):
        self.record('claude-mythos-5-3-fast')
        tiered = dict(RATES, fastMultiplier=3, inputCostPerTokenAbove200kTokens=0.000016,
                      outputCostPerTokenAbove200kTokens=0.00008,
                      cacheCreationInputTokenCostAbove200kTokens=0.00002,
                      cacheReadInputTokenCostAbove200kTokens=0.0000004)
        app.write_json(app.PRICING_PATH, {'fetchedAt': '2026-11-15', 'models': {'claude-fable-5-3': tiered}})
        with patch.object(app, 'ccusage_version', return_value='20.0.48'), contextlib.redirect_stderr(io.StringIO()):
            with self.pricing() as (env, args):
                actual = json.loads(Path(args[-1]).read_text())
                self.assertEqual(json.loads(env['CCUSAGE_MODEL_ALIASES'])['claude-mythos-5-3-fast'], 'claude-fable-5-3-fast')
                self.assertEqual(actual['defaults']['pricingOverrides']['claude-fable-5-3'], tiered)

    def test_dated_only_model_uses_native_canonical_price_lookup(self):
        exe = shutil.which('ccusage')
        if not exe:
            self.skipTest('ccusage is not installed')
        self.record('claude-mythos-5-3-20261115')
        with patch.object(app, 'ccusage_version', return_value='20.0.48'), contextlib.redirect_stderr(io.StringIO()):
            with self.pricing(['claude', 'daily', '--offline', '--json']) as (env, args):
                result = subprocess.run([exe] + args, env=env, capture_output=True, text=True, check=True)
        actual = json.loads(result.stdout)
        self.assertEqual(actual['totals']['totalCost'], 61.2)
        self.assertNotIn('unpricedModels', actual['totals'])

    def test_codex_report_does_not_scan_or_change_pricing(self):
        with patch.object(app, 'mythos_models', side_effect=AssertionError('Codex scanned Claude')):
            with self.pricing(['codex', 'daily']) as (env, args):
                self.assertEqual(env, self.env)
                self.assertEqual(args, ['codex', 'daily'])

    def test_model_cache_does_not_reopen_or_rewrite_unchanged_files(self):
        self.assertEqual(app.mythos_models(self.env), {'claude-mythos-5-3'})
        real_open = open
        source_reads = []
        def tracked_open(path, *args, **kwargs):
            if str(path).endswith('.jsonl'):
                source_reads.append(str(path))
            return real_open(path, *args, **kwargs)
        with patch('builtins.open', side_effect=tracked_open), \
                patch.object(app, 'write_json', side_effect=AssertionError('unchanged cache rewritten')):
            self.assertEqual(app.mythos_models(self.env), {'claude-mythos-5-3'})
        self.assertEqual(source_reads, [])

    def test_model_cache_updates_changed_new_and_deleted_files(self):
        app.mythos_models(self.env)
        old = self.source.stat()
        self.record('claude-mythos-5-4')
        # Same byte count and restored mtime must still be caught by ctime.
        os.utime(self.source, ns=(old.st_atime_ns, old.st_mtime_ns))
        while self.source.stat().st_ctime_ns == old.st_ctime_ns:      # Linux clocks files in ticks of 4 ms
            os.utime(self.source, ns=(old.st_atime_ns, old.st_mtime_ns))
        other = self.project / 'other.jsonl'
        other.write_bytes(self.source.read_bytes().replace(b'5-4', b'5-5'))
        self.assertEqual(app.mythos_models(self.env), {'claude-mythos-5-4', 'claude-mythos-5-5'})
        self.source.unlink()
        self.assertEqual(app.mythos_models(self.env), {'claude-mythos-5-5'})
        cache = json.loads(next(Path(app.MODEL_CACHE_DIR).glob('*.json')).read_text())
        self.assertNotIn(str(self.source), cache['files'])

    def test_model_cache_isolates_roots_and_recovers_from_invalid_cache(self):
        app.mythos_models(self.env)
        other_root = self.root / 'other-claude'
        other_project = other_root / 'projects' / 'test'
        other_project.mkdir(parents=True)
        (other_project / 'session.jsonl').write_bytes(self.source.read_bytes().replace(b'5-3', b'5-9'))
        other_env = dict(self.env, CLAUDE_CONFIG_DIR=str(other_root))
        self.assertEqual(app.mythos_models(other_env), {'claude-mythos-5-9'})
        caches = list(Path(app.MODEL_CACHE_DIR).glob('*.json'))
        self.assertEqual(len(caches), 2)
        for path in caches:
            path.write_text('{invalid')
        self.assertEqual(app.mythos_models(self.env), {'claude-mythos-5-3'})
        self.assertEqual(app.mythos_models(other_env), {'claude-mythos-5-9'})

    def test_model_cache_write_failure_keeps_correct_result(self):
        with patch.object(app, 'write_json', side_effect=OSError('read only')):
            self.assertEqual(app.mythos_models(self.env), {'claude-mythos-5-3'})


if __name__ == '__main__':
    unittest.main()
