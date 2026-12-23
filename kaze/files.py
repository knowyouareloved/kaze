"""Writing files so that a crash can't leave half of one (v2).

Every raw file, manifest and Parquet partition goes through `write_atomic`:

1. write everything to a temporary file **in the same folder**;
2. flush it to the disk (`fsync`), so the bytes exist before the name does;
3. `os.replace` it over the real name.

Step 3 is one operation for the file system: whoever opens the real name sees
the whole old file or the whole new one. A process killed before step 3 leaves
the old file untouched plus a hidden `.name.….part` file, which nothing reads
and git ignores.

    from kaze import files
    files.write_atomic(path, b"...")
    files.write_if_changed(path, b"...")   # 'new' | 'changed' | 'unchanged'
"""
from __future__ import annotations

import contextlib
import hashlib
import os
import secrets
from collections.abc import Callable, Iterator
from pathlib import Path

PART = ".part"  # suffix of an unfinished file; .gitignore knows it


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _temporary(path: Path) -> Path:
    """A name nobody else uses: two processes writing the same file must not
    share a temporary file, or one could publish the other's half."""
    return path.with_name(f".{path.name}.{os.getpid()}-{secrets.token_hex(4)}{PART}")


def _sync(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


@contextlib.contextmanager
def replacing(path: Path, sync: bool = True) -> Iterator[Path]:
    """Give the caller a temporary path to fill; when the block ends without an
    error, move it over `path`. On any error the temporary file is removed and
    `path` is left as it was."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = _temporary(path)
    try:
        yield tmp
        if sync:
            _sync(tmp)
        os.replace(tmp, path)
    except BaseException:  # also KeyboardInterrupt: a cancelled run must clean up too
        tmp.unlink(missing_ok=True)
        raise


def write_atomic(path: Path, data: bytes, sync: bool = True) -> None:
    """Replace `path` with `data`, all or nothing."""
    with replacing(path, sync) as tmp:
        tmp.write_bytes(data)


def write_if_changed(path: Path, data: bytes, same: Callable[[bytes, bytes], bool] | None = None) -> str:
    """Write `data` to `path` only if it differs from what's there. Returns
    'new', 'changed' or 'unchanged'.

    `same(old, new)` decides what "differs" means; the default compares the
    bytes. (Open-Meteo stamps every answer with the time it took to compute,
    so the weather fetch compares the weather in it instead.)"""
    path = Path(path)
    if not path.exists():
        write_atomic(path, data)
        return "new"
    old = path.read_bytes()
    if old == data or (same is not None and same(old, data)):
        return "unchanged"
    write_atomic(path, data)
    return "changed"


def remove_leftovers(folder: Path) -> list[Path]:
    """Delete unfinished files a killed run left anywhere under `folder`.
    Only call it while holding whatever lock guards the folder."""
    gone = []
    for p in sorted(Path(folder).rglob(f".*{PART}")):
        p.unlink(missing_ok=True)
        gone.append(p)
    return gone
