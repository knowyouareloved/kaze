"""Download the FIT/FIP portal's monthly release (roadmap day 17).

The public page (https://www.fit-portal.go.jp/PublicInfo) says which date the
release is "as of" (「2026年11月30日 時点」) and links one Excel file per
prefecture. The links are Salesforce file ids that change with each release,
so they're read from the page every time. Each download names itself in
Content-Disposition, '<JIS code>.<prefecture>_<YYYYMM>.xlsx'; a file whose
name doesn't fit its link or the page's date is refused.

The files are about 84 MB a month and hold operators' names and phone
numbers, so they are saved to a scratch folder for the build and NOT
committed; data/capacity/manifest.json records each one's name, size and
SHA-256, so a later run can tell whether anything changed.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import html
import re
import time
import urllib.parse
from dataclasses import dataclass
from pathlib import Path

from ..errors import KazeError
from .municipality import PREF_CODE, PREFECTURES

PAGE = "https://www.fit-portal.go.jp/PublicInfo"
BASE = "https://www.fit-portal.go.jp"
CODE_LIST_URL = "https://www.soumu.go.jp/main_content/000925835.xlsx"
USER_AGENT = "kaze/0.1 (+https://github.com/knowyouareloved/kaze; open-data research)"
REFUSED = (403, 429)

_AS_OF = re.compile(r"(\d{4})年(\d{1,2})月(\d{1,2})日\s*時点")
_LINK = re.compile(r'href="(/servlet/servlet\.FileDownload\?[^"]+)"[^>]*>\s*([^<]+?)\s*<')
_FILENAME = re.compile(r"^(\d{2})\.(.+)_(\d{6})\.xlsx$")


class PortalError(KazeError, RuntimeError):
    """The page or a download isn't what kaze expects (or the server refused)."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class Link:
    prefecture: str
    url: str


@dataclass(frozen=True)
class Download:
    prefecture: str
    file_name: str  # as named by the server
    path: Path
    bytes: int
    sha256: str


def as_of(page_html: str) -> dt.date:
    """The release date the page states (「YYYY年M月D日 時点」)."""
    text = re.sub(r"<[^>]+>", " ", html.unescape(page_html))
    found = {dt.date(int(y), int(m), int(d)) for y, m, d in _AS_OF.findall(text)}
    if len(found) != 1:
        raise PortalError(f"page states {len(found)} release dates ({sorted(found)}), expected one")
    return found.pop()


def links(page_html: str) -> list[Link]:
    """The 47 prefecture links, in page order. Anything else is an error."""
    out: list[Link] = []
    for href, label in _LINK.findall(page_html):
        name = html.unescape(label).strip()
        if name not in PREF_CODE:
            continue  # e.g. a manual or a notice, not a prefecture file
        out.append(Link(prefecture=name, url=BASE + html.unescape(href)))
    names = [l.prefecture for l in out]
    dup = sorted({n for n in names if names.count(n) > 1})
    missing = [p for p in PREFECTURES if p not in names]
    if dup or missing:
        raise PortalError(f"page links: missing {missing[:5]}{'…' if len(missing) > 5 else ''}, twice {dup}")
    return out


def file_name_from(headers) -> str:
    """The file name in a Content-Disposition header (RFC 5987 or %-encoded)."""
    cd = headers.get("Content-Disposition") or headers.get("content-disposition") or ""
    m = re.search(r"filename\*=UTF-8''([^;]+)", cd, re.I) or re.search(r'filename="?([^";]+)"?', cd, re.I)
    if not m:
        raise PortalError(f"no file name in Content-Disposition {cd!r}")
    return urllib.parse.unquote(m.group(1)).strip()


