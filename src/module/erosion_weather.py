"""ERA5 climate features for the erosion map, fetched from Open-Meteo.

The model's seven climate features were built from hourly ERA5 values at the
0.25-degree nodes, then bilinearly interpolated to each 0.05-degree training
cell. This module repeats that exactly: fetch one calendar year per node,
compute the features on the hourly series, and interpolate the four surrounding
nodes to every parcel cell centre.

Cache: one JSON per (year, node) under src/cache/erosion/climate/. A node is
fetched once; failed or suspicious responses are never cached.
"""

from __future__ import annotations

import calendar
import json
import math
import os
import threading
import time
import traceback
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from bridge import expose
from module import erosion_spec as spec
from module.erosion_providers import FeatureProvider

ROOT = Path(__file__).resolve().parent.parent
CACHE_DIR = ROOT / "cache" / "erosion" / "climate"

API_URL = "https://archive-api.open-meteo.com/v1/archive"
CACHE_VERSION = 1
NODE_STEP = 0.25
NODE_TOLERANCE_DEG = 0.05

MAX_NODES = 200
MISSING_LIMIT = 0.001
MIN_INTERVAL_S = 0.25
REQUEST_TIMEOUT = (10, 60)
RETRY_ATTEMPTS = 4
RETRY_AFTER_CAP_S = 30.0
LARGE_RUN_WEIGHT = 600.0

CLIMATE_FEATURES = [
    "wind_mean",
    "wind_p95",
    "wind_frac_gt6",
    "wind_frac_gt8",
    "wind_jja",
    "rh_mean",
    "rh_jja",
]

FEATURE_LABELS_FA = {
    "wind_mean": "میانگین باد",
    "wind_p95": "صدک ۹۵ باد",
    "wind_frac_gt6": "کسر باد بیش از ۶",
    "wind_frac_gt8": "کسر باد بیش از ۸",
    "wind_jja": "باد تابستان",
    "rh_mean": "میانگین رطوبت",
    "rh_jja": "رطوبت تابستان",
}

ATTRIBUTION = (
    "Weather data by Open-Meteo.com (CC BY 4.0), "
    "based on ERA5 (Copernicus / ECMWF)"
)
APPROX_NOTE_FA = (
    "تخمین وزن درخواست تقریبی است؛ فرمول آن از یک نوشتهٔ Open-Meteo آمده "
    "و ممکن است تغییر کرده باشد."
)

PIP_NUMPY = "pip install numpy"
PIP_REQUESTS = "pip install requests"

_REQUEST_LOCK = threading.Lock()
_last_request_at = 0.0


class WeatherError(Exception):
    """A failure with a Persian message ready for the bridge."""

    def __init__(self, message_fa, suspicious=False):
        super().__init__(message_fa)
        self.message_fa = message_fa
        self.suspicious = suspicious


class WeatherCancelled(Exception):
    """Raised when the caller sets the cancel event."""


# ------------------------------------------------------------------- helpers
def _number(value):
    """Parse a numeric value; None for missing or non-finite input."""
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _require_numpy():
    try:
        import numpy as np
    except ImportError:
        raise WeatherError(
            "کتابخانهٔ numpy نصب نیست. در ترمینال این فرمان را اجرا کنید: "
            + PIP_NUMPY
        ) from None
    return np


def _require_requests():
    try:
        import requests
    except ImportError:
        raise WeatherError(
            "کتابخانهٔ requests نصب نیست. در ترمینال این فرمان را اجرا کنید: "
            + PIP_REQUESTS
        ) from None
    return requests


def _float_array(values, np):
    """Convert JSON numbers to float, mapping null and bad values to NaN."""
    out = np.empty(len(values), dtype=float)
    for index, value in enumerate(values):
        try:
            out[index] = np.nan if value is None else float(value)
        except (TypeError, ValueError):
            out[index] = np.nan
    return out


