"""Feature providers for the erosion tab.

The manual provider lives here; the ERA5 climate provider is in
erosion_weather.py and the SoilGrids provider in erosion_soil.py. The abstract
interface keeps the future pipeline independent of the actual data source.
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from module.erosion_spec import FEATURE_NAMES


class FeatureProvider(ABC):
    """One source of the 15 model features for a cell."""

    @abstractmethod
    def get_features(self, lat, lon, year):
        """Return a dict with exactly the 15 feature names for one cell."""


class ManualProvider(FeatureProvider):
    """Features typed by the user; coordinates are optional metadata."""

    def __init__(self, features):
        self.features = dict(features)

    def get_features(self, lat=None, lon=None, year=None):
        return dict(self.features)


def check_feature_dict(features):
    """Return the missing feature names, in model order."""
    return [name for name in FEATURE_NAMES if name not in features]
