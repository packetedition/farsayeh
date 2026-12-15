"""Manual check: SoilGrids soil features against the training table.

This is a tool, not an automated test. It calls the SoilGrids servers, so run it
yourself:

    .venv/bin/python tools/validate_soil_vs_training.py \\
        --csv datasate_info/dataset/dataset_iran_2019_full.csv --n 10 --seed 1

Each sampled training row becomes one 5000 m parcel cell centred on the row's
lon/lat, and the eight soil layers are averaged over it. The training cell is a
0.05-degree square, so small differences are expected; wrong units, wrong depth
or nodata problems would show as large systematic errors. Informational only.
"""

from __future__ import annotations

import argparse
import csv
import math
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from module.erosion_parcel import make_grid  # noqa: E402
from module.erosion_soil import (  # noqa: E402
    ATTRIBUTION,
    SOIL_FEATURES,
    SoilGridsProvider,
)

REQUIRED_COLUMNS = ["lon", "lat"] + SOIL_FEATURES
CELL_M = 5000.0
HALF_M = 2000.0


def _read_rows(path):
    """Read the columns this tool needs; skip rows with non-finite values."""
    rows = []
    skipped = 0
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        missing = [
            name for name in REQUIRED_COLUMNS if name not in (reader.fieldnames or [])
        ]
        if missing:
            raise SystemExit("ستون‌های لازم در CSV نیست: " + ", ".join(missing))
        for raw in reader:
            try:
                row = {name: float(raw[name]) for name in REQUIRED_COLUMNS}
            except (TypeError, ValueError):
                skipped += 1
                continue
            if not all(math.isfinite(value) for value in row.values()):
                skipped += 1
                continue
            rows.append(row)
    if skipped:
        print(f"rows skipped (bad values): {skipped}")
    return rows


def _one_cell(lat, lon):
    """A 5000 m square cell centred on the point, built by the geometry module."""
    dlat = HALF_M / 111320.0
    dlon = HALF_M / (111320.0 * math.cos(math.radians(lat)))
    grid = make_grid(
        [[lat - dlat, lon - dlon], [lat + dlat, lon + dlon]],
        mode="rectangle2",
        cell_size_m=CELL_M,
        inclusion="center",
    )
    if not grid["ok"]:
        raise SystemExit("ساخت شبکه ناموفق بود: " + "؛ ".join(grid["errors_fa"]))
    if grid["n_cells"] != 1:
        raise SystemExit(f"expected one cell, got {grid['n_cells']}")
    return grid


def _relative(training, predicted):
    if abs(training) < 1e-12:
        return None
    return abs(predicted - training) / abs(training)


def _print_row(index, row, values, error):
    print(f"\nrow {index + 1}: lon {row['lon']:.4f}  lat {row['lat']:.4f}")
    print(
        f"  {'feature':<8}{'training':>12}{'provider':>12}"
        f"{'abs err':>12}{'rel err':>10}"
    )
    for name in SOIL_FEATURES:
        training = row[name]
        if values is None:
            print(f"  {name:<8}{training:>12.6f}{'—':>12}{'—':>12}{'—':>10}")
            continue
        predicted = float(values[name])
        relative = _relative(training, predicted)
        relative_text = "—" if relative is None else f"{100.0 * relative:.2f}%"
        print(
            f"  {name:<8}{training:>12.6f}{predicted:>12.6f}"
            f"{abs(predicted - training):>12.6f}{relative_text:>10}"
        )
    if values is None:
        print(f"  cell error: {error}")


def _summary(np, sample, results):
    """Per-layer MAE, max absolute error, mean relative error and correlation."""
    collected = {name: [] for name in SOIL_FEATURES}
    for index, row in enumerate(sample):
        values = results.get(index)
        if values is None:
            continue
        for name in SOIL_FEATURES:
            collected[name].append((row[name], float(values[name])))

    print("\n== summary ==")
    print(
        f"{'feature':<8}{'n':>4}{'MAE':>12}{'max abs':>12}"
        f"{'mean rel':>10}{'corr':>9}"
    )
    for name in SOIL_FEATURES:
        pairs = collected[name]
        if not pairs:
            print(f"{name:<8}{0:>4}{'—':>12}{'—':>12}{'—':>10}{'—':>9}")
            continue
        array = np.asarray(pairs, dtype=float)
        errors = np.abs(array[:, 0] - array[:, 1])
        relative = [
            abs(predicted - training) / abs(training)
            for training, predicted in pairs
            if abs(training) > 1e-12
        ]
        correlation = float("nan")
        if len(pairs) >= 2:
            left = array[:, 0]
            right = array[:, 1]
            if left.std() > 0 and right.std() > 0:
                correlation = float(np.corrcoef(left, right)[0, 1])
        mean_relative = f"{100.0 * float(np.mean(relative)):.2f}%" if relative else "—"
        print(
            f"{name:<8}{len(pairs):>4}{errors.mean():>12.6f}"
            f"{errors.max():>12.6f}{mean_relative:>10}{correlation:>9.3f}"
        )


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Compare SoilGrids soil features with training rows."
    )
    parser.add_argument("--csv", required=True, help="training CSV path")
    parser.add_argument("--n", type=int, default=10, help="number of random rows")
    parser.add_argument("--seed", type=int, default=1, help="random seed")
    args = parser.parse_args(argv)

    try:
        import numpy as np
    except ImportError:
        print("numpy نصب نیست. اجرا کنید: pip install numpy")
        return 1

    path = Path(args.csv)
    if not path.is_file():
        print(f"CSV پیدا نشد: {path}")
        return 1
    rows = _read_rows(path)
    if not rows:
        print("هیچ ردیف معتبری در CSV نبود.")
        return 1

    count = max(1, min(args.n, len(rows)))
    sample = random.Random(args.seed).sample(rows, count)
    if count < args.n:
        print(f"only {count} valid rows available; using all of them")

    provider = SoilGridsProvider()
    results = {}
    failures = 0
    for index, row in enumerate(sample):
        try:
            grid = _one_cell(row["lat"], row["lon"])
        except SystemExit as exc:
            print(f"row {index + 1}: {exc}")
            failures += 1
            continue
        plan = provider.plan(grid["frame"], grid["cells"])
        if not plan["ok"]:
            print(f"row {index + 1}: plan failed: {plan['errors_fa'][0]}")
            failures += 1
            continue
        values = None
        error = ""
        for tile in plan["tiles"]:
            fetched = provider.fetch_tile(grid["frame"], tile)
            for cell_id, cell in fetched["cells"].items():
                if cell["status"] == "ok":
                    values = cell["features"]
                else:
                    error = cell["warnings_fa"][0]
        results[index] = values
        _print_row(index, row, values, error)

    if not results:
        print("no cell could be validated")
        return 1

    _summary(np, sample, results)
    print(f"\nfailed rows: {failures}")
    print(ATTRIBUTION)
    print("informational only; a 5 km square differs from the 0.05-degree training cell")
    return 0


if __name__ == "__main__":
    sys.exit(main())
