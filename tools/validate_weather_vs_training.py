"""Manual check: provider climate features against the training table.

This is a tool, not an automated test. It calls Open-Meteo, so run it yourself:

    .venv/bin/python tools/validate_weather_vs_training.py \\
        --csv datasate_info/dataset/dataset_iran_2019_full.csv --n 12 --seed 1

It samples random training rows, rebuilds one cell per row, fetches the seven
climate features through the provider, and prints the per-feature error and the
summary. Informational only; large errors mean the request parameters need a
look.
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

from module.erosion_spec import MODEL_TRAIN_YEAR  # noqa: E402
from module.erosion_weather import (  # noqa: E402
    ATTRIBUTION,
    CLIMATE_FEATURES,
    OpenMeteoClimateProvider,
)

REQUIRED_COLUMNS = ["lon", "lat"] + CLIMATE_FEATURES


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


def _relative(training, predicted):
    """Relative absolute error, or None when training is zero."""
    if abs(training) < 1e-12:
        return None
    return abs(predicted - training) / abs(training)


def _print_row(index, row, values):
    print(
        f"\nrow {index + 1}: lon {row['lon']:.4f}  lat {row['lat']:.4f}"
    )
    print(
        f"  {'feature':<15}{'training':>12}{'provider':>12}"
        f"{'abs err':>12}{'rel err':>10}"
    )
    for name in CLIMATE_FEATURES:
        training = row[name]
        if values is None:
            print(f"  {name:<15}{training:>12.6f}{'—':>12}{'—':>12}{'—':>10}")
            continue
        predicted = float(values[name])
        relative = _relative(training, predicted)
        relative_text = "—" if relative is None else f"{100.0 * relative:.2f}%"
        print(
            f"  {name:<15}{training:>12.6f}{predicted:>12.6f}"
            f"{abs(predicted - training):>12.6f}{relative_text:>10}"
        )


def _summary(np, sample, result):
    """Per-feature MAE, max absolute error and correlation."""
    collected = {name: [] for name in CLIMATE_FEATURES}
    for index in range(len(sample)):
        values = result["features"].get(f"row{index}")
        if values is None:
            continue
        for name in CLIMATE_FEATURES:
            collected[name].append((sample[index][name], float(values[name])))

    print("\n== summary ==")
    print(f"{'feature':<15}{'n':>4}{'MAE':>12}{'max abs':>12}{'corr':>9}")
    for name in CLIMATE_FEATURES:
        pairs = collected[name]
        if not pairs:
            print(f"{name:<15}{0:>4}{'—':>12}{'—':>12}{'—':>9}")
            continue
        array = np.asarray(pairs, dtype=float)
        errors = np.abs(array[:, 0] - array[:, 1])
        correlation = float("nan")
        if len(pairs) >= 2:
            left = array[:, 0]
            right = array[:, 1]
            if left.std() > 0 and right.std() > 0:
                correlation = float(np.corrcoef(left, right)[0, 1])
        print(
            f"{name:<15}{len(pairs):>4}{errors.mean():>12.6f}"
            f"{errors.max():>12.6f}{correlation:>9.3f}"
        )


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Compare Open-Meteo climate features with training rows."
    )
    parser.add_argument("--csv", required=True, help="training CSV path")
    parser.add_argument("--n", type=int, default=12, help="number of random rows")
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

    cells = [
        {"id": f"row{index}", "center": {"lat": row["lat"], "lon": row["lon"]}}
        for index, row in enumerate(sample)
    ]
    provider = OpenMeteoClimateProvider()
    plan = provider.plan(cells, MODEL_TRAIN_YEAR)
    if not plan["ok"]:
        print("plan failed:", plan.get("message_fa"))
        return 1
    print(
        f"year {plan['year']}  nodes {plan['n_nodes']}  "
        f"approx_weight {plan['approx_weight']}"
    )
    for warning in plan["warnings_fa"]:
        print("note:", warning)

    result = provider.fetch(cells, MODEL_TRAIN_YEAR)
    if result.get("cancelled"):
        print("cancelled:", result.get("message_fa"))
        return 1
    if not result.get("features"):
        print("fetch failed:", result.get("message_fa"))
        for cell_id, message in result.get("cell_errors", {}).items():
            print(f"  {cell_id}: {message}")
        return 1

    print(f"nodes from cache: {result['n_from_cache']} of {plan['n_nodes']}")
    for index, row in enumerate(sample):
        values = result["features"].get(f"row{index}")
        _print_row(index, row, values)
        if values is None:
            message = result["cell_errors"].get(f"row{index}", "unknown error")
            print(f"  cell error: {message}")

    _summary(np, sample, result)
    print("\n" + ATTRIBUTION)
    print("informational only; large errors mean the request parameters need a look")
    return 0


if __name__ == "__main__":
    sys.exit(main())
