"""
Download the two corpora of Table 5 from Zenodo, exactly as they were analyzed.

The corpora are third-party documents harvested from public Zenodo records on
9 August 2026: 28 machine-actionable DMPs and 59 RO-Crate metadata files. They
are not redistributed here, because each is under its depositor's license and
the plans name people. This script fetches them by identifier instead, from two
files that are distributed:

  data/corpus_records.tsv   for each file, the Zenodo record, the file in it
                            and, for a zip archive, the member that was read;
                            also the MD5 that Zenodo gives for the file.
  data/SHA256SUMS           the SHA-256 of each file as analyzed.

Each download is checked twice: against Zenodo's MD5 before it is read, and
against SHA256SUMS before it is written. A file is written the way the harvest
wrote it (--harvest in madmp_corpus.py and rocrate_corpus.py): the JSON is
parsed and serialized again with an indent of one space. The analyzed file is
therefore not a byte copy of the deposited one, which is why its checksum is
recorded here rather than Zenodo's.

Searching Zenodo again with --harvest would not give the same records, because
deposits are added every day. This script gives the same 87 files.

Run from evaluation/:
    uv run --project .. python fetch_corpus.py
    uv run --project .. python fetch_corpus.py --only madmps
    uv run --project .. python fetch_corpus.py --out /tmp/corpus

A file already present with the right checksum is not downloaded again. The
whole corpus is about 300 MB of downloads, almost all of it zip archives of
crates; the maDMPs alone are under 1 MB.
"""

import io
import csv
import sys
import json
import time
import hashlib
import zipfile
import argparse
import urllib.parse
from pathlib import Path
from collections import Counter

import requests

HERE = Path(__file__).resolve().parent
DATA = HERE / "data"
RECORDS = DATA / "corpus_records.tsv"
SUMS = DATA / "SHA256SUMS"
ZENODO_API = "https://zenodo.org/api/records"
CORPORA = ("madmps", "rocrates")


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_records(records: Path = RECORDS, sums: Path = SUMS) -> list[dict]:
    """The rows of corpus_records.tsv, each with the SHA-256 that SHA256SUMS gives it."""
    digests = {}
    for line in sums.read_text().splitlines():
        digest, path = line.split(maxsplit=1)
        digests[path.lstrip("*")] = digest
    with records.open(newline="") as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    paths = [r["path"] for r in rows]
    if len(set(paths)) != len(paths) or set(paths) != set(digests):
        raise SystemExit(f"{records.name} and {sums.name} do not list the same files")
    for r in rows:
        r["sha256"] = digests[r["path"]]
    return rows


def url(row: dict) -> str:
    """The download link of a file. Zenodo's own links keep a slash in a file name as it is."""
    key = urllib.parse.quote(row["key"], safe="/")
    return f"{ZENODO_API}/{row['record']}/files/{key}/content"


def as_analyzed(raw: bytes, member: str = "") -> bytes:
    """What the harvest wrote for a downloaded file: its JSON, read from `member`
    when the file is a zip archive, serialized again with an indent of one space."""
    if member:
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            raw = z.read(member)
    return json.dumps(json.loads(raw), indent=1).encode("utf-8")


def _retry_after(response) -> int:
    try:
        return max(1, int(response.headers.get("Retry-After", 60)))
    except ValueError:
        return 60


def download(session, row: dict, attempts: int = 3) -> bytes:
    for attempt in range(1, attempts + 1):
        r = session.get(url(row), timeout=(30, 600))
        if r.status_code == 429 and attempt < attempts:      # Zenodo's rate limit
            time.sleep(_retry_after(r))
            continue
        r.raise_for_status()
        return r.content
    raise AssertionError("unreachable")


def fetch(rows: list[dict], out: Path, session=None, pause: float = 0.5):
    """Write each row's file under `out`, unless it is there with the right checksum.

    Returns (counts, failures): how many files were downloaded and how many were
    already present, and a (path, reason) for each file that could not be
    reproduced. A file that fails a check is not written.
    """
    if session is None:
        session = requests.Session()
        session.headers["User-Agent"] = "fair-publish-evaluation (fetch_corpus.py)"
    counts, failures = Counter(), []
    for i, row in enumerate(rows, 1):
        target = out / row["path"]
        if target.is_file() and sha256(target.read_bytes()) == row["sha256"]:
            counts["already present"] += 1
            continue
        try:
            raw = download(session, row)
        except requests.RequestException as e:
            failures.append((row["path"], f"download failed: {e}"))
            continue
        if hashlib.md5(raw).hexdigest() != row["md5"]:
            failures.append((row["path"], "the file on Zenodo is no longer the one harvested "
                                          "(its MD5 differs)"))
            continue
        try:
            data = as_analyzed(raw, row["member"])
        except (zipfile.BadZipFile, KeyError, ValueError) as e:
            failures.append((row["path"], f"could not be read: {e}"))
            continue
        if sha256(data) != row["sha256"]:
            failures.append((row["path"], "its SHA-256 differs from data/SHA256SUMS"))
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        counts["downloaded"] += 1
        print(f"  [{i}/{len(rows)}] {row['path']}")
        time.sleep(pause)
    return counts, failures


def main() -> None:
    ap = argparse.ArgumentParser(
        description="Download the corpora of Table 5 from Zenodo and check every checksum.")
    ap.add_argument("--only", choices=CORPORA, help="fetch one corpus only")
    ap.add_argument("--out", type=Path, default=DATA,
                    help="folder that receives madmps/ and rocrates/ (default: data/, "
                         "where the analyses read them)")
    args = ap.parse_args()
    rows = [r for r in read_records()
            if args.only is None or r["path"].startswith(args.only + "/")]
    counts, failures = fetch(rows, args.out)
    summary = (f"{len(rows)} files: {counts['downloaded']} downloaded, "
               f"{counts['already present']} already present")
    print(f"\n{summary}, " + (f"{len(failures)} failed" if failures else "every checksum matches"))
    for path, reason in failures:
        print(f"  FAILED {path}: {reason}")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
