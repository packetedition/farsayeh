"""SoilGrids soil features for the erosion map (250 m, raw units).

The model's eight soil features are the mean of the native 250 m SoilGrids
pixels inside each parcel cell, in raw SoilGrids units. This module reproduces
that with one GDAL warp per tile: the VRTs are read at native resolution and
averaged onto the local square grid of the parcel frame (overviews disabled,
exactly like ``gdalwarp -r average -ovr NONE``).

Tiles are fetched one at a time so the map can colour progressively. Raw tile
arrays are cached as .npy per layer under src/cache/erosion/soil/; a failed
tile is never cached. Each layer's large VRT index is downloaded once and kept
locally with /vsicurl/ sources, so a dropped connection cannot break every
tile open.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import time
import traceback
from pathlib import Path

from bridge import expose
from module import erosion_spec as spec
from module.erosion_providers import FeatureProvider

ROOT = Path(__file__).resolve().parent.parent
CACHE_DIR = ROOT / "cache" / "erosion" / "soil"
VRT_DIR = CACHE_DIR / "vrt"

BASE_URL = "https://files.isric.org/soilgrids/latest/data"
SOURCE_VERSION = "soilgrids-latest"
VRT_ATTEMPTS = 3
_SOURCE_RE = re.compile(
    r'<SourceFilename relativeToVRT="1">([^<]+)</SourceFilename>'
)

SOIL_FEATURES = ["bdod", "cec", "cfvo", "clay", "ocs", "sand", "silt", "soc"]

# Training used depth 0-5 cm for every layer except organic carbon (0-30 cm).
LAYER_PATHS = {
    "bdod": "bdod/bdod_0-5cm_mean.vrt",
    "cec": "cec/cec_0-5cm_mean.vrt",
    "cfvo": "cfvo/cfvo_0-5cm_mean.vrt",
    "clay": "clay/clay_0-5cm_mean.vrt",
    "ocs": "ocs/ocs_0-30cm_mean.vrt",
    "sand": "sand/sand_0-5cm_mean.vrt",
    "silt": "silt/silt_0-5cm_mean.vrt",
    "soc": "soc/soc_0-5cm_mean.vrt",
}

# Generous physical bounds per layer; outside them the value is suspicious.
SANITY_RANGES = {
    "bdod": (30.0, 250.0),
    "cec": (0.0, 1500.0),
    "cfvo": (0.0, 1000.0),
    "clay": (0.0, 1000.0),
    "ocs": (0.0, 500.0),
    "sand": (0.0, 1000.0),
    "silt": (0.0, 1000.0),
    "soc": (0.0, 10000.0),
}

TEXTURE_SUM_LIMIT = 50.0
MAX_ATTEMPTS = 3

GDAL_OPTIONS = {
    "GDAL_DISABLE_READDIR_ON_OPEN": "EMPTY_DIR",
    "CPL_VSIL_CURL_ALLOWED_EXTENSIONS": ".vrt,.tif",
    "GDAL_HTTP_MAX_RETRY": "5",
    "GDAL_HTTP_RETRY_DELAY": "3",
    "GDAL_HTTP_TIMEOUT": "60",
    "VSI_CACHE": "TRUE",
}

ATTRIBUTION = (
    "SoilGrids 2.0 (c) ISRIC - World Soil Information, CC BY 4.0"
)

PIP_RASTERIO = "pip install rasterio"
PIP_PYPROJ = "pip install pyproj"

RASTERIO_ERROR_FA = (
    "برای خواندن دادهٔ خاک به کتابخانهٔ rasterio نیاز است. "
    "در ترمینال این فرمان را اجرا کنید: " + PIP_RASTERIO
)
PYPROJ_ERROR_FA = (
    "برای تبدیل شبکهٔ زمین به دستگاه محلی به کتابخانهٔ pyproj نیاز است. "
    "در ترمینال این فرمان را اجرا کنید: " + PIP_PYPROJ
)

LABELS = {item["name"]: item["label_fa"] for item in spec.FEATURES}


class SoilError(Exception):
    """A failure with a Persian message ready for the bridge."""

    def __init__(self, message_fa):
        super().__init__(message_fa)
        self.message_fa = message_fa


class SoilCancelled(Exception):
    """Raised when the caller sets the cancel event."""


# ------------------------------------------------------------------- helpers
def _number(value):
    """Parse a finite float; None for anything else."""
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _integer(value):
    """Parse an integer index; None for anything else."""
    number = _number(value)
    if number is None or number != int(number):
        return None
    return int(number)


def _require_numpy():
    try:
        import numpy as np
    except ImportError:
        raise SoilError(
            "کتابخانهٔ numpy نصب نیست. در ترمینال این فرمان را اجرا کنید: "
            "pip install numpy"
        ) from None
    return np


def _require_rasterio():
    try:
        import rasterio
        from rasterio.warp import Resampling, reproject, transform_bounds
    except ImportError:
        raise SoilError(RASTERIO_ERROR_FA) from None
    return rasterio, reproject, transform_bounds, Resampling


def _require_crs():
    try:
        from pyproj import CRS
    except ImportError:
        raise SoilError(PYPROJ_ERROR_FA) from None
    return CRS


def _cancel_check(cancel_event):
    if cancel_event is not None and cancel_event.is_set():
        raise SoilCancelled()


def _frame_info(frame):
    """Read and validate the frame dict produced by step 1."""
    if not isinstance(frame, dict):
        raise SoilError("قاب شبکه (frame) معتبر نیست.")
    proj4 = frame.get("proj4")
    if not isinstance(proj4, str) or "+proj=" not in proj4:
        raise SoilError("رشتهٔ دستگاه مختصات محلی (proj4) معتبر نیست.")
    x_min = _number(frame.get("x_min"))
    y_max = _number(frame.get("y_max"))
    size = _number(frame.get("cell_size_m"))
    n_rows = _integer(frame.get("n_rows"))
    n_cols = _integer(frame.get("n_cols"))
    if x_min is None or y_max is None:
        raise SoilError("مبدأ شبکه (x_min یا y_max) معتبر نیست.")
    if size is None or size <= 0:
        raise SoilError("اندازهٔ مربع در قاب شبکه معتبر نیست.")
    if n_rows is None or n_cols is None or n_rows < 1 or n_cols < 1:
        raise SoilError("تعداد ردیف یا ستون قاب شبکه معتبر نیست.")
    return {
        "proj4": proj4,
        "x_min": x_min,
        "y_max": y_max,
        "size": size,
        "n_rows": n_rows,
        "n_cols": n_cols,
    }


def _tile_info(tile):
    """Read and validate one tile from plan_tiles."""
    if not isinstance(tile, dict):
        raise SoilError("کاشی خاک معتبر نیست.")
    values = {}
    for key in ("row0", "row1", "col0", "col1"):
        number = _integer(tile.get(key))
        if number is None or number < 0:
            raise SoilError("محدودهٔ ردیف/ستون کاشی معتبر نیست.")
        values[key] = number
    if values["row1"] < values["row0"] or values["col1"] < values["col0"]:
        raise SoilError("محدودهٔ کاشی برعکس است.")

    cells = tile.get("cells")
    if not isinstance(cells, (list, tuple)) or not cells:
        raise SoilError("فهرست سلول‌های کاشی خالی یا نامعتبر است.")
    cleaned = []
    for cell in cells:
        if not isinstance(cell, dict):
            raise SoilError("یکی از سلول‌های کاشی معتبر نیست.")
        cell_id = cell.get("id")
        row = _integer(cell.get("row"))
        col = _integer(cell.get("col"))
        if not isinstance(cell_id, str) or not cell_id:
            raise SoilError("شناسهٔ یکی از سلول‌های کاشی معتبر نیست.")
        if row is None or col is None:
            raise SoilError("ردیف یا ستون یکی از سلول‌های کاشی معتبر نیست.")
        if not (values["row0"] <= row <= values["row1"]):
            raise SoilError("سلولی بیرون از محدودهٔ ردیف کاشی است.")
        if not (values["col0"] <= col <= values["col1"]):
            raise SoilError("سلولی بیرون از محدودهٔ ستون کاشی است.")
        cleaned.append({"id": cell_id, "row": row, "col": col})
    return values, cleaned


def _absolute_sources(text, name):
    """Point the VRT's relative tiles at /vsicurl/ so the copy stays local."""
    folder = Path(LAYER_PATHS[name]).parent.as_posix()
    base = f"{BASE_URL}/{folder}"

    def replace(match):
        relative = match.group(1)
        path = relative[2:] if relative.startswith("./") else relative
        return (
            '<SourceFilename relativeToVRT="0">'
            f"/vsicurl/{base}/{path}"
            "</SourceFilename>"
        )

    return _SOURCE_RE.sub(replace, text)


