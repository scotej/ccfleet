"""Offline checks for the graph's visible continuity and retained report details."""

import contextlib
from datetime import datetime, timezone
import io
import os
from pathlib import Path
import runpy
import unittest
from unittest import mock


CCFLEET = runpy.run_path(str(Path(__file__).resolve().parents[1] / "ccfleet"))

# Read the visible connections of each glyph, independently of rasterization.
# Canvas rows are indexed from the bottom, so positive y points upward.
UP, RIGHT, DOWN, LEFT = (0, 1), (1, 0), (0, -1), (-1, 0)
CONNECTIONS = {
    "─": {LEFT, RIGHT}, "│": {UP, DOWN},
    "┌": {RIGHT, DOWN}, "┐": {LEFT, DOWN},
    "└": {UP, RIGHT}, "┘": {UP, LEFT},
    "├": {UP, RIGHT, DOWN}, "┤": {UP, LEFT, DOWN},
    "┬": {LEFT, RIGHT, DOWN}, "┴": {LEFT, RIGHT, UP},
    "┼": {UP, RIGHT, DOWN, LEFT},
    "-": {LEFT, RIGHT}, "|": {UP, DOWN},
    "+": {UP, RIGHT, DOWN, LEFT},
}


class GraphLineTests(unittest.TestCase):
    def draw(self, coords, width, height, ascii_only=False):
        canvas = CCFLEET["graph_line"](coords, width, height, ascii_only=ascii_only)
        self.assertEqual(len(canvas), height)
        self.assertTrue(all(len(row) == width for row in canvas))
        self.assertTrue(all(glyph in CONNECTIONS or glyph == " "
                            for row in canvas for glyph in row))
        return canvas

    def assert_connected(self, canvas, points):
        occupied = {(x, y) for y, row in enumerate(canvas)
                    for x, glyph in enumerate(row) if glyph != " "}
        self.assertTrue(occupied)
        self.assertTrue(set(points) <= occupied, "A recorded point disappeared")
        reached = set()
        pending = [next(iter(occupied))]
        while pending:
            x, y = pending.pop()
            if (x, y) in reached:
                continue
            reached.add((x, y))
            for dx, dy in CONNECTIONS[canvas[y][x]]:
                neighbor = (x + dx, y + dy)
                if neighbor in occupied and (-dx, -dy) in CONNECTIONS[canvas[y + dy][x + dx]]:
                    pending.append(neighbor)
        self.assertEqual(reached, occupied, "Visible strokes do not join")

    def test_every_slope_connects_without_diagonal_gaps(self):
        for x0 in range(7):
            for x1 in range(x0, 7):
                for y0 in range(5):
                    for y1 in range(5):
                        points = [(x0, y0), (x1, y1)]
                        with self.subTest(points=points):
                            self.assert_connected(self.draw(points, 7, 5), points)

    def test_flat_line_is_solid_across_the_entire_time_range(self):
        canvas = self.draw([(0, 2), (8, 2)], 9, 5)
        self.assertEqual(canvas[2], "─" * 9)
        self.assertTrue(all(row == " " * 9 for i, row in enumerate(canvas) if i != 2))

    def test_compressed_spikes_keep_their_full_vertical_extent(self):
        points = [(0, 0), (2, 0), (2, 6), (2, 0), (5, 0)]
        canvas = self.draw(points, 6, 7)
        self.assert_connected(canvas, points)
        self.assertTrue(all(canvas[y][2] != " " for y in range(7)))
        self.assertTrue({UP, LEFT, RIGHT} <= CONNECTIONS[canvas[0][2]])

    def test_many_overlapping_samples_stay_connected(self):
        points = [(x, (sample * 3 + x) % 7)
                  for x in range(10) for sample in range(200)]
        self.assert_connected(self.draw(points, 10, 7), points)

    def test_repeated_single_point_remains_visible(self):
        points = [(2, 1)] * 4
        canvas = self.draw(points, 5, 3)
        self.assert_connected(canvas, points)
        self.assertEqual(sum(glyph != " " for row in canvas for glyph in row), 1)

    def test_ascii_fallback_preserves_connected_strokes(self):
        points = [(0, 0), (3, 5), (3, 1), (8, 4), (11, 0)]
        canvas = self.draw(points, 12, 6, ascii_only=True)
        self.assertTrue(set("".join(canvas)) <= set(" -|+"))
        self.assert_connected(canvas, points)


