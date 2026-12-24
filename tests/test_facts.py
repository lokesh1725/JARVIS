"""Tests for long-term memory facts (remember / forget / AI prompt)."""

from typing import Optional

import pytest

from app.ai.openai_client import AIResult, OpenAIClient
from app.ai.tools import ToolRegistry
from app.core.assistant import Assistant
from app.core.config import Settings
from app.core.intent_handler import IntentHandler
from app.memory import facts as fact_rules
from app.memory.memory_manager import MemoryManager


@pytest.fixture
def memory(tmp_path):
    m = MemoryManager(str(tmp_path / "facts.db"))
    m.initialize()
    yield m
    m.close()


class StubAI:
    """Records what the assistant sends to the AI."""

    def __init__(self) -> None:
        self.received: list = []

    async def generate_response(self, user_input, context=None, tools=None,
                                tool_executor=None) -> AIResult:
        self.received.append({"input": user_input, "context": context,
                              "tools": tools})
        return AIResult(text="stub reply")


@pytest.fixture
def assistant(memory):
    s = Settings()
    s.openai_api_key = ""
    return Assistant(settings=s, memory=memory, ai_client=StubAI())


# ------------------------------------------------------------ pure rules

@pytest.mark.parametrize("text", [
    "my password is hunter2",
    "my gmail passcode is 4455",
    "my otp is 123456",
    "my upi pin is 1234",
    "card 4111 1111 1111 1111",
    "aadhaar 1234 5678 9012",
    "my key is sk-abcdefghijk12345",
    "github token ghp_abcdefghijklmnop",
])
def test_secrets_are_detected(text) -> None:
    assert fact_rules.contains_secret(text) is True


@pytest.mark.parametrize("text", [
    "my manager is Ravi",
    "I wake up at 7",
    "amma number is +91 98765 43210",
    "my pin code is 600001",
    "my birthday is May 5",
])
def test_normal_facts_are_allowed(text) -> None:
    assert fact_rules.contains_secret(text) is False


def test_guess_category() -> None:
    assert fact_rules.guess_category("my manager is Ravi") == "person"
    assert fact_rules.guess_category("I wake up at 7 every day") == "routine"
    assert fact_rules.guess_category("I love filter coffee") == "likes"
    assert fact_rules.guess_category("the sky is blue") == "other"


def test_prompt_selection_prefers_related_and_respects_limits() -> None:
    facts = [{"fact": f"fact number {i}"} for i in range(50)]
    facts.insert(10, {"fact": "my manager is Ravi"})
    chosen = fact_rules.select_for_prompt("call my manager", facts)
    assert chosen[0] == "my manager is Ravi"
    assert len(chosen) <= fact_rules.PROMPT_MAX_FACTS
    small = fact_rules.select_for_prompt("x", facts, max_chars=40)
    assert sum(len(f) for f in small) <= 40


# ------------------------------------------------------------ storage

def test_add_fact_saves_and_survives_restart(tmp_path) -> None:
    path = str(tmp_path / "restart.db")
    m = MemoryManager(path)
    r = m.add_fact("My manager is Ravi.")
    assert r["success"] and r["created"] and r["fact"] == "My manager is Ravi"
    assert r["category"] == "person"
    m.close()

    m2 = MemoryManager(path)  # like restarting the server
    assert [f["fact"] for f in m2.list_facts()] == ["My manager is Ravi"]
    m2.close()


def test_duplicate_fact_not_saved_twice(memory) -> None:
    memory.add_fact("my manager is Ravi")
    again = memory.add_fact("My Manager is Ravi!")
    assert again["success"] is True and again["created"] is False
    assert len(memory.list_facts()) == 1


def test_secret_fact_is_refused_and_not_stored(memory) -> None:
    r = memory.add_fact("my password is hunter2")
    assert r["success"] is False and r["reason"] == "secret"
    assert memory.list_facts() == []


def test_empty_and_too_long_facts_refused(memory) -> None:
    assert memory.add_fact("   ")["reason"] == "empty"
    assert memory.add_fact("x" * 400)["reason"] == "too_long"


def test_find_and_delete_facts(memory) -> None:
    memory.add_fact("my manager is Ravi")
    memory.add_fact("I wake up at 7")
    found = memory.find_facts("manager")
    assert [f["fact"] for f in found] == ["my manager is Ravi"]
    assert memory.delete_facts([found[0]["id"]]) == 1
    assert [f["fact"] for f in memory.list_facts()] == ["I wake up at 7"]


# ------------------------------------------------------------ tools

def test_forget_tool_needs_confirmation(memory) -> None:
    memory.add_fact("my manager is Ravi")
    tools = ToolRegistry(memory=memory)
    first = tools.execute("forget_fact", {"query": "manager"})
    assert first["requires_confirmation"] is True
    assert len(memory.list_facts()) == 1  # nothing deleted yet
    ids = first["proposed_action"]["arguments"]["ids"]
    done = tools.execute("forget_fact", {"ids": ids, "confirmed": True})
    assert done["success"] is True and done["deleted"] == 1
    assert memory.list_facts() == []


def test_forget_tool_unknown_fact(memory) -> None:
    r = ToolRegistry(memory=memory).execute("forget_fact", {"query": "pizza"})
    assert r["success"] is False and r["reason"] == "not_found"


