"""Full parcel analysis in a background thread, streamed to the page (step 4).

One run: validate the request, build the cell grid, fetch ERA5 climate, then walk
the soil tiles from the centre out and predict each tile's cells. Every event is
JSON-safe and pushed as ``erosion_analysis`` through the bridge SSE channel; the
UI of step 5 draws cells as their results arrive.

Only one run is active at a time; starting a new one cancels the previous one.
The last three runs stay in memory for cell details and CSV/GeoJSON export.

Streaming deliberately pauses STREAM_DELAY_S between chunks of a small run so
the colours appear one after another: this delay is purely visual.
"""

from __future__ import annotations

import collections
import csv
import io
import json
import math
import threading
import time
import traceback
import uuid

from bridge import expose, push
from module import erosion_model, erosion_parcel, erosion_soil, erosion_weather
from module import erosion_spec as spec
from module.log import logger

EVENT_NAME = "erosion_analysis"

STREAM_CHUNK = 12
STREAM_DELAY_S = 0.03
STREAM_CELL_LIMIT = 300
PUSH_INTERVAL_S = 0.1
MAX_RUN_SECONDS = 3600
RUN_HISTORY = 3

WEATHER_FEATURE_SET = set(erosion_weather.CLIMATE_FEATURES)
SOIL_FEATURE_SET = set(erosion_soil.SOIL_FEATURES)

MESSAGES = {
    "request": "درخواست تحلیل معتبر نیست.",
    "model": (
        "مدل آماده نیست؛ ابتدا وزن مدل را لود کنید و بررسی سلامت را اجرا کنید."
    ),
    "geometry": "زمین یا شبکهٔ مربع‌های آن معتبر نیست.",
    "weather_plan": "برنامهٔ اقلیم آماده نشد.",
    "soil_plan": "برنامهٔ خاک آماده نشد.",
    "no_weather": "دادهٔ اقلیم برای هیچ مربعی به دست نیامد؛ تحلیلی انجام نشد.",
    "no_cells": "هیچ مربعی برای تحلیل ساخته نشد.",
    "timeout": (
        "زمان مجاز اجرای تحلیل (# دقیقه) تمام شد؛ زمین یا اندازهٔ مربع کوچک‌تری "
        "انتخاب کنید."
    ),
    "cancelled": "تحلیل لغو شد.",
    "internal": "خطای داخلی در اجرای تحلیل رخ داد.",
    "started": "تحلیل در پس‌زمینه شروع شد.",
    "run_missing": "اجرای مورد نظر پیدا نشد یا از حافظه پاک شده است.",
    "cell_missing": "نتیجهٔ این مربع هنوز آماده نیست.",
    "export_empty": "این اجرا هنوز داده‌ای برای خروجی گرفتن ندارد.",
    "features_incomplete": "مقادیر ویژگی‌های این مربع کامل نیست.",
    "weather_cell": "دادهٔ اقلیم این مربع کامل نشد.",
    "soil_tile": "خواندن کاشی خاک ناموفق بود.",
    "model_cell": "پیش‌بینی این مربع انجام نشد.",
    "demo_warning": (
        "حالت نمایشی روشن است: ویژگی‌های اقلیم و خاک ساختگی و هموار هستند "
        "و فقط برای آزمایش نقشه‌اند. پیش‌بینی هنوز با مدل واقعی انجام می‌شود."
    ),
    "demo_badge": "دادهٔ نمایشی",
    "model_note": (
        "پیش‌بینی‌ها خروجی مدل تجربی فرسایش بادی است و اندازه‌گیری میدانی نیست."
    ),
    "no_soil_layer": "برای این مربع دادهٔ خاک وجود ندارد (آب، سازه یا یخ).",
}

_RUN_LOCK = threading.RLock()
_RUNS = collections.OrderedDict()
_ACTIVE = {"run": None}


class _Cancelled(Exception):
    """The cancel token was set."""


class _RunError(Exception):
    """A failure that becomes an error event with a Persian message."""

    def __init__(self, stage, message_fa):
        super().__init__(message_fa)
        self.stage = stage
        self.message_fa = message_fa


class _Run:
    """Everything one analysis keeps for streaming, details and export."""

    def __init__(self, run_id, request, demo):
        self.run_id = run_id
        self.request = request
        self.demo = demo
        self.cancel = threading.Event()
        self.timeout_hit = False
        self.started_at = time.monotonic()
        self.finished_at = None
        self.status = "running"
        self.error_fa = None
        self.last_push_at = 0.0
        self.cells = {}
        self.grid_cells = []
        self.areas = {}
        self.summary = None
        self.warnings = []
        self.n_cells = 0
        self.weather_from_cache = 0
        self.soil_from_cache = 0
        self.thread = None