class AsciiOutput(io.StringIO):
    @property
    def encoding(self):
        return "ascii"


class RenderGraphTests(unittest.TestCase):
    NOW = datetime(2026, 9, 30, 12, tzinfo=timezone.utc)
    ROWS = [
        {"date": "2026-09-28", "totalCost": "0.10", "totalTokens": 1000},
        {"date": "2026-09-29", "totalCost": "0.20", "totalTokens": 2500},
        {"date": "2026-09-30", "totalCost": "0.70", "totalTokens": 500},
    ]

    def render(self, *, period="daily", rows=None, size=(80, 24), ascii_only=False, **kwargs):
        output = AsciiOutput() if ascii_only else io.StringIO()
        renderer = CCFLEET["render_graph"]
        with mock.patch.object(CCFLEET["shutil"], "get_terminal_size", return_value=os.terminal_size(size)), \
                mock.patch.dict(renderer.__globals__, {"CYAN": "", "RESET": ""}), \
                contextlib.redirect_stdout(output):
            renderer(self.ROWS if rows is None else rows, period,
                     CCFLEET["DisplayCurrency"]("AUD", 1.5), now=self.NOW, **kwargs)
        return output.getvalue()

    def test_every_graph_view_draws_lines_and_keeps_exact_totals(self):
        for period in ("daily", "weekly", "monthly", "lifetime"):
            for tokens in (False, True):
                with self.subTest(period=period, tokens=tokens):
                    output = self.render(period=period, tokens=tokens)
                    self.assertNotIn("●", output)
                    self.assertIn("Total cost: AUD 1.50", output)
                    self.assertIn("Total tokens: 4,000", output)
                    plot = [line.split("┤", 1)[1] if "┤" in line else line.split("│", 1)[1]
                            for line in output.splitlines() if "┤" in line or "│" in line]
                    self.assertEqual(len(plot), 11)
                    self.assertTrue(any("─" in row for row in plot))
                    GraphLineTests().assert_connected(list(reversed(plot)), [])

    def test_zero_usage_has_a_solid_visible_baseline(self):
        rows = [{"date": "2026-09-30", "totalCost": 0, "totalTokens": 0}]
        output = self.render(rows=rows)
        baseline = next(line.split("┤", 1)[1] for line in output.splitlines()
                        if line.lstrip().startswith("0 ┤"))
        self.assertTrue(baseline)
        self.assertEqual(set(baseline), {"─"})

    def test_ascii_output_uses_lines_and_retains_exact_totals(self):
        output = self.render(ascii_only=True)
        output.encode("ascii")
        self.assertNotIn("#", output)
        self.assertIn("Total cost: AUD 1.50", output)
        self.assertIn("Total tokens: 4,000", output)
        self.assertIn("---", output)

    def test_narrow_terminal_keeps_totals_when_plot_does_not_fit(self):
        output = self.render(size=(18, 24))
        unwrapped = " ".join(output.split())
        self.assertIn("Widen the terminal to show the timeline.", unwrapped)
        self.assertIn("Total cost: AUD 1.50", unwrapped)
        self.assertIn("Total tokens: 4,000", unwrapped)
        self.assertNotIn("┤", output)

    def test_tokens_without_cost_do_not_add_a_cost_summary(self):
        output = self.render(tokens=True, show_cost=False)
        self.assertNotIn("Total cost:", output)
        self.assertIn("Total tokens: 4,000", output)


if __name__ == "__main__":
    unittest.main()
