"""Tests for the OpenAI Responses API client (network fully mocked)."""

import json
from types import SimpleNamespace

import openai
import pytest

from app.ai.openai_client import AIResult, OpenAIClient


def make_response(text: str = "", tool_calls=None):
    """Build a fake Responses API object."""
    output = []
    for tc in tool_calls or []:
        output.append(
            SimpleNamespace(
                type="function_call",
                name=tc["name"],
                arguments=tc["arguments"],
                call_id=tc.get("call_id", "call_1"),
            )
        )
    return SimpleNamespace(output_text=text, output=output)


class FakeResponses:
    """Queue-based fake for client.responses.create."""

    def __init__(self, responses):
        self._queue = list(responses)
        self.calls = []

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        if not self._queue:
            raise AssertionError("responses.create called more times than expected")
        return self._queue.pop(0)


def make_client(responses=None, api_key: str = "sk-test") -> OpenAIClient:
    client = OpenAIClient(api_key)
    fake = FakeResponses(responses or [])
    client.client = SimpleNamespace(responses=fake)
    return client


@pytest.mark.asyncio
async def test_not_configured_returns_error() -> None:
    client = OpenAIClient(api_key="")
    result = await client.generate_response("hello")
    assert result.ok is False
    assert result.error == "not_configured"
    assert "OPENAI_API_KEY" in result.text


@pytest.mark.asyncio
async def test_simple_chat_returns_text() -> None:
    client = make_client([make_response(text="Hi there!")])
    result = await client.generate_response("hello")
    assert result.text == "Hi there!"
    assert result.ok is True
    assert result.tool_calls == []
    # history updated
    assert len(client.conversation_history) == 2
    assert client.conversation_history[0]["role"] == "user"


@pytest.mark.asyncio
async def test_tool_loop_executes_and_feeds_output_back() -> None:
    first = make_response(tool_calls=[
        {"name": "get_system_info", "arguments": '{"metric": "ram"}', "call_id": "c1"}
    ])
    second = make_response(text="You have 4 GB free.")
    client = make_client([first, second])

    executed = []

    def executor(name: str, args_json: str) -> str:
        executed.append((name, args_json))
        return json.dumps({"success": True, "data": {"available_gb": 4.0}})

    result = await client.generate_response(
        "how much RAM?", tools=[{"type": "function", "name": "get_system_info",
                                 "description": "d", "parameters": {"type": "object"}}],
        tool_executor=executor,
    )

    assert result.text == "You have 4 GB free."
    assert len(executed) == 1
    assert executed[0][0] == "get_system_info"
    assert len(result.tool_calls) == 1
    assert result.tool_calls[0]["result"]["success"] is True

    # Second API call must include the function_call_output item
    fake = client.client.responses
    assert len(fake.calls) == 2
    second_input = fake.calls[1]["input"]
    types = [getattr(i, "type", i.get("type") if isinstance(i, dict) else None)
             for i in second_input]
    assert "function_call_output" in types


@pytest.mark.asyncio
async def test_instructions_contains_system_prompt() -> None:
    client = make_client([make_response(text="ok")])
    await client.generate_response("hi", context={"intent": "chat"})
    call = client.client.responses.calls[0]
    assert "jarvis" in call["instructions"].lower()
    assert "intent" in call["instructions"]


@pytest.mark.asyncio
async def test_history_trimming() -> None:
    client = make_client([make_response(text="ok")] * 20)
    for i in range(20):
        await client.generate_response(f"msg {i}")
    from app.ai.openai_client import MAX_HISTORY_MESSAGES
    assert len(client.conversation_history) <= MAX_HISTORY_MESSAGES


@pytest.mark.asyncio
async def test_auth_error_is_friendly() -> None:
    client = make_client()

    async def raise_auth(**kwargs):
        request = __import__("httpx").Request("POST", "https://api.openai.com/v1/responses")
        response = __import__("httpx").Response(401, request=request)
        raise openai.AuthenticationError("bad key", response=response, body=None)

    client.client.responses.create = raise_auth
    result = await client.generate_response("hello")
    assert result.error == "auth"
    assert "API key" in result.text


@pytest.mark.asyncio
async def test_executor_exception_does_not_crash() -> None:
    first = make_response(tool_calls=[
        {"name": "boom", "arguments": "{}", "call_id": "c1"}
    ])
    client = make_client([first])

    def bad_executor(name, args):
        raise RuntimeError("kaboom")

    result = await client.generate_response(
        "hi",
        tools=[{"type": "function", "name": "boom", "description": "d",
                "parameters": {"type": "object"}}],
        tool_executor=bad_executor,
    )
    assert result.ok is False
    assert "Something went wrong" in result.text


