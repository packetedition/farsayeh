import math
import os

import matplotlib.pyplot as plt
import numpy as np


from bridge import expose, image, show # bridge API

@expose
def wind_speed(elevation, speed, gap, start_range, end_range):
    elevation = int(elevation)
    speed = int(speed)
    gap = int(gap)
    start_range = int(start_range)
    end_range = int(end_range)
    # Loadind text show
    show(wc_status="در حال محاسبه... ")
    speeds_dir = os.path.abspath("assets/speeds")
    elevates = list(range(start_range, end_range + 1, gap))

    if elevates[-1] != end_range:
        elevates.append(end_range)

    speeds = [calculate_wind_speed(speed, elevation, e) for e in elevates]
    show(wc_status="رسم نمودار ۱ از ۲...")
    draw_chart(
        speed, elevation, elevates, speeds, "first.png", gap, start_range, end_range
    )
    show(
        wc_status="رسم نمودار ۲ از ۲...",
        windspeed_image_1=image(os.path.join(speeds_dir, "first.png")),
    )
    elevates = list(map(math.log10, elevates))
    speeds = list(map(math.log10, speeds))

    # ادامه‌ی خط تا x=0 (یعنی ارتفاع 1 متر) و ذخیره‌ی محل برخورد با محور Y
    y_intercept = math.log10(calculate_wind_speed(speed, elevation, 1))
    elevates.insert(0, 0)
    speeds.insert(0, y_intercept)

    draw_chart(
        math.log10(speed),
        math.log10(elevation),
        elevates,
        speeds,
        "second.png",
        0.5,
        0,
        math.log10(end_range),
        show_initial_point=False,
        y_intercept=y_intercept,
    )
    show(
        wc_status="محاسبه انجام شد.",
        z0=f"{y_intercept:.3f}",
        windspeed_image_2=image(os.path.join(speeds_dir, "second.png")),
    )


def draw_chart(
    initial_speed,
    initial_elevation,
    elevates,
    speeds,
    name,
    gap,
    start_range,
    end_range,
    show_initial_point=True,
    y_intercept=None,
):

    save_dir = os.path.abspath("assets/speeds")
    # ساخت پوشه در صورت نبودن
    os.makedirs(save_dir, exist_ok=True)

    x = np.array(elevates)
    y = np.array(speeds)

    plt.figure(figsize=(10, 6))

    # رسم خط اصلی
    plt.plot(x, y, color="blue", linestyle="-", label="خط سرعت باد")

    # نمایش نقاط اصلی
    plt.scatter(x, y, color="blue", s=35, zorder=3)

    # نمایش فقط مقدار Y بالای هر نقطه
    for xi, yi in zip(x, y):
        plt.annotate(
            f"{yi:.2f}",
            (xi, yi),
            xytext=(0, 7),
            textcoords="offset points",
            ha="center",
            fontsize=8,
        )

    if show_initial_point:
        # نمایش نقطه دلخواه
        plt.scatter(
            initial_elevation,
            initial_speed,
            color="red",
            s=100,
            marker="o",
            label="نقطه‌ی اولیه",
            zorder=10,
        )

        # نمایش مقدار Y نقطه دلخواه
        plt.annotate(
            f"{initial_speed}",
            (initial_elevation, initial_speed),
            xytext=(0, 10),
            textcoords="offset points",
            ha="center",
            color="red",
            fontsize=9,
        )

    if y_intercept is not None:
        # نمایش محور Y در x=0 و نقطه‌ی برخورد خط با آن
        plt.axvline(0, color="black", linewidth=1)
        plt.scatter(
            0,
            y_intercept,
            color="green",
            s=100,
            marker="o",
            label="تقاطع با محور Y",
            zorder=10,
        )
        plt.annotate(
            f"y={y_intercept:.3f}",
            (0, y_intercept),
            xytext=(15, -25),
            textcoords="offset points",
            color="green",
            fontsize=9,
            arrowprops=dict(arrowstyle="->", color="green"),
        )

    # تنظیم محور X
    plt.xlim(start_range - gap * 0.3, end_range + gap * 0.3)

    ticks = [t for t in plt.xticks()[0] if start_range <= t <= end_range]
    ticks.extend([start_range, end_range])
    plt.xticks(sorted(set(ticks)))  # pyright: ignore[reportArgumentType]

    # تنظیم خودکار محور Y با توجه به تمام نقاط
    all_y = np.append(y, initial_speed) if show_initial_point else y
    y_min = np.min(all_y)
    y_max = np.max(all_y)

    margin = (y_max - y_min) * 0.1

    if margin == 0:
        margin = 1

    plt.ylim(y_min - margin, y_max + margin)

    # تنظیمات نهایی
    plt.xlabel("Elevation")
    plt.ylabel("Speed")
    plt.title("سرعت باد")

    plt.grid(True, linestyle="--", alpha=0.5)
    plt.legend()
    plt.tight_layout()

    # مسیر فایل
    save_path = os.path.join(save_dir, name)

    # ذخیره نمودار
    plt.savefig(save_path, dpi=300, bbox_inches="tight")


def calculate_wind_speed(initial_speed, initial_elevation, second_elevation) -> float:
    return initial_speed / ((initial_elevation / second_elevation) ** 0.14)


if __name__ == "__main__":
    wind_speed(10, 5, 10, 10, 100)
