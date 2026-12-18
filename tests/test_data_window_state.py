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
    (
        "signal_event_active ? signal_event_direction * signal_event_kind : 0",
        "Signal Event ±1…±5 / 当前信号类型",
    ),
    (
        "not signal_event_active ? na : current_is_hidden ? -1 : signal_has_gate_verdict ? "
        "(signal_event_insufficient ? 1 : signal_event_filter_pass ? 2 : 0) : na",
        "Signal Gate 2=✓ 1=⏳ 0=✗ -1=🚫 / 信号门槛",
    ),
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


class ScriptDefaultsTest(unittest.TestCase):
    def test_bar_close_and_half_life_defaults(self):
        for name, script in (("indicator", SOURCE), ("strategy", HARNESS)):
            with self.subTest(script=name):
                self.assertRegex(script, r"(?m)^alert_on_close = input\.bool\(true,")
                self.assertRegex(script, r"(?m)^stats_half_life_bars = input\.int\(2500,")


class ScriptTitleTest(unittest.TestCase):
    def test_chart_titles_follow_alert_version(self):
        version = re.search(r'^SCRIPT_VERSION = "([^"]+)"', SOURCE, re.MULTILINE).group(1)
        self.assertIn(f'indicator("Adaptive RSI Pro v{version}", shorttitle="ARSI v{version}",', SOURCE)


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
        self.assertEqual(len(kinds), 47)  # 18 plot + 18 plotshape + 2 bgcolor + 6 fill + 3 hline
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

    def test_signal_event_direction_is_signed_unit_when_active(self):
        self.assertIn("bool signal_event_active = signal_event_kind > 0", SOURCE)
        body = re.search(r"(?ms)^int signal_event_direction = switch\n(.*?)\n\n", SOURCE).group(1)
        arms = [line.strip() for line in body.splitlines()]
        self.assertEqual(arms[-1], "=> 0")
        kinds = []
        for arm in arms[:-1]:
            match = re.fullmatch(r"signal_event_kind == (\d) => .+ \? 1 : -1", arm)
            self.assertIsNotNone(match, arm)
            kinds.append(int(match.group(1)))
        self.assertEqual(kinds, [1, 2, 3, 4, 5])

    def test_signal_plots_encode_the_dashboard_mark_priority(self):
        event_expr = pine_ternary_to_python(DATA_WINDOW_PLOTS[4][0])
        for active, direction, kind, expected in [
            (False, 0, 0, 0), (True, 1, 1, 1), (True, -1, 3, -3), (True, 1, 5, 5), (True, -1, 5, -5),
        ]:
            value = eval(event_expr, {"__builtins__": {}}, {
                "signal_event_active": active, "signal_event_direction": direction, "signal_event_kind": kind,
            })
            self.assertEqual(value, expected)

        gate = DATA_WINDOW_PLOTS[5][0].replace("not signal_event_active", "(not signal_event_active)")
        gate = gate.replace("(signal_event_insufficient ? 1 : signal_event_filter_pass ? 2 : 0)", "INNER")
        inner = pine_ternary_to_python("signal_event_insufficient ? 1 : signal_event_filter_pass ? 2 : 0")
        gate_expr = pine_ternary_to_python(gate).replace("INNER", inner)

        def mark(active, hidden, verdict, insufficient, passed):
            # Mirrors signal_mark_text priority: hidden, then ⏳, ✓, ✗; else no mark.
            if not active:
                return None
            if hidden:
                return -1
            if verdict:
                return 1 if insufficient else 2 if passed else 0
            return None

        for active in (False, True):
            for hidden in (False, True):
                for verdict in (False, True):
                    for insufficient in (False, True):
                        for passed in (False, True):
                            value = eval(gate_expr, {"__builtins__": {}}, {
                                "signal_event_active": active, "current_is_hidden": hidden,
                                "signal_has_gate_verdict": verdict, "signal_event_insufficient": insufficient,
                                "signal_event_filter_pass": passed, "na": None,
                            })
                            self.assertEqual(value, mark(active, hidden, verdict, insufficient, passed))

    def test_gate_plot_follows_signal_mark_text_conditions(self):
        mark = re.search(r"(?m)^signal_mark_text = (.+)$", SOURCE).group(1)
        self.assertTrue(mark.startswith("current_is_hidden ? signal_hidden_text : "))
        self.assertIn('(signal_event_insufficient ? "⏳" : signal_event_filter_pass ? "✓" : "✗")', mark)
        verdict = re.search(r"(?m)^signal_has_gate_verdict = (.+)$", SOURCE).group(1)
        self.assertIn(verdict + " ? (signal_event_insufficient", mark)

    def test_grade_values_cover_every_production_grade(self):
        grades = re.findall(r'"([A-D])"', function_body("f_quality_grade"))
        self.assertEqual(sorted(set(grades)), ["A", "B", "C", "D"])


if __name__ == "__main__":
    unittest.main()
