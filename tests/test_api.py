"""Tests for the FastAPI application."""

import pytest
from fastapi.testclient import TestClient

from app.api.main import create_app
from app.core.assistant import AssistantResponse


class FakeAssistant:
    """Async assistant double for API tests."""

    def __init__(self):
        self.seen = []

    async def process(self, text: str) -> AssistantResponse:
        self.seen.append(text)
        if text == "confirm-me":
            return AssistantResponse(
                text="Create the event?",
                intent="confirm",
                needs_confirmation=True,
                confirmation={"id": "x1", "summary": "create event"},
            )
        return AssistantResponse(text=f"echo: {text}", intent="chat")


@pytest.fixture
def client():
    app = create_app(assistant=FakeAssistant())
    with TestClient(app) as c:
        yield c


def test_health(client: TestClient) -> None:
    r = client.get("/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "healthy"
    assert isinstance(body["ai_configured"], bool)


def test_chat_roundtrip(client: TestClient) -> None:
    r = client.post("/chat", json={"message": "hello jarvis"})
    assert r.status_code == 200
    body = r.json()
    assert body["reply"] == "echo: hello jarvis"
    assert body["intent"] == "chat"
    assert "timestamp" in body


def test_chat_rejects_empty_message(client: TestClient) -> None:
    r = client.post("/chat", json={"message": ""})
    assert r.status_code == 422


def test_chat_rejects_missing_body(client: TestClient) -> None:
    r = client.post("/chat", json={})
    assert r.status_code == 422


def test_chat_confirmation_flag(client: TestClient) -> None:
    r = client.post("/chat", json={"message": "confirm-me"})
    body = r.json()
    assert body["needs_confirmation"] is True
    assert body["confirmation"]["id"] == "x1"


def test_system_stats_endpoint(client: TestClient) -> None:
    r = client.get("/api/system")
    assert r.status_code == 200
    body = r.json()
    for key in ("cpu", "ram", "disk", "uptime"):
        assert key in body


def test_conversation_endpoint(client: TestClient) -> None:
    r = client.get("/api/conversation")
    assert r.status_code == 200
    assert "history" in r.json()


def test_reminders_endpoint(client: TestClient) -> None:
    r = client.get("/api/reminders")
    assert r.status_code == 200
    assert "reminders" in r.json()


def test_index_serves_frontend(client: TestClient) -> None:
    r = client.get("/")
    assert r.status_code == 200
    assert "JARVIS" in r.text


def test_static_assets_served(client: TestClient) -> None:
    r = client.get("/static/css/style.css")
    assert r.status_code == 200
    r = client.get("/static/js/app.js")
    assert r.status_code == 200