def _month_of(value):
    """Month number from a timestamp string or a datetime-like object."""
    if hasattr(value, "month"):
        return int(value.month)
    text = str(value)
    try:
        return int(text[5:7])
    except ValueError:
        raise WeatherError(f"زمان نامعتبر در سری داده: {text[:40]}") from None


def _parse_time(value):
    """Parse an API timestamp to naive UTC."""
    text = str(value).replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        raise WeatherError(f"زمان نامعتبر در پاسخ Open-Meteo: {text[:40]}") from None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed


def _now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _node_key(lat, lon):
    return (round(float(lat), 6), round(float(lon), 6))


def _quarter(value, label):
    """Validate a coordinate that must sit on the 0.25-degree ERA5 grid."""
    number = _number(value)
    if number is None:
        raise WeatherError(f"{label} معتبر نیست.")
    step = round(number / NODE_STEP)
    if abs(number - step * NODE_STEP) > 1e-6:
        raise WeatherError(f"{label} باید مضربی از ۰٫۲۵ درجه باشد.")
    return step * NODE_STEP


def _cell_center(cell):
    """Read the centre of a step-1 cell dict."""
    if not isinstance(cell, dict):
        raise WeatherError("هر مربع باید یک دیکشنری با center باشد.")
    center = cell.get("center")
    if isinstance(center, dict):
        lat = _number(center.get("lat"))
        lon = _number(center.get("lon"))
    elif isinstance(center, (list, tuple)) and len(center) == 2:
        lat = _number(center[0])
        lon = _number(center[1])
    else:
        lat = lon = None
    if lat is None or lon is None:
        raise WeatherError("مرکز مربع (عرض و طول) معتبر نیست.")
    if not -90 <= lat <= 90 or not -180 <= lon <= 180:
        raise WeatherError("مرکز مربع بیرون از محدودهٔ WGS84 است.")
    return lat, lon


def _node_weights(lat, lon):
    """Bilinear weights of the four surrounding ERA5 nodes."""
    lat_0 = math.floor(lat / NODE_STEP) * NODE_STEP
    lon_0 = math.floor(lon / NODE_STEP) * NODE_STEP
    fy = (lat - lat_0) / NODE_STEP
    fx = (lon - lon_0) / NODE_STEP
    lat_1 = lat_0 + NODE_STEP
    lon_1 = lon_0 + NODE_STEP
    return [
        (_node_key(lat_0, lon_0), (1.0 - fx) * (1.0 - fy)),
        (_node_key(lat_0, lon_1), fx * (1.0 - fy)),
        (_node_key(lat_1, lon_0), (1.0 - fx) * fy),
        (_node_key(lat_1, lon_1), fx * fy),
    ]


def _interpolate(lat, lon, node_features):
    """Return (features, missing node keys) for one cell centre."""
    totals = {name: 0.0 for name in CLIMATE_FEATURES}
    missing = []
    for key, weight in _node_weights(lat, lon):
        values = node_features.get(key)
        if values is None:
            missing.append(key)
            continue
        for name in CLIMATE_FEATURES:
            totals[name] += weight * float(values[name])
    if missing:
        return None, missing
    return totals, []


# --------------------------------------------------------------------- years
def validate_year(year=None, today=None):
    """Accept only a complete past year and note temporal extrapolation."""
    current = today or date.today()
    if year in (None, ""):
        year = spec.MODEL_TRAIN_YEAR
    try:
        year = int(year)
    except (TypeError, ValueError):
        return {"ok": False, "message_fa": "سال باید عددی چهاررقمی باشد."}
    if year < 1940:
        return {
            "ok": False,
            "message_fa": "آرشیو ERA5 از سال ۱۹۴۰ شروع می‌شود؛ سال کوچک‌تری مجاز نیست.",
        }
    if year > current.year - 1:
        return {
            "ok": False,
            "message_fa": "فقط سال‌های کامل گذشته پذیرفته می‌شود؛ سال جاری یا آینده مجاز نیست.",
        }
    if year == current.year - 1 and current < date(current.year, 1, 10):
        return {
            "ok": False,
            "message_fa": (
                f"آرشیو Open-Meteo حدود ۵ روز تأخیر دارد؛ سال {year} هنوز کامل نیست. "
                "بعد از ۱۰ ژانویه دوباره تلاش کنید."
            ),
        }
    warnings = []
    if year != spec.MODEL_TRAIN_YEAR:
        warnings.append(
            f"مدل فقط با سال {spec.MODEL_TRAIN_YEAR} آموزش دیده است؛ سال {year} "
            "برون‌یابی زمانی است و نتیجه را با احتیاط تفسیر کنید."
        )
    return {"ok": True, "year": year, "warnings_fa": warnings}


