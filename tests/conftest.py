"""Settings shared by every test.

Hypothesis (property-based tests) makes up inputs. Here it makes up the same
ones on every run: a test that is green today and red tomorrow on the same
commit teaches people to press "re-run". To search further than CI does:

    HYPOTHESIS_PROFILE=explore python -m pytest tests/test_properties_grid.py
"""
from __future__ import annotations

import os

from hypothesis import HealthCheck, settings

_COMMON = {"deadline": None, "suppress_health_check": [HealthCheck.too_slow]}
settings.register_profile("kaze", derandomize=True, max_examples=50, **_COMMON)
settings.register_profile("explore", max_examples=2000, **_COMMON)
settings.load_profile(os.environ.get("HYPOTHESIS_PROFILE", "kaze"))