# ------------------------------------------------- OpenAI-compatible providers

def make_settings(base_url: str, model: str = "gemini-3.8-flash"):
    return SimpleNamespace(
        openai_base_url=base_url,
        openai_model=model,
        assistant_name="Jarvis",
    )


def make_chat_client(responses=None, base_url: str = "https://generativelanguage.googleapis.com/v1beta/openai"):
    """Client wired to a non-OpenAI provider (chat completions path)."""
    client = OpenAIClient("AIza-test", settings=make_settings(base_url))
    fake = FakeChat(responses or [])
    client.client = SimpleNamespace(
        responses=SimpleNamespace(create=_unexpected_responses),
        chat=SimpleNamespace(completions=fake),
    )
    return client


async def _unexpected_responses(**kwargs):
    raise AssertionError("responses.create must not be called for non-OpenAI providers")


class FakeChat:
    """Queue-based fake for client.chat.completions.create."""

    def __init__(self, responses):
        self._queue = list(responses)
        self.calls = []

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        if not self._queue:
            raise AssertionError("chat.completions.create called more times than expected")
        return self._queue.pop(0)


def make_cc_response(text: str = "", tool_calls=None):
    tc_objs = [
        SimpleNamespace(
            id=tc.get("call_id", "c1"),
            function=SimpleNamespace(name=tc["name"], arguments=tc["arguments"]),
        )
        for tc in (tool_calls or [])
    ]
    message = SimpleNamespace(content=text, tool_calls=tc_objs or None)
    return SimpleNamespace(choices=[SimpleNamespace(message=message)])


def test_custom_base_url_configures_client() -> None:
    client = OpenAIClient("AIza-x", settings=make_settings("https://example.com/v1/"))
    assert client.base_url == "https://example.com/v1"  # trailing slash stripped
    assert client._use_responses is False
    assert client.client is not None
    assert str(client.client.base_url).rstrip("/") == "https://example.com/v1"


def test_openai_default_uses_responses() -> None:
    client = OpenAIClient("sk-test", settings=make_settings("https://api.openai.com/v1"))
    assert client._use_responses is True


@pytest.mark.asyncio
async def test_chat_path_simple_text() -> None:
    client = make_chat_client([make_cc_response(text="Vanakkam!")])
    result = await client.generate_response("hello")
    assert result.ok is True
    assert result.text == "Vanakkam!"
    call = client.client.chat.completions.calls[0]
    assert call["model"] == "gemini-3.8-flash"
    assert call["messages"][0]["role"] == "system"
    assert call["messages"][-1] == {"role": "user", "content": "hello"}


@pytest.mark.asyncio
async def test_chat_path_tool_loop() -> None:
    first = make_cc_response(tool_calls=[
        {"name": "get_system_info", "arguments": '{"metric": "ram"}', "call_id": "c1"}
    ])
    second = make_cc_response(text="4 GB free.")
    client = make_chat_client([first, second])

    executed = []

    def executor(name, args):
        executed.append(name)
        return '{"available_gb": 4.0}'

    tools = [{"type": "function", "name": "get_system_info",
              "description": "d", "parameters": {"type": "object"}}]
    result = await client.generate_response("ram?", tools=tools, tool_executor=executor)

    assert result.text == "4 GB free."
    assert executed == ["get_system_info"]
    assert len(result.tool_calls) == 1

    calls = client.client.chat.completions.calls
    assert len(calls) == 2
    # tools were wrapped into chat-completions nested format
    assert calls[0]["tools"][0]["function"]["name"] == "get_system_info"
    # second call includes the tool result message
    roles = [m["role"] for m in calls[1]["messages"]]
    assert "tool" in roles


@pytest.mark.asyncio
async def test_responses_404_falls_back_to_chat() -> None:
    client = make_client()  # starts on the responses path
    chat = FakeChat([make_cc_response(text="fallback ok"),
                     make_cc_response(text="second ok")])
    client.client = SimpleNamespace(
        responses=SimpleNamespace(create=_raise_404),
        chat=SimpleNamespace(completions=chat),
    )
    result = await client.generate_response("hi")
    assert result.ok is True
    assert result.text == "fallback ok"
    assert client._use_responses is False  # remembered for next time
    # second call goes straight to chat
    result2 = await client.generate_response("again")
    assert result2.ok is True
    assert result2.text == "second ok"
    assert len(chat.calls) == 2


async def _raise_404(**kwargs):
    import httpx

    request = httpx.Request("POST", "https://api.openai.com/v1/responses")
    response = httpx.Response(404, request=request)
    raise openai.APIStatusError("no route", response=response, body=None)
