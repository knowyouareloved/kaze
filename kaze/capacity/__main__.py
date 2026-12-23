"""python -m kaze.capacity: fetch the portal's release and rebuild data/capacity/.

  --fetch            read the portal page; if its release date is newer than
                     data/capacity/manifest.json's (or --force), download the
                     47 files into --scratch, refresh MIC's code list and
                     rebuild the tables. Same release: nothing is downloaded.
  --from DIR --as-of YYYY-MM-DD
                     rebuild from files already downloaded into DIR.
  --check-page       only read the page and print the release and its links.

Exit codes: 0 done (or nothing new), 1 the page, a file or the code list
was refused or didn't look right (nothing is written then), 2 usage.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import tempfile
from pathlib import Path

from . import build, municipality, portal, read


def _manifest_as_of(out: Path) -> str | None:
    path = out / "manifest.json"
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8")).get("as_of")


def rebuild(release: dt.date, downloads, out: Path, code_list: Path, fetched_at: str) -> list[str]:
    munis = municipality.read_code_list(code_list)
    match = municipality.matcher(munis, municipality.load_aliases(out / "sources.json"))
    areas = build.prefecture_areas()
    split = build.split_prefectures(out / "sources.json", areas)
    facilities = {}
    for d in downloads:
        facilities[d.prefecture] = read.read_file(d.path)
        print(f"  {d.file_name}: {len(facilities[d.prefecture]):,} facilities, {d.bytes / 1e6:.1f} MB")
    result = build.aggregate(release, facilities, match, areas, split)
    man = build.manifest(result, downloads, portal.sha256(Path(code_list).read_bytes()), fetched_at)
    changed = build.write(result, man, out)
    m = man["address_match"]
    print(f"release {release.isoformat()}: {sum(result.rows_per_file.values()):,} facilities; "
          f"addresses matched {m['name'] + m['county'] + m['alias']:,}, not matched {m['none']:,}")
    print("changed: " + (", ".join(changed) if changed else "nothing"))
    return changed


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m kaze.capacity", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--fetch", action="store_true")
    mode.add_argument("--from", dest="from_dir", type=Path)
    mode.add_argument("--check-page", action="store_true")
    ap.add_argument("--as-of", help="release date of the files in --from (YYYY-MM-DD)")
    ap.add_argument("--scratch", type=Path, help="where --fetch saves the Excel files (default: a temp folder)")
    ap.add_argument("--force", action="store_true", help="download even if the release is already built")
    ap.add_argument("--out", type=Path, default=build.OUT)
    ap.add_argument("--code-list", type=Path, default=municipality.RAW)
    args = ap.parse_args(argv)
    now = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    try:
        if args.from_dir:
            if not args.as_of:
                ap.error("--from needs --as-of")
            release, downloads = portal.local_files(args.from_dir, dt.date.fromisoformat(args.as_of))
            rebuild(release, downloads, args.out, args.code_list, now)
            return 0

        import requests

        with requests.Session() as session:
            page = portal.fetch_page(session)
            release = portal.as_of(page)
            links = portal.links(page)
            print(f"portal release: as of {release.isoformat()}, {len(links)} prefecture files")
            if args.check_page:
                for link in links:
                    print(f"  {link.prefecture}: {link.url}")
                return 0
            built = _manifest_as_of(args.out)
            if built == release.isoformat() and not args.force:
                print(f"already built (manifest.json is as of {built}): nothing to download")
                return 0
            if portal.fetch_code_list(session, args.code_list):
                print(f"municipality code list changed: {args.code_list}")
            scratch = args.scratch or Path(tempfile.mkdtemp(prefix="kaze-capacity-"))
            release, downloads = portal.download_all(session, page, scratch)
            print(f"downloaded {len(downloads)} files into {scratch}")
            rebuild(release, downloads, args.out, args.code_list, now)
            return 0
    except (portal.PortalError, read.FormatError, municipality.MunicipalityError, build.AreaError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
