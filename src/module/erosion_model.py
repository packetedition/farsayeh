"""Wind-erosion tab: model loading, health checks, prediction and bridge API.

The heavy libraries are imported lazily so the app starts and the other tabs
keep working when scikit-learn/joblib/pandas are not installed.
"""

from __future__ import annotations

import gc
import hashlib
import json
import math
import os
import threading
import time
import traceback
from pathlib import Path

from bridge import expose, push
from module import erosion_spec as spec

ROOT = Path(__file__).resolve().parent.parent
PROJECT_ROOT = ROOT.parent
SETTINGS_PATH = ROOT / "settings.json"
DEFAULT_MODEL_PATH = PROJECT_ROOT / "model_weights" / spec.MODEL_FILE_NAME

CHUNK_SIZE = 50000
SHA_CHUNK = 1024 * 1024
PIP_COMMAND = "pip install scikit-learn joblib numpy pandas"

_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")

SETTINGS_DEFAULTS = {
    "last_model_path": "",
    "variant": "calibrated",
    "color_mode": "expected",
    "auto_load_on_start": False,
    "strict_range": False,
    "analysis_demo_mode": False,
    "analysis_form": {},
}

METRIC_LABELS_FA = {
    "accuracy": "دقت",
    "balanced_accuracy": "دقت متوازن",
    "macro_f1": "F1 ماکرو",
    "kappa_quadratic": "کاپای درجه دوم",
    "within_1_class": "درستی با حداکثر یک کلاس اختلاف",
    "log_loss": "لاگ‌لاس",
    "brier": "بریر",
    "ece_top": "ECE",
    "mae_expected_class": "خطای کلاس انتظاری",
}

_SETTINGS_LOCK = threading.Lock()


class _ModelState:
    """Process-wide holder for the loaded model and its metadata."""

    def __init__(self):
        self.lock = threading.RLock()
        self.bundle = None
        self.model = None
        self.path = None
        self.variant = "calibrated"
        self.file_size = 0
        self.sha256 = None
        self.load_seconds = None
        self.sklearn_version = None
        self.status = "not_loaded"
        self.message_fa = "مدل لود نشده است."
        self.health = None
        self.generation = 0


_STATE = _ModelState()


# ------------------------------------------------------------------ settings
def _read_settings_file():
    """Read the settings JSON, tolerating a missing or broken file."""
    try:
        with SETTINGS_PATH.open("r", encoding="utf-8") as handle:
            payload = json.load(handle)
        return payload if isinstance(payload, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_settings_file(values):
    """Write settings atomically; a failure only costs persistence."""
    try:
        SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = SETTINGS_PATH.with_name(SETTINGS_PATH.name + ".tmp")
        with tmp.open("w", encoding="utf-8") as handle:
            json.dump(values, handle, ensure_ascii=False, indent=2)
        os.replace(tmp, SETTINGS_PATH)
    except OSError:
        traceback.print_exc()


def get_settings():
    """Return defaults merged with the saved JSON."""
    saved = _read_settings_file()
    values = {key: saved.get(key, default) for key, default in SETTINGS_DEFAULTS.items()}
    if not isinstance(values.get("last_model_path"), str):
        values["last_model_path"] = ""
    if values["variant"] not in ("calibrated", "raw"):
        values["variant"] = "calibrated"
    if values["color_mode"] not in ("expected", "confidence"):
        values["color_mode"] = "expected"
    values["auto_load_on_start"] = bool(values["auto_load_on_start"])
    values["strict_range"] = bool(values["strict_range"])
    values["analysis_demo_mode"] = bool(values["analysis_demo_mode"])
    if not isinstance(values.get("analysis_form"), dict):
        values["analysis_form"] = {}
    if not values["last_model_path"] and DEFAULT_MODEL_PATH.is_file():
        values["last_model_path"] = str(DEFAULT_MODEL_PATH)
    return values


def _save_settings(values):
    with _SETTINGS_LOCK:
        _write_settings_file(values)


def _as_bool(value):
    return value is True or str(value).strip().lower() in ("1", "true", "yes", "on")


def update_settings(changes):
    """Apply a partial settings update and persist it."""
    if not isinstance(changes, dict):
        return {"ok": False, "message_fa": "تنظیمات باید یک دیکشنری باشد."}

    values = get_settings()
    if "last_model_path" in changes:
        values["last_model_path"] = str(changes["last_model_path"] or "").strip()
    if "variant" in changes:
        variant = str(changes["variant"] or "").strip()
        if variant not in ("calibrated", "raw"):
            return {"ok": False, "message_fa": "نوع مدل باید calibrated یا raw باشد."}
        values["variant"] = variant
    if "color_mode" in changes:
        mode = str(changes["color_mode"] or "").strip()
        if mode not in ("expected", "confidence"):
            return {"ok": False, "message_fa": "حالت رنگ انتخاب‌شده معتبر نیست."}
        values["color_mode"] = mode
    if "auto_load_on_start" in changes:
        values["auto_load_on_start"] = _as_bool(changes["auto_load_on_start"])
    if "strict_range" in changes:
        values["strict_range"] = _as_bool(changes["strict_range"])
    if "analysis_demo_mode" in changes:
        values["analysis_demo_mode"] = _as_bool(changes["analysis_demo_mode"])
    if "analysis_form" in changes:
        form = changes["analysis_form"]
        values["analysis_form"] = dict(form) if isinstance(form, dict) else {}

    _save_settings(values)
    return {"ok": True, "settings": values}


# ------------------------------------------------------------------- helpers
def _normalize_number_text(value):
    """Turn Persian/Arabic digits and separators into an ASCII number string."""
    text = str(value).strip().translate(_DIGITS)
    text = text.replace("\u066b", ".").replace("\u066c", "")
    return text.replace(",", "").replace(" ", "").replace("\u00a0", "")


def _size_text(size):
    """Human readable file size."""
    size = int(size or 0)
    if size >= 1024 * 1024 * 1024:
        return f"{size / (1024 ** 3):.2f} GB"
    if size >= 1024 * 1024:
        return f"{size / (1024 ** 2):.1f} MB"
    if size >= 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size} B"


