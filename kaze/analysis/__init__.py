"""Research on the ledger: when, where and why solar and wind get switched off.

Everything here is *descriptive*: it measures what the half-hourly files show,
with uncertainty, and never forecasts. The write-up is
`notes/r1-anatomy-of-curtailment.md`; every number in it is recomputed by
`notes/r1-numbers.py` from the committed files.

- `frame`:         half hours with derived columns, and one row per day (midday)
- `stats`:         the few statistics needed, written out in NumPy
- `nights`:        puzzle: Kyushu's solar at night
- `hokuriku`:      puzzle: Hokuriku's FY2024 total against the government's
- `regime`:        when curtailment happens: the residual-load boundary
- `trend`:         is it rising? like-for-like years, HAC errors, bootstrap
- `concentration`: few days, many areas at once, and the room that was left
- `figures`:       static SVG figures for the note
"""
