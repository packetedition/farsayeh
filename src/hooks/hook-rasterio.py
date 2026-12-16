"""Collect rasterio's GDAL/PROJ data and Windows delvewheel DLLs."""

from PyInstaller.compat import is_win
from PyInstaller.utils.hooks import collect_delvewheel_libs_directory

binaries = []
if is_win:
    _, binaries = collect_delvewheel_libs_directory("rasterio")
