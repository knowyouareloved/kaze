"""The feature table (roadmap day 22): one row per area × day × half hour, built
as one DuckDB query over the Parquet inputs and cached by the hash of its inputs.

    from kaze.features import features, FEATURES, TARGETS
    f = features("09", "2026-05-01", "2026-06-01")
    X, y = f[FEATURES], f["target_potential_mw"]

What each column means and what a row may know: `kaze/features/sql.py`.
The cache and why the bytes are the same every time: `kaze/features/pipeline.py`.
Sizes and build times on the committed data: `data/features/FEATURES.md`.
"""
from kaze.features.pipeline import CACHE, Built, FeatureError, build, features, forecast_parquet, read, write_forecast
from kaze.features.sql import COLUMNS, FEATURES, KEYS, TARGETS

__all__ = ["CACHE", "COLUMNS", "FEATURES", "KEYS", "TARGETS", "Built", "FeatureError", "build", "features",
           "forecast_parquet", "read", "write_forecast"]
