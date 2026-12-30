import contextlib
import io
import unittest

from test_ccfleet import app


class PricingWarningTests(unittest.TestCase):
    def test_hidden_breakdowns_still_warn_about_unpriced_usage(self):
        doc = {'daily': [{'date': '2026-11-15', 'totalTokens': 10, 'totalCost': 0,
                         'modelBreakdowns': [{'modelName': 'claude-fable-99',
                                              'missingPricing': True}]}],
               'totals': {'totalTokens': 10, 'totalCost': 0,
                          'unpricedModels': ['claude-fable-99']}}
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            app.render_report(doc, app.DisplayCurrency(), breakdown=False)
        self.assertIn('Incomplete cost: no price for claude-fable-99', output.getvalue())
        self.assertIn('their cost is excluded', output.getvalue())
        self.assertEqual(output.getvalue().count('Incomplete cost:'), 1)

    def test_complete_report_has_no_warning(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            app.warn_unpriced_models({'daily': [{'totalCost': 2}]})
        self.assertEqual(output.getvalue(), '')
