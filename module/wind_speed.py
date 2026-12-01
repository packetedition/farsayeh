"""Wind speed section: profile chart, log-law chart and the side information.

Both charts put speed on the x axis.  The equation y = ax + b and R^2 are the
Excel-style linear trendline of the plotted main line: least squares of the
vertical value (y) on speed (x), computed from exactly the plotted points.
Chart 1: y = height.  Chart 2: y = ln(height), so the intercept b is ln(z0).
"""

import math
import os

import matplotlib.pyplot as plt
import numpy as np

from bridge import expose, image, show  # bridge API

SPEED_LABEL = "Speed (m/s)"
HEIGHT_LABEL = "Elevation (m)"
LOG_HEIGHT_LABEL = "ln(z) (m)"
SAVE_DIR = "assets/speeds"
SHOW_TREND_LINE = False  # True also draws the trendline (Excel-style) on the charts


@expose
def wind_speed(elevation, speed, gap, start_range, end_range):
    elevation = int(elevation)
    speed = int(speed)
    gap = int(gap)
    start_range = int(start_range)
    end_range = int(end_range)

    show(wc_status="در حال محاسبه... ")
    speeds_dir = os.path.abspath(SAVE_DIR)
    heights = list(range(start_range, end_range + 1, gap))

    if heights[-1] != end_range:
        heights.append(end_range)

    # ln(z) and the profile are undefined at or below the surface.
    heights = [h for h in heights if h > 0]
    if elevation <= 0 or not heights:
        show(wc_status="ارتفاع باید بزرگ‌تر از صفر باشد.")
        return

    speeds = [calculate_wind_speed(speed, elevation, h) for h in heights]
    fit1 = chart1_fit(heights, speeds)

    show(wc_status="رسم نمودار ۱ از ۲...")
    _save_chart(_chart1_figure(heights, speeds, elevation, speed, fit1), "first.png")
    show(
        wc_status="رسم نمودار ۲ از ۲...",
        windspeed_image_1=image(os.path.join(speeds_dir, "first.png")),
    )

    fit2 = chart2_fit(heights, speeds)
    _save_chart(_chart2_figure(heights, speeds, fit2), "second.png")
    show(
        wc_status="محاسبه انجام شد.",
        windspeed_image_2=image(os.path.join(speeds_dir, "second.png")),
        **_result_strings(fit1, fit2),
    )


# ------------------------------------------------------------------- math
def calculate_wind_speed(initial_speed, initial_elevation, second_elevation) -> float:
    return initial_speed / ((initial_elevation / second_elevation) ** 0.14)


def linear_fit(x, y):
    """Least squares y = a*x + b of y on x (Excel trendline) and its R^2.

    Returns None values when there are fewer than 2 points or x is constant.
    """
    x = np.asarray(x, dtype=float)
    y = np.asarray(y, dtype=float)
    ok = np.isfinite(x) & np.isfinite(y)
    x, y = x[ok], y[ok]
    if x.size < 2:
        return {"a": None, "b": None, "r2": None}

    x_mean, y_mean = x.mean(), y.mean()
    sxx = np.sum((x - x_mean) ** 2)
    if sxx == 0:
        return {"a": None, "b": None, "r2": None}

    a = np.sum((x - x_mean) * (y - y_mean)) / sxx
    b = y_mean - a * x_mean
    # R^2 = 1 - SS_res / SS_tot; constant y is perfectly fitted but R^2 is undefined.
    total = np.sum((y - y_mean) ** 2)
    r2 = None if total == 0 else 1.0 - np.sum((y - (a * x + b)) ** 2) / total
    return {"a": _finite_or_none(a), "b": _finite_or_none(b), "r2": _finite_or_none(r2)}


def chart1_fit(heights, speeds):
    """Chart 1 trendline: x = speed, y = height (the plotted main line)."""
    return linear_fit(speeds, heights)


def chart2_fit(heights, speeds):
    """Chart 2 trendline: x = speed, y = ln(height) (the plotted main line).

    The intercept b is the value of ln(z) at speed 0, i.e. ln(z0); z0 = e^b.
    Heights <= 0 are dropped because ln is undefined there.
    """
    _, speed, ln_height = _log_points(heights, speeds)
    fit = linear_fit(speed, ln_height)
    ln_z0 = fit["b"]
    z0 = None
    if ln_z0 is not None:
        try:
            z0 = math.exp(ln_z0)
        except OverflowError:
            z0 = None
    return {**fit, "lnz0": ln_z0, "z0": _finite_or_none(z0)}


def _log_points(heights, speeds):
    height = np.asarray(heights, dtype=float)
    speed = np.asarray(speeds, dtype=float)
    ok = np.isfinite(height) & np.isfinite(speed) & (height > 0)
    height, speed = height[ok], speed[ok]
    return height, speed, np.log(height)


def _finite_or_none(value):
    if value is None:
        return None
    value = float(value)
    return value if math.isfinite(value) else None


# -------------------------------------------------------------- formatting
def format_number(value, digits=4):
    """Display string with about `digits` significant digits, or an em dash."""
    if value is None:
        return "—"
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "—"
    if not math.isfinite(number):
        return "—"

    text = f"{number:.{digits}g}"
    if text.startswith("-"):
        text = "−" + text[1:]
    return text


def format_equation(a, b):
    """y = ax + b without double signs; em dash when a value is missing."""
    if a is None or b is None or not (math.isfinite(a) and math.isfinite(b)):
        return "—"
    sign = "+" if b >= 0 else "−"
    return f"y = {format_number(a)}x {sign} {format_number(abs(b))}"


