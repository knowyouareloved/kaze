"""The Parquet store against the simplest store there is (v2).

`kaze.data.store.build` is incremental: it looks at what changed and does only
that. The model it is compared with deletes everything and builds from
scratch. The claim is that nobody can tell the difference, whatever happened
before: after any mix of new, corrected, reverted, damaged and deleted raw
files, a lost or cut-off state file, a cut-off partition, and builds killed at
any file operation, one finished build leaves **the same bytes** as a full one.

Hypothesis picks the steps and, when the claim fails, shrinks them to the
shortest story that breaks it. All raw files are SYNTHETIC.

    HYPOTHESIS_PROFILE=explore python -m pytest tests/test_store_model.py
"""
from __future__ import annotations

import functools
import io
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

import pandas as pd
import pytest
from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, rule
from test_data_store import write_raw
from test_grid_legacy import make_legacy_csv
from test_grid_parse import make_csv

from kaze.data import store as ds

ROOT = Path(__file__).resolve().parents[1]
MONTHS = [(2098, 12), (2099, 1), (2099, 2)]
BROKEN = b"SYNTHETIC, not a grid file\r\n"


@functools.cache
def month_bytes(year: int, month: int, variant: int, time_label: str = "end") -> bytes:
    """A SYNTHETIC one-day month. Variant 0 doesn't parse; the others differ in one value."""
    if variant == 0:
        return BROKEN

    def tweak(row, day, slot):
        row["原子力"] = str(3000 + variant)
    data = make_csv(days=1, year=year, month=month, tweak=tweak)
    if time_label == "start":  # the other areas write 0:00 … 23:30
        lines = data.decode("cp932").split("\r\n")
        for i in range(2, 50):
            cells = lines[i].split(",")
            cells[1] = f"{(i - 2) // 2}:{(i - 2) % 2 * 30:02d}"
            lines[i] = ",".join(cells)
        data = "\r\n".join(lines).encode("cp932")
    return data


@functools.cache
def hourly_bytes(year: int, variant: int) -> bytes:
    """Variant 0 doesn't parse; 1 and 2 are the same day with another nuclear
    value; 3 is another month, so another partition."""
    if variant == 0:
        return BROKEN

    def tweak(row, day, hour):
        for column in ("原子力", "合計", "東京エリア需要"):
            row[column] = str(int(row[column]) + variant)
    return make_legacy_csv(days=1, year=year, month=5 if variant == 3 else 4, tweak=tweak)


def tree(store: Path) -> dict[str, bytes]:
    """Every file in the store, by path (without the lock, which is always empty)."""
    return {p.relative_to(store).as_posix(): p.read_bytes() for p in sorted(store.rglob("*"))
            if p.is_file() and p.name != ds.LOCK}


class Killed(BaseException):
    """Stands in for SIGKILL: nothing after it reaches the disk."""


