"""Standalone tests for the wind speed section.

Run with:  python tests/test_speed.py
No browser and no network access are required.
"""

import json
import math
import sys
import unittest
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import module.wind_speed as ws  # noqa: E402


def ols(x, y):
    """Independent copy of the Excel-style trendline used by the module."""
    x = np.asarray(x, dtype=float)
    y = np.asarray(y, dtype=float)
    x_mean, y_mean = x.mean(), y.mean()
    a = np.sum((x - x_mean) * (y - y_mean)) / np.sum((x - x_mean) ** 2)
    b = y_mean - a * x_mean
    residual = y - (a * x + b)
    r2 = 1.0 - np.sum(residual**2) / np.sum((y - y_mean) ** 2)
    return a, b, r2


class TestChart2(unittest.TestCase):
    U_STAR = 0.3
    Z0 = 0.03
    HEIGHTS = [1.0, 2.0, 5.0, 10.0, 20.0, 50.0]

    def speeds(self):
        return [(self.U_STAR / 0.4) * math.log(z / self.Z0) for z in self.HEIGHTS]

    def test_recovers_log_law(self):
        """A noise-free log-law profile returns its ln(z0), z0 and R²."""
        speeds = self.speeds()
        fit = ws.chart2_fit(self.HEIGHTS, speeds)

        self.assertAlmostEqual(fit["lnz0"], math.log(self.Z0), places=10)
        self.assertAlmostEqual(fit["z0"], self.Z0, places=10)
        self.assertGreaterEqual(fit["r2"], 1.0 - 1e-12)

        for speed, height in zip(speeds, self.HEIGHTS):
            self.assertAlmostEqual(
                fit["a"] * speed + fit["b"], math.log(height), places=10
            )

    def test_trendline_is_ols_of_plotted_points(self):
        """The fit is the same least squares as the drawn y = ln(z) values."""
        speeds = self.speeds()
        fit = ws.chart2_fit(self.HEIGHTS, speeds)
        a, b, r2 = ols(speeds, np.log(self.HEIGHTS))

        self.assertAlmostEqual(fit["a"], a, places=12)
        self.assertAlmostEqual(fit["b"], b, places=12)
        self.assertAlmostEqual(fit["r2"], r2, places=12)

    def test_raw_x_and_natural_log_y(self):
        """The plotted x is raw speed and the plotted y is ln(height)."""
        speeds = self.speeds()
        fit = ws.chart2_fit(self.HEIGHTS, speeds)
        fig = ws._chart2_figure(self.HEIGHTS, speeds, fit)
        try:
            ax = fig.axes[0]
            np.testing.assert_allclose(ax.lines[0].get_xdata(), speeds)
            np.testing.assert_allclose(
                ax.lines[0].get_ydata(), np.log(self.HEIGHTS)
            )
            self.assertFalse(
                np.allclose(ax.lines[0].get_ydata(), np.log10(self.HEIGHTS))
            )
            self.assertEqual(ax.get_xscale(), "linear")
            self.assertEqual(ax.get_yscale(), "linear")
            self.assertIn("Speed", ax.get_xlabel())
            self.assertIn("ln(z)", ax.get_ylabel())
        finally:
            plt.close(fig)

    def test_z0_is_exp_of_ln_z0(self):
        """z0 is exactly exp(ln z0)."""
        fit = ws.chart2_fit(self.HEIGHTS, self.speeds())
        self.assertAlmostEqual(fit["z0"], math.exp(fit["lnz0"]), places=12)

    def test_degenerate_returns_none(self):
        """Bad or insufficient data gives None values, never NaN or an error."""
        cases = [
            ([0.0, -2.0], [1.0, 2.0]),          # no valid height
            ([10.0], [5.0]),                   # fewer than 2 points
            ([1.0, 2.0, 3.0], [3.0, 3.0, 3.0]),  # constant speed
            ([float("nan"), 1.0], [2.0, 3.0]),   # non-finite height
        ]
        for heights, speeds in cases:
            fit = ws.chart2_fit(heights, speeds)
            for key in ("a", "b", "lnz0", "z0", "r2"):
                self.assertIsNone(fit[key], key)
            json.dumps(fit, allow_nan=False)

    def test_constant_height_has_defined_intercept(self):
        """Constant ln(z) means a level line: b is defined, R² is not."""
        fit = ws.chart2_fit([5.0, 5.0, 5.0], [1.0, 2.0, 3.0])
        self.assertEqual(fit["a"], 0.0)
        self.assertAlmostEqual(fit["b"], math.log(5.0), places=12)
        self.assertAlmostEqual(fit["z0"], 5.0, places=12)
        self.assertIsNone(fit["r2"])


