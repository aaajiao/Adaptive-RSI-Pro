"""Static checks for v7.8 numeric formats and MCP-readable data-window plots.

Plot-only readers (for example the TradingView MCP ``run-pine-indicator``
tool) receive plot values but no table, label or alert text. These tests pin
the data-window-only plots that expose dashboard/alert numbers, their position
after every pre-existing output call (so earlier plot ids do not shift), the
plot-count budget, and the absence of fake-decimal number formats. They do
not execute Pine; TradingView compilation still needs separate verification.
"""

from __future__ import annotations

import re
import textwrap
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "adaptive_rsi.pine").read_text()
HARNESS = (ROOT / "adaptive_rsi_strategy_harness.pine").read_text()
GENERATOR = (ROOT / "tools" / "generate_strategy_harness.py").read_text()

OUTPUT_CALL_RE = re.compile(
    r"(?m)^(?:[A-Za-z_]\w*\s*=\s*)?"
    r"(plot|plotshape|plotchar|plotarrow|plotbar|plotcandle|bgcolor|barcolor|fill|hline|alertcondition)\("
)
# Calls that consume Pine's 64-output budget. hline() is counted as well so
# the check is a conservative upper bound; every color here is input/const.
BUDGET_CALLS = {"plot", "plotshape", "plotchar", "plotarrow", "bgcolor", "barcolor", "fill", "hline", "alertcondition"}
PINE_PLOT_LIMIT = 64

DATA_WINDOW_PLOTS = [
    ("rsi_zscore", "RSI Z-Score / RSI Z值"),
    ("f_grade_score_value(buy_quality_grade)", "Buy Setup Score A=4…D=1 / 买侧形态评分"),
    ("f_grade_score_value(sell_quality_grade)", "Sell Setup Score A=4…D=1 / 卖侧形态评分"),
    ("f_zscore_to_percentile(rsi_zscore)", "Z≈Percentile / Z值近似百分位"),
]

NUMBER_FORMAT_RE = re.compile(r"\{\d+,number,([^}]+)\}")
TOSTRING_FORMAT_RE = re.compile(r'str\.tostring\([^()]*?,\s*"([^"]+)"\)')


def data_window_plot_line(expression: str, title: str) -> str:
    return (
        f'plot({expression}, title="{title}", '
        "display=display.data_window, editable=false)"
    )


def output_calls(text: str) -> list[tuple[int, str]]:
    return [(match.start(), match.group(1)) for match in OUTPUT_CALL_RE.finditer(text)]


def number_formats(text: str) -> list[str]:
    return NUMBER_FORMAT_RE.findall(text) + TOSTRING_FORMAT_RE.findall(text)


def function_body(name: str) -> str:
    match = re.search(rf"(?m)^{re.escape(name)}\([^\n]+\) =>\n((?:    [^\n]*\n|\n)+)", SOURCE)
    if match is None:
        raise AssertionError(f"Missing production function: {name}")
    return textwrap.dedent(match.group(1)).strip()


def pine_ternary_to_python(expression: str) -> str:
    """Translate a flat ``a ? b : c ? d : e`` chain into Python conditionals."""
    parts = re.split(r" \? | : ", expression)
    if len(parts) % 2 == 0:
        raise AssertionError(f"Unexpected ternary shape: {expression}")
    result = parts[-1]
    for index in range(len(parts) - 3, -1, -2):
        result = f"({parts[index + 1]} if {parts[index]} else {result})"
    return result


class NumberFormatTest(unittest.TestCase):
    """Pine treats only 0/# as digit placeholders; '#.1' prints a fake '.1'."""

    def assert_true_decimal_formats(self, text: str, label: str) -> None:
        formats = number_formats(text)
        self.assertTrue(formats, f"{label}: expected numeric formats")
        for fmt in formats:
            for subpattern in fmt.split(";"):
                core = subpattern.lstrip("+-")
                self.assertRegex(
                    core,
                    r"^[#0,]*(\.[0#]+)?$",
                    f"{label}: format {fmt!r} contains literal digits after the decimal point",
                )
        self.assertIsNone(re.search(r"#\.[1-9]", text), f"{label}: fake-decimal pattern remains")

    def test_production_formats_use_real_decimal_placeholders(self):
        self.assert_true_decimal_formats(SOURCE, "adaptive_rsi.pine")

    def test_harness_and_generator_formats_use_real_decimal_placeholders(self):
        self.assert_true_decimal_formats(HARNESS, "harness")
        self.assertIsNone(re.search(r"#\.[1-9]", GENERATOR), "generator: fake-decimal pattern remains")

    def test_alert_text_keeps_one_and_two_decimal_intent(self):
        self.assertIn(
            'str.format("| RSI:{0,number,0.0} Z:{1,number,0.00}σ (≈P{2,number,#}) [Score {3}]{4}"',
            SOURCE,
        )
        self.assertIn('str.format(" | SL:-{0,number,0.0}% TP:+{1,number,0.0}%"', SOURCE)
        self.assertIn('str.format(" | SL:+{0,number,0.0}% TP:-{1,number,0.0}%"', SOURCE)
        self.assertIn('str.tostring(rsi, "0.0")', SOURCE)