class KillAt:
    """Let `n` file operations happen, then fail that one and every later one,
    clean-up included, as if the process were gone."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, n: int):
        self.left, self.dead = n, False
        for owner, name in [(os, "replace"), (ds.pq, "write_table"), (Path, "write_bytes"), (shutil, "rmtree"),
                            (Path, "rmdir")]:
            monkeypatch.setattr(owner, name, self.wrap(getattr(owner, name), counts=True))
        monkeypatch.setattr(Path, "unlink", self.wrap(Path.unlink, counts=False))

    def wrap(self, real, counts: bool):
        @functools.wraps(real)
        def call(*args, **kwargs):
            if counts:
                self.left -= 1
                self.dead = self.dead or self.left < 0
            if self.dead:
                raise Killed
            return real(*args, **kwargs)
        return call


# None: go on changing things; -1: build now; 0 to 12: a build killed at that file operation
THEN = st.one_of(st.none(), st.just(-1), st.just(-1), st.integers(0, 12))


class StoreMachine(RuleBasedStateMachine):
    def __init__(self):
        super().__init__()
        self.tmp = Path(tempfile.mkdtemp(prefix="kaze-model-"))
        self.raw, self.store = self.tmp / "raw", self.tmp / "store"
        self.raw.mkdir()
        self.finished = False

    def teardown(self):
        shutil.rmtree(self.tmp)

    # ---- what the fetch or an operator can do to the raw files

    @rule(month=st.sampled_from(MONTHS), variant=st.integers(0, 2), listed=st.booleans(), then=THEN)
    def write_month(self, month, variant, listed, then):
        write_raw(self.raw, "09", *month, month_bytes(*month, variant), manifest=listed)
        if not listed:  # a file the manifest has never heard of
            path = self.raw / "09" / "manifest.json"
            m = json.loads(path.read_text())
            m["files"].pop(f"eria_jukyu_{month[0]}{month[1]:02d}_09.csv", None)
            path.write_text(json.dumps(m))
        self.after(then)

    @rule(month=st.sampled_from(MONTHS), then=THEN)
    def delete_month(self, month, then):
        (self.raw / "09" / f"eria_jukyu_{month[0]}{month[1]:02d}_09.csv").unlink(missing_ok=True)
        self.after(then)

    @rule(month=st.sampled_from(MONTHS), variant=st.integers(1, 2), then=THEN)
    def write_chubu_csv(self, month, variant, then):
        write_raw(self.raw, "04", *month, month_bytes(*month, variant, "start"))
        self.after(then)

    @rule(variants=st.lists(st.integers(0, 2), min_size=3, max_size=3), damaged=st.booleans(), then=THEN)
    def write_chubu_zip(self, variants, damaged, then):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for (y, m), v in zip(MONTHS, variants, strict=True):
                z.writestr(zipfile.ZipInfo(f"eria_jukyu_{y}{m:02d}_04.csv", (2099, 2, 2, 9, 44, 0)), month_bytes(y, m, v, "start"))
        data = bytearray(buf.getvalue())
        if damaged:
            data[60:90] = b"\xff" * 30
        (self.raw / "04").mkdir(exist_ok=True)
        (self.raw / "04" / "eria_jukyu_2099.zip").write_bytes(data)
        self.after(then)

    @rule(year=st.sampled_from([2091, 2092]), variant=st.integers(0, 3), then=THEN)
    def write_hourly(self, year, variant, then):
        (self.raw / "03").mkdir(exist_ok=True)
        (self.raw / "03" / f"area-{year}.csv").write_bytes(hourly_bytes(year, variant))
        self.after(then)

    @rule(year=st.sampled_from([2091, 2092]), then=THEN)
    def delete_hourly(self, year, then):
        (self.raw / "03" / f"area-{year}.csv").unlink(missing_ok=True)
        self.after(then)

    @rule(month=st.sampled_from(MONTHS), n=st.integers(2, 6))
    def correction_taken_back(self, month, n):
        """A month goes A, B, A, with the build of B killed on the way."""
        self.write_month(month, 1, True, then=-1)
        self.write_month(month, 2, True, then=n)
        self.write_month(month, 1, True, then=-1)

    @rule(month=st.sampled_from(MONTHS), after=st.sampled_from([0, None]))
    def good_month_then_a_bad_or_no_file(self, month, after):
        self.write_month(month, 1, True, then=-1)
        if after is None:
            self.delete_month(month, then=-1)
        else:
            self.write_month(month, after, True, then=-1)

    @rule(n=st.integers(2, 6))
    def hourly_correction_taken_back(self, n):
        self.write_hourly(2091, 1, then=-1)
        self.write_hourly(2091, 2, then=n)
        self.write_hourly(2091, 1, then=-1)

    # ---- what can happen to the store

    @rule(cut=st.sampled_from([None, 0, 40]), then=THEN)
    def lose_the_state_file(self, cut, then):
        path = self.store / ds.STATE
        if path.exists():
            data = path.read_bytes()
            path.unlink()
            if cut is not None:
                path.write_bytes(data[:cut])
        self.after(then)

    @rule(pick=st.integers(0, 99), then=THEN)
    def cut_off_a_partition(self, pick, then):
        parts = sorted(self.store.glob(f"area=*/*/*/{ds.PART}"))
        if parts:
            path = parts[pick % len(parts)]
            path.write_bytes(path.read_bytes()[:100])
        self.after(then)

    # ---- builds, finished or not

    def after(self, then: int | None):
        """What follows a change: nothing yet, a build, or a build killed at operation `then`."""
        self.finished = False
        if then is not None:
            self.build() if then < 0 else self.killed_build(then, force=False)

    @rule(n=st.integers(0, 25), force=st.booleans())
    def killed_build(self, n, force):
        with pytest.MonkeyPatch.context() as mp:
            KillAt(mp, n)
            try:
                ds.build(self.raw, self.store, force=force)
                ds.build_hourly(self.raw, self.store, force=force)
            except Killed:
                pass
        self.finished = False

    @rule()
    def build(self):
        ds.build(self.raw, self.store)
        ds.build_hourly(self.raw, self.store)
        self.finished = True

    # ---- the claim

    @invariant()
    def a_finished_build_equals_a_full_one(self):
        if not self.finished:
            return
        with tempfile.TemporaryDirectory() as tmp:
            full = Path(tmp) / "store"
            ds.build(self.raw, full)
            ds.build_hourly(self.raw, full)
            got, want = tree(self.store), tree(full)
        assert sorted(got) == sorted(want)
        assert [k for k in want if got[k] != want[k]] == []
        again = ds.build(self.raw, self.store)
        assert again.written == [] and again.removed == []


TestStoreModel = StoreMachine.TestCase
TestStoreModel.settings = settings(max_examples=30 if settings.default.max_examples <= 50 else 500,
                                   stateful_step_count=14)


# ---------------------------------------------------------------- the stories worth keeping as examples

def test_found_a_correction_taken_back_after_a_crash_was_missed(tmp_path, monkeypatch):
    """Built from A; B arrives, the build writes B's partition and is killed
    before it can write that down; the operator goes back to A. The old state
    file said "built from A" and the partition existed, so B was served."""
    raw, store = tmp_path / "raw", tmp_path / "store"
    a, b = month_bytes(2099, 1, 1), month_bytes(2099, 1, 2)
    write_raw(raw, "09", 2099, 1, a)
    ds.build(raw, store)
    before = tree(store)
    write_raw(raw, "09", 2099, 1, b)
    real = ds._save_state

    def dies_at_the_end(where, state):
        if "pending" not in state:
            raise Killed
        real(where, state)
    monkeypatch.setattr(ds, "_save_state", dies_at_the_end)
    with pytest.raises(Killed):
        ds.build(raw, store)
    monkeypatch.undo()
    write_raw(raw, "09", 2099, 1, a)
    assert ds.build(raw, store).written == ["area=09/year=2099/month=01"]
    assert tree(store) == before


def test_found_a_partition_nobody_knows_is_not_served(tmp_path):
    """The state file is lost and a raw month is gone: its partition used to
    stay in the store for ever, and load() read it."""
    raw, store = tmp_path / "raw", tmp_path / "store"
    write_raw(raw, "09", 2099, 1, month_bytes(2099, 1, 1))
    gone = write_raw(raw, "09", 2099, 2, month_bytes(2099, 2, 1))
    ds.build(raw, store)
    (store / ds.STATE).unlink()
    gone.unlink()
    assert ds.build(raw, store).removed == ["area=09/year=2099/month=02"]
    assert len(ds.load("09", raw=raw, store=store, check=False)) == 48


def test_found_an_old_chubu_csv_no_longer_hides_the_newer_zip(tmp_path):
    """Chubu's server keeps two months as csvs. Once a third one is on disk the
    oldest is never downloaded again, while the zip goes on being corrected."""
    raw, store = tmp_path / "raw", tmp_path / "store"
    for m in MONTHS:
        write_raw(raw, "04", *m, month_bytes(*m, 1, "start"))
    with zipfile.ZipFile(raw / "04" / "eria_jukyu_2099.zip", "w") as z:
        for y, m in MONTHS:
            z.writestr(zipfile.ZipInfo(f"eria_jukyu_{y}{m:02d}_04.csv", (2099, 2, 2, 9, 44, 0)), month_bytes(y, m, 2, "start"))
    df = ds.load("04", raw=raw, store=store, check=False)
    assert df.groupby("date")["nuclear_mw"].first().tolist() == [3002, 3001, 3001]
    assert ds.superseded(raw) == [f"04/eria_jukyu_2099.zip:eria_jukyu_{y}{m:02d}_04.csv" for y, m in MONTHS[1:]]
    pd.testing.assert_frame_equal(df, ds.gp.parse_dir(raw / "04"))   # the reader without a store agrees


def test_found_a_zip_packed_too_early_does_not_bring_old_numbers_back(tmp_path):
    """The other side of the test above, as it would have gone in january 2027:
    a third month arrives, but the zip was last packed while the oldest csv was
    still being refreshed. The csv holds the later correction and has to stay."""
    raw, store = tmp_path / "raw", tmp_path / "store"
    for m in MONTHS:
        write_raw(raw, "04", *m, month_bytes(*m, 1, "start"))
    name = "eria_jukyu_209812_04.csv"

    def pack(day: tuple[int, int, int]) -> int:
        with zipfile.ZipFile(raw / "04" / "eria_jukyu_2098.zip", "w") as z:
            z.writestr(zipfile.ZipInfo(name, (*day, 9, 44, 0)), month_bytes(2098, 12, 2, "start"))
        return int(ds.load("04", raw=raw, store=store, check=False)["nuclear_mw"].iloc[0])

    assert pack((2099, 1, 31)) == 3001      # december was still refreshed in january
    assert pack((2099, 2, 1)) == 3002       # from february on only the zip is


def test_found_the_state_file_names_where_the_bytes_are_now(tmp_path):
    """The csv of a month arrives with the same bytes as the zip's copy: the
    partition is right, but the state file went on naming the zip as its source."""
    raw, store = tmp_path / "raw", tmp_path / "store"
    (raw / "04").mkdir(parents=True)
    body = month_bytes(2098, 12, 1, "start")
    with zipfile.ZipFile(raw / "04" / "eria_jukyu_2098.zip", "w") as z:
        z.writestr("eria_jukyu_209812_04.csv", body)
    source = lambda: ds.load_state(store)["partitions"]["area=04/year=2098/month=12"]["source_file"]
    ds.build(raw, store)
    assert source() == "eria_jukyu_2098.zip:eria_jukyu_209812_04.csv"
    write_raw(raw, "04", 2098, 12, body)
    assert ds.build(raw, store).written == []
    assert source() == "eria_jukyu_209812_04.csv"


# ---------------------------------------------------------------- real processes

def command(raw: Path, store: Path) -> list[str]:
    return [sys.executable, "-m", "kaze.data", "--raw", str(raw), "--store", str(store)]


@pytest.fixture
def many_months(tmp_path):
    raw = tmp_path / "raw"
    for m in range(1, 13):
        write_raw(raw, "09", 2099, m, month_bytes(2099, m, 1))
    full = tmp_path / "full"
    ds.build(raw, full)
    ds.build_hourly(raw, full)          # `python -m kaze.data` does both
    return raw, full


@pytest.mark.skipif(os.name != "posix", reason="needs SIGKILL")
def test_sigkill_then_rerun_gives_the_same_bytes(tmp_path, many_months):
    raw, full = many_months
    store = tmp_path / "store"
    kills = 0
    for partitions in (1, 4, 8):
        p = subprocess.Popen(command(raw, store), cwd=ROOT, stdout=subprocess.DEVNULL)
        deadline = time.monotonic() + 60
        while p.poll() is None and time.monotonic() < deadline:
            if len(list(store.glob(f"area=*/*/*/{ds.PART}"))) >= partitions:
                p.send_signal(signal.SIGKILL)
                break
        kills += p.wait() == -signal.SIGKILL
    assert kills >= 1
    assert subprocess.run(command(raw, store), cwd=ROOT, stdout=subprocess.DEVNULL, check=False).returncode == 0
    assert tree(store) == tree(full)


@pytest.mark.skipif(os.name != "posix", reason="the lock needs fcntl")
def test_two_builds_at_once_take_turns(tmp_path, many_months):
    raw, full = many_months
    store = tmp_path / "store"
    both = [subprocess.Popen(command(raw, store), cwd=ROOT, stdout=subprocess.PIPE, text=True) for _ in range(2)]
    said = [p.communicate(timeout=120)[0] for p in both]
    assert [p.returncode for p in both] == [0, 0]
    assert sorted("12 written" in s for s in said) == [False, True]     # the second one had nothing left to do
    assert tree(store) == tree(full)
