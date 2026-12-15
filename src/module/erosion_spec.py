"""Single source of truth for the wind-erosion tab.

The feature list, class edges, Persian labels and colour scale live here so the
manual form and the future map read exactly the same numbers.
"""

from __future__ import annotations

from datetime import date

MODEL_FILE_NAME = "model_bundle_with_wind.joblib"
HF_REPO_URL = "https://huggingface.co/Javadrobatjazi/wind_erosion_beta"
HF_FILE_PAGE_URL = (
    "https://huggingface.co/Javadrobatjazi/wind_erosion_beta/"
    "blob/main/model_bundle_with_wind.joblib"
)
HF_DOWNLOAD_URL = (
    "https://huggingface.co/Javadrobatjazi/wind_erosion_beta/"
    "resolve/main/model_bundle_with_wind.joblib"
)

# --- parcel grid limits ------------------------------------------------------
# Soil inputs come from SoilGrids at 250 m, weather from ERA5 at ~25 km, and the
# model was trained on ~5 km cell averages (0.05 deg). A square finer than 250 m
# adds no soil information, and one climate value covers a whole small parcel,
# so colour differences between small squares come almost only from soil.
MIN_CELL_M = 250
DEFAULT_CELL_M = 500
MAX_CELLS = 2500
SOILGRIDS_PIXEL_M = 250
MODEL_CELL_DEG = 0.05
ERA5_DEG = 0.25

# Training region as (west, south, east, north) in decimal degrees.
MODEL_REGION = (45.5, 30.5, 61.5, 36.0)

# The bundle was trained on one calendar year; weather defaults to this year.
MODEL_TRAIN_YEAR = 2019

# Soft sanity box for user input: (lat_min, lat_max, lon_min, lon_max).
SANITY_BBOX = (24.0, 41.0, 43.0, 64.0)

# Feature order must match bundle["features"]; the model contract is positional.
FEATURE_NAMES = [
    "bdod", "cec", "cfvo", "clay", "ocs", "sand", "silt", "soc",
    "wind_mean", "wind_p95", "wind_frac_gt6", "wind_frac_gt8", "wind_jja",
    "rh_mean", "rh_jja",
]

SOIL = "soil"
WIND = "wind"
HUMIDITY = "humidity"

GROUPS = [
    {"id": SOIL, "label_fa": "خاک"},
    {"id": WIND, "label_fa": "باد"},
    {"id": HUMIDITY, "label_fa": "رطوبت"},
]

