"""The SEC contact line comes from a private file, never from the code."""

import pytest

from filing_downloader import edgar
from filing_downloader.identity import SETTING, sec_user_agent


def test_read_from_env_file(tmp_path, monkeypatch):
    monkeypatch.delenv(SETTING, raising=False)
    env = tmp_path / ".env"
    assert sec_user_agent(env) == ""
    env.write_text("OTHER_KEY=abc\n" + SETTING + '="Some Name contact"\n', encoding="utf-8")
    assert sec_user_agent(env) == "Some Name contact"


def test_environment_variable_wins(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text(f"{SETTING}=from file\n", encoding="utf-8")
    monkeypatch.setenv(SETTING, "from variable")
    assert sec_user_agent(env) == "from variable"


def test_missing_contact_line_stops_with_instructions(monkeypatch):
    monkeypatch.setitem(edgar.SEC_HEADERS, "User-Agent", "")
    monkeypatch.setattr(edgar.requests, "get", lambda *a, **k: pytest.fail("should not have asked the SEC"))
    with pytest.raises(edgar.EdgarError, match=SETTING):
        edgar.fetch_document("https://sec.test/x")
