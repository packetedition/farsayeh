"""Feature providers for the erosion tab.

Only the manual provider is active. The network providers are documented stubs
so the future map can fetch real features without reshaping this module.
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


class OpenMeteoProvider(FeatureProvider):
    """Future ERA5-compatible climate provider (not implemented, no network now).

    Climate features must follow the training definitions exactly, from hourly
    data of ONE calendar year:
      * speed = 10 m wind speed in m/s (Open-Meteo wind_speed_10m with
        wind_speed_unit=ms); relative_humidity_2m hourly in %.
      * wind_mean = mean of hourly speeds.
      * wind_p95 = 95th percentile of hourly speeds.
      * wind_frac_gt6 / wind_frac_gt8 = fraction of hours above 6 / 8 m/s.
      * wind_jja = mean over June-August only.
      * rh_mean / rh_jja = mean over the year / June-August.
    Training used ERA5 (0.25 deg) bilinearly interpolated to the cells; the
    Open-Meteo archive may differ slightly, so compare a few known cells first.
    """

    def get_features(self, lat, lon, year):
        raise NotImplementedError("OpenMeteoProvider is not implemented yet.")


class SoilGridsProvider(FeatureProvider):
    """Future soil provider (not implemented, no network now).

    SoilGrids 250 m layers averaged over the 0.05-degree cell, raw units,
    depth 0-5 cm (ocs 0-30 cm). No unit conversion.
    Cells are 0.05-degree squares aligned to multiples of 0.05; the cell centre
    is origin + (i + 0.5) * 0.05.
    """

    def get_features(self, lat, lon, year):
        raise NotImplementedError("SoilGridsProvider is not implemented yet.")


def check_feature_dict(features):
    """Return the missing feature names, in model order."""
    return [name for name in FEATURE_NAMES if name not in features]
