"""One polite HTTP client for every source (v2).

The grid, weather, calendar and EDINET fetchers each used to have their own
loop with its own pause and its own idea of an error. The rules now live here:

- **a pause per host.** At least `pause` seconds between the end of one answer
  and the next question to the same server.
- **retry only what may pass by itself**: a network error, or HTTP 500, 502,
  503, 504. A 404 is an answer. A 403 or 429 is a refusal, and asking again is
  how a short block becomes a long one, so it is never retried here (each
  fetcher then stops asking that server, see `ask_until_refused`).
- **wait longer each time, and not a round number.** Before retry n the client
  waits a random time between 0 and `base_s × 2^(n-1)`, at most `cap_s`. The
  growth gives a struggling server room; the randomness ("jitter") stops many
  clients that failed together from coming back together. If the server says
  `Retry-After`, that is waited instead, or, if it is longer than `cap_s`, the
  request is given up.
- **a retry quota per host.** Retries help with a hiccup and hurt in an outage:
  with 3 attempts each, a dead server gets three times the traffic, and kaze's
  run takes three times as long. So each host has a few retry tokens. A retry
  spends one, a good answer earns back a tenth. When Tohoku's site is down
  (data/grid/OUTAGES.md) the first requests use the tokens up, and every other
  url is still asked, once. It also caps the extra traffic of a healthy run at
  `quota` + 10% of its requests.

A retry asks the same url again, so what is requested, what is stored and what
a failed run means are unchanged: an error is still an error, it just means
"after trying again".

    client = net.Client(requests.Session(), pause=1.0)
    resp = client.get("https://…")     # any status; FetchError if no answer at all
"""
from __future__ import annotations

import datetime as dt
import logging
import random
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from typing import Any, Protocol, TypeVar
from urllib.parse import urlsplit

from kaze.errors import KazeError

log = logging.getLogger(__name__)

USER_AGENT = "kaze/0.1 (+https://github.com/knowyouareloved/kaze; open-data research)"
TRANSIENT = frozenset({500, 502, 503, 504})
# a server that answers these is refusing us, not failing: asking it for every
# other month of the area in the same run only adds load and can make a block last
REFUSED = (403, 429)
REFUND = 0.1  # retry tokens a good answer earns back

T = TypeVar("T")
R = TypeVar("R")


class FetchError(KazeError, RuntimeError):
    """A download that failed for a reason other than 'not published yet'.
    `status` is the HTTP status when the server answered, else None."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class Response(Protocol):
    """The part of `requests.Response` kaze uses (tests pass a small fake)."""
    status_code: int

    @property
    def content(self) -> bytes: ...


@dataclass(frozen=True)
class Retry:
    """How often and how long: see the module doc."""
    attempts: int = 3        # 1 = never retry
    base_s: float = 2.0
    cap_s: float = 30.0
    quota: float = 4.0       # retry tokens per host
    statuses: frozenset[int] = TRANSIENT

    def ceiling(self, retry: int) -> float:
        """The longest wait before retry number `retry` (1, 2, …)."""
        # 2.0 ** 1024 overflows; the cap is reached long before 2^30
        return min(self.cap_s, self.base_s * 2.0 ** min(retry - 1, 30))


def _sleep(seconds: float) -> None:
    """The one place a real run waits; the tests replace it (tests/conftest.py)."""
    time.sleep(seconds)


def retry_after(resp: object, now: dt.datetime | None = None) -> float | None:
    """Seconds asked for in a Retry-After header (a number or an HTTP date), or None."""
    headers = getattr(resp, "headers", None)
    text = headers.get("Retry-After") if isinstance(headers, Mapping) else None
    if not text:
        return None
    if text.strip().isascii() and text.strip().isdigit():
        return float(text)
    try:
        when = parsedate_to_datetime(text)
    except ValueError:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=dt.UTC)
    return max(0.0, (when - (now or dt.datetime.now(tz=dt.UTC))).total_seconds())


class Client:
    """A `requests.Session` (or a fake with the same `get`) that behaves."""

    def __init__(self, session: Any, pause: float = 1.0, retry: Retry | None = None, *,
                 headers: Mapping[str, str] | None = None, redact: Callable[[str], str] = str,
                 rng: random.Random | None = None,
                 sleep: Callable[[float], None] | None = None,
                 clock: Callable[[], float] | None = None):
        self.session = session
        self.pause = pause
        self.retry = retry or Retry()
        self.headers = {"User-Agent": USER_AGENT} if headers is None else dict(headers)
        self.redact = redact  # takes secrets out of anything that is logged or raised
        self._rng = rng or random.Random()
        self._sleep = sleep or (lambda s: _sleep(s))  # looked up when called
        self._clock = clock or time.monotonic
        self._answered: dict[str, float] = {}
        self._tokens: dict[str, float] = {}

    def _wait_turn(self, host: str) -> None:
        last = self._answered.get(host)
        if last is not None and (left := self.pause - (self._clock() - last)) > 0:
            self._sleep(left)

    def _may_retry(self, host: str) -> bool:
        """Spend a retry token if there is one."""
        have = self._tokens.get(host, self.retry.quota)
        if have < 1:
            return False
        self._tokens[host] = have - 1
        return True

    def get(self, url: str, timeout: float = 60, **kwargs: Any) -> Response:
        """GET `url`. Returns the answer whatever its status, after retrying the
        transient ones; raises FetchError when there was no answer at all."""
        host = urlsplit(url).netloc
        if self.headers:
            kwargs["headers"] = self.headers
        attempt = 1
        while True:
            self._wait_turn(host)
            resp: Response | None = None
            failure: Exception | None = None
            try:
                resp = self.session.get(url, timeout=timeout, **kwargs)
            except Exception as exc:  # network errors from requests or a fake session  # noqa: BLE001
                failure = exc
            self._answered[host] = self._clock()
            if resp is not None and resp.status_code not in self.retry.statuses:
                if resp.status_code < 400:
                    self._tokens[host] = min(self.retry.quota, self._tokens.get(host, self.retry.quota) + REFUND)
                return resp
            what = self.redact(f"{type(failure).__name__}: {failure}" if resp is None else f"HTTP {resp.status_code}")
            wait = self._rng.uniform(0, self.retry.ceiling(attempt))
            asked = retry_after(resp)
            if asked is not None:
                wait = asked
            if attempt >= self.retry.attempts or wait > self.retry.cap_s or not self._may_retry(host):
                if resp is None:
                    raise FetchError(what) from failure
                return resp
            log.warning("%s: %s; trying again in %.1f s (%d of %d)", self.redact(url), what, wait,
                        attempt + 1, self.retry.attempts)
            self._sleep(wait)
            attempt += 1


def client(session: Any, pause: float = 1.0) -> Client:
    """`session` as a Client. One that already is a Client comes back as it is,
    so its pauses and retry quota carry over from one group of files to the next."""
    return session if isinstance(session, Client) else Client(session, pause=pause)


def ask_until_refused(items: Iterable[T], ask: Callable[[T], R], not_asked: Callable[[T, str], R],
                      refusal: Callable[[R], str | None], refused: str | None = None) -> list[R]:
    """`ask(item)` for each item, until one is refused (`refusal(result)` says
    why); every item after that gets `not_asked(item, why)` and its url isn't
    requested in this run. Results come back in order, one per item."""
    out: list[R] = []
    for item in items:
        if refused is not None:
            out.append(not_asked(item, refused))
            continue
        result = ask(item)
        out.append(result)
        refused = refusal(result)
    return out
