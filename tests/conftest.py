"""Shared test setup.

Tests never touch the network and never read the developer's configuration.
Two guards, because they cover different sources:

* ``.env`` — ignored entirely (``_ignore_local_dotenv``), so tests see the
  built-in defaults and are never configured by a file that holds a wallet key.
* the process environment — it wins over ``.env`` in pydantic-settings, so a
  shell that exports ``MAYA_LANGSMITH_TRACE`` could still switch tracing on.
  Pinning it off here keeps graph tests from sending traces.
"""
from __future__ import annotations

import os

import pytest

from maya.config import Settings

os.environ["MAYA_LANGSMITH_TRACE"] = "off"


@pytest.fixture(autouse=True)
def _ignore_local_dotenv(monkeypatch):
    """Tests must see the built-in defaults, not the developer's ``.env``.

    ``Settings`` loads ``.env`` from the working directory. With a real one
    present (``MAYA_MODE=testnet``, ``MAYA_VENUE=hyperliquid``) nine tests
    that assert on defaults failed, and tests were being configured by a file
    that also holds a wallet key.
    """
    monkeypatch.setitem(Settings.model_config, "env_file", None)