# ------------------------------------------------------------- hourly series
def climate_features_from_hourly(times, wind_ms, t2m_c, d2m_c, year):
    """Build the 7 climate features exactly as the model was trained."""
    np = _require_numpy()
    wind = _float_array(wind_ms, np)
    temp = _float_array(t2m_c, np)
    dew = _float_array(d2m_c, np)
    if not (len(times) == len(wind) == len(temp) == len(dew)):
        return {
            "ok": False,
            "message_fa": "طول زمان‌ها و متغیرهای هواشناسی یکسان نیست.",
        }
    if len(wind) == 0:
        return {"ok": False, "message_fa": "سری ساعتی خالی است."}

    months = np.array([_month_of(value) for value in times], dtype=int)
    missing = np.isnan(wind) | np.isnan(temp) | np.isnan(dew)
    n_missing = int(missing.sum())
    if n_missing / len(wind) > MISSING_LIMIT:
        percent = 100.0 * n_missing / len(wind)
        return {
            "ok": False,
            "message_fa": (
                f"دادهٔ خالی این گره {n_missing} از {len(wind)} ساعت "
                f"({percent:.2f}٪) است؛ حداکثر ۰٫۱٪ مجاز است."
            ),
        }

    with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
        e_dew = np.exp(17.625 * dew / (243.04 + dew))
        e_temp = np.exp(17.625 * temp / (243.04 + temp))
        humidity = np.clip(100.0 * e_dew / e_temp, 0.0, 100.0)

    speed_ok = ~np.isnan(wind)
    humidity_ok = ~np.isnan(humidity)
    jja = np.isin(months, (6, 7, 8))
    speed_jja = wind[jja & speed_ok]
    humidity_jja = humidity[jja & humidity_ok]
    if not speed_ok.any():
        return {"ok": False, "message_fa": "هیچ ساعت معتبری برای باد وجود ندارد."}
    if speed_jja.size == 0:
        return {"ok": False, "message_fa": "دادهٔ باد تابستان (ژوئن تا اوت) خالی است."}
    if not humidity_ok.any():
        return {"ok": False, "message_fa": "هیچ ساعت معتبری برای رطوبت وجود ندارد."}
    if humidity_jja.size == 0:
        return {
            "ok": False,
            "message_fa": "دادهٔ رطوبت تابستان (ژوئن تا اوت) خالی است.",
        }

    features = {
        "wind_mean": float(np.nanmean(wind)),
        "wind_p95": float(np.nanpercentile(wind, 95)),
        "wind_frac_gt6": float(np.mean(wind[speed_ok] > 6.0)),
        "wind_frac_gt8": float(np.mean(wind[speed_ok] > 8.0)),
        "wind_jja": float(np.mean(speed_jja)),
        "rh_mean": float(np.nanmean(humidity)),
        "rh_jja": float(np.mean(humidity_jja)),
    }
    for name, value in features.items():
        if not math.isfinite(value):
            return {
                "ok": False,
                "message_fa": f"ویژگی {FEATURE_LABELS_FA.get(name, name)} متناهی نیست.",
            }

    warnings = []
    if n_missing:
        warnings.append(
            f"{n_missing} ساعت از {len(wind)} ساعت داده خالی بود؛ "
            "آمار با ساعت‌های موجود محاسبه شد."
        )
    return {
        "ok": True,
        "year": int(year),
        "features": features,
        "n_hours": len(wind),
        "n_missing": n_missing,
        "warnings_fa": warnings,
    }


