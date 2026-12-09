"""Tests for the Assistant orchestrator pipeline."""

import subprocess
from typing import Any, Dict, Optional

import pytest

from app.ai.openai_client import AIResult
from app.core.assistant import Assistant, AssistantResponse, PendingAction
from app.core.config import Settings
from app.memory.memory_manager import MemoryManager


@pytest.fixture
def captured_popen(monkeypatch):
    calls = []

    def fake_popen(cmd, *args, **kwargs):
        calls.append(cmd)

        class Proc:
            pid = 1

        return Proc()

    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    return calls


@pytest.fixture
def assistant() -> Assistant:
    s = Settings()
    s.openai_api_key = ""  # force "no key" path for deterministic tests
    return Assistant(settings=s, memory=None)


class StubAI:
    """Deterministic AI stub injected into the Assistant."""

    def __init__(self, text: str = "stub reply", error: Optional[str] = None):
        self.text = text
        self.error = error
        self.received: list = []

    async def generate_response(self, user_input, context=None, tools=None,
                                tool_executor=None) -> AIResult:
        self.received.append({"input": user_input, "context": context,
                              "tools": tools, "tool_executor": tool_executor})
        return AIResult(text=self.text, error=self.error)


@pytest.mark.asyncio
async def test_open_youtube_fast_path(assistant: Assistant, captured_popen) -> None:
    resp = await assistant.process("Open YouTube.")
    assert resp.intent == "open_app"
    assert "Opening YouTube" in resp.text
    assert captured_popen and captured_popen[0][0] == "firefox"
    assert captured_popen[0][1] == "https://youtube.com"


@pytest.mark.asyncio
async def test_open_vscode_fast_path(assistant: Assistant, captured_popen) -> None:
    resp = await assistant.process("launch vscode")
    assert resp.intent == "open_app"
    assert captured_popen[0][0] == "code"


@pytest.mark.asyncio
async def test_ram_query_uses_live_data(assistant: Assistant) -> None:
    resp = await assistant.process("How much RAM is available?")
    assert resp.intent == "system"
    assert "RAM" in resp.text
    assert "GB" in resp.text


@pytest.mark.asyncio
async def test_cpu_query(assistant: Assistant) -> None:
    resp = await assistant.process("Check my CPU usage.")
    assert resp.intent == "system"
    assert "CPU" in resp.text


@pytest.mark.asyncio
async def test_exit_intent(assistant: Assistant) -> None:
    resp = await assistant.process("goodbye")
    assert resp.intent == "exit"
    assert "Goodbye" in resp.text


@pytest.mark.asyncio
async def test_empty_input(assistant: Assistant) -> None:
    resp = await assistant.process("   ")
    assert "catch" in resp.text.lower()


@pytest.mark.asyncio
async def test_chat_without_api_key_gives_local_fallback(assistant: Assistant) -> None:
    resp = await assistant.process("tell me something interesting")
    assert resp.intent == "chat"
    assert "not configured" in resp.text or "API key" in resp.text


@pytest.mark.asyncio
async def test_llm_path_uses_stub_and_tools() -> None:
    s = Settings()
    s.openai_api_key = "sk-test"
    a = Assistant(settings=s, memory=None, ai_client=StubAI("fake reply"))
    resp = await assistant_process_chat(a)
    assert resp.text == "fake reply"
    assert a.ai.received[0]["tools"], "tool schemas must be passed to the model"
    assert callable(a.ai.received[0]["tool_executor"])


async def assistant_process_chat(a: Assistant) -> AssistantResponse:
    return await a.process("what's the meaning of life")


@pytest.mark.asyncio
async def test_memory_records_conversation(tmp_path) -> None:
    s = Settings()
    s.openai_api_key = ""
    memory = MemoryManager(str(tmp_path / "m.db"))
    memory.initialize()
    a = Assistant(settings=s, memory=memory)
    await a.process("How much RAM is available?")
    history = memory.get_recent_conversation(limit=10)
    assert any(h["role"] == "user" for h in history)
    assert any(h["role"] == "assistant" for h in history)
    memory.close()


@pytest.mark.asyncio
async def test_confirmation_flow_accept(assistant: Assistant) -> None:
    assistant.pending = PendingAction(
        id="abc123",
        tool_name="get_system_info",
        arguments={"metric": "ram"},
        summary="check RAM usage",
    )
    resp = await assistant.process("yes")
    assert "Done" in resp.text
    assert assistant.pending is None


@pytest.mark.asyncio
async def test_confirmation_flow_deny(assistant: Assistant) -> None:
    assistant.pending = PendingAction(
        id="abc123",
        tool_name="get_system_info",
        arguments={"metric": "ram"},
        summary="check RAM usage",
    )
    resp = await assistant.process("no")
    assert "cancel" in resp.text.lower()
    assert assistant.pending is None


@pytest.mark.asyncio
async def test_confirmation_flow_reasks_on_unclear_input(assistant: Assistant) -> None:
    assistant.pending = PendingAction(
        id="abc123",
        tool_name="get_system_info",
        arguments={"metric": "ram"},
        summary="check RAM usage",
    )
    resp = await assistant.process("hmm maybe later")
    assert resp.needs_confirmation is True
    assert "should I go ahead" in resp.text
    assert assistant.pending is not None  # still waiting


@pytest.mark.asyncio
async def test_pending_confirmation_surfaces_in_response() -> None:
    """Tool results flagged requires_confirmation create a pending action."""
    s = Settings()
    s.openai_api_key = "sk-test"
    a = Assistant(settings=s, memory=None, ai_client=StubAI("Should I create it?"))

    # Stub the registry so the tool returns a confirmation-required payload
    a.tools.execute_json = lambda name, args_json: (
        '{"success": false, "requires_confirmation": true, '
        '"proposed_action": {"arguments": {"title": "MED-133"}, '
        '"summary": "create event MED-133"}}'
    )

    out = a._tool_executor("create_calendar_event", '{"title": "MED-133"}')
    assert "requires_confirmation" in out
    assert a.pending is not None
    assert a.pending.summary == "create event MED-133"
    assert a.pending.arguments == {"title": "MED-133"}
