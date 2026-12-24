"""Shared pytest fixtures for JARVIS tests."""

import os
import sys
from pathlib import Path

# Ensure the project root is importable regardless of how pytest is invoked.
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Phase 10: never launch a real browser during tests. Existing tests assert
# the plain `firefox <url>` fallback (subprocess), and new tests inject fake
# WebDriver sessions explicitly.
os.environ.setdefault("BROWSER_AUTOMATION", "False")
# Never show real low-battery / disk / meeting pop-ups during tests.
os.environ.setdefault("ALERTS_ENABLED", "False")

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _clean_browser_manager():
    """Isolate the shared BrowserManager singleton between tests.

    Context retention (current site / last query) is a feature — but it must
    not leak from one test into the next.
    """
    from app.system.browser_session import get_manager

    manager = get_manager()
    manager.reset()
    manager.set_automation(None)
    manager.set_driver_factory(None)
    yield
    manager.reset()
    manager.set_automation(None)
    manager.set_driver_factory(None)
