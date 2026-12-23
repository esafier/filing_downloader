"""
Who the SEC sees when this tool downloads something.

The SEC asks every automated client to name itself and give a contact
address. That is personal, and this repo is public, so it is read from the
environment or from the .env file next to downloader.py, which git ignores.
"""

import os
from pathlib import Path

SETTING = "SEC_USER_AGENT"
ENV_FILE = Path(__file__).resolve().parent.parent / ".env"


def sec_user_agent(env_file=ENV_FILE):
    """The contact line for the SEC, or "" if it has not been set up."""
    value = os.environ.get(SETTING, "")
    if not value and env_file.exists():
        for line in env_file.read_text(encoding="utf-8-sig").splitlines():
            name, separator, setting = line.partition("=")
            if separator and name.strip() == SETTING:
                value = setting
    return value.strip().strip('"')