def check_file_name(name: str, prefecture: str, release: dt.date) -> None:
    """'13.東京都_202611.xlsx' must fit the link's prefecture and the page's date."""
    m = _FILENAME.match(name)
    if not m:
        raise PortalError(f"{prefecture}: file name {name!r} isn't '<code>.<prefecture>_<YYYYMM>.xlsx'")
    code, pref, ym = m.groups()
    if pref != prefecture or code != PREF_CODE[prefecture]:
        raise PortalError(f"{prefecture}: link gave {name!r}")
    if ym != release.strftime("%Y%m"):
        raise PortalError(f"{prefecture}: {name!r} is not the page's release ({release.isoformat()})")


def looks_like_xlsx(data: bytes) -> bool:
    return data[:4] == b"PK\x03\x04"


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def get(session, url: str, timeout: float = 120):
    resp = session.get(url, timeout=timeout, headers={"User-Agent": USER_AGENT})
    if resp.status_code in REFUSED:
        raise PortalError(f"HTTP {resp.status_code} for {url}", status=resp.status_code)
    if resp.status_code != 200:
        raise PortalError(f"HTTP {resp.status_code} for {url}", status=resp.status_code)
    return resp


def fetch_page(session) -> str:
    resp = get(session, PAGE, timeout=60)
    resp.encoding = resp.encoding or "utf-8"
    return resp.text


def download_all(session, page_html: str, dest: Path, pause: float = 1.0) -> tuple[dt.date, list[Download]]:
    """Download every prefecture's file of the release the page shows into
    `dest`. Stops at the first refusal or bad file (nothing half-built)."""
    release = as_of(page_html)
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    out: list[Download] = []
    for i, link in enumerate(links(page_html)):
        if i and pause:
            time.sleep(pause)
        resp = get(session, link.url)
        data = resp.content
        name = file_name_from(resp.headers)
        check_file_name(name, link.prefecture, release)
        if not looks_like_xlsx(data):
            raise PortalError(f"{link.prefecture}: {name} isn't an .xlsx ({len(data)} bytes)")
        path = dest / name
        path.write_bytes(data)
        out.append(Download(prefecture=link.prefecture, file_name=name, path=path,
                            bytes=len(data), sha256=sha256(data)))
    return release, out


def local_files(folder: Path, release: dt.date | None = None) -> tuple[dt.date, list[Download]]:
    """A folder of files already downloaded (same names as the server's):
    exactly one per prefecture, all from one release."""
    folder = Path(folder)
    found: dict[str, Download] = {}
    months: set[str] = set()
    for path in sorted(folder.glob("*.xlsx")):
        m = _FILENAME.match(path.name)
        if not m or m.group(2) not in PREF_CODE or m.group(1) != PREF_CODE[m.group(2)]:
            raise PortalError(f"{path.name}: not a portal file name")
        if m.group(2) in found:
            raise PortalError(f"{m.group(2)} twice in {folder}")
        months.add(m.group(3))
        data = path.read_bytes()
        found[m.group(2)] = Download(prefecture=m.group(2), file_name=path.name, path=path,
                                     bytes=len(data), sha256=sha256(data))
    missing = [p for p in PREFECTURES if p not in found]
    if missing:
        raise PortalError(f"{folder}: no file for {missing[:5]}{'…' if len(missing) > 5 else ''}")
    if len(months) != 1:
        raise PortalError(f"{folder}: files from {sorted(months)}, expected one release")
    month = months.pop()
    if release is None:
        raise PortalError("give the release date (the page's 「…時点」) for local files")
    if release.strftime("%Y%m") != month:
        raise PortalError(f"files are {month}, release date {release.isoformat()}")
    return release, [found[p] for p in PREFECTURES]


def write_if_changed(path: Path, data: bytes) -> bool:
    path = Path(path)
    if path.exists() and path.read_bytes() == data:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return True


def fetch_code_list(session, dest: Path) -> bool:
    """MIC's municipality code list -> data/capacity/raw/municipalities.xlsx
    (bytes as downloaded). True if the file changed."""
    resp = get(session, CODE_LIST_URL, timeout=60)
    if not looks_like_xlsx(resp.content):
        raise PortalError(f"{CODE_LIST_URL} isn't an .xlsx")
    return write_if_changed(dest, resp.content)
