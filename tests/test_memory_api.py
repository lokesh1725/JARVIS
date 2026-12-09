"""Tests for the memory CRUD API (Phase 6)."""

import pytest
from fastapi.testclient import TestClient

from app.api.main import create_app
from app.memory.memory_manager import MemoryManager


class FakeAssistant:
    async def process(self, text):
        from app.core.assistant import AssistantResponse

        return AssistantResponse(text=f"echo: {text}")


@pytest.fixture
def client(tmp_path):
    memory = MemoryManager(str(tmp_path / "mem.db"))
    memory.initialize()
    app = create_app(assistant=FakeAssistant(), memory=memory)
    with TestClient(app) as c:
        yield c
    memory.close()


def test_memories_overview(client: TestClient) -> None:
    r = client.get("/api/memories")
    assert r.status_code == 200
    body = r.json()
    assert body["available"] is True
    for key in ("preferences", "frequently_used_apps", "projects", "reminders"):
        assert key in body


def test_preference_lifecycle(client: TestClient) -> None:
    # create/update
    r = client.put("/api/memories/preferences/language", json={"value": "ta"})
    assert r.status_code == 200
    # read
    r = client.get("/api/memories/preferences/language")
    assert r.status_code == 200
    assert r.json()["value"] == "ta"
    # update
    client.put("/api/memories/preferences/language", json={"value": "en"})
    assert client.get("/api/memories/preferences/language").json()["value"] == "en"
    # delete
    r = client.delete("/api/memories/preferences/language")
    assert r.status_code == 200
    # gone
    assert client.get("/api/memories/preferences/language").status_code == 404
    assert client.delete("/api/memories/preferences/language").status_code == 404


def test_put_preference_requires_value(client: TestClient) -> None:
    assert client.put("/api/memories/preferences/x", json={}).status_code == 422


def test_clear_conversation(client: TestClient) -> None:
    client.post("/chat", json={"message": "hello"})
    r = client.delete("/api/conversation")
    assert r.status_code == 200
    assert r.json()["cleared"] >= 0
    hist = client.get("/api/conversation").json()["history"]
    # fake assistant does not record; just ensure endpoint still healthy
    assert isinstance(hist, list)


def test_delete_reminder(client: TestClient) -> None:
    assert client.delete("/api/reminders/999999").status_code == 404


def test_apps_endpoint_for_launcher(client: TestClient) -> None:
    r = client.get("/api/apps")
    assert r.status_code == 200
    body = r.json()
    keys = [a["key"] for a in body["apps"]]
    assert "firefox" in keys
    assert "downloads" in body["folders"]