# -------------------------------------------------------------------- network
def _retry_after(response):
    """Short numeric Retry-After, capped for UI responsiveness."""
    try:
        return min(float(response.headers.get("Retry-After", 0)), RETRY_AFTER_CAP_S)
    except (TypeError, ValueError):
        return 0.0


def _wait_for_slot():
    """Reserve the next global request slot (minimum interval between calls)."""
    global _last_request_at
    with _REQUEST_LOCK:
        now = time.monotonic()
        wait = max(0.0, _last_request_at + MIN_INTERVAL_S - now)
        _last_request_at = now + wait
    if wait > 0:
        time.sleep(wait)


def _cancel_sleep(seconds, cancel_event):
    """Sleep in small steps so cancellation stays responsive."""
    deadline = time.monotonic() + seconds
    while True:
        if cancel_event is not None and cancel_event.is_set():
            raise WeatherCancelled()
        left = deadline - time.monotonic()
        if left <= 0:
            return
        time.sleep(min(left, 0.2))


def _reason_from_response(response):
    """Terminal-only diagnostic from an error response."""
    try:
        return str(response.json().get("reason") or "")[:300]
    except ValueError:
        return response.text[:300]


def _request_payload(requests, params, cancel_event):
    """GET the archive endpoint with retries and exponential backoff."""
    last_message = "دریافت دادهٔ اقلیم از Open-Meteo ناموفق بود."
    with requests.Session() as session:
        for attempt in range(1, RETRY_ATTEMPTS + 1):
            if cancel_event is not None and cancel_event.is_set():
                raise WeatherCancelled()
            response = None
            _wait_for_slot()
            try:
                response = session.get(API_URL, params=params, timeout=REQUEST_TIMEOUT)
            except requests.Timeout:
                last_message = "زمان اتصال به Open-Meteo تمام شد."
            except requests.ConnectionError:
                last_message = (
                    "اتصال به Open-Meteo برقرار نشد. اتصال اینترنت را بررسی کنید."
                )
            except requests.RequestException:
                last_message = "خطای شبکه در دریافت دادهٔ اقلیم رخ داد."
            else:
                if response.status_code == 200:
                    try:
                        payload = response.json()
                    except ValueError:
                        raise WeatherError(
                            "پاسخ Open-Meteo خوانا نبود. دوباره تلاش کنید."
                        ) from None
                    if not isinstance(payload, dict):
                        raise WeatherError("پاسخ Open-Meteo ساختار مورد انتظار را نداشت.")
                    if payload.get("error"):
                        print(f"[erosion-weather] API error: {payload.get('reason')}")
                        raise WeatherError(
                            "Open-Meteo درخواست را نپذیرفت. سال یا مختصات گره را بررسی کنید."
                        )
                    return payload
                if response.status_code == 400:
                    print(f"[erosion-weather] HTTP 400: {_reason_from_response(response)}")
                    raise WeatherError(
                        "Open-Meteo درخواست را نپذیرفت. پارامترهای درخواست را بررسی کنید."
                    )
                if response.status_code == 429:
                    last_message = (
                        "Open-Meteo موقتاً درخواست‌ها را محدود کرده است. "
                        "کمی بعد دوباره تلاش کنید."
                    )
                elif 500 <= response.status_code < 600:
                    last_message = (
                        f"سرویس Open-Meteo موقتاً در دسترس نیست "
                        f"(کد {response.status_code})."
                    )
                else:
                    raise WeatherError(
                        f"Open-Meteo پاسخ نامنتظره داد (کد {response.status_code})."
                    )

            if attempt < RETRY_ATTEMPTS:
                delay = min(2 ** (attempt - 1), 8)
                if response is not None and response.status_code == 429:
                    delay = max(delay, _retry_after(response))
                _cancel_sleep(delay, cancel_event)
    raise WeatherError(last_message)


