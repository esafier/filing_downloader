import pytest

from filing_downloader import edgar


@pytest.fixture(autouse=True)
def test_identity(monkeypatch):
    """CI has no .env, and tests never reach the SEC, so any name will do."""
    monkeypatch.setitem(edgar.SEC_HEADERS, "User-Agent", "filing-downloader-tests")
