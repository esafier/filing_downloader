import pytest

from filing_downloader import edgar, originals


@pytest.fixture(autouse=True)
def test_identity(monkeypatch):
    """CI has no .env, and tests never reach the SEC, so any name will do."""
    monkeypatch.setitem(edgar.SEC_HEADERS, "User-Agent", "filing-downloader-tests")


@pytest.fixture(autouse=True)
def test_originals(monkeypatch, tmp_path_factory):
    """Tests must not add made-up filings to the real store."""
    monkeypatch.setattr(originals, "ORIGINALS_DIR", tmp_path_factory.mktemp("originals"))
