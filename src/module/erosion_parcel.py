"""Parcel geometry and square grid for the erosion map (pure Python, no network).

Step 1 turns user vertices (WGS84 decimal degrees) into a validated polygon and
a grid of square cells measured in metres. Cells are built in a local
azimuthal-equidistant frame centred on the parcel, and that proj4 string is
returned so step 3 can warp rasters onto exactly the same frame.

Why the limits: SoilGrids soil is 250 m, ERA5 weather is ~25 km, and the model
was trained on ~5 km (0.05 deg) cell averages. A square finer than 250 m adds no
soil information, and weather is practically constant inside a small parcel, so
colour differences between squares come almost only from soil.
"""

from __future__ import annotations

import math
import re
import traceback

from bridge import expose
from module import erosion_spec as spec

PIP_COMMAND = "pip install pyproj"
DEDUPE_M = 0.5
MIN_AREA_M2 = 1.0
LARGE_AREA_HA = 50000.0
GRID_EPS = 1e-9
ON_SEGMENT_M = 1e-6

MIN_CELL_REASON_FA = (
    "اندازه مربع به ۲۵۰ متر افزایش یافت؛ کوچک‌تر از آن اطلاعات تازه‌ای نمی‌دهد."
)
PYPROJ_ERROR_FA = (
    "برای محاسبهٔ مساحت و شبکه به کتابخانهٔ pyproj نیاز است. "
    "در ترمینال این فرمان را اجرا کنید: " + PIP_COMMAND
)
ACCURACY_NOTE_FA = (
    "دقت داده‌ها: خاک ۲۵۰ متر، باد و رطوبت حدود ۲۵ کیلومتر (ERA5)، "
    "و مدل روی میانگین سلول‌های حدود ۵ کیلومتری آموزش دیده است."
)

_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
_SEPARATORS = re.compile(r"[,،;؛\t ]+")


