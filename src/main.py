"""Entry point: importing the modules registers their @expose functions."""

from bridge import run
from module import (  # noqa: F401  (import registers handlers)
    cleaner,
    demo,
    erosion_model,
    erosion_parcel,
    erosion_pipeline,
    erosion_soil,
    erosion_weather,
    rose,
    wind_speed,
)

if __name__ == "__main__":
    cleaner.clear_assets_files()  # clear every Files in assets Directory!
    run()