class TestChart1(unittest.TestCase):
    HEIGHTS = [10, 20, 40, 80, 100]
    INITIAL_SPEED = 10.0
    INITIAL_HEIGHT = 10.0

    def speeds(self):
        return [
            ws.calculate_wind_speed(self.INITIAL_SPEED, self.INITIAL_HEIGHT, h)
            for h in self.HEIGHTS
        ]

    def test_trendline_matches_plotted_points(self):
        """Chart 1 fits height on speed, the same data the chart draws."""
        speeds = self.speeds()
        fit = ws.chart1_fit(self.HEIGHTS, speeds)
        a, b, r2 = ols(speeds, self.HEIGHTS)

        self.assertAlmostEqual(fit["a"], a, places=12)
        self.assertAlmostEqual(fit["b"], b, places=12)
        self.assertAlmostEqual(fit["r2"], r2, places=12)

    def test_axes_and_artists(self):
        """Chart 1 puts speed on x and height on y."""
        speeds = self.speeds()
        fit = ws.chart1_fit(self.HEIGHTS, speeds)
        fig = ws._chart1_figure(
            self.HEIGHTS,
            speeds,
            self.INITIAL_HEIGHT,
            self.INITIAL_SPEED,
            fit,
        )
        try:
            ax = fig.axes[0]
            np.testing.assert_allclose(ax.lines[0].get_xdata(), speeds)
            np.testing.assert_allclose(ax.lines[0].get_ydata(), self.HEIGHTS)
            self.assertIn("Speed", ax.get_xlabel())
            self.assertIn("Elevation", ax.get_ylabel())
            self.assertEqual(ax.get_xscale(), "linear")
            self.assertEqual(ax.get_yscale(), "linear")
        finally:
            plt.close(fig)


class TestFormatting(unittest.TestCase):
    def test_numbers_and_equations(self):
        """Signs use the math minus and equations never print '+ -'."""
        self.assertEqual(ws.format_number(None), "—")
        self.assertEqual(ws.format_number(float("nan")), "—")
        self.assertEqual(ws.format_number(float("inf")), "—")
        self.assertEqual(ws.format_number(-3.21), "−3.21")
        self.assertEqual(ws.format_equation(-0.5, -1.2), "y = −0.5x − 1.2")
        self.assertEqual(ws.format_equation(0.52, 1.3), "y = 0.52x + 1.3")
        self.assertEqual(ws.format_equation(None, 1.0), "—")
        self.assertEqual(ws.format_exponent(None), "—")
        self.assertEqual(ws.format_exponent(-3.21), "−3.2100")

    def test_result_strings_are_json_safe(self):
        """Normal and empty results survive json.dumps with allow_nan=False."""
        fit1 = ws.chart1_fit([10, 20, 30], [5, 6, 7])
        fit2 = ws.chart2_fit([10, 20, 30], [5, 6, 7])
        payload = ws._result_strings(fit1, fit2)
        json.dumps(payload, allow_nan=False)
        self.assertEqual(payload["c2_z0"], ws.format_number(fit2["z0"]))
        self.assertNotIn("c1_z0", payload)

        empty = ws._result_strings(ws.linear_fit([], []), ws.chart2_fit([], []))
        json.dumps(empty, allow_nan=False)
        for value in empty.values():
            self.assertEqual(value, "—")


class TestEndToEnd(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.old_show = ws.show
        self.old_image = ws.image
        self.old_save = ws._save_chart
        ws.show = lambda **values: self.calls.append(values)
        ws.image = lambda path: "data:image/png;base64,x"
        ws._save_chart = lambda fig, name: plt.close(fig)

    def tearDown(self):
        ws.show = self.old_show
        ws.image = self.old_image
        ws._save_chart = self.old_save

    def test_full_run_is_json_safe(self):
        """A full run sends only JSON-safe display strings."""
        ws.wind_speed(10, 5, 10, 10, 100)
        for changes in self.calls:
            json.dumps(changes, allow_nan=False)

        last = self.calls[-1]
        for key in (
            "c1_eq",
            "c1_r2",
            "c2_lnz0",
            "c2_eq",
            "c2_r2",
            "c2_lnz0_exp",
            "c2_z0",
        ):
            self.assertIsInstance(last[key], str, key)
        self.assertNotIn("c1_z0", last)
        self.assertTrue(last["windspeed_image_2"].startswith("data:image/png"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