class DataWindowPlotTest(unittest.TestCase):
    def test_new_plots_exist_in_order_as_data_window_only(self):
        positions = []
        for expression, title in DATA_WINDOW_PLOTS:
            line = data_window_plot_line(expression, title)
            self.assertEqual(SOURCE.count(line), 1, line)
            positions.append(SOURCE.index(line))
        self.assertEqual(positions, sorted(positions))

    def test_new_plots_follow_every_existing_output_call(self):
        first_new = min(SOURCE.index(data_window_plot_line(e, t)) for e, t in DATA_WINDOW_PLOTS)
        calls = output_calls(SOURCE)
        earlier = [kind for start, kind in calls if start < first_new]
        later = [kind for start, kind in calls if start >= first_new]
        self.assertEqual(later, ["plot"] * len(DATA_WINDOW_PLOTS))
        # Pre-existing outputs keep their v7.7 order, so their plot ids do not move.
        self.assertEqual(
            earlier,
            ["plot"] * 12 + ["fill"] * 6 + ["hline"] * 3 + ["plotshape"] * 18 + ["bgcolor"] * 2,
        )

    def test_only_new_plots_are_data_window_only_and_nothing_new_is_drawn(self):
        self.assertEqual(SOURCE.count("display=display.data_window"), len(DATA_WINDOW_PLOTS))
        self.assertEqual(SOURCE.count("editable=false"), len(DATA_WINDOW_PLOTS))

    def test_output_budget_stays_within_pine_limit(self):
        kinds = [kind for _, kind in output_calls(SOURCE)]
        self.assertTrue(set(kinds) <= BUDGET_CALLS, set(kinds) - BUDGET_CALLS)
        self.assertEqual(len(kinds), 45)  # 16 plot + 18 plotshape + 2 bgcolor + 6 fill + 3 hline
        self.assertLessEqual(len(kinds), PINE_PLOT_LIMIT)

    def test_harness_carries_the_same_plots_before_strategy_execution(self):
        for expression, title in DATA_WINDOW_PLOTS:
            self.assertEqual(HARNESS.count(data_window_plot_line(expression, title)), 1)
        self.assertLessEqual(len(output_calls(HARNESS)), PINE_PLOT_LIMIT)

    def test_percentile_plot_uses_the_alert_percentile_expression(self):
        self.assertEqual(SOURCE.count("zscore_pct = f_zscore_to_percentile(rsi_zscore)"), 2)
        self.assertIn('"| RSI:{0,number,0.0} Z:{1,number,0.00}σ (≈P{2,number,#})', SOURCE)

    def test_grade_value_encoding(self):
        # Distinct from the pre-existing index→letter helper f_grade_value().
        self.assertEqual(len(re.findall(r"(?m)^f_grade_score_value\(", SOURCE)), 1)
        self.assertEqual(len(re.findall(r"(?m)^f_grade_value\(", SOURCE)), 1)
        body = function_body("f_grade_score_value")
        expression = pine_ternary_to_python(body)
        expected = {"A": 4, "B": 3, "C": 2, "D": 1, "": None, "E": None}
        for grade, value in expected.items():
            result = eval(expression, {"__builtins__": {}}, {"_grade": grade, "na": None})
            self.assertEqual(result, value, grade)

    def test_grade_values_cover_every_production_grade(self):
        grades = re.findall(r'"([A-D])"', function_body("f_quality_grade"))
        self.assertEqual(sorted(set(grades)), ["A", "B", "C", "D"])


if __name__ == "__main__":
    unittest.main()
