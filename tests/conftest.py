"""Shared test setup.

The suite must not depend on what happens to be in the developer's shell. This
was learned the hard way: a `PLATFORM_API_TOKEN` exported for a manual probe
turned 34 passing tests into 401s, and the failure gives no hint that the cause
is ambient environment rather than the code.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Variables that change behaviour and must be neutral unless a test sets them.
# Not the credentials -- live tests need those, and they are opt-in by marker.
AMBIENT = ("PLATFORM_API_TOKEN", "PLATFORM_SANDBOX")


@pytest.fixture(autouse=True)
def _neutral_environment(monkeypatch):
    """Clear behaviour-changing variables before every test.

    Autouse and monkeypatch-based, so a test that wants one sets it itself and
    the setting is undone afterwards either way.
    """
    for name in AMBIENT:
        monkeypatch.delenv(name, raising=False)