def _request_params(lat, lon, year):
    """Archive request for one ERA5 node and one complete year."""
    return {
        "latitude": lat,
        "longitude": lon,
        "start_date": f"{year}-01-01",
        "end_date": f"{year}-12-31",
        "hourly": "wind_speed_10m,temperature_2m,dew_point_2m",
        "wind_speed_unit": "ms",
        "timezone": "GMT",
        "models": "era5",
        "cell_selection": "nearest",
        "elevation": "nan",
    }


def _check_range(values, low, high, label, np):
    """Suspicious values mean the node is not trusted and must not be cached."""
    valid = values[~np.isnan(values)]
    if valid.size and (valid.min() < low or valid.max() > high):
        raise WeatherError(
            f"مقدار {label} بیرون از بازهٔ {low} تا {high} است؛ "
            "پاسخ گره مشکوک است و ذخیره نشد.",
            suspicious=True,
        )


def _verify_payload(payload, lat, lon, year, np):
    """Check hours, returned coordinates and physical ranges."""
    hourly = payload.get("hourly")
    if not isinstance(hourly, dict):
        raise WeatherError("پاسخ Open-Meteo بخش hourly نداشت.")
    times = hourly.get("time")
    wind = hourly.get("wind_speed_10m")
    temp = hourly.get("temperature_2m")
    dew = hourly.get("dew_point_2m")
    if not all(isinstance(values, list) for values in (times, wind, temp, dew)):
        raise WeatherError("پاسخ Open-Meteo یکی از سری‌های ساعتی را نداشت.")

    expected = (366 if calendar.isleap(year) else 365) * 24
    if len(times) != expected:
        raise WeatherError(
            f"تعداد ساعت‌های داده ({len(times)}) با {expected} ساعت "
            f"سال {year} برابر نیست."
        )
    if not (len(wind) == len(temp) == len(dew) == len(times)):
        raise WeatherError("طول سری‌های ساعتی پاسخ یکسان نیست.")

    start = datetime(year, 1, 1)
    for index, value in enumerate(times):
        if _parse_time(value) != start + timedelta(hours=index):
            raise WeatherError(
                "زمان‌های پاسخ ساعتی و پیوسته نیستند یا از ۱ ژانویه شروع نمی‌شوند."
            )

    returned_lat = _number(payload.get("latitude"))
    returned_lon = _number(payload.get("longitude"))
    if returned_lat is None or returned_lon is None:
        raise WeatherError(
            "مختصات گره در پاسخ Open-Meteo پیدا نشد.",
            suspicious=True,
        )
    if (
        abs(returned_lat - lat) > NODE_TOLERANCE_DEG
        or abs(returned_lon - lon) > NODE_TOLERANCE_DEG
    ):
        raise WeatherError(
            f"مختصات بازگشتی ({returned_lat:.3f}, {returned_lon:.3f}) با گرهٔ "
            f"درخواستی ({lat:.3f}, {lon:.3f}) بیش از ۰٫۰۵ درجه فاصله دارد.",
            suspicious=True,
        )

    wind_values = _float_array(wind, np)
    temp_values = _float_array(temp, np)
    dew_values = _float_array(dew, np)
    _check_range(wind_values, 0.0, 70.0, "سرعت باد", np)
    _check_range(temp_values, -60.0, 60.0, "دما", np)
    _check_range(dew_values, -60.0, 60.0, "نقطهٔ شبنم", np)
    return wind_values, temp_values, dew_values, {
        "lat": returned_lat,
        "lon": returned_lon,
    }


# ---------------------------------------------------------------------- cache
def _cache_path(lat, lon, year, cache_dir=None):
    folder = Path(cache_dir) if cache_dir else CACHE_DIR
    name = f"climate_{int(year)}_{lat:.2f}_{lon:.2f}.json"
    return folder / name


