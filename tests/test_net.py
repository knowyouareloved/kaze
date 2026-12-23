"""Tests for kaze.net, the one polite client. No network and no real waiting:
the session, the clock and the random numbers are all fakes."""
from __future__ import annotations

import datetime as dt
import logging
import random

import pytest
from hypothesis import given
from hypothesis import strategies as st

from kaze import net

URL = "https://grid.example.invalid/a.csv"
OTHER = "https://weather.example.invalid/b.json"


class Answer:
    def __init__(self, status_code=200, content=b"x", headers=None):
        self.status_code, self.content, self.headers = status_code, content, headers or {}


class Server:
    """Gives its answers in order (the last one for ever) on a clock of its own."""

    def __init__(self, *answers, takes: float = 0.0):
        self.answers, self.takes = list(answers), takes
        self.now = 100.0
        self.calls: list[tuple[str, float]] = []   # url, time asked
        self.slept: list[float] = []

    def get(self, url, timeout=None, **kwargs):
        self.calls.append((url, self.now))
        self.now += self.takes
        a = self.answers[min(len(self.calls), len(self.answers)) - 1]
        if isinstance(a, Exception):
            raise a
        return a

    def sleep(self, s):
        self.slept.append(s)
        self.now += s

    def client(self, pause=0.0, **retry) -> net.Client:
        return net.Client(self, pause, net.Retry(**retry), rng=random.Random(1), sleep=self.sleep,
                          clock=lambda: self.now)


@pytest.mark.parametrize("status", [200, 304, 400, 401, 403, 404, 410, 429])
def test_an_answer_is_an_answer_and_is_not_asked_for_again(status):
    s = Server(Answer(status))
    assert s.client().get(URL).status_code == status and len(s.calls) == 1


@pytest.mark.parametrize("hiccup", [Answer(500), Answer(502), Answer(503), Answer(504), ConnectionError("reset"),
                                    TimeoutError("slow")])
def test_a_hiccup_is_retried(hiccup, caplog):
    s = Server(hiccup, Answer(200, b"data"))
    assert s.client().get(URL).content == b"data"
    assert [u for u, _ in s.calls] == [URL, URL]       # the same url, not another one
    assert "trying again" in caplog.text and caplog.records[0].levelno == logging.WARNING


def test_it_gives_up_after_the_last_attempt():
    s = Server(Answer(503))
    assert s.client(attempts=3).get(URL).status_code == 503 and len(s.calls) == 3
    s = Server(ConnectionError("no route"))
    with pytest.raises(net.FetchError, match="ConnectionError: no route") as e:
        s.client(attempts=3).get(URL)
    assert len(s.calls) == 3 and e.value.status is None


def test_pause_is_per_host_and_counts_from_the_last_answer():
    s = Server(Answer(), takes=0.4)
    c = s.client(pause=1.0)
    for url in (URL, URL, OTHER, URL):
        c.get(url)
    assert [round(t, 6) for _, t in s.calls] == [100.0, 101.4, 101.8, 102.8]


@given(st.integers(1, 5000), st.floats(0.01, 60), st.floats(0.01, 600))
def test_the_wait_before_a_retry_never_passes_the_cap_or_the_doubling(retry, base, cap):
    r = net.Retry(base_s=base, cap_s=cap)
    assert 0 < r.ceiling(retry) <= cap
    assert r.ceiling(1) == min(cap, base)
    assert r.ceiling(retry) <= r.ceiling(retry + 1)


def test_waits_grow_and_are_spread_out():
    s = Server(Answer(503))
    s.client(attempts=8, base_s=2, cap_s=30, quota=99).get(URL)
    assert len(s.slept) == 7
    assert all(0 <= w <= m for w, m in zip(s.slept, [2, 4, 8, 16, 30, 30, 30], strict=True))
    assert len(set(s.slept)) == 7


def test_retry_after_is_obeyed_or_the_request_is_given_up():
    s = Server(Answer(503, headers={"Retry-After": "7"}), Answer())
    assert s.client().get(URL).status_code == 200 and s.slept == [7.0]
    s = Server(Answer(503, headers={"Retry-After": "3600"}), Answer())
    assert s.client(cap_s=30).get(URL).status_code == 503 and s.slept == [] and len(s.calls) == 1


def test_retry_after_reads_seconds_dates_and_nonsense():
    now = dt.datetime(2099, 1, 1, 0, 0, tzinfo=dt.UTC)
    ask = lambda text: net.retry_after(Answer(503, headers={"Retry-After": text}), now)
    assert ask("12") == 12.0
    assert ask("Thu, 01 Jan 2099 00:00:20 GMT") == 20.0
    assert ask("Wed, 31 Dec 2098 23:00:00 GMT") == 0.0
    assert ask("soon") is None and ask("²") is None and net.retry_after(object()) is None


def test_a_dead_host_stops_being_retried_but_every_url_is_still_asked():
    s = Server(ConnectionError("NameResolutionError"))
    c = s.client(attempts=3, quota=4)
    for _ in range(35):                                  # Tohoku's 35 months
        with pytest.raises(net.FetchError):
            c.get(URL)
    assert len(s.calls) == 35 + 4                        # not 35 × 3


def test_one_dead_host_does_not_use_up_the_retries_of_another():
    s = Server(*[Answer(503)] * 10, Answer(503), Answer(200))
    c = s.client(attempts=3, quota=2)
    for _ in range(8):
        c.get(URL)
    assert len(s.calls) == 10
    assert c.get(OTHER).status_code == 200 and len(s.calls) == 12


@given(st.lists(st.sampled_from([200, 200, 200, 404, 503]), min_size=1, max_size=300))
def test_extra_traffic_is_capped_whatever_the_server_does(statuses):
    s = Server(*[Answer(x) for x in statuses], Answer(200))
    c = s.client(attempts=3, quota=4)
    asked = 0
    while len(s.calls) < len(statuses):
        c.get(URL)
        asked += 1
    assert len(s.calls) - asked <= 4 + net.REFUND * asked + 1e-9


def test_client_is_reused_not_wrapped_twice():
    c = net.Client(Server(Answer()), pause=3)
    assert net.client(c, pause=0) is c
    assert net.client(Server(Answer()), pause=0).pause == 0


def test_every_request_says_who_is_asking():
    seen = {}

    class S:
        def get(self, url, timeout=None, headers=None):
            seen.update(headers)
            return Answer()
    net.Client(S()).get(URL)
    assert seen["User-Agent"].startswith("kaze/")


# ---------------------------------------------------------------- ask_until_refused

@given(st.lists(st.booleans(), max_size=12), st.booleans())
def test_nothing_is_asked_after_a_refusal(refuses, already):
    asked = []

    def ask(i):
        asked.append(i)
        return i
    out = net.ask_until_refused(range(len(refuses)), ask, not_asked=lambda i, why: (i, why),
                                refusal=lambda i: f"{i} refused" if refuses[i] else None,
                                refused="before" if already else None)
    first = next((i for i, r in enumerate(refuses) if r), len(refuses))
    n = 0 if already else min(first + 1, len(refuses))
    why = "before" if already else f"{first} refused"
    assert asked == list(range(n))
    assert out == list(range(n)) + [(i, why) for i in range(n, len(refuses))]
