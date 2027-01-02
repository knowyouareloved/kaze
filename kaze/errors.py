"""What can go wrong in kaze, as one small family of exceptions.

Every error kaze raises on purpose is a `KazeError`, so a caller (a workflow
step, a notebook) can write `except KazeError` and still let real bugs
through. The classes live next to the code that raises them; this module only
holds the root, so nothing has to import anything heavy to catch one.

    KazeError
    ├── kaze.net.FetchError            a download failed (`.status` = the HTTP answer)
    ├── kaze.grid.parse.ParseError     a grid file isn't in a known format
    ├── kaze.weather.parse.ParseError  a weather response isn't what was asked for
    ├── kaze.weather.forecast.LeakageError   a model was about to see the future
    ├── kaze.backtest.BacktestError    a backtest set up so its score wouldn't be honest
    ├── kaze.weather.points.PointError the point list makes no sense
    ├── kaze.calendar.CalendarError    the holiday list isn't what it should be
    ├── kaze.data.store.StoreError     the Parquet store can't answer
    ├── kaze.data.contract.ContractError     a table breaks a rule of the data contract
    ├── kaze.data.provenance.ProvenanceError a number can't be traced back to its file
    ├── kaze.grid.revisions.RevisionError    the git history can't answer
    ├── kaze.capacity.portal.PortalError     the FIT/FIP page or a download isn't what kaze expects (`.status`)
    ├── kaze.capacity.read.FormatError       a portal Excel file isn't in the known layout
    ├── kaze.capacity.municipality.MunicipalityError  the code list or an alias makes no sense
    ├── kaze.capacity.build.AreaError        the prefecture -> grid area rule makes no sense
    └── kaze.edinet.client.EdinetError an EDINET request failed

Each class also keeps the built-in base it had before (`ValueError` or
`RuntimeError`), so older `except` clauses still work.
"""


class KazeError(Exception):
    """Anything kaze refuses to do, with a message that says why."""
