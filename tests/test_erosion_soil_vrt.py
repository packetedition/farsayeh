"""Offline tests for the local SoilGrids VRT mirror.

Run with:  .venv/bin/python tests/test_erosion_soil_vrt.py
No network access is required.
"""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from module import erosion_soil as soil  # noqa: E402


class AbsoluteSourcesTest(unittest.TestCase):
    def test_relative_sources_become_vsicurl(self):
        sample = (
            '<VRTDataset rasterXSize="10" rasterYSize="10">\n'
            '  <SourceFilename relativeToVRT="1">'
            "./cec_0-5cm_mean/tileSG-1-2/tileSG-1-2_3-3.tif"
            "</SourceFilename>\n"
            "</VRTDataset>\n"
        )
        text = soil._absolute_sources(sample, "cec")
        self.assertIn('relativeToVRT="0"', text)
        self.assertIn(
            "/vsicurl/" + soil.BASE_URL + "/cec/cec_0-5cm_mean/"
            "tileSG-1-2/tileSG-1-2_3-3.tif",
            text,
        )
        self.assertNotIn('relativeToVRT="1"', text)


class LayerSourceCacheTest(unittest.TestCase):
    def test_cached_vrt_is_used_without_download(self):
        with tempfile.TemporaryDirectory() as tmp:
            old_dir = soil.VRT_DIR
            soil.VRT_DIR = Path(tmp)
            try:
                path = Path(tmp) / "cec.vrt"
                path.write_text("<VRTDataset/>", encoding="utf-8")
                self.assertEqual(soil._layer_source("cec"), str(path))
            finally:
                soil.VRT_DIR = old_dir


class DownloadVrtTest(unittest.TestCase):
    def test_truncated_vrt_retries_then_fails(self):
        class FakeResponse:
            text = "<VRTDataset/>"

            def raise_for_status(self):
                pass

        class FakeRequests:
            def __init__(self):
                self.calls = 0

            def get(self, url, timeout):
                self.calls += 1
                return FakeResponse()

        fake = FakeRequests()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cec.vrt"
            with mock.patch.dict(sys.modules, {"requests": fake}), \
                    mock.patch.object(soil.time, "sleep"):
                with self.assertRaises(soil.SoilError):
                    soil._download_vrt("cec", path)
            self.assertEqual(fake.calls, soil.VRT_ATTEMPTS)
            self.assertFalse(path.exists())


if __name__ == "__main__":
    unittest.main()
