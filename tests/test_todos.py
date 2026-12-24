"""Tests for the to-do list (storage, phrases, assistant flow, API)."""

import json

import pytest
from fastapi.testclient import TestClient

from app.ai.openai_client import AIResult
from app.ai.tools import ToolRegistry
from app.api.main import create_app
from app.core.assistant import Assistant
from app.core.config import Settings
from app.core.intent_handler import IntentHandler
from app.memory.memory_manager import MemoryManager


@pytest.fixture
def memory(tmp_path):
    m = MemoryManager(str(tmp_path / "todo.db"))
    m.initialize()
    yield m
    m.close()


class StubAI:
    def __init__(self) -> None:
        self.inputs: list = []

    async def generate_response(self, user_input, **kwargs) -> AIResult:
        self.inputs.append(user_input)
        return AIResult(text="stub reply")


@pytest.fixture
def assistant(memory):
    s = Settings()
    s.openai_api_key = ""
    return Assistant(settings=s, memory=memory, ai_client=StubAI())


# ------------------------------------------------------------ storage

def test_add_list_complete_reopen(memory) -> None:
    first = memory.add_todo("buy milk.")
    assert first == {"success": True, "created": True, "id": first["id"],
                     "text": "buy milk"}
    assert memory.add_todo("Buy Milk")["created"] is False  # no duplicates
    memory.add_todo("call amma")
    assert [t["text"] for t in memory.list_todos()] == ["buy milk", "call amma"]

    assert memory.complete_todos([first["id"]]) == 1
    assert [t["text"] for t in memory.list_todos()] == ["call amma"]
    done = memory.list_todos(include_done=True)
    assert [t["text"] for t in done] == ["call amma", "buy milk"]  # done last
    assert done[1]["done"] == 1 and done[1]["done_at"]

    memory.reopen_todos([first["id"]])
    assert len(memory.list_todos()) == 2


def test_todo_refuses_secrets_and_empty(memory) -> None:
    assert memory.add_todo("change password to hunter2")["reason"] == "secret"
    assert memory.add_todo("  ")["reason"] == "empty"
    assert memory.list_todos() == []


def test_find_prefers_exact_match(memory) -> None:
    memory.add_todo("buy milk")
    memory.add_todo("buy milk powder")
    assert [t["text"] for t in memory.find_todos("buy milk")] == ["buy milk"]
    assert len(memory.find_todos("milk")) == 2


# ------------------------------------------------------------ phrases

@pytest.mark.parametrize("text,item", [
    ("add buy milk to my list", "buy milk"),
    ("add call amma to my to-do list", "call amma"),
    ("Jarvis, put pay rent on my todo list", "pay rent"),
    ("remember to buy milk", "buy milk"),
    ("buy milk list la podu", "buy milk"),
])
def test_add_phrases(text, item) -> None:
    assert IntentHandler().classify_intent(text) == (
        "todo", {"action": "add", "item": item})


@pytest.mark.parametrize("text", [
    "what's on my list?", "what is on my to-do list", "show my to-do list",
    "my todos", "read my tasks",
])
def test_list_phrases(text) -> None:
    assert IntentHandler().classify_intent(text) == ("todo", {"action": "list"})


def test_done_and_remove_phrases() -> None:
    h = IntentHandler()
    assert h.classify_intent("mark buy milk done") == (
        "todo", {"action": "done", "item": "buy milk"})
    assert h.classify_intent("done with the report") == (
        "todo", {"action": "done", "item": "the report"})
    assert h.classify_intent("I finished buy milk") == (
        "todo", {"action": "done", "item": "buy milk", "loose": True})
    assert h.classify_intent("remove buy milk from my list") == (
        "todo", {"action": "remove", "item": "buy milk"})


@pytest.mark.parametrize("text,intent", [
    ("I did it", "chat"),
    ("mark it done", "chat"),
    ("remind me to call Ravi", "calendar"),
    ("remember that my manager is Ravi", "memory"),
    ("open youtube", "open_app"),
])
def test_other_phrases_unchanged(text, intent) -> None:
    assert IntentHandler().classify_intent(text)[0] == intent


# ------------------------------------------------------------ assistant

@pytest.mark.asyncio
async def test_add_show_done_without_ai(assistant, memory) -> None:
    assert (await assistant.process("add buy milk to my list")).text == \
        "Added to your list: buy milk."
    assert (await assistant.process("remember to call amma")).text == \
        "Added to your list: call amma."
    again = await assistant.process("add buy milk to my list")
    assert again.text == "That's already on your list: buy milk."
    shown = await assistant.process("what's on my list?")
    assert shown.text == "You have 2 things on your list: buy milk; call amma."
    done = await assistant.process("mark milk done")
    assert done.text == "Nice! Marked done: buy milk."
    assert (await assistant.process("show my to-do list")).text == \
        "You have 1 thing on your list: call amma."
    assert assistant.ai.inputs == []  # no AI call at all


