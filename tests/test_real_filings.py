"""
Four real SEC filings (public documents, stored compressed in tests/filings)
run through the whole extraction. A code change that loses text from a real
filing turns the pull request red, even when every made-up filing still passes.

To add one: copy its .json.gz from originals/<TICKER>/ into tests/filings/<TICKER>/.
"""

import re
from pathlib import Path

import pytest

from filing_downloader import originals
from filing_downloader.corpus import build, verify
from filing_downloader.corpus.html import html_to_markdown

FILINGS = sorted(Path(__file__).with_name("filings").glob("*/*.json.gz"))


def describe(path):
    return f"{path.parent.name}-{path.name.split('.')[0]}"


@pytest.fixture(scope="module", params=FILINGS, ids=describe)
def extracted(request, tmp_path_factory):
    """(original, folder of saved files, problems, why only partly checked)"""
    original = originals.read(request.param)
    folder = tmp_path_factory.mktemp("real")
    return (original, folder, *build.recheck_original(original, folder))


def endings(folder):
    return {re.split(r"_(?:10-K|10-Q|DEF14A)_", path.stem)[1] for path in folder.glob("*.md")}


def test_nothing_is_lost(extracted):
    _, folder, problems, partly = extracted
    assert problems == [] and partly == ""
    assert "Full" not in endings(folder)


def test_expected_files_are_there(extracted):
    original, folder, _, _ = extracted
    expected = {"10-K": {"01_Business", "07_MDA", "08_Financials", "08N_Notes"},
                "10-Q": {"Financials", "MDA", "Notes"},
                "DEF 14A": {"SummaryComp", "DirectorComp", "Ownership"}}[original["kind"]]
    assert expected <= endings(folder)


def test_a_piece_cut_from_a_section_is_noticed(extracted):
    """Proves the check itself still works on real filings, not only that it stays quiet."""
    original, folder, _, _ = extracted
    kind, meta, role = original["kind"], original["meta"], original["role"]
    ending = {"10-K": "Notes.md", "10-Q": "Notes.md", "DEF 14A": "SummaryComp.md"}[kind]
    files = verify.read_bodies(folder, [path.name for path in folder.glob("*.md")])
    name = next(name for name in files if name.endswith(ending))
    middle = len(files[name]) // 2
    files[name] = files[name][:middle] + files[name][middle + 6000:]
    check = verify.check_filing(original["html"], html_to_markdown(original["html"], note_charts=kind == "DEF 14A"),
                                files, kind, role["business"], role["notes"], meta["report_date"])
    assert check.unsorted if kind == "DEF 14A" else check.keep_whole


def test_there_are_real_filings_of_every_kind():
    assert {originals.read(path)["kind"] for path in FILINGS} == {"10-K", "10-Q", "DEF 14A"}
