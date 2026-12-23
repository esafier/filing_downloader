"""
Compressed copies of the SEC originals the corpus was made from.

They stay on this PC, in originals/ next to downloader.py: too big for
OneDrive and GitHub, and always there to download again. Their one use is
"python downloader.py check", which reruns them after a code change.

One file per filing, <TICKER>/<accession>.json.gz, holding what process_filing
needs: {"kind", "meta", "role", "html"}.
"""

import gzip
import json

from .config import ORIGINALS_DIR


def save(kind, meta, html, role):
    """Stores one original. A failure is only printed: the filing itself matters more."""
    try:
        folder = ORIGINALS_DIR / meta["ticker"]
        folder.mkdir(parents=True, exist_ok=True)
        content = json.dumps({"kind": kind, "meta": meta, "role": role, "html": html})
        (folder / f"{meta['accession']}.json.gz").write_bytes(gzip.compress(content.encode("utf-8"), mtime=0))
    except OSError as error:
        print(f"(original not stored: {error})", end=" ")


def stored(ticker=None):
    """Paths of the stored originals, of one ticker or of all."""
    return sorted(ORIGINALS_DIR.glob(f"{ticker or '*'}/*.json.gz"))


def read(path):
    return json.loads(gzip.decompress(path.read_bytes()).decode("utf-8"))


def keep_only(ticker, accessions):
    """Drops the originals of filings that left the corpus."""
    for path in stored(ticker):
        if path.name.removesuffix(".json.gz") not in accessions:
            try:
                path.unlink()
            except OSError as error:
                print(f"  NOTE: could not remove {path.name}: {error}")
