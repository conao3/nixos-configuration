"""Accounts, ids and paths of the collectors, read from the TOML file in LLM_USAGE_CONFIG.

config.example.toml lists every key. Without the file or a key, the collector of that
service is left out or reports an error, and the others keep working.
"""

import os
import tomllib
from pathlib import Path


def load(path=None):
    path = path or os.environ.get("LLM_USAGE_CONFIG")
    return tomllib.loads(Path(path).expanduser().read_text()) if path else {}


SETTINGS = load()


def setting(section, key, default=None):
    return SETTINGS.get(section, {}).get(key, default)


def path_setting(section, key, default):
    return Path(setting(section, key, default)).expanduser()