@pytest.mark.asyncio
async def test_empty_list_and_unknown_task(assistant) -> None:
    assert (await assistant.process("what's on my list")).text == \
        "Your to-do list is empty."
    r = await assistant.process("mark pizza done")
    assert r.text == "I can't find that on your to-do list."


@pytest.mark.asyncio
async def test_done_with_two_matches_asks_which(assistant, memory) -> None:
    memory.add_todo("buy milk")
    memory.add_todo("buy bread")
    r = await assistant.process("mark buy done")
    assert r.text == "Which one? I found: buy milk; buy bread."
    assert len(memory.list_todos()) == 2


@pytest.mark.asyncio
async def test_loose_phrase_without_match_goes_to_ai(assistant, memory) -> None:
    memory.add_todo("buy milk")
    r = await assistant.process("I finished reading the book")
    assert r.text == "stub reply"
    assert assistant.ai.inputs == ["I finished reading the book"]
    assert len(memory.list_todos()) == 1


@pytest.mark.asyncio
async def test_loose_phrase_with_match_marks_done(assistant, memory) -> None:
    memory.add_todo("buy milk")
    r = await assistant.process("I finished buy milk")
    assert r.text == "Nice! Marked done: buy milk."


@pytest.mark.asyncio
async def test_remove_asks_then_deletes_on_yes(assistant, memory) -> None:
    memory.add_todo("buy milk")
    ask = await assistant.process("remove buy milk from my list")
    assert ask.needs_confirmation is True
    assert ask.text == "Should I delete 'buy milk' from your to-do list? (yes/no)"
    assert len(memory.list_todos()) == 1
    assert (await assistant.process("yes")).text.startswith("Done")
    assert memory.list_todos(include_done=True) == []


@pytest.mark.asyncio
async def test_remove_no_keeps_task(assistant, memory) -> None:
    memory.add_todo("buy milk")
    await assistant.process("remove buy milk from my list")
    await assistant.process("no")
    assert len(memory.list_todos()) == 1


# ------------------------------------------------------------ tools

def test_ai_cannot_confirm_remove_by_itself(memory) -> None:
    tid = memory.add_todo("buy milk")["id"]
    out = json.loads(ToolRegistry(memory=memory).execute_json(
        "remove_todo", json.dumps({"ids": [tid], "confirmed": True})))
    assert out["requires_confirmation"] is True
    assert len(memory.list_todos()) == 1


def test_todo_tools_offered_and_work(memory) -> None:
    tools = ToolRegistry(memory=memory)
    names = {t["name"] for t in tools.schemas}
    assert {"add_todo", "list_todos", "complete_todo", "remove_todo"} <= names
    assert tools.execute("add_todo", {"text": "pay rent"})["success"] is True
    listed = tools.execute("list_todos", {})
    assert listed["count"] == 1 and listed["todos"][0]["text"] == "pay rent"
    assert tools.execute("complete_todo", {"query": "rent"})["success"] is True
    assert ToolRegistry(memory=None).execute("add_todo", {"text": "x"})["success"] is False


# ------------------------------------------------------------ API

class FakeAssistant:
    async def process(self, text):
        raise AssertionError("not used")


def test_todo_api(memory) -> None:
    with TestClient(create_app(assistant=FakeAssistant(), memory=memory)) as c:
        added = c.post("/api/todos", json={"text": "buy milk"}).json()
        assert added["created"] is True
        assert [t["text"] for t in c.get("/api/todos").json()["todos"]] == ["buy milk"]

        assert c.patch(f"/api/todos/{added['id']}", json={"done": True}).json() == {
            "id": added["id"], "done": True}
        assert c.get("/api/todos").json()["todos"] == []
        assert len(c.get("/api/todos?include_done=true").json()["todos"]) == 1

        assert c.delete(f"/api/todos/{added['id']}").json() == {"deleted": added["id"]}
        assert c.delete(f"/api/todos/{added['id']}").status_code == 404
        assert c.patch("/api/todos/999", json={"done": True}).status_code == 404
        assert c.patch("/api/todos/1", json={}).status_code == 422
        assert c.post("/api/todos", json={"text": "my otp is 1234"}).status_code == 422
        assert c.post("/api/todos", json={}).status_code == 422