def _variant_label(variant):
    for item in spec.VARIANTS:
        if item["id"] == variant:
            return item["label_fa"]
    return variant


def _status_payload():
    """JSON-safe snapshot of the loaded model state."""
    with _STATE.lock:
        train_ranges = None
        if isinstance(_STATE.bundle, dict):
            raw = _STATE.bundle.get("train_ranges")
            if isinstance(raw, dict):
                train_ranges = raw
        return {
            "state": _STATE.status,
            "message_fa": _STATE.message_fa,
            "path": _STATE.path,
            "variant": _STATE.variant,
            "variant_label_fa": _variant_label(_STATE.variant),
            "file_size": _STATE.file_size,
            "file_size_text": _size_text(_STATE.file_size),
            "sha256": _STATE.sha256,
            "load_seconds": _STATE.load_seconds,
            "sklearn_version": _STATE.sklearn_version,
            "train_ranges": train_ranges,
            "health": _STATE.health,
            "ready": _STATE.status == "ready",
            "loaded": _STATE.model is not None,
        }


def _emit_status():
    """Push the current status to every open page."""
    try:
        push("erosion_status", _status_payload())
    except Exception:
        traceback.print_exc()


# --------------------------------------------------------------- path checks
def validate_model_path(path):
    """Validate a local model path and return Persian feedback."""
    raw = str(path or "").strip()
    while raw[:1] in ("'", '"'):
        raw = raw[1:].strip()
    while raw[-1:] in ("'", '"'):
        raw = raw[:-1].strip()

    if not raw:
        return {"ok": False, "message_fa": "مسیر فایل مدل را وارد کنید.", "size": 0}
    candidate = Path(os.path.expanduser(raw))
    if not candidate.exists():
        return {"ok": False, "message_fa": "فایل در این مسیر پیدا نشد.", "size": 0}
    if not candidate.is_file():
        return {"ok": False, "message_fa": "این مسیر یک فایل نیست.", "size": 0}

    expected = spec.MODEL_FILE_NAME
    name = candidate.name
    name_ok = name.lower() == expected.lower() if os.name == "nt" else name == expected
    if not name_ok:
        return {
            "ok": False,
            "message_fa": f"فقط فایل {expected} پذیرفته می‌شود.",
            "size": 0,
        }

    try:
        size = candidate.stat().st_size
    except OSError:
        return {"ok": False, "message_fa": "خواندن اطلاعات فایل ناموفق بود.", "size": 0}
    if size <= 0:
        return {"ok": False, "message_fa": "فایل خالی است.", "size": 0}

    return {
        "ok": True,
        "message_fa": "مسیر معتبر است.",
        "path": str(candidate.resolve()),
        "size": size,
        "size_text": _size_text(size),
    }