# min/max are physical hard bounds. None means the side is unbounded.
FEATURES = [
    {
        "name": "bdod", "label_fa": "چگالی ظاهری خاک", "unit": "cg/cm3",
        "group": SOIL, "min": 0, "max": None, "exclusive_min": True,
        "help_fa": "مقدار خام SoilGrids؛ مثلاً 140 یعنی 1.40 کیلوگرم بر دسی‌متر مکعب.",
    },
    {
        "name": "cec", "label_fa": "ظرفیت تبادل کاتیونی", "unit": "mmol(c)/kg",
        "group": SOIL, "min": 0, "max": None, "exclusive_min": False,
        "help_fa": "مقدار خام SoilGrids؛ برای cmol(c)/kg بر ۱۰ تقسیم کنید.",
    },
    {
        "name": "cfvo", "label_fa": "کسر حجمی قطعات درشت (بزرگ‌تر از ۲ میلی‌متر)",
        "unit": "cm3/dm3", "group": SOIL, "min": 0, "max": 1000,
        "exclusive_min": False,
        "help_fa": "مقدار خام SoilGrids؛ برای درصد بر ۱۰ تقسیم کنید.",
    },
    {
        "name": "clay", "label_fa": "رس", "unit": "g/kg",
        "group": SOIL, "min": 0, "max": 1000, "exclusive_min": False,
        "help_fa": "مقدار خام SoilGrids؛ برای درصد بر ۱۰ تقسیم کنید.",
    },
    {
        "name": "ocs", "label_fa": "ذخیره کربن آلی (عمق ۰ تا ۳۰ سانتی‌متر)",
        "unit": "t/ha", "group": SOIL, "min": 0, "max": None,
        "exclusive_min": False,
        "help_fa": "عمق ۰ تا ۳۰ سانتی‌متر، مقدار خام SoilGrids.",
    },
    {
        "name": "sand", "label_fa": "شن", "unit": "g/kg",
        "group": SOIL, "min": 0, "max": 1000, "exclusive_min": False,
        "help_fa": "مقدار خام SoilGrids. مجموع رس، شن و سیلت باید نزدیک 1000 باشد.",
    },
    {
        "name": "silt", "label_fa": "سیلت", "unit": "g/kg",
        "group": SOIL, "min": 0, "max": 1000, "exclusive_min": False,
        "help_fa": "مقدار خام SoilGrids. مجموع رس، شن و سیلت باید نزدیک 1000 باشد.",
    },
    {
        "name": "soc", "label_fa": "کربن آلی خاک", "unit": "dg/kg",
        "group": SOIL, "min": 0, "max": None, "exclusive_min": False,
        "help_fa": "مقدار خام SoilGrids؛ برای g/kg بر ۱۰ تقسیم کنید.",
    },
    {
        "name": "wind_mean", "label_fa": "میانگین سالانه سرعت باد (۱۰ متری)",
        "unit": "m/s", "group": WIND, "min": 0, "max": None,
        "exclusive_min": False,
        "help_fa": "میانگین ساعتی یک سال کامل؛ باد ۱۰ متری: sqrt(u10²+v10²).",
    },
    {
        "name": "wind_p95", "label_fa": "صدک ۹۵ام سرعت ساعتی باد",
        "unit": "m/s", "group": WIND, "min": 0, "max": None,
        "exclusive_min": False,
        "help_fa": "صدک ۹۵ سرعت ساعتی همان سال؛ باید از میانگین کمتر نباشد.",
    },
    {
        "name": "wind_frac_gt6", "label_fa": "کسر ساعت‌های سال با باد بیش از ۶ متر بر ثانیه",
        "unit": "کسر 0 تا 1", "group": WIND, "min": 0, "max": 1,
        "exclusive_min": False,
        "help_fa": "سهم ساعت‌های سال با سرعت بیش از ۶ متر بر ثانیه.",
    },
    {
        "name": "wind_frac_gt8", "label_fa": "کسر ساعت‌های سال با باد بیش از ۸ متر بر ثانیه",
        "unit": "کسر 0 تا 1", "group": WIND, "min": 0, "max": 1,
        "exclusive_min": False,
        "help_fa": "سهم ساعت‌های سال با سرعت بیش از ۸ متر بر ثانیه.",
    },
    {
        "name": "wind_jja", "label_fa": "میانگین سرعت باد تابستان (ژوئن تا اوت)",
        "unit": "m/s", "group": WIND, "min": 0, "max": None,
        "exclusive_min": False,
        "help_fa": "میانگین ساعتی باد ۱۰ متری در ژوئن، جولای و اوت.",
    },
    {
        "name": "rh_mean", "label_fa": "میانگین سالانه رطوبت نسبی (۲ متری)",
        "unit": "%", "group": HUMIDITY, "min": 0, "max": 100,
        "exclusive_min": False,
        "help_fa": "میانگین ساعتی رطوبت نسبی ۲ متری در یک سال کامل.",
    },
    {
        "name": "rh_jja", "label_fa": "میانگین رطوبت نسبی تابستان (ژوئن تا اوت)",
        "unit": "%", "group": HUMIDITY, "min": 0, "max": 100,
        "exclusive_min": False,
        "help_fa": "میانگین رطوبت نسبی ۲ متری در ژوئن، جولای و اوت.",
    },
]

FEATURE_BY_NAME = {item["name"]: item for item in FEATURES}

CLASS_NAMES_EN = ["negligible", "low", "high", "very_high"]
CLASS_NAMES_FA = ["ناچیز", "کم", "زیاد", "بسیار زیاد"]
CLASS_EDGES_T_KM2_YR = [100.0, 1000.0, 10000.0]

# 1 t/km2/yr = 1 g/m2/yr = 0.001 kg/m2/yr.
CLASS_RANGES_FA = [
    "کمتر از 100 t/km2/yr (کمتر از 0.1 kg/m2/yr)",
    "100 تا کمتر از 1000 t/km2/yr (0.1 تا کمتر از 1 kg/m2/yr)",
    "1000 تا کمتر از 10000 t/km2/yr (1 تا کمتر از 10 kg/m2/yr)",
    "10000 t/km2/yr و بیشتر (10 kg/m2/yr و بیشتر)",
]