def _download_vrt(name, path):
    """Download one VRT once; a local copy avoids re-fetching it per tile."""
    try:
        import requests
    except ImportError:
        raise SoilError(
            "کتابخانهٔ requests نصب نیست. در ترمینال این فرمان را اجرا کنید: "
            "pip install requests"
        ) from None
    url = f"{BASE_URL}/{LAYER_PATHS[name]}"
    message = ""
    for attempt in range(1, VRT_ATTEMPTS + 1):
        try:
            response = requests.get(url, timeout=(10, 120))
            response.raise_for_status()
            text = response.text
            if "<VRTDataset" not in text or "</VRTDataset>" not in text:
                raise ValueError("پاسخ سرور یک VRT کامل نبود.")
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
            tmp.write_text(_absolute_sources(text, name), encoding="utf-8")
            os.replace(tmp, path)
            return
        except Exception as exc:
            message = f"{type(exc).__name__}: {exc}"
            if attempt < VRT_ATTEMPTS:
                time.sleep(attempt)
    raise SoilError(
        f"دریافت فهرست لایهٔ {LABELS.get(name, name)} از SoilGrids ناموفق بود "
        f"({message})."
    )


def _layer_source(name):
    """Path of the local VRT mirror, downloaded on first use."""
    path = VRT_DIR / f"{name}.vrt"
    if not path.is_file():
        _download_vrt(name, path)
    return str(path)