def compute_sha256(path):
    """Stream a file through SHA-256 in chunks."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(SHA_CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


# ------------------------------------------------------------------- loading
def _set_error(message_fa):
    """Store and announce a terminal error."""
    with _STATE.lock:
        _STATE.status = "error"
        _STATE.message_fa = message_fa
        _STATE.model = None
        _STATE.bundle = None
        _STATE.health = None
    _emit_status()


def _load_worker(path, variant, token):
    """Load the bundle in a worker thread, then run the health check."""
    started = time.perf_counter()
    try:
        try:
            import joblib  # noqa: F401  (lazy)
            import sklearn  # noqa: F401  (lazy)
        except ImportError:
            _set_error(
                "کتابخانه‌های لازم نصب نیستند. در ترمینال این فرمان را اجرا کنید: "
                + PIP_COMMAND
            )
            return

        try:
            bundle = joblib.load(path)
        except MemoryError:
            _set_error("حافظه کافی برای لود مدل نیست. RAM را آزاد کنید و دوباره تلاش کنید.")
            return
        except Exception as exc:
            installed = "نامشخص"
            try:
                import sklearn

                installed = sklearn.__version__
            except Exception:
                pass
            _set_error(
                "بارگذاری فایل مدل ناموفق بود. "
                f"نسخهٔ نصب‌شدهٔ scikit-learn: {installed}. "
                "فایل باید با joblib ساخته شده و نسخهٔ scikit-learn آن نزدیک باشد. "
                f"جزئیات: {type(exc).__name__}: {exc}"
            )
            return

        if not isinstance(bundle, dict):
            _set_error("محتوای فایل مدل یک دیکشنری معتبر نیست.")
            return

        model_key = "model_calibrated" if variant == "calibrated" else "model_raw"
        if model_key not in bundle:
            _set_error(f"مدل انتخاب‌شده ({_variant_label(variant)}) در فایل وجود ندارد.")
            return

        other_key = "model_raw" if model_key == "model_calibrated" else "model_calibrated"
        bundle.pop(other_key, None)  # keep only the selected variant in RAM

        load_seconds = time.perf_counter() - started
        try:
            sha256 = compute_sha256(path)
        except OSError:
            sha256 = None

        with _STATE.lock:
            if token != _STATE.generation:
                return
            _STATE.bundle = bundle
            _STATE.model = bundle[model_key]
            _STATE.path = str(path)
            _STATE.variant = variant
            _STATE.file_size = Path(path).stat().st_size
            _STATE.sha256 = sha256
            _STATE.load_seconds = round(load_seconds, 3)
            _STATE.sklearn_version = bundle.get("sklearn_version")
            _STATE.health = None
            _STATE.status = "loading"
            _STATE.message_fa = "در حال بررسی مدل…"

        health = _run_health()
        with _STATE.lock:
            if token != _STATE.generation:
                return
            _STATE.health = health
            if health["status"] == "ready":
                _STATE.status = "ready"
                _STATE.message_fa = "مدل آماده است."
            else:
                _STATE.status = "error"
                _STATE.message_fa = "لود انجام شد اما بررسی مدل خطا دارد."

        settings = get_settings()
        settings["last_model_path"] = str(path)
        settings["variant"] = variant
        _save_settings(settings)
        _emit_status()
    except Exception as exc:
        traceback.print_exc()
        with _STATE.lock:
            if token != _STATE.generation:
                return
        _set_error(f"خطای غیرمنتظره در لود مدل: {type(exc).__name__}: {exc}")


def load_model(path, variant=None):
    """Start loading in the background; the call returns immediately."""
    variant = str(variant or get_settings()["variant"]).strip()
    if variant not in ("calibrated", "raw"):
        return {"ok": False, "message_fa": "نوع مدل باید calibrated یا raw باشد."}

    checked = validate_model_path(path)
    if not checked["ok"]:
        return checked

    with _STATE.lock:
        if _STATE.status == "loading":
            return {"ok": False, "message_fa": "یک لود دیگر در حال اجراست."}
        _STATE.generation += 1
        token = _STATE.generation
        _STATE.status = "loading"
        _STATE.message_fa = "در حال لود مدل روی رم…"
        _STATE.path = checked["path"]
        _STATE.variant = variant
        _STATE.file_size = checked["size"]
        _STATE.health = None

    _emit_status()
    threading.Thread(
        target=_load_worker,
        args=(checked["path"], variant, token),
        daemon=True,
    ).start()
    return {"ok": True, "message_fa": "لود مدل آغاز شد."}


def unload_model():
    """Drop every model reference and release memory."""
    with _STATE.lock:
        _STATE.generation += 1
        _STATE.bundle = None
        _STATE.model = None
        _STATE.path = None
        _STATE.sha256 = None
        _STATE.file_size = 0
        _STATE.load_seconds = None
        _STATE.sklearn_version = None
        _STATE.health = None
        _STATE.status = "not_loaded"
        _STATE.message_fa = "مدل از رم حذف شد."
    gc.collect()
    _emit_status()
    return {"ok": True, "message_fa": "مدل از رم حذف شد."}


# -------------------------------------------------------------------- health
def _check(check_id, label_fa, ok, detail_fa, level="info"):
    return {
        "id": check_id,
        "label_fa": label_fa,
        "ok": bool(ok),
        "detail_fa": detail_fa,
        "level": level,
    }


def _midpoint_row():
    """One row built from the midpoint of every training range."""
    with _STATE.lock:
        train_ranges = dict((_STATE.bundle or {}).get("train_ranges") or {})
    row = []
    for name in spec.FEATURE_NAMES:
        low, high = train_ranges[name]
        row.append((float(low) + float(high)) / 2.0)
    return row


def _prediction_frame(rows):
    """Build the float64 DataFrame the model expects."""
    import pandas as pd

    frame = pd.DataFrame(rows, columns=spec.FEATURE_NAMES)
    return frame.astype("float64")


def _predict_frame(frame):
    """Run predict_proba and return a float NumPy array."""
    with _STATE.lock:
        model = _STATE.model
    if model is None:
        raise RuntimeError("model is not loaded")
    import numpy as np

    return np.asarray(model.predict_proba(frame), dtype=float)


def _dry_run_check():
    """Predict one row and a two-row batch, then validate the output."""
    try:
        import numpy as np

        row = _midpoint_row()
        started = time.perf_counter()
        single = _predict_frame(_prediction_frame([row]))
        batch = _predict_frame(_prediction_frame([row, row]))
        elapsed_ms = (time.perf_counter() - started) * 1000.0

        single_ok = single.shape == (1, 4)
        batch_ok = batch.shape == (2, 4)
        finite = bool(np.isfinite(single).all() and np.isfinite(batch).all())
        non_negative = bool((single >= 0).all() and (batch >= 0).all())
        sum_ok = bool(
            np.allclose(single.sum(axis=1), 1.0, atol=1e-6)
            and np.allclose(batch.sum(axis=1), 1.0, atol=1e-6)
        )
        ok = single_ok and batch_ok and finite and non_negative and sum_ok
        detail = (
            f"شکل تک‌ردیفی {single.shape} و دوردیفی {batch.shape}؛ "
            f"مقادیر متناهی: {'بله' if finite else 'خیر'}؛ "
            f"نامنفی: {'بله' if non_negative else 'خیر'}؛ "
            f"مجموع ردیف‌ها 1: {'بله' if sum_ok else 'خیر'}؛ "
            f"زمان: {elapsed_ms:.1f} ms"
        )
        return _check("dry_run", "اجرای آزمایشی پیش‌بینی", ok, detail,
                      "error" if not ok else "info")
    except Exception as exc:
        return _check(
            "dry_run", "اجرای آزمایشی پیش‌بینی", False,
            f"اجرای آزمایشی ناموفق بود: {type(exc).__name__}: {exc}", "error",
        )


def _run_health():
    """Build the full health report from the current state."""
    with _STATE.lock:
        bundle = _STATE.bundle
        model = _STATE.model
        variant = _STATE.variant
        path = _STATE.path
        file_size = _STATE.file_size
        sha256 = _STATE.sha256
        load_seconds = _STATE.load_seconds

    if not isinstance(bundle, dict) or model is None:
        return {
            "status": "error",
            "message_fa": "مدلی لود نشده است.",
            "checks": [_check("loaded", "مدل لود شده", False, "مدل لود نشده است.", "error")],
        }

    checks = []

    # 1) bundle is a dict with the required keys
    required = [
        "features", "class_names", "class_edges_t_km2_yr", "train_ranges",
        "sklearn_version",
    ]
    missing = [key for key in required if key not in bundle]
    checks.append(_check(
        "bundle_keys", "کلیدهای لازم در بستهٔ مدل", not missing,
        "همهٔ کلیدها موجود است." if not missing else "کلیدهای غایب: " + ", ".join(missing),
        "error",
    ))

    # 2) feature order
    features = bundle.get("features")
    features_ok = list(features or []) == spec.FEATURE_NAMES
    checks.append(_check(
        "features", "ترتیب ۱۵ ویژگی", features_ok,
        "ترتیب ویژگی‌ها با قرارداد مدل یکی است." if features_ok
        else "ترتیب یا نام ویژگی‌ها با قرارداد مدل یکی نیست.",
        "error",
    ))

    # 3) class names and edges
    raw_names = bundle.get("class_names") or {}
    names = {}
    try:
        names = {int(key): str(value) for key, value in raw_names.items()}
    except (AttributeError, TypeError, ValueError):
        names = {}
    names_ok = len(names) == 4 and set(names) == {0, 1, 2, 3}
    expected_names = dict(enumerate(spec.CLASS_NAMES_EN))
    if not names_ok:
        names_detail = "class_names باید ۴ کلاس 0 تا 3 داشته باشد."
    elif names != expected_names:
        names_detail = "نام کلاس‌ها با نام‌های مورد انتظار یکی نیست."
    else:
        names_detail = "۴ کلاس با نام‌های مورد انتظار موجود است."
    checks.append(_check(
        "class_names", "نام کلاس‌ها", names_ok,
        names_detail, "error" if not names_ok else ("warn" if names != expected_names else "info"),
    ))
    if not names_ok:
        checks[-1]["level"] = "error"
    elif names != expected_names:
        checks[-1]["level"] = "warn"

    edges = bundle.get("class_edges_t_km2_yr") or []
    try:
        edges_ok = len(edges) == 3 and all(
            abs(float(edge) - expected) < 1e-9
            for edge, expected in zip(edges, spec.CLASS_EDGES_T_KM2_YR)
        )
    except (TypeError, ValueError):
        edges_ok = False
    checks.append(_check(
        "class_edges", "آستانهٔ کلاس‌ها", edges_ok,
        "آستانه‌ها برابر 100، 1000 و 10000 است." if edges_ok
        else f"آستانه‌های فایل ({edges}) با آستانه‌های رابط ({spec.CLASS_EDGES_T_KM2_YR}) یکی نیست.",
        "info" if edges_ok else "warn",
    ))

    # 4) selected model
    has_proba = callable(getattr(model, "predict_proba", None))
    classes = list(getattr(model, "classes_", []))
    classes_ok = classes == [0, 1, 2, 3]
    model_ok = has_proba and classes_ok
    checks.append(_check(
        "model", "مدل انتخاب‌شده", model_ok,
        f"variant={variant}؛ predict_proba: {'دارد' if has_proba else 'ندارد'}؛ "
        f"classes_ = {classes}",
        "error",
    ))

    # 5) scikit-learn version
    installed = None
    try:
        import sklearn

        installed = sklearn.__version__
    except Exception:
        installed = None
    expected_version = str(bundle.get("sklearn_version") or "")
    version_ok = True
    version_level = "info"
    if installed and expected_version:
        installed_pair = ".".join(installed.split(".")[:2])
        expected_pair = ".".join(expected_version.split(".")[:2])
        if installed_pair != expected_pair:
            version_ok = False
            version_level = "warn"
    checks.append(_check(
        "sklearn_version", "نسخهٔ scikit-learn", version_ok,
        f"نصب‌شده: {installed or 'نامشخص'}؛ نسخهٔ ساخت بسته: {expected_version or 'نامشخص'}",
        version_level,
    ))

    # 6) dry run
    checks.append(_dry_run_check())

    # 7) training ranges
    ranges = bundle.get("train_ranges") or {}
    range_problems = []
    for name in spec.FEATURE_NAMES:
        pair = ranges.get(name) if isinstance(ranges, dict) else None
        try:
            low, high = float(pair[0]), float(pair[1])
        except (TypeError, ValueError, IndexError):
            range_problems.append(name)
            continue
        if not low < high:
            range_problems.append(name)
    checks.append(_check(
        "train_ranges", "بازهٔ آموزش ۱۵ ویژگی", not range_problems,
        "همهٔ بازه‌ها معتبرند (min < max)." if not range_problems
        else "مشکل در: " + ", ".join(range_problems),
        "error",
    ))

    # 8) info rows
    checks.extend(_info_checks(bundle, variant, path, file_size, sha256, load_seconds))

    status = "ready"
    for item in checks:
        if item["level"] == "error" and not item["ok"]:
            status = "error"
            break

    return {
        "status": status,
        "message_fa": "مدل آماده است." if status == "ready" else "بررسی مدل خطا دارد.",
        "checks": checks,
    }


def _info_checks(bundle, variant, path, file_size, sha256, load_seconds):
    """Info rows: training metadata, file identity and the test metrics."""
    rows = []
    rows.append(_check(
        "info_year", "سال آموزش", True,
        str(bundle.get("train_year", "ثبت نشده")), "info",
    ))
    rows.append(_check(
        "info_created", "تاریخ ساخت بسته", True,
        str(bundle.get("created", "ثبت نشده")), "info",
    ))
    rows.append(_check(
        "info_backend", "موتور جست‌وجوی فراپارامتر", True,
        str(bundle.get("search_backend") or "ثبت نشده"), "info",
    ))
    rows.append(_check(
        "info_variant", "نوع مدل بارگذاری‌شده", True,
        _variant_label(variant), "info",
    ))
    rows.append(_check(
        "info_file", "مسیر فایل", True, str(path or "—"), "info",
    ))
    rows.append(_check(
        "info_size", "حجم فایل", True, _size_text(file_size), "info",
    ))
    rows.append(_check(
        "info_sha", "SHA-256 فایل", True, sha256 or "هنوز محاسبه نشده", "info",
    ))
    rows.append(_check(
        "info_load", "زمان لود", True,
        f"{load_seconds:.3f} ثانیه" if load_seconds is not None else "—", "info",
    ))

    metrics_key = "metrics_test_calibrated" if variant == "calibrated" else "metrics_test_raw"
    metrics = bundle.get(metrics_key) or {}
    if isinstance(metrics, dict) and metrics:
        for key, value in metrics.items():
            label = METRIC_LABELS_FA.get(key, key)
            try:
                text = f"{float(value):.4f}"
            except (TypeError, ValueError):
                text = str(value)
            rows.append(_check(f"metric_{key}", "معیار آزمون — " + label, True, text, "info"))
    else:
        rows.append(_check(
            "metric_missing", "معیار آزمون", False,
            f"کلید {metrics_key} در بسته پیدا نشد.", "warn",
        ))
    return rows


def health_check():
    """Run all checks and return {status, message_fa, checks}."""
    return _run_health()


# ----------------------------------------------------------------- prediction
def _parse_feature(value, feature):
    """Parse one input and return (number, error_fa)."""
    label = feature["label_fa"]
    if value is None:
        return None, f"مقدار «{label}» وارد نشده است."
    if isinstance(value, bool):
        return None, f"«{label}» باید عدد باشد."
    text = _normalize_number_text(value)
    if text == "":
        return None, f"مقدار «{label}» وارد نشده است."
    try:
        number = float(text)
    except (TypeError, ValueError):
        return None, f"«{label}» باید عدد باشد."
    if not math.isfinite(number):
        return None, f"«{label}» باید عدد متناهی باشد."

    low, high = feature.get("min"), feature.get("max")
    if low is not None:
        if feature.get("exclusive_min"):
            if number <= low:
                return None, f"«{label}» باید بزرگ‌تر از {low} باشد."
        elif number < low:
            return None, f"«{label}» نباید کمتر از {low} باشد."
    if high is not None and number > high:
        return None, f"«{label}» نباید بیشتر از {high} باشد."
    return number, None


def _range_label(name):
    return spec.FEATURE_BY_NAME[name]["label_fa"]


def _validate_row(row, train_ranges, strict):
    """Return (values, errors, warnings, out_of_range) for one input row."""
    errors = []
    values = {}
    if not isinstance(row, dict):
        return None, ["هر ردیف ورودی باید یک دیکشنری باشد."], [], []

    for feature in spec.FEATURES:
        name = feature["name"]
        number, error = _parse_feature(row.get(name), feature)
        if error:
            errors.append(error)
        else:
            values[name] = number

    warnings = []
    out_of_range = []
    if not errors and isinstance(train_ranges, dict):
        for name in spec.FEATURE_NAMES:
            pair = train_ranges.get(name)
            if not pair:
                continue
            try:
                low, high = float(pair[0]), float(pair[1])
            except (TypeError, ValueError, IndexError):
                continue
            if values[name] < low or values[name] > high:
                out_of_range.append(name)
        if out_of_range:
            labels = "، ".join(_range_label(name) for name in out_of_range)
            if strict:
                errors.append(
                    "در حالت سخت‌گیرانه پیش‌بینی انجام نمی‌شود؛ "
                    f"این مقادیر خارج از بازهٔ آموزش‌اند: {labels}."
                )
            else:
                warnings.append(f"خارج از بازهٔ آموزش: {labels}.")

        # Texture sum should be near 1000 g/kg.
        texture = values.get("clay", 0.0) + values.get("sand", 0.0) + values.get("silt", 0.0)
        if abs(texture - 1000.0) > 50.0:
            warnings.append(
                f"جمع رس، شن و سیلت {texture:g} است و باید نزدیک 1000 باشد."
            )

        if values.get("wind_p95", 0.0) < values.get("wind_mean", 0.0):
            warnings.append("صدک ۹۵ باد از میانگین سرعت باد کمتر است.")
        if values.get("wind_frac_gt8", 0.0) > values.get("wind_frac_gt6", 0.0):
            warnings.append("کسر ساعت‌های بالای ۸ متر بر ثانیه از کسر بالای ۶ بیشتر است.")

    if errors:
        return None, errors, warnings, out_of_range
    return [values[name] for name in spec.FEATURE_NAMES], [], warnings, out_of_range


def _copy_meta(row):
    """Pass-through fields such as id/lat/lon for the future map."""
    if not isinstance(row, dict):
        return {}
    return {key: value for key, value in row.items() if key not in spec.FEATURE_BY_NAME}


def _result_from_row(proba, warnings, out_of_range, meta, color_mode):
    """Build one JSON-safe result dict from four probabilities."""
    probabilities = [float(value) for value in proba]
    pred_class = max(range(len(probabilities)), key=lambda index: probabilities[index])
    confidence = probabilities[pred_class]
    expected_class = sum(index * value for index, value in enumerate(probabilities))
    risk_t = spec.risk_t(probabilities, color_mode)
    return {
        "ok": True,
        "pred_class": pred_class,
        "pred_name_en": spec.CLASS_NAMES_EN[pred_class],
        "pred_name_fa": spec.CLASS_NAMES_FA[pred_class],
        "probabilities": probabilities,
        "confidence": confidence,
        "expected_class": expected_class,
        "risk_t": risk_t,
        "color": spec.risk_color(risk_t),
        "range_text_fa": spec.CLASS_RANGES_FA[pred_class],
        "warnings_fa": list(warnings),
        "out_of_range": list(out_of_range),
        "extrapolation": bool(out_of_range),
        "meta": meta,
    }


def _error_result(errors, warnings, out_of_range, meta):
    return {
        "ok": False,
        "errors_fa": list(errors),
        "warnings_fa": list(warnings),
        "out_of_range": list(out_of_range),
        "extrapolation": bool(out_of_range),
        "meta": meta,
    }


def predict_batch(rows):
    """Validate and predict a list of rows in chunks; one result dict per row."""
    with _STATE.lock:
        model = _STATE.model
        bundle = _STATE.bundle
        status = _STATE.status

    if model is None or not isinstance(bundle, dict):
        return {"ok": False, "message_fa": "مدل لود نشده است."}
    if status != "ready":
        return {"ok": False, "message_fa": "مدل آماده نیست؛ ابتدا لود و بررسی مدل را انجام دهید."}
    if not isinstance(rows, list) or not rows:
        return {"ok": False, "message_fa": "حداقل یک ردیف ورودی لازم است."}

    settings = get_settings()
    color_mode = settings["color_mode"]
    strict = settings["strict_range"]
    train_ranges = bundle.get("train_ranges") or {}

    results = [None] * len(rows)
    valid_values = []
    valid_indexes = []
    for index, row in enumerate(rows):
        values, errors, warnings, out_of_range = _validate_row(row, train_ranges, strict)
        meta = _copy_meta(row)
        if errors:
            results[index] = _error_result(errors, warnings, out_of_range, meta)
        else:
            valid_indexes.append(index)
            valid_values.append(values)
            results[index] = (warnings, out_of_range, meta)

    if valid_indexes:
        try:
            import numpy as np
        except ImportError:
            return {
                "ok": False,
                "message_fa": "کتابخانه‌های لازم نصب نیستند. اجرا کنید: " + PIP_COMMAND,
            }

        try:
            for start in range(0, len(valid_values), CHUNK_SIZE):
                chunk = valid_values[start:start + CHUNK_SIZE]
                proba = _predict_frame(_prediction_frame(chunk))
                if proba.shape != (len(chunk), 4):
                    return {
                        "ok": False,
                        "message_fa": "خروجی مدل شکل مورد انتظار (n, 4) را ندارد.",
                    }
                if not np.isfinite(proba).all():
                    return {
                        "ok": False,
                        "message_fa": "خروجی مدل مقدار نامتناهی دارد.",
                    }
                for offset, probabilities in enumerate(proba.tolist()):
                    row_index = valid_indexes[start + offset]
                    warnings, out_of_range, meta = results[row_index]
                    results[row_index] = _result_from_row(
                        probabilities, warnings, out_of_range, meta, color_mode
                    )
        except Exception as exc:
            traceback.print_exc()
            return {
                "ok": False,
                "message_fa": f"پیش‌بینی ناموفق بود: {type(exc).__name__}: {exc}",
            }

    return {
        "ok": True,
        "color_mode": color_mode,
        "count": len(rows),
        "results": results,
    }


# ------------------------------------------------------------ bridge handlers
@expose
def erosion_get_spec():
    """Form specification, settings and current model status."""
    payload = spec.build_spec()
    payload["settings"] = get_settings()
    payload["status"] = _status_payload()
    payload["default_path"] = str(DEFAULT_MODEL_PATH)
    return payload


@expose
def erosion_get_help():
    """Persian help payload; the page fetches it once and caches it."""
    try:
        from module import erosion_help

        return erosion_help.get_help_payload()
    except Exception as exc:
        traceback.print_exc()
        return {
            "ok": False,
            "message_fa": f"راهنما در دسترس نیست: {type(exc).__name__}: {exc}",
        }


@expose
def erosion_get_settings():
    """Current persisted settings."""
    return {"ok": True, "settings": get_settings()}


@expose
def erosion_set_settings(values):
    """Persist a partial settings update."""
    return update_settings(values)


@expose
def erosion_validate_path(path):
    """Live path validation for the model bar."""
    return validate_model_path(path)


@expose
def erosion_sha256(path):
    """On-demand SHA-256 of the selected file."""
    checked = validate_model_path(path)
    if not checked["ok"]:
        return checked
    try:
        digest = compute_sha256(checked["path"])
    except OSError as exc:
        return {"ok": False, "message_fa": f"محاسبهٔ SHA-256 ناموفق بود: {exc}"}
    return {
        "ok": True,
        "sha256": digest,
        "message_fa": "SHA-256 محاسبه شد؛ آن را با مقدار صفحهٔ فایل در Hugging Face مقایسه کنید.",
    }


@expose
def erosion_load(path, variant=None):
    """Start loading the model in a background thread."""
    return load_model(path, variant)


@expose
def erosion_unload():
    """Remove the model from memory."""
    return unload_model()


@expose
def erosion_health():
    """Run the health check and push the result to the page."""
    health = health_check()
    with _STATE.lock:
        if _STATE.model is not None:
            _STATE.health = health
            if health["status"] == "ready":
                _STATE.status = "ready"
                _STATE.message_fa = "مدل آماده است."
            else:
                _STATE.status = "error"
                _STATE.message_fa = "بررسی مدل خطا دارد."
    _emit_status()
    return health


@expose
def erosion_predict(rows):
    """Predict one or many rows (vectorised, chunked)."""
    return predict_batch(rows)


@expose
def erosion_get_status():
    """Status snapshot used after a page refresh."""
    return _status_payload()


@expose
def erosion_browse():
    """Optional native file picker; the text path field works without it."""
    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        try:
            root.attributes("-topmost", True)
        except Exception:
            pass
        path = filedialog.askopenfilename(
            title="انتخاب فایل مدل",
            filetypes=[("Joblib model", "*.joblib"), ("All files", "*.*")],
        )
        root.destroy()
        if not path:
            return {"ok": False, "message_fa": "فایلی انتخاب نشد."}
        checked = validate_model_path(path)
        return checked
    except Exception:
        return {
            "ok": False,
            "message_fa": "انتخاب فایل در این محیط ممکن نیست؛ مسیر را دستی وارد کنید.",
        }


# --------------------------------------------------------------- startup hook
def _auto_load_on_start():
    """Load the saved model at startup; any failure is ignored."""
    try:
        settings = get_settings()
        if not settings["auto_load_on_start"]:
            return
        path = settings["last_model_path"] or str(DEFAULT_MODEL_PATH)
        checked = validate_model_path(path)
        if not checked["ok"]:
            return
        load_model(checked["path"], settings["variant"])
    except Exception:
        traceback.print_exc()


threading.Thread(target=_auto_load_on_start, daemon=True).start()
