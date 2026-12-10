"""Phase 10: API tests — /api/browser endpoint and ChatResponse.browser."""

import pytest
from fastapi.testclient import TestClient

from app.api.main import create_app
from app.api.schemas import BrowserStateResponse, ChatResponse
from app.core.assistant import AssistantResponse
from app.system.browser_session import get_manager


class FakeAssistant:
    """Returns a browser snapshot with every reply."""

    def __init__(self, browser=None):
        self.browser = browser

    async def process(self, text: str) -> AssistantResponse:
        return AssistantResponse(text=f"echo: {text}", intent="browser",
                                 browser=self.browser)


@pytest.fixture
def client():
    app = create_app(assistant=FakeAssistant(browser={
        "automation_enabled": True,
        "session_active": True,
        "status": "ACTION COMPLETED",
        "state": "completed",
        "site": "youtube",
        "url": "https://www.youtube.com",
        "title": "YouTube",
        "tab_count": 1,
        "tab_index": 1,
        "last_query": "react",
        "last_action": "SEARCHING YOUTUBE",
        "last_error": None,
        "backend": "selenium",
        "results": [],
        "recent_actions": [],
        "updated_at": 123.0,
    }))
    with TestClient(app) as c:
        yield c


def test_api_browser_endpoint_shape(client: TestClient) -> None:
    r = client.get("/api/browser")
    assert r.status_code == 200
    body = r.json()
    for key in ("automation_enabled", "session_active", "status", "state",
                "site", "url", "title", "tab_count", "last_action",
                "backend", "results", "recent_actions"):
        assert key in body, key
    assert isinstance(body["automation_enabled"], bool)


def test_api_browser_endpoint_live_snapshot(client: TestClient) -> None:
    """The endpoint reads the real shared manager (idle by default)."""
    get_manager().reset()
    r = client.get("/api/browser")
    body = r.json()
    assert body["automation_enabled"] is False  # conftest forces it off
    assert body["session_active"] is False
    assert body["state"] == "idle"


def test_chat_includes_browser_snapshot(client: TestClient) -> None:
    r = client.post("/chat", json={"message": "search for fastapi"})
    assert r.status_code == 200
    body = r.json()
    assert "browser" in body
    assert body["browser"]["site"] == "youtube"
    assert body["browser"]["status"] == "ACTION COMPLETED"
    assert body["reply"] == "echo: search for fastapi"


def test_chat_browser_none_by_default() -> None:
    """A response without a snapshot serialises as browser: null."""
    resp = ChatResponse(reply="hi", timestamp="2026-01-01T00:00:00+00:00")
    assert resp.browser is None


def test_browser_state_response_accepts_real_snapshot() -> None:
    get_manager().reset()
    snap = get_manager().snapshot()
    model = BrowserStateResponse(**snap)  # extra keys ignored, no crash
    assert model.automation_enabled is False
    assert model.state == "idle"


def test_browser_state_response_rejects_missing_fields() -> None:
    with pytest.raises(Exception):
        BrowserStateResponse(status="IDLE")  # automation_enabled required