def _gdal_message(exc, name):
    """Translate a GDAL/rasterio failure into a short Persian message."""
    text = str(exc)
    lower = text.lower()
    label = LABELS.get(name, name)
    if "timed out" in lower or "timeout" in lower:
        return f"زمان اتصال به سرور SoilGrids برای لایهٔ {label} تمام شد."
    if (
        "connection" in lower
        or "could not resolve" in lower
        or "network" in lower
        or "failed to open" in lower
    ):
        return (
            f"اتصال به سرور SoilGrids برای لایهٔ {label} برقرار نشد. "
            "اتصال اینترنت را بررسی کنید."
        )
    if "403" in lower or "401" in lower:
        return f"سرور SoilGrids دسترسی به لایهٔ {label} را رد کرد."
    if "404" in lower:
        return f"لایهٔ {label} در سرور SoilGrids پیدا نشد."
    if "cannot read" in lower or "i/o error" in lower:
        return (
            f"خواندن دادهٔ لایهٔ {label} از سرور SoilGrids ناقص ماند؛ "
            "اتصال را بررسی کنید و دوباره تلاش کنید."
        )
    if "nodata" in lower:
        return f"لایهٔ {label} مقدار nodata ندارد؛ خواندن مطمئن نیست."
    return f"خواندن لایهٔ {label} ناموفق بود: {text[:160]}"


