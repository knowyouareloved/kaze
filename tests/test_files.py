"""Tests for kaze.files: all-or-nothing writes. The bytes are SYNTHETIC."""
from __future__ import annotations

import os
import signal
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from kaze import files

ROOT = Path(__file__).resolve().parents[1]


def leftovers(folder: Path) -> list[Path]:
    return [p for p in folder.rglob("*") if p.name.endswith(files.PART)]


def test_write_if_changed_says_what_it_did(tmp_path):
    p = tmp_path / "a" / "b.bin"
    assert files.write_if_changed(p, b"1") == "new"
    before = p.stat()
    assert files.write_if_changed(p, b"1") == "unchanged"
    assert (p.stat().st_mtime_ns, p.stat().st_ino) == (before.st_mtime_ns, before.st_ino)
    assert files.write_if_changed(p, b"2") == "changed"
    assert p.read_bytes() == b"2" and not leftovers(tmp_path)


def test_write_if_changed_with_its_own_idea_of_same(tmp_path):
    p = tmp_path / "f"
    p.write_bytes(b"a1")
    first_letter = lambda old, new: old[:1] == new[:1]
    assert files.write_if_changed(p, b"a2", first_letter) == "unchanged" and p.read_bytes() == b"a1"
    assert files.write_if_changed(p, b"b1", first_letter) == "changed" and p.read_bytes() == b"b1"


@pytest.mark.parametrize("error", [ValueError("x"), KeyboardInterrupt()])
def test_an_error_midway_keeps_the_old_file_and_cleans_up(tmp_path, error):
    p = tmp_path / "f"
    p.write_bytes(b"old")
    with pytest.raises(type(error)), files.replacing(p) as tmp:
        tmp.write_bytes(b"ha")
        raise error
    assert p.read_bytes() == b"old" and not leftovers(tmp_path)


def test_two_writers_never_share_a_temporary_file(tmp_path):
    p = tmp_path / "f"
    with files.replacing(p) as one, files.replacing(p) as two:
        assert one != two and one.parent == two.parent == tmp_path
        one.write_bytes(b"one")
        two.write_bytes(b"two")
    assert p.read_bytes() == b"one"  # the block that ends last wins, whole


@pytest.mark.skipif(os.name != "posix", reason="needs SIGKILL")
def test_a_killed_process_leaves_the_whole_old_file(tmp_path):
    """The real thing: a child process is killed (SIGKILL, no cleanup possible)
    after writing half of the new content."""
    p = tmp_path / "f"
    p.write_bytes(b"old and whole")
    child = textwrap.dedent("""
        import os, signal, sys
        from pathlib import Path
        from kaze import files
        with files.replacing(Path(sys.argv[1])) as tmp:
            tmp.write_bytes(b"new but ha")
            os.kill(os.getpid(), signal.SIGKILL)
    """)
    run = subprocess.run([sys.executable, "-c", child, str(p)], cwd=ROOT, check=False)
    assert run.returncode == -signal.SIGKILL
    assert p.read_bytes() == b"old and whole"
    assert len(leftovers(tmp_path)) == 1
    assert files.remove_leftovers(tmp_path) and not leftovers(tmp_path)
    assert p.exists()


@given(st.binary(max_size=200), st.binary(max_size=200))
def test_the_file_is_always_one_of_the_two_versions(tmp_path_factory, old, new):
    p = tmp_path_factory.mktemp("w") / "f"
    files.write_atomic(p, old)
    assert files.write_if_changed(p, new) == ("unchanged" if old == new else "changed")
    assert p.read_bytes() == new


def test_the_new_file_takes_the_name_and_never_overwrites_the_old_one(tmp_path):
    """Writing into the existing file instead of replacing it would pass every
    test above, and could still be caught half way by a kill or a reader. A
    second name for the old file (a hard link) shows the difference: it keeps
    the old bytes only if nobody wrote into them."""
    path, old = tmp_path / "a.csv", tmp_path / "old"
    path.write_bytes(b"old")
    os.link(path, old)
    files.write_atomic(path, b"new")
    assert (path.read_bytes(), old.read_bytes()) == (b"new", b"old")
