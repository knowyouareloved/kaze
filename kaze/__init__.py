"""kaze 風: following Japan's money into renewables.

Layers (built over 30 days, see ROADMAP.md):
  edinet  - listed companies and infrastructure funds (EDINET annual reports)
  jepx    - day-ahead power prices by area
  fit     - FIT/FIP certified renewable facilities
  bonds   - ESG bonds (JPX ESG Bond Information Platform)
  projfin - offshore wind project-finance model
"""

import json
from pathlib import Path

__version__ = "0.1.0"

DATA_DIR = Path(__file__).resolve().parent.parent / "data"


def load_universe(path: Path | None = None) -> dict:
    """Return the peer universe (data/universe.json)."""
    with open(path or DATA_DIR / "universe.json", encoding="utf-8") as f:
        return json.load(f)