def _log(level, message):
    logger(level, message, "erosion-pipeline")


def _emit(run, payload, force=True, throttle=False):
    """Push one event; stage progress is dropped, result batches stay ≤10/s."""
    body = {"run_id": run.run_id, **payload}
    if run.demo:
        body["demo"] = True
    now = time.monotonic()
    gap = now - run.last_push_at
    if not force and gap < PUSH_INTERVAL_S:
        return
    if throttle and gap < PUSH_INTERVAL_S:
        time.sleep(PUSH_INTERVAL_S - gap)
    run.last_push_at = time.monotonic()
    try:
        push(EVENT_NAME, body)
    except Exception:
        traceback.print_exc()


def _check(run):
    """Honour the time guard, then the cancel token."""
    elapsed = time.monotonic() - run.started_at
    if run.timeout_hit or elapsed > MAX_RUN_SECONDS:
        raise _RunError(
            "timeout", MESSAGES["timeout"].replace("#", str(MAX_RUN_SECONDS // 60))
        )
    if run.cancel.is_set():
        raise _Cancelled()


def _stage(run, stage, state, done=0, total=0, message_fa=""):
    _emit(
        run,
        {
            "type": "stage",
            "stage": stage,
            "state": state,
            "done": int(done),
            "total": int(total),
            "message_fa": message_fa,
        },
        force=state != "progress",
    )


# ------------------------------------------------------------------ request
def _parse_request(request):
    """Read the JS request and map it to the geometry arguments."""
    if not isinstance(request, dict):
        raise _RunError("request", MESSAGES["request"])
    vertices = request.get("vertices")
    if not isinstance(vertices, (list, tuple)) or not vertices:
        raise _RunError("request", "مختصات زمین (vertices) داده نشده است.")
    mode = str(request.get("mode") or "polygon")
    inclusion = str(request.get("inclusion") or "center")
    threshold = request.get("coverage_threshold")
    if threshold is None:
        threshold = request.get("threshold", 0.5)
    return {
        "vertices": vertices,
        "mode": mode,
        "cell_size_m": request.get("cell_size_m"),
        "n_parts": request.get("n_parts"),
        "inclusion": inclusion,
        "threshold": threshold,
        "year": request.get("year"),
    }


def _build_grid(parsed):
    """make_grid with the parsed request; raises a geometry error on failure."""
    grid = erosion_parcel.make_grid(
        parsed["vertices"],
        mode=parsed["mode"],
        cell_size_m=parsed["cell_size_m"],
        n_parts=parsed["n_parts"],
        inclusion=parsed["inclusion"],
        threshold=parsed["threshold"],
    )
    if not grid["ok"]:
        raise _RunError("geometry", "؛ ".join(grid["errors_fa"]) or MESSAGES["geometry"])
    if not grid["cells"]:
        raise _RunError("geometry", MESSAGES["no_cells"])
    return grid


def _slim_cells(cells):
    """Grid cells as the UI needs them, without the heavy result fields."""
    return [
        {
            "id": cell["id"],
            "row": cell["row"],
            "col": cell["col"],
            "corners": cell["corners"],
            "center": cell["center"],
            "area_ha": cell["area_ha"],
            "coverage": cell["coverage"],
        }
        for cell in cells
    ]


# ------------------------------------------------------------------- demo
def _range_pair(train_ranges, name):
    """Training range of one feature as two finite floats."""
    pair = None
    if isinstance(train_ranges, dict):
        pair = train_ranges.get(name)
    try:
        low, high = float(pair[0]), float(pair[1])
    except (TypeError, ValueError, IndexError):
        return 0.0, 1.0
    if not (math.isfinite(low) and math.isfinite(high)) or high <= low:
        return 0.0, 1.0
    return low, high


def _pick(train_ranges, name, fraction):
    """A value inside the training range at the given 0..1 position."""
    low, high = _range_pair(train_ranges, name)
    return low + min(1.0, max(0.0, fraction)) * (high - low)


def _wave(lat, lon, phase):
    """Smooth deterministic 0..1 field for demo mode."""
    value = 0.5 + 0.5 * math.sin(lat * 0.7 + lon * 1.3 + phase)
    value += 0.15 * math.sin(lat * 2.3 - lon * 3.7 + phase * 1.7)
    return min(1.0, max(0.0, value))


def _demo_climate(lat, lon, train_ranges):
    """Synthetic climate values inside the training ranges."""
    wind_mean = _pick(train_ranges, "wind_mean", 0.25 + 0.2 * _wave(lat, lon, 0.3))
    wind_p95 = max(
        wind_mean,
        _pick(train_ranges, "wind_p95", 0.6 + 0.2 * _wave(lat, lon, 1.1)),
    )
    frac_gt6 = _pick(train_ranges, "wind_frac_gt6", 0.2 + 0.3 * _wave(lat, lon, 2.0))
    frac_gt8 = min(
        frac_gt6, _pick(train_ranges, "wind_frac_gt8", 0.2 + 0.3 * _wave(lat, lon, 2.8))
    )
    return {
        "wind_mean": wind_mean,
        "wind_p95": wind_p95,
        "wind_frac_gt6": frac_gt6,
        "wind_frac_gt8": frac_gt8,
        "wind_jja": _pick(train_ranges, "wind_jja", 0.3 + 0.2 * _wave(lat, lon, 3.6)),
        "rh_mean": _pick(train_ranges, "rh_mean", 0.4 + 0.2 * _wave(lat, lon, 4.4)),
        "rh_jja": _pick(train_ranges, "rh_jja", 0.3 + 0.2 * _wave(lat, lon, 5.2)),
    }


def _demo_soil(lat, lon, train_ranges):
    """Synthetic soil values; texture only approximates a sum of 1000."""
    clay = _pick(train_ranges, "clay", 0.2 + 0.15 * _wave(lat, lon, 0.7))
    sand = _pick(train_ranges, "sand", 0.5 + 0.15 * _wave(lat, lon, 1.5))
    silt_low, silt_high = _range_pair(train_ranges, "silt")
    silt = min(silt_high, max(silt_low, 1000.0 - clay - sand))
    return {
        "bdod": _pick(train_ranges, "bdod", 0.3 + 0.2 * _wave(lat, lon, 6.0)),
        "cec": _pick(train_ranges, "cec", 0.3 + 0.2 * _wave(lat, lon, 6.8)),
        "cfvo": _pick(train_ranges, "cfvo", 0.2 + 0.2 * _wave(lat, lon, 7.6)),
        "clay": clay,
        "ocs": _pick(train_ranges, "ocs", 0.3 + 0.2 * _wave(lat, lon, 8.4)),
        "sand": sand,
        "silt": silt,
        "soc": _pick(train_ranges, "soc", 0.3 + 0.2 * _wave(lat, lon, 9.2)),
    }


class _DemoWeatherProvider:
    """Smooth synthetic climate; the real plan still gives the node count."""

    def __init__(self, train_ranges):
        self.real = erosion_weather.OpenMeteoClimateProvider()
        self.train_ranges = train_ranges

    def plan(self, cells, year=None):
        return self.real.plan(cells, year)

    def fetch(self, cells, year=None, progress_cb=None, cancel_event=None):
        features = {}
        total = len(cells)
        for index, cell in enumerate(cells):
            if cancel_event is not None and cancel_event.is_set():
                return {"ok": False, "cancelled": True, "features": {}}
            center = cell["center"]
            features[cell["id"]] = _demo_climate(
                float(center["lat"]), float(center["lon"]), self.train_ranges
            )
            if progress_cb is not None:
                progress_cb(index + 1, total, center)
        return {
            "ok": True,
            "cancelled": False,
            "features": features,
            "cell_errors": {},
            "nodes": {},
            "n_from_cache": 0,
            "warnings_fa": [],
            "attribution": erosion_weather.ATTRIBUTION,
        }


class _DemoSoilProvider:
    """Smooth synthetic soil; the real plan still gives the tiles."""

    def __init__(self, train_ranges):
        self.real = erosion_soil.SoilGridsProvider()
        self.train_ranges = train_ranges
        self.centers = {}

    def plan(self, frame, cells):
        self.centers = {cell["id"]: cell["center"] for cell in cells}
        return self.real.plan(frame, cells)

    def fetch_tile(self, frame, tile, cancel_event=None):
        if cancel_event is not None and cancel_event.is_set():
            return {"ok": False, "cancelled": True, "cells": {}, "from_cache": False}
        payload = {}
        for cell in tile["cells"]:
            center = self.centers[cell["id"]]
            payload[cell["id"]] = {
                "features": _demo_soil(
                    float(center["lat"]), float(center["lon"]), self.train_ranges
                ),
                "status": "ok",
                "warnings_fa": [],
            }
        return {
            "ok": True,
            "cancelled": False,
            "tile": tile.get("index"),
            "cells": payload,
            "n_ok": len(payload),
            "n_no_soil_data": 0,
            "n_error": 0,
            "from_cache": False,
            "message_fa": None,
            "attribution": erosion_soil.ATTRIBUTION,
        }


# ------------------------------------------------------------------ results
def _cell_status(
    cell_id, status, message_fa, provenance, warnings=None, features=None
):
    """A non-ok cell result with the full key set the UI expects."""
    return {
        "id": cell_id,
        "status": status,
        "message_fa": message_fa,
        "features": features,
        "pred_class": None,
        "pred_name_fa": None,
        "probabilities": None,
        "confidence": None,
        "expected_class": None,
        "risk_t": None,
        "color": None,
        "warnings_fa": list(warnings or [message_fa]),
        "out_of_range": [],
        "provenance": provenance,
    }


def _ok_cell(cell_id, features, prediction, provenance, warnings):
    """A predicted cell with raw features and model output."""
    return {
        "id": cell_id,
        "status": "ok",
        "message_fa": None,
        "features": features,
        "pred_class": prediction["pred_class"],
        "pred_name_fa": prediction["pred_name_fa"],
        "probabilities": prediction["probabilities"],
        "confidence": prediction["confidence"],
        "expected_class": prediction["expected_class"],
        "risk_t": prediction["risk_t"],
        "color": prediction["color"],
        "warnings_fa": warnings,
        "out_of_range": prediction["out_of_range"],
        "provenance": provenance,
    }


def _merge_features(soil, climate):
    """All 15 features in model order, or (None, missing names)."""
    values = {}
    missing = []
    for name in spec.FEATURE_NAMES:
        source = soil if name in SOIL_FEATURE_SET else climate
        value = source.get(name) if isinstance(source, dict) else None
        try:
            number = float(value)
        except (TypeError, ValueError):
            missing.append(name)
            continue
        if not math.isfinite(number):
            missing.append(name)
            continue
        values[name] = number
    return (values if not missing else None), missing


# ------------------------------------------------------------------ weather
def _fetch_weather(run, cells, plan):
    """Fetch the climate nodes with stage events; returns the per-cell features."""
    # Demo mode reports cells, not nodes, because it has no network requests.
    total = len(cells) if run.demo else int(plan.get("n_nodes") or 0)
    _stage(run, "weather", "start", 0, total, "دریافت دادهٔ اقلیم آغاز شد.")

    def progress(done, node_total, _node):
        if time.monotonic() - run.started_at > MAX_RUN_SECONDS:
            run.timeout_hit = True
            run.cancel.set()
        _stage(
            run,
            "weather",
            "progress",
            done,
            node_total,
            f"گرهٔ اقلیم {done} از {node_total}",
        )

    result = run.weather.fetch(
        cells, plan.get("year"), progress_cb=progress, cancel_event=run.cancel
    )
    _check(run)
    if result.get("cancelled"):
        raise _Cancelled()

    features = result.get("features") or {}
    errors = {
        str(key): str(value) for key, value in (result.get("cell_errors") or {}).items()
    }
    warnings = list(result.get("warnings_fa") or [])
    if features:
        _stage(
            run,
            "weather",
            "done",
            len(features),
            len(cells),
            "دادهٔ اقلیم آماده است.",
        )
    else:
        _stage(run, "weather", "error", 0, total, MESSAGES["no_weather"])
    return features, errors, int(result.get("n_from_cache") or 0), warnings


# --------------------------------------------------------------------- soil
def _stream_cells(run, tile_index, results):
    """Emit result batches; the delay on small runs is purely visual."""
    delay = STREAM_DELAY_S if run.n_cells <= STREAM_CELL_LIMIT else 0.0
    for start in range(0, len(results), STREAM_CHUNK):
        _check(run)
        if delay and start:
            time.sleep(delay)
        _emit(
            run,
            {
                "type": "cells",
                "tile": tile_index,
                "results": results[start:start + STREAM_CHUNK],
            },
            throttle=True,
        )


def _run_soil(run, cells, frame, soil_plan, climate, weather_errors):
    """Tile by tile: soil values, model prediction, streamed cell batches."""
    total_tiles = int(soil_plan.get("n_tiles") or 0)
    cells_by_id = {cell["id"]: cell for cell in cells}
    soil_from_cache = 0
    failed_tiles = 0
    processed = 0
    _stage(run, "soil", "start", 0, total_tiles, "خواندن خاک کاشی‌به‌کاشی آغاز شد.")
    _stage(run, "predict", "start", 0, run.n_cells, "پیش‌بینی آغاز شد.")

    for tile in soil_plan["tiles"]:
        _check(run)
        tile_index = tile.get("index")
        data = run.soil.fetch_tile(frame, tile, cancel_event=run.cancel)
        _check(run)
        if data.get("cancelled"):
            raise _Cancelled()
        if data.get("from_cache"):
            soil_from_cache += 1
        if not data.get("ok"):
            failed_tiles += 1

        results = []
        rows = []
        pending = []
        for cell_id in tile["cell_ids"]:
            cell = cells_by_id.get(cell_id) or {"center": {"lat": 0.0, "lon": 0.0}}
            provenance = _provenance(run, cell, tile_index)
            entry = (data.get("cells") or {}).get(cell_id)
            if not isinstance(entry, dict):
                message = data.get("message_fa") or MESSAGES["soil_tile"]
                results.append(_cell_status(cell_id, "soil_error", message, provenance))
                continue
            status = entry.get("status")
            if status == "error":
                message = "؛ ".join(entry.get("warnings_fa") or []) or MESSAGES["soil_tile"]
                results.append(_cell_status(cell_id, "soil_error", message, provenance))
                continue
            if status != "ok":
                results.append(
                    _cell_status(
                        cell_id,
                        "no_soil_data",
                        MESSAGES["no_soil_layer"],
                        provenance,
                        entry.get("warnings_fa"),
                    )
                )
                continue
            if cell_id in weather_errors or cell_id not in climate:
                message = weather_errors.get(cell_id, MESSAGES["weather_cell"])
                results.append(
                    _cell_status(cell_id, "weather_error", message, provenance)
                )
                continue

            features, missing = _merge_features(
                entry.get("features"), climate[cell_id]
            )
            if features is None:
                message = MESSAGES["features_incomplete"]
                if missing:
                    message += " ویژگی‌های غایب: " + "، ".join(missing)
                results.append(
                    _cell_status(cell_id, "model_error", message, provenance)
                )
                continue
            rows.append({**features, "id": cell_id})
            pending.append((len(results), cell_id, features, provenance, entry))
            results.append(None)

        if rows:
            batch = erosion_model.predict_batch(rows)
            if not batch.get("ok"):
                message = batch.get("message_fa") or MESSAGES["model_cell"]
                for index, cell_id, features, provenance, entry in pending:
                    results[index] = _cell_status(
                        cell_id,
                        "model_error",
                        message,
                        provenance,
                        features=features,
                    )
            else:
                by_id = {}
                for item in batch["results"]:
                    meta = item.get("meta") or {}
                    if meta.get("id"):
                        by_id[str(meta["id"])] = item
                for index, cell_id, features, provenance, entry in pending:
                    prediction = by_id.get(cell_id)
                    if not prediction or not prediction.get("ok"):
                        errors = (prediction or {}).get("errors_fa") or [
                            MESSAGES["model_cell"]
                        ]
                        results[index] = _cell_status(
                            cell_id,
                            "model_error",
                            "؛ ".join(errors),
                            provenance,
                            (prediction or {}).get("warnings_fa"),
                            features=features,
                        )
                        continue
                    warnings = list(entry.get("warnings_fa") or [])
                    warnings += list(prediction.get("warnings_fa") or [])
                    results[index] = _ok_cell(
                        cell_id, features, prediction, provenance, warnings
                    )

        with _RUN_LOCK:
            for result in results:
                if result is not None:
                    run.cells[result["id"]] = result
                    if result["status"] != "ok":
                        run.warnings.extend(result["warnings_fa"])

        processed += len(results)
        current = (tile_index + 1) if isinstance(tile_index, int) else processed
        _stage(
            run,
            "soil",
            "progress",
            current,
            total_tiles,
            f"کاشی {current} از {total_tiles} آماده شد.",
        )
        _stage(run, "predict", "progress", processed, run.n_cells)
        _stream_cells(run, tile_index, results)

    _stage(run, "soil", "done", total_tiles, total_tiles, "دادهٔ خاک آماده است.")
    _stage(run, "predict", "done", processed, run.n_cells, "پیش‌بینی تمام شد.")
    return soil_from_cache, failed_tiles


def _provenance(run, cell, tile_index):
    """Weather nodes and soil tile behind one cell."""
    if run.demo:
        return {"weather_nodes": [], "soil_tile": tile_index}
    center = cell.get("center") or {}
    try:
        nodes = erosion_weather.cell_weather_nodes(
            float(center.get("lat")), float(center.get("lon"))
        )
    except (TypeError, ValueError):
        nodes = []
    return {"weather_nodes": nodes, "soil_tile": tile_index}


# --------------------------------------------------------------------- done
def _summary(run):
    """Counts, areas, mean risk and cache hits for the done event."""
    counts = {name: 0 for name in spec.CLASS_NAMES_EN}
    areas = {name: 0.0 for name in spec.CLASS_NAMES_EN}
    n_ok = 0
    n_problem = 0
    risk_sum = 0.0
    with _RUN_LOCK:
        cells = list(run.cells.values())
    for cell in cells:
        if cell["status"] != "ok":
            n_problem += 1
            continue
        n_ok += 1
        name = spec.CLASS_NAMES_EN[int(cell["pred_class"])]
        counts[name] += 1
        areas[name] += float(run.areas.get(cell["id"], 0.0))
        risk_sum += float(cell["risk_t"])
    return {
        "counts_by_class": counts,
        "area_ha_by_class": {key: round(value, 4) for key, value in areas.items()},
        "n_ok": n_ok,
        "n_problem": n_problem,
        "mean_risk_t": round(risk_sum / n_ok, 4) if n_ok else None,
    }


def _attribution():
    return [
        erosion_weather.ATTRIBUTION,
        erosion_soil.ATTRIBUTION,
        MESSAGES["model_note"],
    ]


def _finish(run):
    """Emit the done event with the run summary."""
    summary = _summary(run)
    summary["elapsed_s"] = round(time.monotonic() - run.started_at, 1)
    summary["weather_nodes_from_cache"] = run.weather_from_cache
    summary["soil_tiles_from_cache"] = run.soil_from_cache
    run.summary = summary
    warnings = list(dict.fromkeys(run.warnings))
    _emit(
        run,
        {
            "type": "done",
            "summary": summary,
            "attribution_fa": _attribution(),
            "warnings_fa": warnings,
        },
    )


# ------------------------------------------------------------------- worker
def _execute(run):
    """The whole analysis, in order, with cancellation checks between steps."""
    status = erosion_model.erosion_get_status()
    if not status.get("ready"):
        raise _RunError(
            "model", MESSAGES["model"] + " " + str(status.get("message_fa") or "")
        )

    parsed = _parse_request(run.request)
    grid = _build_grid(parsed)
    cells = grid["cells"]
    frame = grid["frame"]
    run.n_cells = len(cells)
    run.grid_cells = _slim_cells(cells)
    run.areas = {cell["id"]: float(cell["area_ha"]) for cell in cells}
    run.warnings = list(grid.get("warnings_fa") or [])

    _emit(
        run,
        {
            "type": "grid",
            "parcel": grid["parcel"],
            "bbox_deg": grid["bbox_deg"],
            "cells": run.grid_cells,
        },
    )
    _check(run)

    _log(1, f"run {run.run_id}: {run.n_cells} cells, demo={run.demo}")
    weather_plan = run.weather.plan(cells, parsed["year"])
    if not weather_plan.get("ok"):
        errors = weather_plan.get("errors_fa") or [
            weather_plan.get("message_fa") or MESSAGES["weather_plan"]
        ]
        raise _RunError("weather", "؛ ".join(errors))
    _check(run)

    soil_plan = run.soil.plan(frame, cells)
    if not soil_plan.get("ok"):
        errors = soil_plan.get("errors_fa") or [MESSAGES["soil_plan"]]
        raise _RunError("soil", "؛ ".join(errors))

    plan_warnings = list(weather_plan.get("warnings_fa") or [])
    if run.demo:
        plan_warnings.append(MESSAGES["demo_warning"])
    run.warnings.extend(plan_warnings)
    _emit(
        run,
        {
            "type": "plan",
            "n_cells": run.n_cells,
            "n_weather_nodes": int(weather_plan.get("n_nodes") or 0),
            "n_soil_tiles": int(soil_plan.get("n_tiles") or 0),
            "approx_weather_weight": float(
                weather_plan.get("approx_weight") or 0.0
            ),
            "year": weather_plan.get("year"),
            "cell_size_m": grid["frame"]["cell_size_m"],
            "warnings_fa": plan_warnings,
            "scale_notes": list(grid.get("scale_notes") or []),
        },
    )
    _check(run)

    climate, weather_errors, weather_cache, weather_warnings = _fetch_weather(
        run, cells, weather_plan
    )
    run.weather_from_cache = weather_cache
    run.warnings.extend(weather_warnings)
    _check(run)

    if not climate:
        # No climate at all: skip soil and finish with weather_error cells.
        for cell in cells:
            result = _cell_status(
                cell["id"],
                "weather_error",
                weather_errors.get(cell["id"], MESSAGES["no_weather"]),
                _provenance(run, cell, None),
            )
            with _RUN_LOCK:
                run.cells[cell["id"]] = result
        _stream_cells(run, None, list(run.cells.values()))
        _finish(run)
        return

    run.soil_from_cache, failed_tiles = _run_soil(
        run, cells, frame, soil_plan, climate, weather_errors
    )
    if failed_tiles:
        run.warnings.append(f"{failed_tiles} کاشی خاک با خطا خوانده شد.")
    _check(run)
    _finish(run)


def _run_worker(run):
    """Thread entry: run, then report one terminal event."""
    try:
        _execute(run)
        run.status = "done"
        _log(1, f"run {run.run_id}: done")
    except _Cancelled:
        run.status = "cancelled"
        _log(1, f"run {run.run_id}: cancelled")
        _emit(run, {"type": "cancelled", "message_fa": MESSAGES["cancelled"]})
    except _RunError as exc:
        run.status = "error"
        run.error_fa = exc.message_fa
        _log(2, f"run {run.run_id}: {exc.stage}: {exc.message_fa}")
        _emit(
            run,
            {
                "type": "error",
                "stage": exc.stage,
                "message_fa": exc.message_fa,
            },
        )
    except Exception as exc:
        traceback.print_exc()
        run.status = "error"
        run.error_fa = MESSAGES["internal"]
        _log(3, f"run {run.run_id}: {type(exc).__name__}: {exc}")
        _emit(
            run,
            {
                "type": "error",
                "stage": "internal",
                "message_fa": MESSAGES["internal"] + f" ({type(exc).__name__})",
            },
        )
    finally:
        run.finished_at = time.monotonic()
        with _RUN_LOCK:
            if _ACTIVE.get("run") is run:
                _ACTIVE["run"] = None


# -------------------------------------------------------------------- bridge
def _estimate(request):
    """Cells, climate nodes and soil tiles for a request; no network."""
    try:
        parsed = _parse_request(request)
        grid = _build_grid(parsed)
    except _RunError as exc:
        return {
            "ok": False,
            "errors_fa": [exc.message_fa],
            "warnings_fa": [],
        }

    cells = grid["cells"]
    frame = grid["frame"]
    weather_plan = erosion_weather.OpenMeteoClimateProvider().plan(
        cells, parsed["year"]
    )
    soil_plan = erosion_soil.SoilGridsProvider().plan(frame, cells)
    errors = []
    if not weather_plan.get("ok"):
        errors.extend(
            weather_plan.get("errors_fa") or [MESSAGES["weather_plan"]]
        )
    if not soil_plan.get("ok"):
        errors.extend(soil_plan.get("errors_fa") or [MESSAGES["soil_plan"]])
    warnings = list(grid.get("warnings_fa") or [])
    warnings.extend(weather_plan.get("warnings_fa") or [])
    try:
        model_ready = bool(erosion_model.erosion_get_status().get("ready"))
        demo = bool(erosion_model.get_settings().get("analysis_demo_mode"))
    except Exception:
        model_ready, demo = False, False
    return {
        "ok": not errors,
        "errors_fa": errors,
        "n_cells": len(cells),
        "n_weather_nodes": int(weather_plan.get("n_nodes") or 0),
        "n_soil_tiles": int(soil_plan.get("n_tiles") or 0),
        "approx_weather_weight": float(weather_plan.get("approx_weight") or 0.0),
        "year": weather_plan.get("year"),
        "cell_size_m": frame["cell_size_m"],
        "warnings_fa": warnings,
        "scale_notes": list(grid.get("scale_notes") or []),
        "model_ready": model_ready,
        "demo": demo,
    }


@expose
def analysis_estimate(request):
    """Bridge wrapper: every failure becomes a Persian error payload."""
    try:
        return _estimate(request)
    except Exception as exc:
        traceback.print_exc()
        return {
            "ok": False,
            "errors_fa": [f"برآورد تحلیل ناموفق بود: {type(exc).__name__}: {exc}"],
            "warnings_fa": [],
        }


@expose
def analysis_start(request):
    """Start a run in the background and return its id immediately."""
    try:
        demo = bool(erosion_model.get_settings().get("analysis_demo_mode"))
        if not erosion_model.erosion_get_status().get("ready"):
            return {"ok": False, "message_fa": MESSAGES["model"]}
        train_ranges = None
        if demo:
            train_ranges = erosion_model.erosion_get_status().get("train_ranges")
        run_id = "an_" + uuid.uuid4().hex[:10]
        run = _Run(run_id, request, demo)
        if demo:
            run.weather = _DemoWeatherProvider(train_ranges or {})
            run.soil = _DemoSoilProvider(train_ranges or {})
        else:
            run.weather = erosion_weather.OpenMeteoClimateProvider()
            run.soil = erosion_soil.SoilGridsProvider()

        with _RUN_LOCK:
            previous = _ACTIVE.get("run")
            if previous is not None and previous.status == "running":
                previous.cancel.set()
            _RUNS[run_id] = run
            while len(_RUNS) > RUN_HISTORY:
                _RUNS.popitem(last=False)
            _ACTIVE["run"] = run
        run.thread = threading.Thread(
            target=_run_worker, args=(run,), daemon=True, name=f"erosion-{run_id}"
        )
        run.thread.start()
        return {
            "ok": True,
            "run_id": run_id,
            "demo": demo,
            "message_fa": MESSAGES["started"],
        }
    except Exception as exc:
        traceback.print_exc()
        return {
            "ok": False,
            "message_fa": f"شروع تحلیل ناموفق بود: {type(exc).__name__}: {exc}",
        }


@expose
def analysis_cancel(run_id):
    """Ask one run to stop; the worker emits the cancelled event."""
    with _RUN_LOCK:
        run = _RUNS.get(str(run_id))
    if run is None:
        return {"ok": False, "message_fa": MESSAGES["run_missing"]}
    if run.status != "running":
        return {"ok": True, "message_fa": "این اجرا قبلاً تمام شده است."}
    run.cancel.set()
    return {"ok": True, "message_fa": MESSAGES["cancelled"]}


@expose
def analysis_get_cell(run_id, cell_id):
    """Full stored result of one cell, with the 15 features and their units."""
    with _RUN_LOCK:
        run = _RUNS.get(str(run_id))
        cell = dict(run.cells.get(str(cell_id))) if run is not None else None
    if run is None:
        return {"ok": False, "message_fa": MESSAGES["run_missing"]}
    if cell is None:
        return {"ok": False, "message_fa": MESSAGES["cell_missing"]}
    features = cell.get("features") or {}
    detail = []
    for name in spec.FEATURE_NAMES:
        feature = spec.FEATURE_BY_NAME[name]
        detail.append(
            {
                "name": name,
                "label_fa": feature["label_fa"],
                "unit": feature["unit"],
                "value": features.get(name),
            }
        )
    return {
        "ok": True,
        "run_id": run.run_id,
        "cell": cell,
        "features_detail": detail,
        "attribution_fa": _attribution(),
    }


def _csv_text(run, cells_map):
    """One CSV row per cell, model feature order then prediction fields."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    header = ["id", "row", "col", "lat", "lon", "status"]
    header += list(spec.FEATURE_NAMES)
    header += [
        "pred_class",
        "pred_name_fa",
        "confidence",
        "expected_class",
        "risk_t",
        "color",
        "message_fa",
    ]
    writer.writerow(header)
    for cell in run.grid_cells:
        result = cells_map.get(cell["id"])
        center = cell.get("center") or {}
        features = (result or {}).get("features") or {}
        row = [
            cell["id"],
            cell["row"],
            cell["col"],
            center.get("lat"),
            center.get("lon"),
            (result or {}).get("status", "pending"),
        ]
        for name in spec.FEATURE_NAMES:
            row.append(features.get(name))
        row += [
            (result or {}).get("pred_class"),
            (result or {}).get("pred_name_fa"),
            (result or {}).get("confidence"),
            (result or {}).get("expected_class"),
            (result or {}).get("risk_t"),
            (result or {}).get("color"),
            (result or {}).get("message_fa"),
        ]
        writer.writerow(["" if value is None else value for value in row])
    return buffer.getvalue()


def _geojson_text(run, cells_map):
    """One polygon per grid cell; prediction and features as properties."""
    features = []
    for cell in run.grid_cells:
        result = cells_map.get(cell["id"]) or {}
        ring = [[point[1], point[0]] for point in cell["corners"]]
        if ring and ring[0] != ring[-1]:
            ring.append(ring[0])
        features.append(
            {
                "type": "Feature",
                "geometry": {"type": "Polygon", "coordinates": [ring]},
                "properties": {
                    "id": cell["id"],
                    "row": cell["row"],
                    "col": cell["col"],
                    "area_ha": cell["area_ha"],
                    "status": result.get("status", "pending"),
                    "pred_class": result.get("pred_class"),
                    "pred_name_fa": result.get("pred_name_fa"),
                    "confidence": result.get("confidence"),
                    "expected_class": result.get("expected_class"),
                    "risk_t": result.get("risk_t"),
                    "color": result.get("color"),
                    "message_fa": result.get("message_fa"),
                    "features": result.get("features"),
                    "provenance": result.get("provenance"),
                },
            }
        )
    payload = {"type": "FeatureCollection", "features": features}
    return json.dumps(payload, ensure_ascii=False)


@expose
def analysis_export(run_id, fmt="csv"):
    """CSV or GeoJSON text of one stored run."""
    with _RUN_LOCK:
        run = _RUNS.get(str(run_id))
        if run is None:
            return {"ok": False, "message_fa": MESSAGES["run_missing"]}
        if not run.cells:
            return {"ok": False, "message_fa": MESSAGES["export_empty"]}
        cells_map = dict(run.cells)
    fmt = str(fmt or "csv").lower()
    if fmt == "csv":
        text = _csv_text(run, cells_map)
    elif fmt == "geojson":
        text = _geojson_text(run, cells_map)
    else:
        return {"ok": False, "message_fa": "قالب خروجی باید csv یا geojson باشد."}
    return {
        "ok": True,
        "run_id": run.run_id,
        "format": fmt,
        "filename": f"erosion_{run.run_id}.{fmt}",
        "text": text,
        "n_cells": len(cells_map),
        "demo": run.demo,
    }