# --------------------------------------------------------------------- cache
def _cache_key(frame, row0, col0, height, width, name):
    """Stable hash of the source request and the destination grid."""
    raw = json.dumps(
        {
            "source": SOURCE_VERSION,
            "proj4": frame["proj4"],
            "x_min": frame["x_min"] + col0 * frame["size"],
            "y_max": frame["y_max"] - row0 * frame["size"],
            "cell_size_m": frame["size"],
            "height": height,
            "width": width,
            "layer": name,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:20]


def _cache_path(folder, key):
    return folder / f"soil_{key}.npy"


def _cache_read(path, shape, np):
    """Load a cached tile array when it matches the expected shape."""
    try:
        array = np.load(path, allow_pickle=False)
    except (OSError, ValueError):
        return None
    if array.dtype != np.float32 or array.shape != shape:
        return None
    return array


def _cache_write(path, array, np):
    """Atomic .npy write; a cache failure never breaks the tile."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        with tmp.open("wb") as handle:
            np.save(handle, array.astype("float32", copy=False))
        os.replace(tmp, path)
    except OSError:
        traceback.print_exc()


# ------------------------------------------------------------------- reading
def _read_layer(
    rasterio_modules,
    np,
    dst_crs,
    name,
    dst_transform,
    width,
    height,
):
    """Warp one native-resolution SoilGrids layer onto a tile grid."""
    rasterio, reproject, transform_bounds, Resampling = rasterio_modules
    from rasterio.windows import Window

    destination = np.full((height, width), np.nan, dtype=np.float32)
    dst_left = dst_transform.c
    dst_top = dst_transform.f
    dst_right = dst_left + width * dst_transform.a
    dst_bottom = dst_top + height * dst_transform.e

    with rasterio.Env(**GDAL_OPTIONS):
        with rasterio.open(_layer_source(name)) as source:
            if source.nodata is None:
                raise SoilError(
                    f"لایهٔ {LABELS.get(name, name)} مقدار nodata ندارد؛ "
                    "خواندن مطمئن نیست."
                )
            left, bottom, right, top = transform_bounds(
                dst_crs, source.crs, dst_left, dst_bottom, dst_right, dst_top
            )
            window = source.window(left, bottom, right, top)
            window = window.round_offsets(op="floor").round_lengths(op="ceil")
            col_off = max(0, int(window.col_off))
            row_off = max(0, int(window.row_off))
            col_end = min(source.width, int(window.col_off + window.width))
            row_end = min(source.height, int(window.row_off + window.height))
            if col_end <= col_off or row_end <= row_off:
                return destination
            window = Window(col_off, row_off, col_end - col_off, row_end - row_off)
            data = source.read(1, window=window)
            reproject(
                source=data,
                destination=destination,
                src_transform=source.window_transform(window),
                src_crs=source.crs,
                src_nodata=source.nodata,
                dst_transform=dst_transform,
                dst_crs=dst_crs,
                dst_nodata=np.nan,
                resampling=Resampling.average,
            )
    return destination


def _load_layer(
    rasterio_modules,
    np,
    dst_crs,
    frame,
    row0,
    col0,
    height,
    width,
    name,
    folder,
):
    """Read one layer tile from cache or from the network, with retries."""
    key = _cache_key(frame, row0, col0, height, width, name)
    path = _cache_path(folder, key)
    cached = _cache_read(path, (height, width), np)
    if cached is not None:
        return cached, True

    from rasterio.transform import from_origin

    dst_transform = from_origin(
        frame["x_min"] + col0 * frame["size"],
        frame["y_max"] - row0 * frame["size"],
        frame["size"],
        frame["size"],
    )
    message = ""
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            array = _read_layer(
                rasterio_modules,
                np,
                dst_crs,
                name,
                dst_transform,
                width,
                height,
            )
        except SoilError:
            raise
        except Exception as exc:
            traceback.print_exc()
            message = _gdal_message(exc, name)
            if attempt < MAX_ATTEMPTS:
                time.sleep(attempt)
                continue
            raise SoilError(message) from None
        _cache_write(path, array, np)
        return array, False
    raise SoilError(message or "خواندن لایهٔ خاک ناموفق بود.")


# --------------------------------------------------------------------- plan
def plan_tiles(frame, cells, tile_side_m=4000):
    """Group included cells into square tiles, ordered from the centre out."""
    info = _frame_info(frame)
    if not isinstance(cells, (list, tuple)) or not cells:
        raise SoilError("حداقل یک مربع برای محاسبهٔ خاک لازم است.")
    side = _number(tile_side_m)
    if side is None or side <= 0:
        raise SoilError("اندازهٔ کاشی باید عددی مثبت باشد.")

    tile_cells = max(1, round(side / info["size"]))
    groups = {}
    for cell in cells:
        if not isinstance(cell, dict):
            raise SoilError("یکی از مربع‌ها معتبر نیست.")
        cell_id = cell.get("id")
        row = _integer(cell.get("row"))
        col = _integer(cell.get("col"))
        if not isinstance(cell_id, str) or not cell_id:
            raise SoilError("شناسهٔ یکی از مربع‌ها معتبر نیست.")
        if row is None or col is None or row < 0 or col < 0:
            raise SoilError("ردیف یا ستون یکی از مربع‌ها معتبر نیست.")
        if row >= info["n_rows"] or col >= info["n_cols"]:
            raise SoilError("مربعی بیرون از قاب شبکه است.")
        groups.setdefault((row // tile_cells, col // tile_cells), []).append(
            {"id": cell_id, "row": row, "col": col}
        )

    centre_row = (info["n_rows"] - 1) / 2.0
    centre_col = (info["n_cols"] - 1) / 2.0
    tiles = []
    for (tile_row, tile_col), tile_cells_list in groups.items():
        row0 = tile_row * tile_cells
        col0 = tile_col * tile_cells
        row1 = min(row0 + tile_cells - 1, info["n_rows"] - 1)
        col1 = min(col0 + tile_cells - 1, info["n_cols"] - 1)
        tile_cells_list.sort(key=lambda item: (item["row"], item["col"]))
        tiles.append(
            {
                "row0": row0,
                "row1": row1,
                "col0": col0,
                "col1": col1,
                "n_rows": row1 - row0 + 1,
                "n_cols": col1 - col0 + 1,
                "cell_ids": [item["id"] for item in tile_cells_list],
                "cells": tile_cells_list,
            }
        )

    tiles.sort(
        key=lambda tile: (
            (
                (tile["row0"] + tile["row1"] + 1) / 2.0 - centre_row
            )
            ** 2
            + (
                (tile["col0"] + tile["col1"] + 1) / 2.0 - centre_col
            )
            ** 2,
            tile["row0"],
            tile["col0"],
        )
    )
    for index, tile in enumerate(tiles):
        tile["index"] = index

    return {
        "ok": True,
        "errors_fa": [],
        "n_tiles": len(tiles),
        "tile_cells": tile_cells,
        "tiles": tiles,
        "attribution": ATTRIBUTION,
    }


# -------------------------------------------------------------------- tiles
def _sanity_warnings(values):
    """Soft checks on raw SoilGrids values, in Persian."""
    warnings = []
    for name in SOIL_FEATURES:
        low, high = SANITY_RANGES[name]
        value = values[name]
        if value < low or value > high:
            warnings.append(
                f"مقدار {LABELS.get(name, name)} ({value:.4g}) بیرون از بازهٔ "
                f"{low:g} تا {high:g} است."
            )
    texture = values["clay"] + values["sand"] + values["silt"]
    if abs(texture - 1000.0) > TEXTURE_SUM_LIMIT:
        warnings.append(
            f"مجموع رس، شن و سیلت {texture:.1f} است؛ باید نزدیک ۱۰۰۰ باشد."
        )
    return warnings


def _tile_failed(tile_index, cells, message):
    """Mark every cell of a failed tile with the same Persian error."""
    payload = {}
    for cell in cells:
        payload[cell["id"]] = {
            "features": None,
            "status": "error",
            "warnings_fa": [message],
        }
    return {
        "ok": False,
        "cancelled": False,
        "tile": tile_index,
        "cells": payload,
        "n_ok": 0,
        "n_no_soil_data": 0,
        "n_error": len(payload),
        "from_cache": False,
        "message_fa": message,
        "attribution": ATTRIBUTION,
    }


def fetch_tile(frame, tile, cancel_event=None, cache_dir=None):
    """Fetch (or read from cache) one tile and average it per cell."""
    tile_index = tile.get("index") if isinstance(tile, dict) else None
    cells = []
    try:
        info = _frame_info(frame)
        bounds, cells = _tile_info(tile)
        _cancel_check(cancel_event)
        np = _require_numpy()
        rasterio_modules = _require_rasterio()
        CRS = _require_crs()
        dst_crs = CRS.from_proj4(info["proj4"])
        folder = Path(cache_dir) if cache_dir else CACHE_DIR
        height = bounds["row1"] - bounds["row0"] + 1
        width = bounds["col1"] - bounds["col0"] + 1

        arrays = {}
        all_from_cache = True
        for name in SOIL_FEATURES:
            _cancel_check(cancel_event)
            array, from_cache = _load_layer(
                rasterio_modules,
                np,
                dst_crs,
                info,
                bounds["row0"],
                bounds["col0"],
                height,
                width,
                name,
                folder,
            )
            arrays[name] = array
            all_from_cache = all_from_cache and from_cache

        payload = {}
        n_ok = 0
        n_no_data = 0
        for cell in cells:
            row = cell["row"] - bounds["row0"]
            col = cell["col"] - bounds["col0"]
            values = {}
            for name in SOIL_FEATURES:
                value = float(arrays[name][row, col])
                if math.isnan(value):
                    values = None
                    break
                values[name] = value
            if values is None:
                payload[cell["id"]] = {
                    "features": None,
                    "status": "no_soil_data",
                    "warnings_fa": [
                        "برای این مربع دادهٔ خاک وجود ندارد (آب، سازه یا یخ)."
                    ],
                }
                n_no_data += 1
                continue
            payload[cell["id"]] = {
                "features": values,
                "status": "ok",
                "warnings_fa": _sanity_warnings(values),
            }
            n_ok += 1

        return {
            "ok": True,
            "cancelled": False,
            "tile": tile_index,
            "cells": payload,
            "n_ok": n_ok,
            "n_no_soil_data": n_no_data,
            "n_error": 0,
            "from_cache": all_from_cache,
            "message_fa": None,
            "attribution": ATTRIBUTION,
        }
    except SoilCancelled:
        return {
            "ok": False,
            "cancelled": True,
            "tile": tile_index,
            "cells": {},
            "n_ok": 0,
            "n_no_soil_data": 0,
            "n_error": len(cells),
            "from_cache": False,
            "message_fa": "دریافت دادهٔ خاک لغو شد.",
            "attribution": ATTRIBUTION,
        }
    except SoilError as exc:
        return _tile_failed(tile_index, cells, exc.message_fa)
    except Exception as exc:
        traceback.print_exc()
        return _tile_failed(
            tile_index,
            cells,
            f"دریافت دادهٔ خاک ناموفق بود: {type(exc).__name__}: {exc}",
        )


# ----------------------------------------------------------------- provider
class SoilGridsProvider(FeatureProvider):
    """SoilGrids 2.0 soil features for the parcel tiles."""

    def __init__(self, cache_dir=None):
        self.cache_dir = Path(cache_dir) if cache_dir else CACHE_DIR

    def plan(self, frame, cells, tile_side_m=4000):
        """Tiles of the included cells, ordered from the centre out."""
        try:
            return plan_tiles(frame, cells, tile_side_m)
        except SoilError as exc:
            message = exc.message_fa
        except Exception as exc:
            traceback.print_exc()
            message = f"برنامهٔ خاک ناموفق بود: {type(exc).__name__}: {exc}"
        return {
            "ok": False,
            "errors_fa": [message],
            "n_tiles": 0,
            "tile_cells": 0,
            "tiles": [],
            "attribution": ATTRIBUTION,
        }

    def fetch_tile(self, frame, tile, cancel_event=None):
        """One tile of per-cell soil features."""
        return fetch_tile(
            frame,
            tile,
            cancel_event=cancel_event,
            cache_dir=self.cache_dir,
        )

    def get_features(self, lat, lon, year=None):
        """Soil needs the parcel frame, so this single-point form is unused."""
        raise NotImplementedError(
            "SoilGridsProvider needs a parcel frame; use plan() and fetch_tile()."
        )


# ------------------------------------------------------------ bridge handler
@expose
def soil_plan(frame, cells, tile_side_m=4000):
    """Plan the soil tiles for the parcel cells (no network)."""
    try:
        return SoilGridsProvider().plan(frame, cells, tile_side_m)
    except Exception as exc:
        traceback.print_exc()
        message = f"برنامهٔ خاک ناموفق بود: {type(exc).__name__}: {exc}"
        return {
            "ok": False,
            "errors_fa": [message],
            "n_tiles": 0,
            "tile_cells": 0,
            "tiles": [],
            "attribution": ATTRIBUTION,
        }
