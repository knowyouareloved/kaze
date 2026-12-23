"""Where the panels are: METI's certified FIT/FIP facilities (roadmap day 17).

`python -m kaze.capacity --fetch` downloads the portal's monthly release
(one Excel file per prefecture), matches every facility's address to a
municipality with MIC's code list, and writes capacity per municipality,
prefecture and grid area to data/capacity/ (see build.py). The raw files
are not committed: they are large and hold operators' names and numbers.
"""
from .build import aggregate, prefecture_areas, split_prefectures
from .municipality import Matcher, matcher, read_code_list
from .read import Facility, FormatError, read_file

__all__ = ["Facility", "FormatError", "Matcher", "aggregate", "matcher", "prefecture_areas",
           "read_code_list", "read_file", "split_prefectures"]