def _cache_read(path, lat, lon, year):
    """Return a verified cache payload or None."""
    try:
        with path.open("r", encoding="utf-8") as handle:
            payload = json.load(handle)
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    if payload.get("cache_version") != CACHE_VERSION:
        return None
    if payload.get("year") != int(year):
        return None
    requested = payload.get("requested")
    if not isinstance(requested, dict):
        return None
    cached_lat = _number(requested.get("lat"))
    cached_lon = _number(requested.get("lon"))
    if cached_lat is None or cached_lon is None:
        return None
    if abs(cached_lat - lat) > 1e-6 or abs(cached_lon - lon) > 1e-6:
        return None
    features = payload.get("features")
    if not isinstance(features, dict):
        return None
    for name in CLIMATE_FEATURES:
        if _number(features.get(name)) is None:
            return None
    return payload


def _cache_write(path, payload):
    """Atomic write; a failed cache never breaks the request."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        with tmp.open("w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False)
        os.replace(tmp, path)
    except OSError:
        traceback.print_exc()


# --------------------------------------------------------------------- nodes
def climate_nodes_for_cells(cells):
    """Sorted unique ERA5 nodes needed by the four corners of every cell."""
    if not isinstance(cells, (list, tuple)) or not cells:
        raise WeatherError("حداقل یک مربع برای محاسبهٔ اقلیم لازم است.")
    nodes = set()
    for cell in cells:
        lat, lon = _cell_center(cell)
        lat_0 = math.floor(lat / NODE_STEP) * NODE_STEP
        lon_0 = math.floor(lon / NODE_STEP) * NODE_STEP
        for lat_offset in (0.0, NODE_STEP):
            for lon_offset in (0.0, NODE_STEP):
                nodes.add(_node_key(lat_0 + lat_offset, lon_0 + lon_offset))
    return sorted(nodes)


def cell_weather_nodes(lat, lon):
    """The four ERA5 nodes blended into one cell centre (provenance)."""
    return [
        [node_lat, node_lon]
        for (node_lat, node_lon), _weight in _node_weights(
            float(lat), float(lon)
        )
    ]


def fetch_node(lat, lon, year, cache_dir=None, cancel_event=None):
    """Fetch (or read from cache) one ERA5 node and return the 7 features."""
    try:
        lat = _quarter(lat, "عرض گره")
        lon = _quarter(lon, "طول گره")
        checked = validate_year(year)
        if not checked["ok"]:
            return {"ok": False, "message_fa": checked["message_fa"]}
        year = checked["year"]
        path = _cache_path(lat, lon, year, cache_dir)
        cached = _cache_read(path, lat, lon, year)
        if cached is not None:
            return {
                "ok": True,
                "from_cache": True,
                "node": {"lat": lat, "lon": lon},
                "returned": cached.get("returned"),
                "year": year,
                "features": cached["features"],
                "n_hours": cached.get("n_hours"),
                "n_missing": cached.get("n_missing"),
                "fetched_at": cached.get("fetched_at"),
                "warnings_fa": [],
            }

        if cancel_event is not None and cancel_event.is_set():
            raise WeatherCancelled()
        np = _require_numpy()
        requests = _require_requests()
        payload = _request_payload(
            requests, _request_params(lat, lon, year), cancel_event
        )
        wind, temp, dew, returned = _verify_payload(payload, lat, lon, year, np)
        result = climate_features_from_hourly(
            payload["hourly"]["time"], wind, temp, dew, year
        )
        if not result["ok"]:
            return {"ok": False, "message_fa": result["message_fa"]}

        record = {
            "cache_version": CACHE_VERSION,
            "year": year,
            "requested": {"lat": lat, "lon": lon},
            "returned": returned,
            "features": result["features"],
            "n_hours": result["n_hours"],
            "n_missing": result["n_missing"],
            "fetched_at": _now_iso(),
        }
        _cache_write(path, record)
        return {
            "ok": True,
            "from_cache": False,
            "node": {"lat": lat, "lon": lon},
            "returned": returned,
            "year": year,
            "features": result["features"],
            "n_hours": result["n_hours"],
            "n_missing": result["n_missing"],
            "fetched_at": record["fetched_at"],
            "warnings_fa": result["warnings_fa"],
        }
    except WeatherCancelled:
        return {"ok": False, "cancelled": True, "message_fa": "دریافت داده لغو شد."}
    except WeatherError as exc:
        if exc.suspicious:
            print(
                f"[erosion-weather] suspicious node {lat:.2f},{lon:.2f}: "
                f"{exc.message_fa}"
            )
        return {
            "ok": False,
            "suspicious": bool(exc.suspicious),
            "message_fa": exc.message_fa,
        }
    except Exception as exc:
        traceback.print_exc()
        return {
            "ok": False,
            "message_fa": f"دریافت اقلیم ناموفق بود: {type(exc).__name__}: {exc}",
        }


# ------------------------------------------------------------------ provider
class OpenMeteoClimateProvider(FeatureProvider):
    """Climate features for parcel cells, with a per-node disk cache."""

    def __init__(self, cache_dir=None):
        self.cache_dir = Path(cache_dir) if cache_dir else CACHE_DIR

    def plan(self, cells, year=None):
        """List the ERA5 nodes and an approximate request weight."""
        checked = validate_year(year)
        if not checked["ok"]:
            return {
                "ok": False,
                "message_fa": checked["message_fa"],
                "errors_fa": [checked["message_fa"]],
                "year": None,
                "n_nodes": 0,
                "nodes": [],
                "approx_weight": 0.0,
            }
        year = checked["year"]
        try:
            nodes = climate_nodes_for_cells(cells)
        except WeatherError as exc:
            return {
                "ok": False,
                "message_fa": exc.message_fa,
                "errors_fa": [exc.message_fa],
                "year": year,
                "n_nodes": 0,
                "nodes": [],
                "approx_weight": 0.0,
            }

        if len(nodes) > MAX_NODES:
            message = (
                f"تعداد گره‌های اقلیم ({len(nodes)}) از سقف {MAX_NODES} بیشتر است؛ "
                "زمین کوچک‌تری انتخاب کنید یا اندازهٔ مربع را بزرگ‌تر کنید."
            )
            return {
                "ok": False,
                "message_fa": message,
                "errors_fa": [message],
                "year": year,
                "n_nodes": len(nodes),
                "nodes": [],
                "approx_weight": 0.0,
            }

        days = 366 if calendar.isleap(year) else 365
        approx_weight = round(len(nodes) * (days / 14.0) * (3.0 / 10.0), 2)
        warnings = list(checked["warnings_fa"])
        if approx_weight > LARGE_RUN_WEIGHT:
            warnings.append(
                f"حجم تقریبی این اجرا ({approx_weight}) زیاد است و ممکن است "
                "به سقف درخواست‌های Open-Meteo بخورد."
            )
        return {
            "ok": True,
            "year": year,
            "n_nodes": len(nodes),
            "nodes": [[lat, lon] for lat, lon in nodes],
            "approx_weight": approx_weight,
            "approx_note_fa": APPROX_NOTE_FA,
            "warnings_fa": warnings,
        }

    def fetch(self, cells, year=None, progress_cb=None, cancel_event=None):
        """Fetch nodes sequentially, then interpolate every cell centre."""
        plan = self.plan(cells, year)
        if not plan["ok"]:
            return {
                "ok": False,
                "message_fa": plan["message_fa"],
                "errors_fa": plan.get("errors_fa", []),
                "year": plan.get("year"),
                "features": {},
                "cell_errors": {},
                "nodes": {},
                "n_from_cache": 0,
                "warnings_fa": [],
                "attribution": ATTRIBUTION,
                "cancelled": False,
            }

        year = plan["year"]
        total = plan["n_nodes"]
        node_features = {}
        node_info = {}
        n_from_cache = 0
        nodes_with_missing = 0

        for done, (lat, lon) in enumerate(plan["nodes"], start=1):
            if cancel_event is not None and cancel_event.is_set():
                return {
                    "ok": False,
                    "cancelled": True,
                    "message_fa": "دریافت دادهٔ اقلیم لغو شد.",
                    "features": {},
                    "cell_errors": {},
                    "nodes": node_info,
                    "n_from_cache": n_from_cache,
                    "warnings_fa": [],
                    "attribution": ATTRIBUTION,
                }
            info = fetch_node(
                lat,
                lon,
                year,
                cache_dir=self.cache_dir,
                cancel_event=cancel_event,
            )
            if info.get("cancelled"):
                return {
                    "ok": False,
                    "cancelled": True,
                    "message_fa": info["message_fa"],
                    "features": {},
                    "cell_errors": {},
                    "nodes": node_info,
                    "n_from_cache": n_from_cache,
                    "warnings_fa": [],
                    "attribution": ATTRIBUTION,
                }

            key = _node_key(lat, lon)
            label = f"{lat:.2f},{lon:.2f}"
            node_info[label] = {
                "ok": bool(info.get("ok")),
                "from_cache": bool(info.get("from_cache")),
                "suspicious": bool(info.get("suspicious")),
                "returned": info.get("returned"),
                "n_missing": info.get("n_missing"),
                "message_fa": info.get("message_fa"),
            }
            if info.get("ok"):
                node_features[key] = info["features"]
                if info.get("from_cache"):
                    n_from_cache += 1
                if (info.get("n_missing") or 0) > 0:
                    nodes_with_missing += 1

            if progress_cb is not None:
                try:
                    progress_cb(done, total, {"lat": lat, "lon": lon})
                except Exception:
                    traceback.print_exc()

        features = {}
        cell_errors = {}
        for index, cell in enumerate(cells):
            cell_id = "cell_%d" % index
            if isinstance(cell, dict) and cell.get("id") not in (None, ""):
                cell_id = str(cell["id"])
            try:
                lat, lon = _cell_center(cell)
            except WeatherError as exc:
                cell_errors[cell_id] = exc.message_fa
                continue
            values, missing = _interpolate(lat, lon, node_features)
            if missing:
                points = "، ".join(f"({a:.2f}, {b:.2f})" for a, b in missing)
                cell_errors[cell_id] = (
                    "دادهٔ اقلیم این مربع کامل نیست؛ گره‌های دریافتنشده: " + points
                )
            else:
                features[cell_id] = values

        warnings = list(plan["warnings_fa"])
        if nodes_with_missing:
            warnings.append(
                f"{nodes_with_missing} گره ساعت‌های خالی داشتند؛ "
                "آمار با ساعت‌های موجود محاسبه شد."
            )
        failed = total - len(node_features)
        if failed:
            warnings.append(
                f"{failed} گرهٔ اقلیم دریافت نشد؛ فقط مربع‌های وابسته خطا گرفتند."
            )
        return {
            "ok": bool(features),
            "year": year,
            "message_fa": (
                "دادهٔ اقلیم همهٔ مربع‌ها آماده است."
                if not cell_errors
                else "برای بخشی از مربع‌ها دادهٔ اقلیم کامل نشد."
            ),
            "features": features,
            "cell_errors": cell_errors,
            "nodes": node_info,
            "n_from_cache": n_from_cache,
            "warnings_fa": warnings,
            "attribution": ATTRIBUTION,
            "cancelled": False,
        }

    def get_features(self, lat, lon, year=None):
        """Single-point form required by FeatureProvider."""
        cell = {"id": "cell", "center": {"lat": lat, "lon": lon}}
        result = self.fetch([cell], year)
        if not result["ok"]:
            message = result.get("message_fa") or "دریافت اقلیم ناموفق بود."
            raise WeatherError(message)
        return result["features"]["cell"]


# ------------------------------------------------------------ bridge handler
@expose
def weather_plan(cells, year=None):
    """Plan the ERA5 node fetches for the parcel cells."""
    try:
        return OpenMeteoClimateProvider().plan(cells, year)
    except Exception as exc:
        traceback.print_exc()
        message = f"برنامهٔ اقلیم ناموفق بود: {type(exc).__name__}: {exc}"
        return {
            "ok": False,
            "message_fa": message,
            "errors_fa": [message],
            "year": None,
            "n_nodes": 0,
            "nodes": [],
            "approx_weight": 0.0,
        }
