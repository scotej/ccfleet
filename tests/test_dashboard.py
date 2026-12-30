import base64
import datetime
import importlib.machinery
import importlib.util
import io
import json
import os
import pathlib
import re
import select
import signal
import stat
import sys
import tempfile
import time
import unittest
import zlib
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader('ccfleet_dashboard', str(ROOT / 'ccfleet'))
spec = importlib.util.spec_from_loader(loader.name, loader)
app = importlib.util.module_from_spec(spec)
loader.exec_module(app)

NOW = datetime.datetime(2026, 12, 30, 20, 20, tzinfo=datetime.timezone(datetime.timedelta(hours=11)))
KINDS = [kind for kind, _ in app.Dashboard.TABS]
IMAGE = re.compile(rb'\033_Ga=T,([^;]*);([^\033]*)\033\\((?:\033_Gm=[01];[^\033]*\033\\)*)')


def model(name, cost, tokens, **more):
    return dict({'modelName': name, 'cost': cost, 'inputTokens': tokens, 'outputTokens': 0,
                 'cacheCreationTokens': 0, 'cacheReadTokens': 0}, **more)


def record(day, *models):
    return {'period': day, 'agent': 'all', 'modelBreakdowns': list(models), 'modelsUsed': [m['modelName'] for m in models],
            'totalCost': sum(m['cost'] for m in models), 'totalTokens': sum(m['inputTokens'] for m in models),
            'inputTokens': sum(m['inputTokens'] for m in models), 'outputTokens': 0,
            'cacheCreationTokens': 0, 'cacheReadTokens': 0}


def documents(days=40):
    mix = lambda i: (model('claude-opus-5-6', 10.0 + i, 1000000 * (i + 1)),
                     model('gpt-6.3-astra', 5.0, 500000, tierBreakdowns=[
                         {'tier': 'fast', 'inputTokens': 250000}, {'tier': 'standard', 'inputTokens': 250000}]),
                     model('GLM-5.4', 1.0, 90000))
    first = datetime.date(2026, 12, 30)
    daily = [record((first - datetime.timedelta(days=i)).isoformat(), *mix(i)) for i in range(days) if i != 3]
    sessions = [dict(record('01a2%04d-aaaa-bbbb' % i, *mix(i)[:1]), agent='claude',
                     metadata={'lastActivity': '2026-12-%02dT03:00:00.000Z' % (1 + i % 28)}) for i in range(60)]
    blocks = [{'id': str(i), 'startTime': '2026-12-%02dT05:00:00.000Z' % (i + 1), 'endTime': '2026-12-%02dT10:00:00.000Z' % (i + 1),
               'isActive': i == 24, 'isGap': i == 5, 'costUSD': 3.0 + i, 'models': ['<synthetic>', 'claude-opus-5-6'],
               'totalTokens': 100, 'tokenCounts': {'inputTokens': 40, 'cacheReadInputTokens': 60},
               'burnRate': {'costPerHour': 9} if i == 24 else None,
               'projection': {'totalCost': 30} if i == 24 else None} for i in range(25)]
    return {'daily': {'daily': daily}, 'weekly': {'weekly': [record('2026-12-28', *mix(1)), record('2026-12-14', *mix(2))]},
            'monthly': {'monthly': [record('2026-12', *mix(1)), record('2026-10', *mix(2))]},
            'session': {'session': sessions}, 'blocks': {'blocks': blocks}}


class Screen:
    """Collects painter output and checks every picture as a terminal would."""

    def __init__(self, pixels=True, depth=24, theme=None):
        self.chunks = []
        self.painter = app.Painter(theme or app.Theme((11, 14, 20), (191, 189, 182)), depth, (9, 18) if pixels else None,
                                   write=lambda data: (self.chunks.append(bytes(data)), len(data))[1])
        self.board = app.Dashboard(self.painter, money=app.DisplayCurrency('AUD', 1.5), now=NOW)
        for kind, document in documents().items():
            self.board.rows[kind] = app.report_rows(document, kind, NOW)
        device = app.add_rows(self.board.rows['daily'])
        self.board.rows['devices'] = [dict(device, folder=name, mine=name == 'one', removed=False, title=name, long=name, stale=old, synced='9d ago', used='1 Dec', platform='Linux',
                                           version='1.0', facts=[('Last sync', 'x')]) for name, old in (('one', False), ('two', True))]

    def draw(self, cols, lines):
        self.chunks.clear()
        self.board.draw(cols, lines)
        return b''.join(self.chunks)

    def text(self):
        return [''.join(char for char, _ in row) for row in self.painter.frame.cells]


class DashboardTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(setattr, app, 'COLOR', app.COLOR)
        app.COLOR = True

    def test_every_view_fits_every_window_with_and_without_graphics(self):
        for pixels in (True, False):
            screen = Screen(pixels)
            for cols, lines in ((200, 60), (150, 44), (100, 34), (80, 24), (60, 18), (40, 12), (36, 10), (20, 5)):
                for kind in KINDS:
                    for extra in ('', 'c', 't', 'x', '?'):
                        with self.subTest(pixels=pixels, size=(cols, lines), kind=kind, key=extra):
                            screen.board.switch(kind)
                            if extra:
                                screen.board.press(extra)
                            sent = screen.draw(cols, lines)
                            self.assertEqual({app.text_cells(line) for line in screen.text()}, {cols})
                            for spec in screen.painter.wanted.values():
                                x, y, w, h = spec[:4]
                                self.assertTrue(x >= 0 and y >= 0 and x + w <= cols and y + h <= lines, spec[:5])
                            for head, start, rest in IMAGE.findall(sent):
                                keys = dict(part.split(b'=') for part in head.split(b','))
                                data = start + b''.join(re.findall(rb';([^\033]*)', rest))
                                self.assertEqual(len(zlib.decompress(base64.b64decode(data))), int(keys[b's']) * int(keys[b'v']) * 4)
                            self.assertEqual(b'\033_Ga=T' in sent, pixels and cols >= 36 and lines >= 10 and b'\033_Ga=T' in sent)
                            if extra == '?':
                                screen.board.help = False
                            elif extra:
                                screen.board.press(extra)

    def test_columns_span_the_full_width_without_touching(self):
        for kind in KINDS:
            for full, width in ((f, w) for f in (True, False) for w in (30, 50, 76, 96, 140, 220)):
                columns = app.fit_columns(app.sheet_columns(kind, 'AUD', full), width)
                with self.subTest(kind=kind, width=width):
                    self.assertTrue({'title', 'cost'} <= {c[0] for c in columns})
                    for left, right in zip(columns, columns[1:]):
                        self.assertGreaterEqual(right[2] - left[2] - left[3], 2)
                    if width >= 76:
                        self.assertEqual(columns[-1][2] + columns[-1][3], width)

    def test_repeat_frame_sends_nothing_and_moving_leaves_the_chart_alone(self):
        screen = Screen()
        self.assertIn(b'a=T', screen.draw(150, 44))
        self.assertEqual(screen.draw(150, 44), b'\033[?2026h\033[0m\033[?2026l')
        marks = screen.painter.sent['marks'][0]
        screen.board.press('down')
        moved = screen.draw(150, 44)
        self.assertNotIn(b'i=%d,' % marks, moved)
        self.assertIn(b'a=p', moved)
        self.assertLess(len(moved), 60000)

    def test_no_picture_stays_behind_when_the_columns_change_width(self):
        """Every picture on screen is the one that would be drawn now."""
        screen, shown = Screen(), {}
        painter, screen.board.rows = screen.painter, app.demo_views(NOW)
        painter.cell = (18, 38)
        for key in ('down', '2', 'end', 't', '4', 'down', 'f', '1', 'c', '3', 'c', 'x', '6', '7'):
            screen.board.press(key)
            screen.draw(166, 52)
            for name, (_x, _y, cols, rows, _depth, full, draw) in painter.wanted.items():
                canvas = app.Canvas(cols * painter.cell[0], rows * painter.cell[1])
                draw(canvas)
                if name in shown and shown[name][0] == (cols, rows, full):
                    self.assertTrue(shown[name][1] == canvas.rows, '%s is stale after %s' % (name, key))
                else:
                    shown[name] = ((cols, rows, full), canvas.rows)
            shown = {name: kept for name, kept in shown.items() if name in painter.wanted}

    def test_totals_filters_and_fast_share_come_from_the_same_rows(self):
        screen = Screen()
        rows = screen.board.view('daily')
        total = app.add_rows(rows)
        self.assertAlmostEqual(total['cost'], sum(r['totalCost'] for r in documents()['daily']['daily']))
        self.assertAlmostEqual(sum(part[0] for part in app.bar_parts(total, 'cost', screen.painter.theme)), total['cost'])
        astra = next(m for m in total['models'] if m['name'] == 'gpt-6.3-astra')
        self.assertEqual(astra['fast'] * 2, astra['tokens'])
        for name in ('Claude', 'GPT', 'GLM', None):
            screen.board.press('f')
            self.assertEqual(screen.board.family, name)
            screen.draw(150, 44)
        self.assertAlmostEqual(app.add_rows([app.only_family(r, 'GPT') for r in rows])['cost'], 5.0 * len(rows))
        self.assertIn('50% fast', '\n'.join(screen.text()))

    def test_scale_covers_the_data_with_plain_steps_and_little_waste(self):
        for lines in range(1, 24):
            for top in (0, .004, .7, 1, 3.3, 9.99, 10, 99, 551, 999.99, 1000.5, 4034, 66104, 3.1e9):
                step, ticks = app.Dashboard.scale_for(top, lines)
                self.assertGreaterEqual(step * ticks * (1 + 1e-9), top, (top, lines))
                self.assertGreaterEqual(lines // ticks, 1, (top, lines))
                if lines >= 6 and top:
                    self.assertGreater(top / (step * ticks) * (lines // ticks * ticks) / lines, .6, (top, lines, step, ticks))

    def test_idle_days_keep_their_place_in_the_chart(self):
        screen = Screen()
        points = screen.board.points(screen.board.view('daily'))
        self.assertEqual(len(points), 40)
        self.assertEqual([i for i, (row, _) in enumerate(points) if row is None], [36])
        days = [row['day'] for _, row in points]
        self.assertEqual(days, sorted(days))

    def test_blocks_skip_gaps_and_take_their_family_from_a_known_model(self):
        rows = app.report_rows(documents()['blocks'], 'blocks', NOW)
        self.assertEqual((len(rows), rows[0]['live'], rows[0]['family'], rows[0]['tokens']), (24, True, 'Claude', 100))
        self.assertEqual(rows[0]['facts'], [('Spending per hour', 9), ('On course for', 30)])
        screen = Screen()
        screen.board.switch('blocks')
        screen.draw(150, 44)
        self.assertRegex('\n'.join(screen.text()), r'–\d\d:\d\d')
        self.assertNotRegex('\n'.join(screen.text()), r'–\d\d:\d\d +●')

    def test_a_tiny_share_never_becomes_a_stray_line_beside_its_bar(self):
        red, pink, green, blue = (200, 0, 0), (200, 90, 90), (0, 200, 0), (0, 0, 200)

        def drawn(length, *parts):
            """The bar as the runs of colour a terminal would show, left to right."""
            canvas = app.Canvas(length + 20, 18)
            canvas.segments(10, 0, 10 + length, 18, parts, 3, 7)
            middle, runs = canvas.rows[9], []
            for x in range(canvas.width):
                pixel = tuple(middle[x * 4:x * 4 + 3]) if middle[x * 4 + 3] else None
                if runs and runs[-1][0] == pixel:
                    runs[-1][1] += 1
                else:
                    runs.append([pixel, 1])
            corners = [canvas.rows[y][x * 4 + 3] for y in (0, 17) for x in (10, 9 + length)]
            return runs[1:-1], corners

        # One pixel of another family used to float three pixels past a square end.
        self.assertEqual(drawn(256, (190, red, 'a'), (62, pink, 'a'), (1.2, green, 'b'))[0], [[red, 193], [pink, 63]])
        self.assertEqual(drawn(200, (100, red, 'a'), (2, green, 'b'), (100, blue, 'c'))[0], [[red, 97], [None, 3], [blue, 100]])
        self.assertEqual(drawn(200, (100, red, 'a'), (1, pink, 'a'), (99, red, 'a'))[0], [[red, 200]])
        self.assertEqual(drawn(200, (180, red, 'a'), (20, green, 'b'))[0], [[red, 177], [None, 3], [green, 20]])
        # The gaps alone used to fill a short bar and hide its largest part.
        self.assertEqual(drawn(6, (3, red, 'a'), (2, green, 'b'), (2, blue, 'c'))[0], [[red, 6]])
        self.assertEqual(drawn(4, (1, green, 'b'), (1, blue, 'c'))[0], [[green, 4]])
        for parts in (((1, red, 'a'),), ((190, red, 'a'), (3, pink, 'a')), ((3, pink, 'a'), (190, red, 'a'), (1, green, 'b'))):
            runs, corners = drawn(200, *parts)
            self.assertEqual(sum(size for _, size in runs), 200)
            self.assertEqual(corners, [0] * 4, 'every end is round, however thin its last part')
        for length in (2, 5, 9, 40, 333.3):
            for amounts in ((5, 1, 1, 1), (1, 1, 1, 1), (0, 0, 3, 90), (1e9, 1, 1e8, 1)):
                spans = app.bar_spans(list(zip(amounts, (red, pink, green, blue), 'aabc')), length, 3)
                self.assertEqual(spans[0][0], 0)
                self.assertAlmostEqual(spans[-1][1], length)
                for (_, stop, _), (start, _, _) in zip(spans, spans[1:]):
                    self.assertIn(round(start - stop, 6), (0, 3))
        self.assertEqual(app.bar_spans([], 100, 3), [])

    def test_lifetime_adds_up_the_days_and_splits_them_by_model(self):
        screen = Screen()
        board = screen.board
        days = board.view('daily')
        board.switch('lifetime')
        rows = board.view()
        self.assertEqual([r['title'] for r in rows], ['All models', 'Opus 5.6', 'GPT-6.3 Astra', 'GLM-5.4'])
        for key in ('cost', 'tokens', 'inputTokens'):
            self.assertAlmostEqual(rows[0][key], sum(d[key] for d in days))
            self.assertAlmostEqual(rows[0][key], sum(r[key] for r in rows[1:]))
        self.assertEqual(dict(rows[0]['facts']), {'First used': '21 Nov 2026', 'Last used': '30 Dec 2026', 'Active days': '39'})
        screen.draw(150, 44)
        text = '\n'.join(screen.text())
        self.assertIn('AUD since 21 November 2026', text)
        self.assertIn('Cumulative spend (AUD)', text)
        self.assertIn('3 models', text)
        self.assertNotIn('all time', text, 'the headline is that number')
        total = board.spend(rows[0]['cost'])
        self.assertEqual(board.story()[0], total)
        self.assertFalse([t for t in board.targets if t[4][0] == 'row' and t[1] < 20], 'days in the chart are not rows of the list')

        curve = [sum(board.amount(row) for _, row in board.points(rows)[:n + 1]) for n in range(40)]
        self.assertAlmostEqual(curve[-1], rows[0]['cost'] * 1.5)
        board.press('down')
        board.press('down')
        screen.draw(150, 44)
        self.assertIn('Cumulative spend (AUD) on GPT-6.3 Astra', '\n'.join(screen.text()))
        self.assertAlmostEqual(sum(board.amount(row) for _, row in board.points(rows)), 5.0 * 39 * 1.5)
        self.assertEqual(board.story()[1], 'AUD on GPT-6.3 Astra, %d%% of your lifetime total' % round(100 * 5 * 39 / rows[0]['cost']))
        board.press('f')
        self.assertEqual([r['title'] for r in board.view()], ['All models', 'Opus 5.6'])
        screen.draw(150, 44)                                # the selection was past the end of this list

    def test_lifetime_runs_up_to_today_and_needs_no_report_of_its_own(self):
        screen = Screen()
        board = screen.board
        board.rows = {'daily': app.report_rows({'daily': [record('2025-12-28', model('claude-opus-5-6', 4.0, 100))]}, 'daily', NOW)}
        board.switch('lifetime')
        points = board.points(board.view())
        self.assertEqual((points[0][1]['day'], points[-1][1]['day']), (datetime.date(2025, 12, 28), NOW.date()))
        self.assertEqual(board.axis_label(points[0][1], 0), '28 Dec 2025')
        self.assertEqual(board.axis_label(points[-1][1], 0), '30 Dec')
        for size in ((150, 44), (80, 24), (40, 12)):
            screen.draw(*size)
        board.rows, board.errors = {}, {'daily': 'ccusage is missing'}
        screen.draw(150, 44)
        self.assertIn('ccusage is missing', '\n'.join(screen.text()))
        self.assertEqual({app.report_for(kind) for kind in KINDS}, set(KINDS) - {'lifetime'})

    def test_every_view_has_a_tab_and_a_number(self):
        for cols in (37, 44, 60, 63, 72, 80, 96, 150):
            screen = Screen(pixels=False)
            screen.draw(cols, 30)
            self.assertEqual([t[4][1] for t in screen.board.targets if t[4][0] == 'tab'], KINDS, cols)
        for number, kind in enumerate(KINDS, 1):
            screen.board.press(str(number))
            self.assertEqual(screen.board.kind, kind)
        screen.board.problems = ['Syncing needs attention: ccfleet status']
        for cols in range(60, 160):                         # the note must not lose its place to the longer tab bar
            screen.draw(cols, 30)
            self.assertIn('▲ Sync', screen.text()[1], cols)
            self.assertEqual([t[4][1] for t in screen.board.targets if t[4][0] == 'tab'], KINDS, cols)

    def test_a_status_is_always_somewhere_on_the_screen_and_whole(self):
        screen = Screen(pixels=False)
        screen.board.stale = 1
        for status in ('Removing…', 'Not in the demo', 'Syncing this device…', 'Sync failed: no remote'):
            for cols in range(36, 201):
                screen.board.status = status
                screen.draw(cols, 30)
                self.assertIn(status, screen.text()[1] + screen.text()[-1], cols)

    def test_lifetime_shows_the_newest_model_and_never_a_false_share(self):
        """A year of one model, and two others that were only used today."""
        today = NOW.date()
        rows = [record((today - datetime.timedelta(days=i)).isoformat(), model('claude-opus-5-5', 20.0, 1000),
                       *[model('claude-opus-5-6', 150.0, 500), model('mystery-9', 0, 4000, missingPricing=True)] * (not i)) for i in range(365)]
        for pixels in (False, True):
            screen = Screen(pixels)
            board = screen.board
            board.rows = {'daily': app.report_rows({'daily': rows}, 'daily', NOW)}
            board.switch('lifetime')
            board.press('down')
            board.press('down')
            screen.draw(100, 30)
            self.assertEqual(board.story()[1], 'AUD on Opus 5.6, 2% of your lifetime total')
            if not pixels:
                self.assertRegex('\n'.join(screen.text()[6:14]), '[▁▂▃▄▅▆▇█]', 'the last column is today')
            board.press('down')
            screen.draw(100, 30)
            self.assertEqual(board.story()[1], 'AUD on Mystery 9, which has no known price')
            self.assertRegex('\n'.join(screen.text()), r'Mystery 9 .*no price')
            board.press('t')
            self.assertIn('of your lifetime total', board.story()[1], 'its tokens are known')
            board.press('t')
            board.press('f')
            board.press('home')
            board.press('down')
            screen.draw(100, 30)
            self.assertEqual(board.story()[1], 'AUD on Opus 5.5, 98% of your Claude total')

    def test_character_chart_shows_the_smaller_part_of_a_stack(self):
        screen = Screen(pixels=False)
        frame = screen.painter.begin(4, 6)
        screen.board.stack(1, 5, 12, [(6, (1, 1, 1), 'a'), (4, (2, 2, 2), 'b')])
        seen = {colour for row in frame.cells for _, style in row for colour in style[:2] if colour}
        self.assertEqual(seen, {(1, 1, 1), (2, 2, 2)})

    def test_families_keep_their_brand_and_siblings_stay_close(self):
        dark, light = app.Theme((11, 14, 20), (191, 189, 182)), app.Theme((250, 250, 250), (92, 97, 102))
        for name, family in (('claude-opus-5-6', 'Claude'), ('gpt-6.3-astra', 'GPT'), ('codex-auto-review', 'GPT'), ('gemini-3-pro', 'Gemini'),
                             ('grok-5', 'Grok'), ('GLM-5.4', 'GLM'), ('deepseek/deepseek-v4', 'DeepSeek'), ('moonshotai/kimi-k3', 'Kimi'),
                             ('qwen3-coder', 'Qwen'), ('MiniMax-M3', 'MiniMax'), ('mistral-large', 'Mistral'), ('vendor/free-model', 'Other')):
            self.assertEqual(app.model_family(name), family, name)
        self.assertEqual(dark.family['Claude'], (217, 119, 87))
        for theme in (dark, light):
            for colour in theme.family.values():
                self.assertGreaterEqual(app.contrast(colour, theme.panel), 2.9)
            base = theme.model('claude-opus-5-6')
            shades = {theme.model(n) for n in ('claude-opus-5-6', 'claude-opus-5-5', 'claude-sonnet-5-6', 'claude-haiku-5-5', 'claude-fable-5-2', 'claude-mythos-5-2')}
            self.assertEqual(len(shades), 6)
            self.assertLess(max(abs(a - b) for shade in shades for a, b in zip(shade, base)), 75)

    def test_token_kinds_can_be_told_apart_on_every_background(self):
        for background, text in (((11, 14, 20), (191, 189, 182)), ((0, 0, 0), (255, 255, 255)), ((0, 43, 54), (131, 148, 150)),
                                 ((250, 250, 250), (92, 97, 102)), ((255, 255, 255), (0, 0, 0)), (None, None)):
            theme = app.Theme(background, text)
            steps = [app.contrast(a, b) for a, b in zip(theme.tokens, theme.tokens[1:])]
            self.assertGreater(min(steps), 1.4, (background, steps))
            self.assertGreater(steps[-1], 2, 'cache write and cache read')
            self.assertGreater(app.contrast(theme.tokens[-1], theme.panel), 1.3)

    def test_headline_follows_the_selection(self):
        screen = Screen()
        self.assertTrue(screen.board.story()[1].startswith('AUD so far today, '), screen.board.story())
        screen.board.press('down')
        screen.draw(150, 44)
        self.assertTrue(screen.board.story()[1].startswith('AUD yesterday'), screen.board.story())
        for kind, words in (('monthly', 'so far in December'), ('session', 'in one session'), ('blocks', 'so far in this 5-hour block'), ('devices', 'from one, synced')):
            screen.board.switch(kind)
            screen.draw(150, 44)
            self.assertIn(words, screen.board.story()[1])

    def test_names_and_counts_read_naturally(self):
        for name, title in (('claude-opus-5-6', 'Opus 5.6'), ('claude-haiku-4-5-20251001', 'Haiku 4.5'), ('gpt-6.3-astra', 'GPT-6.3 Astra'),
                            ('GLM-5.4', 'GLM-5.4'), ('claude-mythos-5-2 / claude-fable-5-2', 'Mythos 5.2 / Fable 5.2'), ('bad\033[31m', 'Bad[31m')):
            self.assertEqual(app.model_title(name), title)
        for value, text in ((0, '0'), (4567, '4,567'), (123456, '123K'), (999999, '1.00M'), (12345678, '12.3M'), (12345678901, '12.3B')):
            self.assertEqual(app.short_count(value), text)

    def test_keys_mouse_and_wide_text(self):
        self.assertEqual(app.decode_keys(b'\033[A\033OBj\r\t\033[Z\033[5~\x03'), ['up', 'down', 'j', 'enter', 'tab', 'backtab', 'pageup', '\x03'])
        self.assertEqual(app.decode_keys(b'\033[<0;5;3M\033[<65;1;1M'), [('mouse', 0, 4, 2, True), ('mouse', 65, 0, 0, True)])
        notch = b'\033[<65;9;9M' * 3                         # what Ghostty sends for one
        self.assertEqual(app.decode_keys(notch + b'\033[<64;9;9M' + b'j' + notch),
                         [('mouse', 65, 8, 8, True), ('mouse', 64, 8, 8, True), 'j', ('mouse', 65, 8, 8, True)])
        self.assertEqual(len(app.decode_keys(b'\033[<0;5;3M\033[<0;5;3m' * 2)), 4, 'clicks all count')
        screen = Screen()
        for event in app.decode_keys(notch):
            screen.board.press(event)
        self.assertEqual(screen.board.selected['daily'], 1)
        screen.draw(150, 44)
        x, y, _w, _h, target = next(t for t in screen.board.targets if t[4] == ('tab', 'monthly'))
        screen.board.press(('mouse', 0, x + 1, y, True))
        self.assertEqual(screen.board.kind, 'monthly')
        self.assertEqual(app.clip_text('日本語テキスト', 6), '日本…')
        frame = app.Frame(8, 1)
        frame.text(0, 0, '日本x')
        self.assertEqual([c for c, _ in frame.cells[0]][:5], ['日', '', '本', '', 'x'])

    def test_currency_follows_the_region_and_only_changes_with_a_rate(self):
        for locale, code in (('en_AU.UTF-8', 'AUD'), ('de_DE', 'EUR'), ('zh-Hans_CN', 'CNY'), ('en_US.UTF-8', 'USD'), ('C.UTF-8', 'USD'), ('', 'USD')):
            with patch.object(app.sys, 'platform', 'linux'), patch.dict(os.environ, {'LC_ALL': '', 'LC_MONETARY': '', 'LANG': locale}):
                self.assertEqual(app.local_currency(), code, locale)
        with tempfile.TemporaryDirectory() as folder, patch.object(app, 'CONFIG_PATH', folder + '/config.json'), \
                patch.object(app, 'FX_PATH', folder + '/rates.json'):
            app.write_json(app.CONFIG_PATH, {'deviceId': 'x'})
            cfg = {'currency': 'USD'}
            with patch.object(app, 'urlopen', side_effect=OSError('offline')):
                self.assertIn('No exchange rate for AUD', app.use_currency(cfg, 'AUD'))
            self.assertEqual(cfg['currency'], 'USD')
            answer = io.BytesIO(json.dumps({'base': 'USD', 'quote': 'AUD', 'rate': 1.5, 'date': '2026-12-30'}).encode())
            with patch.object(app, 'urlopen', return_value=answer):
                self.assertEqual(app.use_currency(cfg, 'AUD'), '')
            self.assertEqual(app.read_json(app.CONFIG_PATH), {'deviceId': 'x', 'currency': 'AUD', 'exchangeRate': None})
        self.assertEqual(Screen().board.press('$'), 'currency')

    def test_help_and_quit_are_always_on_screen(self):
        for pixels in (True, False):
            for cols, lines in ((200, 50), (100, 30), (80, 24), (60, 18), (44, 14)):
                screen = Screen(pixels)
                screen.draw(cols, lines)
                foot = screen.text()[-1]
                self.assertIn('all keys', foot, (cols, lines))
                self.assertIn('quit', foot, (cols, lines))
                screen.board.press('?')
                screen.draw(cols, lines)
                self.assertIn('close or quit', ' '.join(screen.text()), (cols, lines))
        plain = Screen(pixels=False, depth=0)
        plain.draw(100, 30)
        self.assertNotIn('●', plain.text()[-1], 'colour dots mean nothing without colour')
        plain.board.press('?')
        plain.draw(100, 30)
        self.assertIn('┌', ''.join(plain.text()))

    def test_no_usage_says_where_it_looked_and_the_demo_says_it_is_one(self):
        screen = Screen()
        screen.board.rows = {kind: [] for kind in KINDS}
        screen.board.empty = ['Claude Code  nothing in ~/.claude/projects']
        screen.board.label = 'demo, made-up usage'
        for kind in KINDS:
            screen.board.switch(kind)
            screen.draw(120, 40)
            text = '\n'.join(screen.text())
            self.assertIn('nothing in ~/.claude/projects', text)
            self.assertIn('made-up', text)

    @unittest.skipUnless(os.name == 'posix', 'SIGWINCH is POSIX-only')
    def test_a_resize_wakes_the_key_read_before_python_handles_the_signal(self):
        before = signal.getsignal(signal.SIGWINCH)
        with app.resize_events():
            # Stands for a handler that has not had its turn yet: select() has just begun.
            signal.signal(signal.SIGWINCH, lambda *_: None)
            os.kill(os.getpid(), signal.SIGWINCH)
            self.assertEqual(select.select([app._RESIZE_FD], [], [], 5)[0], [app._RESIZE_FD])
        self.assertEqual(signal.getsignal(signal.SIGWINCH), before)
        previous = signal.set_wakeup_fd(-1)
        self.assertEqual(previous, -1, 'nothing is left behind')

    def test_removing_a_device_takes_two_presses_and_keeps_the_total(self):
        screen = Screen()
        board = screen.board
        self.assertIsNone(board.press('d'), 'does nothing in other views')
        board.switch('devices')
        screen.draw(140, 40)
        self.assertIsNone(board.press('d'))
        self.assertIn('machine you are on', board.status)
        self.assertIn('d remove', screen.text()[-1])
        board.press('down')
        screen.draw(140, 40)
        self.assertIsNone(board.press('d'))
        self.assertIsNone(board.press('d'), 'two presses at once: the question was not on the screen yet')
        screen.draw(140, 40)
        self.assertIn('d again removes two; its usage still counts', screen.text()[-1])
        board.press('up')
        board.press('down')
        self.assertIsNone(board.press('d'), 'any other key calls it off')
        screen.draw(140, 40)
        self.assertEqual((board.press('d'), board.chosen), ('device', ('two', True)))
        before = [line for line in screen.text() if 'Total, 2 devices' in line][0].split()[-2:]
        board.rows['devices'][1]['removed'] = True
        screen.draw(140, 40)
        total = [line for line in screen.text() if 'Total, 1 device, 1 removed' in line][0]
        self.assertEqual(total.split()[-2:], before)
        self.assertEqual([r['title'] for r in board.view('devices')], ['one'])
        board.press('x')
        self.assertEqual([r['title'] for r in board.view('devices')], ['one', 'two'])
        board.selected['devices'] = 1
        self.assertEqual((board.press('d'), board.chosen), ('device', ('two', False)))

    def test_no_device_is_removed_without_a_question_on_the_screen(self):
        for cols, lines in [(cols, lines) for cols in list(range(36, 140, 4)) + [80, 200] for lines in (10, 24, 40)]:
            with self.subTest(size=(cols, lines)):
                screen = Screen()
                board = screen.board
                board.switch('devices')
                board.press('down')
                board.press('d')
                for news in ('Syncing this device…', '', 'Removed another'):    # what the loader says meanwhile
                    board.status = news
                    screen.draw(cols, lines)
                    self.assertIn('d again removes two', screen.text()[-1])
                self.assertEqual(board.press('d'), 'device')
                board.status = 'Removed two'
                screen.draw(cols, lines)
                self.assertIn('Removed two', screen.text()[-1] + screen.text()[0] + screen.text()[1])
                board.press('up')
                screen.draw(cols, lines)
                self.assertIn('q quit', screen.text()[-1], 'the keys are back')
                board.status = 'Loading…'
                screen.draw(cols, lines)
                self.assertIn('q quit', screen.text()[-1], 'loading does not hide them')
        board.press('down')
        board.press('d')
        screen.draw(80, 24)
        screen.draw(30, 8)
        self.assertIsNone(board.press('d'), 'too small to show anything')

    def test_a_removed_device_says_so_without_colour(self):
        screen = Screen(pixels=False, depth=0)
        screen.board.switch('devices')
        screen.board.rows['devices'][1]['removed'] = True
        screen.board.press('x')
        for cols in (36, 44, 60, 80, 140):
            screen.draw(cols, 30)
            self.assertTrue([line for line in screen.text() if '× two' in line and ('removed' in line or cols < 44)], cols)
        screen.board.press('down')
        screen.board.press('enter')
        screen.draw(80, 24)
        self.assertTrue([line for line in screen.text() if 'Status' in line and 'removed' in line])

    def test_every_key_works_in_the_demo(self):
        screen = Screen()
        board = screen.board
        board.rows.update(app.demo_views(NOW))
        for kind in KINDS:
            board.switch(kind)
            for key in ('d', 'down', 'd', 'd', 'x', 'd', 'enter', 'end', 'd', 'd', 'f', 't', 'c', 'o', 'esc'):
                board.press(key)
                screen.draw(100, 30)
        self.assertEqual([r['stale'] for r in board.rows['devices']], [False, False, False, True])

    def test_terminal_answers_choose_theme_and_graphics(self):
        answers = (b'\033]10;rgb:5c5c/6161/6666\033\\\033]11;rgb:fafa/fafa/fafa\007\033[6;36;17t\033_Gi=7099;OK\033\\\033[?62c')
        with patch.object(app, 'ask_terminal', return_value=answers):
            theme, cell = app.probe_terminal(0)
        self.assertEqual((theme.dark, theme.paint, cell), (False, False, (17, 36)))
        with patch.object(app, 'ask_terminal', return_value=b'\033[?62c'):
            theme, cell = app.probe_terminal(0)
        self.assertEqual((theme.paint, cell), (True, None))

    def test_printed_reports_only_change_on_a_colour_terminal(self):
        document = documents()['daily']
        with patch.object(app, 'dashboard_supported', return_value=False):
            self.assertIsNone(app.printed_sheet(document, ['daily'], app.DisplayCurrency(), False, {}))
        lines = app.render_sheet(document, 'daily', app.DisplayCurrency('AUD', 1.5), app.Theme((0, 0, 0), (200, 200, 200)), 24, 120, True, now=NOW)
        plain = [re.sub(r'\033\[[0-9;]*m', '', line) for line in lines]
        self.assertTrue(all(len(line) <= 118 for line in plain))
        self.assertIn('Opus 5.6', '\n'.join(plain))
        self.assertIn(app.DisplayCurrency('AUD', 1.5).format(sum(r['totalCost'] for r in document['daily']))[4:], plain[-1])

    def test_one_device_never_collects_its_neighbour(self):
        env = {'CLAUDE_CONFIG_DIR': '/d/devices/laptop/claude,/d/devices/laptop.guest/claude', 'CODEX_HOME': '/d/devices/laptop.guest/codex'}
        with tempfile.TemporaryDirectory() as home, patch.object(app, 'HOME', home):
            narrowed = app.one_device_env(env, '/d', 'laptop')
        self.assertEqual(narrowed['CLAUDE_CONFIG_DIR'], '/d/devices/laptop/claude')
        self.assertTrue(narrowed['CODEX_HOME'].endswith('empty'))

    @unittest.skipIf(os.name == 'nt', 'needs a POSIX terminal')
    def test_the_real_program_draws_resizes_and_restores_the_terminal(self):
        import fcntl
        import pty
        import struct
        import termios
        with tempfile.TemporaryDirectory() as home:
            data = pathlib.Path(home, 'data')
            (data / '.git').mkdir(parents=True)
            (data / 'devices/one/claude/projects').mkdir(parents=True)
            (data / 'devices/one/meta.json').write_text(json.dumps({'lastSync': '2026-12-01T00:00:00Z'}))
            pathlib.Path(home, '.config/ccfleet').mkdir(parents=True)
            pathlib.Path(home, '.config/ccfleet/config.json').write_text(json.dumps(
                {'dataDir': str(data), 'deviceId': 'one', 'edition': 'full', 'autoPull': False, 'currency': 'USD'}))
            pathlib.Path(home, 'reports.json').write_text(json.dumps(documents()))
            engine = pathlib.Path(home, 'ccusage')
            engine.write_text('#!%s\nimport json, sys\nif sys.stdin.isatty(): open(%r, "w").close()\nif "--version" in sys.argv: print("ccusage 20.1.6"); sys.exit()\n'
                              'print(json.dumps(json.load(open(%r))[sys.argv[1]]))\n' % (sys.executable, home + '/had-a-keyboard', home + '/reports.json'))
            engine.chmod(engine.stat().st_mode | stat.S_IXUSR)
            pid, fd = pty.fork()
            if not pid:
                try:
                    time.sleep(.2)
                    os.execve(sys.executable, [sys.executable, str(ROOT / 'ccfleet')], dict(
                        os.environ, HOME=home, TERM='xterm-ghostty', COLORTERM='truecolor', CCFLEET_CCUSAGE=str(engine),
                        PYTHONDONTWRITEBYTECODE='1'))        # or a last report still writes to home while it is deleted
                finally:
                    os._exit(127)
            self.addCleanup(os.close, fd)
            fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack('HHHH', 40, 140, 1260, 720))
            before = termios.tcgetattr(fd)
            output, status = b'', None

            def read_until(wanted, seconds=20):
                nonlocal output
                start, until = len(output), time.monotonic() + seconds
                while time.monotonic() < until and not wanted(output[start:]):
                    if select.select([fd], [], [], .05)[0]:
                        try:
                            chunk = os.read(fd, 65536)
                        except OSError:
                            break
                        output += chunk
                        if b'\033[c' in chunk:
                            os.write(fd, b'\033]11;rgb:0b/0e/14\033\\\033]10;rgb:bf/bd/b6\033\\\033[6;18;9t\033_Gi=7099;OK\033\\\033[?62c')
                return wanted(output[start:])
            try:
                self.assertTrue(read_until(lambda new: b'Opus 5.6' in new and b'a=T' in new), output[-2000:])
                fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack('HHHH', 30, 100, 900, 540))
                os.kill(pid, signal.SIGWINCH)
                self.assertTrue(read_until(lambda new: b'\033[2J' in new and b'a=T' in new), output[-2000:])
                os.write(fd, b'q')
                self.assertTrue(read_until(lambda new: b'\033[?1049l' in new), output[-2000:])
                until = time.monotonic() + 10
                while status is None and time.monotonic() < until:
                    read_until(lambda new: False, .05)          # macOS drains before it exits
                    done, code = os.waitpid(pid, os.WNOHANG)
                    status = code if done else None
                self.assertEqual(status, 0, output[-2000:])
                self.assertIn(b'\033[?1000l', output)
                self.assertFalse(os.path.exists(home + '/had-a-keyboard'), 'a report could leave the terminal in raw mode')
                after = termios.tcgetattr(fd)
                pending = getattr(termios, 'PENDIN', 0)
                self.assertEqual(before[3] & ~pending, after[3] & ~pending)
            finally:
                if status is None:
                    os.kill(pid, signal.SIGKILL)
                    os.waitpid(pid, 0)


if __name__ == '__main__':
    unittest.main()