# Smooth scale: deep blue (safe) to near-black red (very high).
GRADIENT_STOPS = [
    (0.00, "#1d4e9e"),
    (0.12, "#2f8fd0"),
    (0.24, "#35b5b0"),
    (0.34, "#8bcf52"),
    (0.46, "#e6e03a"),
    (0.58, "#fdb02f"),
    (0.67, "#f77f1e"),
    (0.80, "#e0301e"),
    (0.90, "#9b0d17"),
    (1.00, "#2a0508"),
]

COLOR_MODES = [
    {"id": "expected", "label_fa": "بر اساس کلاس انتظاری (پیش‌فرض)"},
    {"id": "confidence", "label_fa": "بر اساس اطمینان پیش‌بینی"},
]

VARIANTS = [
    {"id": "calibrated", "label_fa": "کالیبره‌شده (پیش‌فرض)"},
    {"id": "raw", "label_fa": "خام (Random Forest)"},
]

FOOTNOTE_FA = (
    "این نتیجه یک تخمین است که خروجی RWEQ را تقلید می‌کند "
    "(GloWE-8D، سال 2019) و اندازه‌گیری میدانی نیست. "
    "فقط داخل محدودهٔ آموزش (ایران مرکزی و شرقی) و بازهٔ مقادیر آموزش معتبر است. "
    "نام کلاس‌ها و آستانه‌ها برچسب‌گذاری خود من است و سند رسمی نیست."
)


def _clamp(value, low=0.0, high=1.0):
    """Clamp a number into [low, high]."""
    return max(low, min(high, float(value)))


def risk_t(probabilities, mode="expected"):
    """Map four class probabilities to the colour position t in [0, 1]."""
    proba = [float(value) for value in probabilities]
    if mode == "confidence":
        best = max(range(len(proba)), key=lambda index: proba[index])
        confidence = _clamp((proba[best] - 0.25) / 0.75)
        return _clamp((best + confidence) / 4.0)
    expected_class = sum(index * value for index, value in enumerate(proba))
    return _clamp(expected_class / 3.0)


def _hex_to_rgb(color):
    """Turn '#rrggbb' into an (r, g, b) tuple."""
    text = color.lstrip("#")
    return tuple(int(text[index:index + 2], 16) for index in (0, 2, 4))


def risk_color(t):
    """Interpolate the shared gradient at position t and return '#rrggbb'."""
    position = _clamp(t)
    for index in range(len(GRADIENT_STOPS) - 1):
        left_t, left_color = GRADIENT_STOPS[index]
        right_t, right_color = GRADIENT_STOPS[index + 1]
        if position <= right_t:
            span = right_t - left_t or 1.0
            ratio = (position - left_t) / span
            left_rgb = _hex_to_rgb(left_color)
            right_rgb = _hex_to_rgb(right_color)
            rgb = [
                round(left_rgb[channel] + (right_rgb[channel] - left_rgb[channel]) * ratio)
                for channel in range(3)
            ]
            return "#{:02x}{:02x}{:02x}".format(*rgb)
    return GRADIENT_STOPS[-1][1]


def class_colors():
    """Anchor colour of every class (used by the probability bars)."""
    return [risk_color(index / 3.0) for index in range(4)]


def build_spec():
    """Return the JSON-safe form specification requested by the frontend."""
    return {
        "model_file_name": MODEL_FILE_NAME,
        "hf_repo_url": HF_REPO_URL,
        "hf_file_page_url": HF_FILE_PAGE_URL,
        "hf_download_url": HF_DOWNLOAD_URL,
        "features": [dict(item) for item in FEATURES],
        "feature_names": list(FEATURE_NAMES),
        "groups": [dict(group) for group in GROUPS],
        "class_names_en": list(CLASS_NAMES_EN),
        "class_names_fa": list(CLASS_NAMES_FA),
        "class_edges_t_km2_yr": list(CLASS_EDGES_T_KM2_YR),
        "class_ranges_fa": list(CLASS_RANGES_FA),
        "gradient": [{"t": point, "color": color} for point, color in GRADIENT_STOPS],
        "class_colors": class_colors(),
        "color_modes": [dict(mode) for mode in COLOR_MODES],
        "variants": [dict(variant) for variant in VARIANTS],
        "footnote_fa": FOOTNOTE_FA,
        "analysis": {
            "train_year": MODEL_TRAIN_YEAR,
            "min_cell_m": MIN_CELL_M,
            "default_cell_m": DEFAULT_CELL_M,
            "max_cells": MAX_CELLS,
            "size_options_m": [250, 500, 1000, 2000, 5000],
            "first_year": 1940,
            "last_year": date.today().year - 1,
            "region": list(MODEL_REGION),
        },
    }