def format_exponent(value):
    """Superscript text for the z0 formula, about four decimal places."""
    if value is None:
        return "—"
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "—"
    if not math.isfinite(number):
        return "—"

    text = f"{number:.4f}" if abs(number) < 1e4 else f"{number:.4g}"
    if text.startswith("-"):
        text = "−" + text[1:]
    return text


def _result_strings(fit1, fit2):
    """Every value sent to the page, already formatted and JSON-safe."""
    return {
        "c1_eq": format_equation(fit1["a"], fit1["b"]),
        "c1_r2": format_number(fit1["r2"]),
        "c2_lnz0": format_number(fit2["lnz0"]),
        "c2_eq": format_equation(fit2["a"], fit2["b"]),
        "c2_r2": format_number(fit2["r2"]),
        "c2_lnz0_exp": format_exponent(fit2["lnz0"]),
        "c2_z0": format_number(fit2["z0"]),
    }


# --------------------------------------------------------------- rendering
def _chart1_figure(heights, speeds, initial_height, initial_speed, fit):
    speed = np.asarray(speeds, dtype=float)
    height = np.asarray(heights, dtype=float)

    fig, ax = plt.subplots(figsize=(10, 6))
    ax.plot(speed, height, color="blue", linestyle="-", label="خط سرعت باد")
    ax.scatter(speed, height, color="blue", s=35, zorder=3)

    for xi, yi in zip(speed, height):
        if xi == initial_speed and yi == initial_height:
            continue
        ax.annotate(
            f"{xi:.2f}",
            (xi, yi),
            xytext=(0, 7),
            textcoords="offset points",
            ha="center",
            fontsize=8,
        )

    ax.scatter(
        initial_speed,
        initial_height,
        color="red",
        s=100,
        marker="o",
        label="نقطه‌ی اولیه",
        zorder=10,
    )
    ax.annotate(
        f"{initial_speed}",
        (initial_speed, initial_height),
        xytext=(0, 10),
        textcoords="offset points",
        ha="center",
        color="red",
        fontsize=9,
    )

    if SHOW_TREND_LINE and fit["a"] is not None:
        line_x = np.array([speed.min(), speed.max()])
        ax.plot(
            line_x,
            fit["a"] * line_x + fit["b"],
            color="orange",
            linestyle="--",
            label="خط روند",
        )

    x_min = min(speed.min(), initial_speed)
    x_max = max(speed.max(), initial_speed)
    y_min = min(height.min(), initial_height)
    y_max = max(height.max(), initial_height)
    _set_limits(ax, (x_min, x_max), (y_min, y_max))

    ticks = sorted(set(height.tolist() + [float(initial_height)]))
    if len(ticks) <= 12:
        ax.set_yticks(ticks)

    ax.set_xlabel(SPEED_LABEL)
    ax.set_ylabel(HEIGHT_LABEL)
    ax.set_title("نمودار ۱ — سرعت باد")
    _finish(ax)
    return fig


def _chart2_figure(heights, speeds, fit):
    height, speed, ln_height = _log_points(heights, speeds)

    fig, ax = plt.subplots(figsize=(10, 6))
    ax.plot(speed, ln_height, color="blue", linestyle="-", label="خط سرعت باد")
    ax.scatter(speed, ln_height, color="blue", s=35, zorder=3)

    for xi, yi in zip(speed, ln_height):
        ax.annotate(
            f"{yi:.2f}",
            (xi, yi),
            xytext=(0, 7),
            textcoords="offset points",
            ha="center",
            fontsize=8,
        )

    if SHOW_TREND_LINE and fit["a"] is not None:
        line_x = np.array([0.0, float(speed.max())])
        ax.plot(
            line_x,
            fit["a"] * line_x + fit["b"],
            color="orange",
            linestyle="--",
            label="خط روند",
        )
    if fit["b"] is not None:
        # Intercept b = ln(z0) at speed 0.
        ax.axvline(0, color="black", linewidth=1)
        ax.scatter(
            0,
            fit["b"],
            color="green",
            s=100,
            marker="o",
            label="تقاطع با محور Y",
            zorder=10,
        )
        ax.annotate(
            "Ln(z0) = " + format_number(fit["lnz0"]),
            (0, fit["b"]),
            xytext=(15, -25),
            textcoords="offset points",
            color="green",
            fontsize=9,
            arrowprops=dict(arrowstyle="->", color="green"),
        )

    y_values = ln_height.tolist()
    if fit["b"] is not None:
        y_values.append(fit["b"])
    _set_limits(ax, (0.0, float(speed.max())), (min(y_values), max(y_values)))

    ax.set_xlabel(SPEED_LABEL)
    ax.set_ylabel(LOG_HEIGHT_LABEL)
    ax.set_title("نمودار ۲ — سرعت باد (ln z)")
    _finish(ax)
    return fig


def _set_limits(ax, x_range, y_range):
    x_min, x_max = x_range
    x_margin = (x_max - x_min) * 0.08 or 1.0
    ax.set_xlim(x_min - x_margin, x_max + x_margin)

    y_min, y_max = y_range
    y_margin = (y_max - y_min) * 0.1 or 1.0
    ax.set_ylim(y_min - y_margin, y_max + y_margin)


def _finish(ax):
    ax.grid(True, linestyle="--", alpha=0.5)
    ax.legend()


def _save_chart(fig, name):
    save_dir = os.path.abspath(SAVE_DIR)
    os.makedirs(save_dir, exist_ok=True)
    fig.savefig(os.path.join(save_dir, name), dpi=300, bbox_inches="tight")
    plt.close(fig)


if __name__ == "__main__":
    wind_speed(10, 5, 10, 10, 100)