# ------------------------------------------------------------------- parsing
def _number(value):
    """Parse one number, accepting Persian/Arabic digits and separators."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        number = float(value)
        return number if math.isfinite(number) else None
    text = str(value).strip().translate(_DIGITS)
    text = text.replace("\u066b", ".").replace("\u066c", "")
    text = text.replace("\u00a0", "").replace(" ", "")
    if not text:
        return None
    try:
        number = float(text)
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def parse_vertices_text(text, order="latlon"):
    """Parse 'lat, lon' lines into vertices and Persian line errors."""
    result = {"ok": False, "vertices": [], "errors_fa": [], "suggest_swap": False}
    if not isinstance(text, str) or not text.strip():
        result["errors_fa"] = ["متنی وارد نشده است؛ هر رأس در یک خط بنویسید."]
        return result

    swap = order == "lonlat"
    for line_number, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if not line:
            continue
        parts = [part for part in _SEPARATORS.split(line) if part]
        if len(parts) != 2:
            result["errors_fa"].append(
                f"خط {line_number}: باید دقیقاً دو عدد باشد (مثلاً 35.7, 51.4)."
            )
            continue
        first = _number(parts[0])
        second = _number(parts[1])
        if first is None or second is None:
            result["errors_fa"].append(
                f"خط {line_number}: عدد نامعتبر است؛ فقط عدد اعشاری بپذیرید."
            )
            continue
        if swap:
            lat, lon = second, first
        else:
            lat, lon = first, second
            if 44 <= first <= 64 and 24 <= second <= 41:
                result["suggest_swap"] = True
        result["vertices"].append([lat, lon])

    if not result["vertices"] and not result["errors_fa"]:
        result["errors_fa"] = ["هیچ رأس معتبری پیدا نشد."]
    result["ok"] = not result["errors_fa"]
    return result


# -------------------------------------------------------------- validation
def _pairs(vertices):
    """Turn the input into (lat, lon) tuples, with per-vertex errors."""
    if not isinstance(vertices, (list, tuple)):
        return [], ["رأس‌ها باید فهرست جفت [عرض، طول] باشند."]
    pairs = []
    errors = []
    for index, item in enumerate(vertices or [], start=1):
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            errors.append(f"رأس {index}: باید جفت [عرض، طول] باشد.")
            continue
        lat = _number(item[0])
        lon = _number(item[1])
        if lat is None or lon is None:
            errors.append(f"رأس {index}: عرض یا طول عدد معتبر نیست.")
            continue
        pairs.append((lat, lon))
    return pairs, errors


def _rectify_rectangle(first, second):
    """Expand two opposite corners into an axis-aligned rectangle ring."""
    lat_a, lon_a = first
    lat_b, lon_b = second
    return [
        (lat_a, lon_a),
        (lat_a, lon_b),
        (lat_b, lon_b),
        (lat_b, lon_a),
    ]


def _check_bounds(pairs):
    """Return Persian errors for latitudes/longitudes outside WGS84."""
    errors = []
    for index, (lat, lon) in enumerate(pairs, start=1):
        if not -90 <= lat <= 90:
            errors.append(f"رأس {index}: عرض جغرافیایی باید بین -90 و 90 باشد.")
        if not -180 <= lon <= 180:
            errors.append(f"رأس {index}: طول جغرافیایی باید بین -180 و 180 باشد.")
    return errors


def _frame(points):
    """Local azimuthal-equidistant frame centred on the parcel bbox."""
    lats = [point[0] for point in points]
    lons = [point[1] for point in points]
    lat_0 = (min(lats) + max(lats)) / 2.0
    lon_0 = (min(lons) + max(lons)) / 2.0
    proj4 = (
        f"+proj=aeqd +lat_0={lat_0:.10f} +lon_0={lon_0:.10f} "
        "+x_0=0 +y_0=0 +datum=WGS84 +units=m +no_defs"
    )
    return {"lat_0": lat_0, "lon_0": lon_0, "proj4": proj4}


def _transformer(frame):
    """Build the pyproj transformer lazily; ImportError is expected if missing."""
    from pyproj import Transformer

    return Transformer.from_crs("EPSG:4326", frame["proj4"], always_xy=True)


def _local_ring(points):
    """Project [lat, lon] points into the local frame and drop duplicates."""
    frame = _frame(points)
    transformer = _transformer(frame)
    xs, ys = transformer.transform(
        [point[1] for point in points],
        [point[0] for point in points],
    )
    return frame, transformer, _dedupe_ring(list(zip(xs, ys)))


def _dedupe_ring(ring):
    """Remove consecutive points closer than DEDUPE_M, including the wrap."""
    unique = []
    for point in ring:
        if not unique or math.hypot(
            point[0] - unique[-1][0], point[1] - unique[-1][1]
        ) >= DEDUPE_M:
            unique.append(point)
    if len(unique) > 1 and math.hypot(
        unique[0][0] - unique[-1][0], unique[0][1] - unique[-1][1]
    ) < DEDUPE_M:
        unique.pop()
    return unique


def _ring_area(ring):
    """Shoelace area in square metres."""
    total = 0.0
    count = len(ring)
    for index in range(count):
        x1, y1 = ring[index]
        x2, y2 = ring[(index + 1) % count]
        total += x1 * y2 - x2 * y1
    return abs(total) / 2.0


def _ring_centroid(ring):
    """Polygon centroid in the local frame, with a mean fallback."""
    count = len(ring)
    if not count:
        return (0.0, 0.0)
    double_area = 0.0
    x_sum = 0.0
    y_sum = 0.0
    for index in range(count):
        x1, y1 = ring[index]
        x2, y2 = ring[(index + 1) % count]
        cross = x1 * y2 - x2 * y1
        double_area += cross
        x_sum += (x1 + x2) * cross
        y_sum += (y1 + y2) * cross
    if abs(double_area) < 1e-12:
        return (
            sum(point[0] for point in ring) / count,
            sum(point[1] for point in ring) / count,
        )
    return (x_sum / (3.0 * double_area), y_sum / (3.0 * double_area))


def _orient(a, b, c):
    """Sign of the cross product of AB and AC."""
    value = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
    if abs(value) < 1e-12:
        return 0
    return 1 if value > 0 else -1


def _on_segment(point, a, b):
    """True when point lies on segment AB within the metre tolerance."""
    dx = b[0] - a[0]
    dy = b[1] - a[1]
    length_sq = dx * dx + dy * dy
    if length_sq == 0:
        return math.hypot(point[0] - a[0], point[1] - a[1]) <= ON_SEGMENT_M
    t = ((point[0] - a[0]) * dx + (point[1] - a[1]) * dy) / length_sq
    if t < -1e-12 or t > 1.0 + 1e-12:
        return False
    px = a[0] + t * dx
    py = a[1] + t * dy
    return math.hypot(point[0] - px, point[1] - py) <= ON_SEGMENT_M


def _segments_intersect(a, b, c, d):
    """Segment intersection test, endpoint touching included."""
    o1 = _orient(a, b, c)
    o2 = _orient(a, b, d)
    o3 = _orient(c, d, a)
    o4 = _orient(c, d, b)
    if o1 != o2 and o3 != o4:
        return True
    if o1 == 0 and _on_segment(c, a, b):
        return True
    if o2 == 0 and _on_segment(d, a, b):
        return True
    if o3 == 0 and _on_segment(a, c, d):
        return True
    if o4 == 0 and _on_segment(b, c, d):
        return True
    return False


def _is_simple(ring):
    """O(n^2) check that no two non-adjacent edges touch."""
    count = len(ring)
    for i in range(count):
        a = ring[i]
        b = ring[(i + 1) % count]
        for j in range(i + 1, count):
            if abs(i - j) <= 1 or (i == 0 and j == count - 1):
                continue
            c = ring[j]
            d = ring[(j + 1) % count]
            if _segments_intersect(a, b, c, d):
                return False
    return True


def _angle_sorted(ring):
    """Order ring vertices by angle around their mean point."""
    if not ring:
        return []
    centre_x = sum(point[0] for point in ring) / len(ring)
    centre_y = sum(point[1] for point in ring) / len(ring)
    return sorted(
        ring,
        key=lambda point: math.atan2(point[1] - centre_y, point[0] - centre_x),
    )


def _is_convex(ring):
    """True when every turn goes the same way (collinear turns allowed)."""
    count = len(ring)
    sign = 0
    for index in range(count):
        cross = (
            (ring[(index + 1) % count][0] - ring[index][0])
            * (ring[(index + 2) % count][1] - ring[index][1])
            - (ring[(index + 1) % count][1] - ring[index][1])
            * (ring[(index + 2) % count][0] - ring[index][0])
        )
        if abs(cross) < 1e-9:
            continue
        current = 1 if cross > 0 else -1
        if sign and current != sign:
            return False
        sign = current
    return sign != 0


def _auto_order(ring, transformer):
    """Return angle-sorted vertices only when they form a convex polygon."""
    ordered = _angle_sorted(ring)
    if len(ordered) < 3 or not _is_simple(ordered) or not _is_convex(ordered):
        return None
    if _ring_area(ordered) < MIN_AREA_M2:
        return None
    lons, lats = transformer.transform(
        [point[0] for point in ordered],
        [point[1] for point in ordered],
        direction="INVERSE",
    )
    return [[float(lat), float(lon)] for lat, lon in zip(lats, lons)]


def _model_overlap(west, south, east, north):
    """Fraction of the parcel bbox that lies inside the training region."""
    region_w, region_s, region_e, region_n = spec.MODEL_REGION
    inner_w = max(west, region_w)
    inner_s = max(south, region_s)
    inner_e = min(east, region_e)
    inner_n = min(north, region_n)
    if inner_e <= inner_w or inner_n <= inner_s:
        return 0.0
    parcel_area = (east - west) * (north - south)
    if parcel_area <= 0:
        return 0.0
    return (inner_e - inner_w) * (inner_n - inner_s) / parcel_area


def validate_parcel(vertices, mode="polygon"):
    """Validate vertices and return the canonical ring plus soft warnings."""
    base = {
        "ok": False,
        "errors_fa": [],
        "warnings_fa": [],
        "mode": mode,
        "vertices": [],
        "area_ha": None,
        "centroid": None,
        "bbox_deg": None,
        "region_overlap": None,
        "can_auto_order": False,
        "suggested_vertices": None,
    }
    if mode not in ("rectangle2", "polygon"):
        base["errors_fa"] = ["حالت باید rectangle2 یا polygon باشد."]
        return base

    pairs, errors = _pairs(vertices)
    if errors:
        base["errors_fa"] = errors
        return base
    if mode == "rectangle2":
        if len(pairs) != 2:
            base["errors_fa"] = ["برای مستطیل دقیقاً دو گوشهٔ مقابل لازم است."]
            return base
        pairs = _rectify_rectangle(pairs[0], pairs[1])
    elif len(pairs) < 3:
        base["errors_fa"] = ["چندضلعی حداقل ۳ رأس لازم دارد."]
        return base

    bounds_errors = _check_bounds(pairs)
    if bounds_errors:
        base["errors_fa"] = bounds_errors
        return base

    try:
        _, transformer, ring = _local_ring(pairs)
    except ImportError:
        base["errors_fa"] = [PYPROJ_ERROR_FA]
        return base
    except Exception as exc:  # pyproj version/CRS problem; keep the app alive
        traceback.print_exc()
        base["errors_fa"] = [
            f"ساخت دستگاه مختصات محلی ناموفق بود: {type(exc).__name__}: {exc}"
        ]
        return base

    if len(ring) < 3:
        base["errors_fa"] = [
            "پس از حذف رأس‌های تکراری، حداقل ۳ رأس یکتا لازم است."
        ]
        return base

    area = _ring_area(ring)
    if area < MIN_AREA_M2:
        base["errors_fa"] = ["مساحت زمین تقریباً صفر است؛ رأس‌ها روی یک خط هستند."]
        return base

    warnings = []
    if not _is_simple(ring):
        base["errors_fa"].append(
            "اضلاع چندضلعی همدیگر را قطع می‌کنند؛ ترتیب رأس‌ها درست نیست."
        )
        suggested = _auto_order(ring, transformer)
        if suggested is not None:
            base["can_auto_order"] = True
            base["suggested_vertices"] = suggested
            base["errors_fa"].append(
                "با مرتب‌کردن رأس‌ها حول مرکز، چندضلعی ساده می‌شود؛ "
                "می‌توانید «مرتب‌سازی خودکار» را بزنید."
            )
        base["warnings_fa"] = warnings
        return base

    centre_x, centre_y = _ring_centroid(ring)
    centre_lon, centre_lat = transformer.transform(
        centre_x, centre_y, direction="INVERSE"
    )

    ring_lons, ring_lats = transformer.transform(
        [point[0] for point in ring],
        [point[1] for point in ring],
        direction="INVERSE",
    )
    canonical = [
        [float(lat), float(lon)] for lat, lon in zip(ring_lats, ring_lons)
    ]
    lats = [vertex[0] for vertex in canonical]
    lons = [vertex[1] for vertex in canonical]
    west, east = min(lons), max(lons)
    south, north = min(lats), max(lats)

    sanity_lat_min, sanity_lat_max, sanity_lon_min, sanity_lon_max = spec.SANITY_BBOX
    inside_box = (
        south >= sanity_lat_min
        and north <= sanity_lat_max
        and west >= sanity_lon_min
        and east <= sanity_lon_max
    )
    if not inside_box:
        outside = (
            north < sanity_lat_min
            or south > sanity_lat_max
            or east < sanity_lon_min
            or west > sanity_lon_max
        )
        warnings.append(
            "کل زمین بیرون از بازهٔ منطقی ایران است؛ عرض و طول را بررسی کنید."
            if outside
            else "بخشی از زمین بیرون از بازهٔ منطقی ایران است؛ عرض و طول را بررسی کنید."
        )

    area_ha = area / 10000.0
    if area_ha > LARGE_AREA_HA:
        warnings.append(
            f"مساحت زمین حدود {area_ha:.0f} هکتار است؛ تعداد مربع‌ها زیاد می‌شود."
        )

    overlap = _model_overlap(west, south, east, north)
    if overlap < 1:
        warnings.append(
            "بخشی از زمین بیرون از محدوده آموزش مدل است؛ نتیجه برون‌یابی است."
        )

    base.update(
        {
            "ok": True,
            "warnings_fa": warnings,
            "vertices": canonical,
            "area_ha": round(area_ha, 6),
            "centroid": {"lat": float(centre_lat), "lon": float(centre_lon)},
            "bbox_deg": [west, south, east, north],
            "region_overlap": round(overlap, 6),
        }
    )
    return base


# -------------------------------------------------------------------- grid
def size_from_count(area_m2, n_parts):
    """Cell size that splits an area into n parts, clamped to MIN_CELL_M."""
    area = _number(area_m2)
    parts = _number(n_parts)
    if area is None or area <= 0 or parts is None or parts < 1:
        return {
            "ok": False,
            "message_fa": "مساحت و تعداد قطعات باید عددی مثبت باشند.",
        }
    requested = math.sqrt(area / parts)
    effective = max(float(spec.MIN_CELL_M), requested)
    clamped = effective > requested + 1e-9
    return {
        "ok": True,
        "requested_cell_m": requested,
        "effective_cell_m": effective,
        "clamped": clamped,
        "reason_fa": MIN_CELL_REASON_FA if clamped else None,
    }


def _resolve_size(cell_size_m, n_parts, area_m2):
    """Pick the requested size: explicit cell size wins over part count."""
    if cell_size_m not in (None, ""):
        requested = _number(cell_size_m)
        if requested is None or requested <= 0:
            return {
                "ok": False,
                "message_fa": "اندازهٔ مربع باید عددی بزرگ‌تر از صفر باشد.",
            }
        clamped = requested < spec.MIN_CELL_M
        return {
            "ok": True,
            "requested_cell_m": requested,
            "effective_cell_m": max(float(spec.MIN_CELL_M), requested),
            "clamped": clamped,
            "reason_fa": MIN_CELL_REASON_FA if clamped else None,
        }
    if n_parts not in (None, ""):
        return size_from_count(area_m2, n_parts)
    requested = float(spec.DEFAULT_CELL_M)
    return {
        "ok": True,
        "requested_cell_m": requested,
        "effective_cell_m": requested,
        "clamped": False,
        "reason_fa": None,
    }


def _grid_shape(ring, size):
    """Symmetric grid around the bbox centre, row 0 north and col 0 west."""
    xs = [point[0] for point in ring]
    ys = [point[1] for point in ring]
    width = max(xs) - min(xs)
    height = max(ys) - min(ys)
    cols = max(1, math.ceil(width / size - GRID_EPS))
    rows = max(1, math.ceil(height / size - GRID_EPS))
    x_min = (min(xs) + max(xs)) / 2.0 - cols * size / 2.0
    y_max = (min(ys) + max(ys)) / 2.0 + rows * size / 2.0
    return width, height, x_min, y_max, rows, cols


def _point_in_ring(x, y, ring):
    """Ray casting with the boundary counted as inside."""
    point = (x, y)
    inside = False
    count = len(ring)
    for index in range(count):
        a = ring[index]
        b = ring[(index + 1) % count]
        if _on_segment(point, a, b):
            return True
        if (a[1] > y) != (b[1] > y):
            x_cross = (b[0] - a[0]) * (y - a[1]) / (b[1] - a[1]) + a[0]
            if x < x_cross:
                inside = not inside
    return inside


def _cut_x(a, b, x):
    """Intersection of segment AB with the vertical line x."""
    dx = b[0] - a[0]
    if abs(dx) < 1e-12:
        return (x, a[1])
    ratio = (x - a[0]) / dx
    return (x, a[1] + (b[1] - a[1]) * ratio)


def _cut_y(a, b, y):
    """Intersection of segment AB with the horizontal line y."""
    dy = b[1] - a[1]
    if abs(dy) < 1e-12:
        return (a[0], y)
    ratio = (y - a[1]) / dy
    return (a[0] + (b[0] - a[0]) * ratio, y)


def _clip_ring(ring, x0, y0, x1, y1):
    """Sutherland-Hodgman clip of a ring by an axis-aligned square."""
    points = list(ring)
    sides = (
        (lambda point: point[0] >= x0, lambda a, b: _cut_x(a, b, x0)),
        (lambda point: point[0] <= x1, lambda a, b: _cut_x(a, b, x1)),
        (lambda point: point[1] >= y0, lambda a, b: _cut_y(a, b, y0)),
        (lambda point: point[1] <= y1, lambda a, b: _cut_y(a, b, y1)),
    )
    for inside, intersect in sides:
        if not points:
            return []
        output = []
        previous = points[-1]
        for current in points:
            current_in = inside(current)
            previous_in = inside(previous)
            if current_in:
                if not previous_in:
                    output.append(intersect(previous, current))
                output.append(current)
            elif previous_in:
                output.append(intersect(previous, current))
            previous = current
        points = output
    return points


def _coverage(ring, x0, y0, x1, y1):
    """Covered fraction of one square, clipped exactly by area."""
    clipped = _clip_ring(ring, x0, y0, x1, y1)
    if len(clipped) < 3:
        return 0.0
    area = (x1 - x0) * (y1 - y0)
    if area <= 0:
        return 0.0
    return min(1.0, _ring_area(clipped) / area)


def _select_cells(ring, x_min, y_max, size, rows, cols, inclusion, threshold):
    """Return (row, col, coverage) for every included cell."""
    included = []
    for row in range(rows):
        y1 = y_max - row * size
        y0 = y1 - size
        for col in range(cols):
            x0 = x_min + col * size
            x1 = x0 + size
            if inclusion == "center":
                if not _point_in_ring((x0 + x1) / 2.0, (y0 + y1) / 2.0, ring):
                    continue
                coverage = _coverage(ring, x0, y0, x1, y1)
            else:
                coverage = _coverage(ring, x0, y0, x1, y1)
                if coverage + 1e-12 < threshold:
                    continue
            included.append((row, col, coverage))
    return included


def _smallest_cell_m(width, height):
    """Smallest whole-metre size whose bbox count fits MAX_CELLS."""
    size = max(
        float(spec.MIN_CELL_M),
        math.sqrt(max(width * height, 0.0) / spec.MAX_CELLS),
    )
    for _ in range(100000):
        cols = max(1, math.ceil(width / size - GRID_EPS))
        rows = max(1, math.ceil(height / size - GRID_EPS))
        if cols * rows <= spec.MAX_CELLS:
            return int(math.ceil(size))
        size += 1.0
    return int(math.ceil(size))


def _too_many_text(width, height, count):
    """Persian message with the smallest bbox-based size that fits."""
    smallest = _smallest_cell_m(width, height)
    return (
        f"تعداد مربع‌ها ({count}) از حد مجاز ({spec.MAX_CELLS}) بیشتر است. "
        f"کوچک‌ترین اندازهٔ مربع که در این محدوده جا می‌شود حدود {smallest} متر است."
    )


def describe_scale(cell_size_m, area_ha, forced_single_cell, region_overlap):
    """Persian scale notes; the accuracy line is always present."""
    notes = [{"level": "info", "text_fa": ACCURACY_NOTE_FA}]
    size = _number(cell_size_m)
    if size is not None and size < 1000:
        notes.append(
            {
                "level": "warn",
                "text_fa": (
                    "در مقیاس‌های ریز، تفاوت رنگ مربع‌ها تقریباً فقط از خاک می‌آید؛ "
                    "باد و رطوبت برای همه مربع‌ها تقریباً یکسان است."
                ),
            }
        )
    if size is not None and size < 5000:
        notes.append(
            {
                "level": "warn",
                "text_fa": (
                    "اعتبار مدل در این مقیاس آزمایش نشده؛ نتیجه را برای مقایسه "
                    "نسبی خاک‌ها به کار ببرید، نه خطر دقیق هر قطعه."
                ),
            }
        )
    if forced_single_cell:
        notes.append(
            {
                "level": "warn",
                "text_fa": (
                    "این زمین از یک پیکسل ۲۵۰ متری خاک کوچک‌تر است؛ "
                    "فقط یک مربع ساخته شد."
                ),
            }
        )
    overlap = _number(region_overlap)
    if overlap is not None and overlap < 1:
        notes.append(
            {
                "level": "warn",
                "text_fa": (
                    "بخشی از زمین بیرون از محدوده آموزش مدل است؛ "
                    "نتیجه برون‌یابی است."
                ),
            }
        )
    return notes


def _failed(errors, warnings=None):
    """Error payload with the same keys as a successful grid."""
    return {
        "ok": False,
        "errors_fa": list(errors),
        "warnings_fa": list(warnings or []),
        "scale_notes": [],
        "parcel": None,
        "frame": None,
        "bbox_deg": None,
        "effective": None,
        "cells": [],
        "n_cells": 0,
    }


def _plan_failed(errors, warnings=None):
    """Failure inside the shared grid plan."""
    return {"ok": False, "errors_fa": list(errors), "warnings_fa": list(warnings or [])}


def _prepare_grid(vertices, mode, cell_size_m, n_parts, inclusion, threshold):
    """Shared validation and plan for make_grid and estimate_cells."""
    checked = validate_parcel(vertices, mode)
    if not checked["ok"]:
        return _plan_failed(checked["errors_fa"])
    warnings = checked["warnings_fa"]
    if inclusion not in ("center", "coverage"):
        return _plan_failed(["نوع شمول باید center یا coverage باشد."], warnings)
    limit = _number(threshold)
    if limit is None or not 0 <= limit <= 1:
        return _plan_failed(
            ["آستانهٔ پوشش باید عددی بین ۰ و ۱ باشد."], warnings
        )
    limit = float(limit)

    size_info = _resolve_size(cell_size_m, n_parts, checked["area_ha"] * 10000.0)
    if not size_info["ok"]:
        return _plan_failed([size_info["message_fa"]], warnings)

    points = [(vertex[0], vertex[1]) for vertex in checked["vertices"]]
    try:
        frame, transformer, ring = _local_ring(points)
    except ImportError:
        return _plan_failed([PYPROJ_ERROR_FA], warnings)
    except Exception as exc:
        traceback.print_exc()
        return _plan_failed(
            [f"ساخت دستگاه مختصات محلی ناموفق بود: {type(exc).__name__}: {exc}"],
            warnings,
        )

    size = float(size_info["effective_cell_m"])
    width, height, x_min, y_max, rows, cols = _grid_shape(ring, size)
    if rows * cols > 4 * spec.MAX_CELLS:
        return _plan_failed(
            [_too_many_text(width, height, rows * cols)], warnings
        )

    included = _select_cells(
        ring, x_min, y_max, size, rows, cols, inclusion, limit
    )
    forced = not included
    if forced:
        centre_x, centre_y = _ring_centroid(ring)
        x_min = centre_x - size / 2.0
        y_max = centre_y + size / 2.0
        rows = cols = 1
        included = [
            (
                0,
                0,
                _coverage(
                    ring,
                    x_min,
                    centre_y - size / 2.0,
                    x_min + size,
                    y_max,
                ),
            )
        ]
    if len(included) > spec.MAX_CELLS:
        return _plan_failed(
            [_too_many_text(width, height, len(included))], warnings
        )

    return {
        "ok": True,
        "warnings_fa": warnings,
        "checked": checked,
        "frame": frame,
        "transformer": transformer,
        "ring": ring,
        "size": size,
        "size_info": size_info,
        "x_min": x_min,
        "y_max": y_max,
        "rows": rows,
        "cols": cols,
        "included": included,
        "forced": forced,
        "inclusion": inclusion,
    }


def _cells_payload(plan):
    """Project every included cell centre and corner, then build the list."""
    transformer = plan["transformer"]
    size = plan["size"]
    centres = []
    corners = []
    for row, col, _coverage_value in plan["included"]:
        x0 = plan["x_min"] + col * size
        y1 = plan["y_max"] - row * size
        x1 = x0 + size
        y0 = y1 - size
        centres.append(((x0 + x1) / 2.0, (y0 + y1) / 2.0))
        corners.append([(x0, y0), (x1, y0), (x1, y1), (x0, y1)])

    centre_lons, centre_lats = transformer.transform(
        [point[0] for point in centres],
        [point[1] for point in centres],
        direction="INVERSE",
    )
    flat = [point for quad in corners for point in quad]
    corner_lons, corner_lats = transformer.transform(
        [point[0] for point in flat],
        [point[1] for point in flat],
        direction="INVERSE",
    )

    cells = []
    for index, (row, col, coverage) in enumerate(plan["included"]):
        offset = index * 4
        quad = [
            [float(corner_lats[offset + step]), float(corner_lons[offset + step])]
            for step in range(4)
        ]
        cells.append(
            {
                "id": f"r{row}c{col}",
                "row": row,
                "col": col,
                "center": {
                    "lat": float(centre_lats[index]),
                    "lon": float(centre_lons[index]),
                },
                "corners": quad,
                "area_ha": round(size * size / 10000.0, 6),
                "coverage": round(max(0.0, min(1.0, coverage)), 6),
            }
        )
    return cells


def _warnings(checked, notes):
    """Merge validation warnings and warn-level scale notes, in order."""
    warnings = list(checked["warnings_fa"])
    for note in notes:
        if note["level"] == "warn" and note["text_fa"] not in warnings:
            warnings.append(note["text_fa"])
    return warnings


def make_grid(
    vertices,
    mode="polygon",
    cell_size_m=None,
    n_parts=None,
    inclusion="center",
    threshold=0.5,
):
    """Build the validated parcel plus a square-cell grid in metres."""
    plan = _prepare_grid(vertices, mode, cell_size_m, n_parts, inclusion, threshold)
    if not plan["ok"]:
        return _failed(plan["errors_fa"], plan.get("warnings_fa"))

    checked = plan["checked"]
    notes = describe_scale(
        plan["size"],
        checked["area_ha"],
        plan["forced"],
        checked["region_overlap"],
    )
    cells = _cells_payload(plan)
    size_info = plan["size_info"]

    return {
        "ok": True,
        "errors_fa": [],
        "warnings_fa": _warnings(checked, notes),
        "scale_notes": notes,
        "parcel": {
            "vertices": checked["vertices"],
            "area_ha": checked["area_ha"],
            "centroid": checked["centroid"],
        },
        "frame": {
            "proj4": plan["frame"]["proj4"],
            "x_min": plan["x_min"],
            "y_max": plan["y_max"],
            "cell_size_m": plan["size"],
            "n_rows": plan["rows"],
            "n_cols": plan["cols"],
        },
        "bbox_deg": checked["bbox_deg"],
        "effective": {
            "requested_cell_m": round(size_info["requested_cell_m"], 6),
            "effective_cell_m": plan["size"],
            "clamped": bool(size_info["clamped"]),
            "reason_fa": size_info["reason_fa"],
            "inclusion": plan["inclusion"],
            "forced_single_cell": plan["forced"],
        },
        "cells": cells,
        "n_cells": len(cells),
    }


def estimate_cells(
    vertices,
    mode="polygon",
    cell_size_m=None,
    n_parts=None,
    inclusion="center",
    threshold=0.5,
):
    """Cheap included-cell count: same rules, no cell geometry built."""
    plan = _prepare_grid(vertices, mode, cell_size_m, n_parts, inclusion, threshold)
    if not plan["ok"]:
        return {
            "ok": False,
            "errors_fa": plan["errors_fa"],
            "n_rows": 0,
            "n_cols": 0,
            "n_cells": 0,
            "forced_single_cell": False,
            "effective_cell_m": None,
            "effective": None,
            "warnings_fa": plan.get("warnings_fa", []),
        }
    size_info = plan["size_info"]
    return {
        "ok": True,
        "errors_fa": [],
        "n_rows": plan["rows"],
        "n_cols": plan["cols"],
        "n_cells": len(plan["included"]),
        "forced_single_cell": plan["forced"],
        "effective_cell_m": plan["size"],
        "effective": {
            "requested_cell_m": round(size_info["requested_cell_m"], 6),
            "effective_cell_m": plan["size"],
            "clamped": bool(size_info["clamped"]),
            "reason_fa": size_info["reason_fa"],
        },
        "warnings_fa": plan["warnings_fa"],
    }


# ------------------------------------------------------------ bridge handlers
@expose
def parcel_parse_text(text, order="latlon"):
    """Parse vertex lines from the textarea."""
    return parse_vertices_text(text, order)


@expose
def parcel_validate(vertices, mode="polygon"):
    """Validate vertices and return the canonical parcel."""
    return validate_parcel(vertices, mode)


@expose
def parcel_make_grid(
    vertices,
    mode="polygon",
    cell_size_m=None,
    n_parts=None,
    inclusion="center",
    threshold=0.5,
):
    """Build the parcel grid (JSON-safe)."""
    return make_grid(vertices, mode, cell_size_m, n_parts, inclusion, threshold)


@expose
def parcel_estimate_cells(
    vertices,
    mode="polygon",
    cell_size_m=None,
    n_parts=None,
    inclusion="center",
    threshold=0.5,
):
    """Count included cells without building their geometry."""
    return estimate_cells(vertices, mode, cell_size_m, n_parts, inclusion, threshold)


# ------------------------------------------------------------- terminal demo
if __name__ == "__main__":
    sample = [
        [35.68, 51.41],
        [35.68, 51.46],
        [35.72, 51.46],
        [35.72, 51.41],
    ]
    result = make_grid(sample, mode="polygon", cell_size_m=500)
    print("ok:", result["ok"])
    for error in result["errors_fa"]:
        print("error:", error)
    for warning in result["warnings_fa"]:
        print("warn:", warning)
    if result["ok"]:
        frame = result["frame"]
        print(
            "cells:", result["n_cells"],
            "grid:", frame["n_rows"], "x", frame["n_cols"],
            "size:", frame["cell_size_m"],
        )
        print("area_ha:", result["parcel"]["area_ha"])
        print("proj4:", frame["proj4"])