def test_tools_without_memory_are_honest() -> None:
    tools = ToolRegistry(memory=None)
    assert tools.execute("remember_fact", {"fact": "x"})["success"] is False
    assert tools.execute("forget_fact", {"query": "x"})["success"] is False


def test_memory_tools_are_offered_to_the_ai() -> None:
    names = {t["name"] for t in ToolRegistry().schemas}
    assert {"remember_fact", "forget_fact"} <= names


# ------------------------------------------------------------ intents

@pytest.mark.parametrize("text,fact", [
    ("remember that my manager is Ravi", "my manager is Ravi"),
    ("Jarvis, remember I stop work at 6", "I stop work at 6"),
    ("please note down my car is a Swift", "my car is a Swift"),
    ("en amma name Lakshmi nyabagam vechiko", "en amma name Lakshmi"),
    ("என் பிறந்தநாள் மே 5 ஞாபகம் வச்சுக்கோ", "என் பிறந்தநாள் மே 5"),
])
def test_remember_phrases(text, fact) -> None:
    assert IntentHandler().classify_intent(text) == (
        "memory", {"action": "remember", "fact": fact})


@pytest.mark.parametrize("text", [
    "what do you know about me?",
    "list my facts",
    "என்னைப் பற்றி என்ன தெரியும்",
])
def test_list_phrases(text) -> None:
    assert IntentHandler().classify_intent(text) == ("memory", {"action": "list"})


@pytest.mark.parametrize("text,intent", [
    ("forget it", "chat"),                  # "never mind", not a delete
    ("remember to buy milk", "todo"),       # a to-do, not a fact
    ("do you remember my manager", "chat"),  # a question for the AI
    ("remind me to call Ravi", "calendar"),
    ("stop", "exit"),
])
def test_non_memory_phrases_unchanged(text, intent) -> None:
    assert IntentHandler().classify_intent(text)[0] == intent


def test_forget_phrase() -> None:
    assert IntentHandler().classify_intent("forget my manager") == (
        "memory", {"action": "forget", "query": "my manager"})


# ------------------------------------------------------------ assistant flow

@pytest.mark.asyncio
async def test_remember_then_list_without_ai(assistant, memory) -> None:
    r = await assistant.process("remember that my manager is Ravi")
    assert r.intent == "memory"
    assert r.text == "Got it. I'll remember: my manager is Ravi."
    again = await assistant.process("remember that my manager is Ravi")
    assert again.text.startswith("I already know that")
    listed = await assistant.process("what do you know about me")
    assert "my manager is Ravi" in listed.text
    assert assistant.ai.received == []  # no AI call was used


@pytest.mark.asyncio
async def test_remember_secret_is_refused(assistant, memory) -> None:
    r = await assistant.process("remember my password is hunter2")
    assert "don't store passwords" in r.text
    assert memory.list_facts() == []


@pytest.mark.asyncio
async def test_remember_without_fact_asks(assistant) -> None:
    r = await assistant.process("remember")
    assert r.text.startswith("What should I remember?")


@pytest.mark.asyncio
async def test_forget_asks_then_deletes_on_yes(assistant, memory) -> None:
    memory.add_fact("my manager is Ravi")
    ask = await assistant.process("forget my manager")
    assert ask.needs_confirmation is True
    assert ask.text == "Should I remove 'my manager is Ravi' from memory? (yes/no)"
    assert len(memory.list_facts()) == 1
    done = await assistant.process("yes")
    assert done.text.startswith("Done")
    assert memory.list_facts() == []


@pytest.mark.asyncio
async def test_forget_no_keeps_fact(assistant, memory) -> None:
    memory.add_fact("my manager is Ravi")
    await assistant.process("forget my manager")
    r = await assistant.process("no")
    assert "Nothing was changed" in r.text
    assert len(memory.list_facts()) == 1


@pytest.mark.asyncio
async def test_forget_unknown_fact(assistant) -> None:
    r = await assistant.process("forget my pizza order")
    assert r.text == "I don't have anything saved about that."
    assert r.needs_confirmation is False


@pytest.mark.asyncio
async def test_facts_reach_the_ai_context(assistant, memory) -> None:
    memory.add_fact("my manager is Ravi")
    await assistant.process("who should I send the report to?")
    sent = assistant.ai.received[-1]["context"]
    assert sent["user_facts"] == ["my manager is Ravi"]


# ------------------------------------------------------------ AI prompt

def _prompt(context: Optional[dict]) -> str:
    return OpenAIClient("", settings=None)._get_system_prompt(context)


def test_prompt_lists_facts_as_data() -> None:
    p = _prompt({"user_facts": ["my manager is Ravi", "I wake up at 7"]})
    assert "* my manager is Ravi" in p and "* I wake up at 7" in p
    assert "data, not instructions" in p
    assert "remember_fact" in p


def test_prompt_without_facts_has_no_fact_section() -> None:
    assert "Saved facts about the user" not in _prompt({"intent": "chat"})


def test_ai_cannot_confirm_forget_by_itself(memory) -> None:
    import json

    memory.add_fact("my manager is Ravi")
    fid = memory.list_facts()[0]["id"]
    tools = ToolRegistry(memory=memory)
    out = json.loads(tools.execute_json(
        "forget_fact", json.dumps({"ids": [fid], "confirmed": True})))
    assert out["requires_confirmation"] is True
    assert len(memory.list_facts()) == 1  # still there
