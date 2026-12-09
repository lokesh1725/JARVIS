"""Tests for intent classification and entity extraction."""

from app.core.intent_handler import IntentHandler


def make() -> IntentHandler:
    return IntentHandler()


def test_open_youtube() -> None:
    intent, entities = make().classify_intent("Open YouTube.")
    assert intent == "open_app"
    assert entities["app_key"] == "youtube"


def test_open_vscode_alias_code() -> None:
    intent, entities = make().classify_intent("launch code")
    assert intent == "open_app"
    assert entities["app_key"] == "code"  # normalized to vscode by caller


def test_open_terminal() -> None:
    intent, entities = make().classify_intent("open terminal")
    assert intent == "open_app"
    assert entities["app_key"] == "terminal"


def test_system_ram_query() -> None:
    intent, entities = make().classify_intent("How much RAM is available?")
    assert intent == "system"
    assert entities["query"] == "ram"


def test_system_cpu_query() -> None:
    intent, entities = make().classify_intent("Check my CPU usage.")
    assert intent == "system"
    assert entities["query"] == "cpu"


def test_system_disk_query() -> None:
    intent, entities = make().classify_intent("check disk space")
    assert intent == "system"
    assert entities["query"] == "disk"


def test_running_processes_query() -> None:
    intent, entities = make().classify_intent("What applications are running?")
    assert intent == "system"
    assert entities["query"] == "processes"


def test_uptime_query() -> None:
    intent, entities = make().classify_intent("what is the uptime")
    assert intent == "system"
    assert entities["query"] == "uptime"


def test_calendar_reminder_intent() -> None:
    intent, entities = make().classify_intent(
        "add a reminder to complete MED-133 tomorrow"
    )
    assert intent == "calendar"
    assert entities.get("time_reference") == "tomorrow"


def test_browser_search_intent() -> None:
    intent, entities = make().classify_intent("Search for React tutorials.")
    assert intent == "browser"
    assert entities["action"] == "search"
    assert "react tutorials" in entities["query"].lower()


def test_open_site_browser_intent() -> None:
    intent, entities = make().classify_intent("open github")
    assert intent == "browser"
    assert entities.get("url") == "github.com"


def test_exit_intent() -> None:
    intent, _ = make().classify_intent("goodbye jarvis")
    assert intent == "exit"


def test_unknown_text_defaults_to_chat() -> None:
    intent, entities = make().classify_intent("tell me a joke about robots")
    assert intent == "chat"
    assert entities["text"]


def test_tamil_entity_extraction() -> None:
    entities = make().extract_tamil_entities("naalai kaalai 10 maniku meeting")
    assert entities.get("tamil_naalai") == "tomorrow"
    assert entities.get("tamil_kaalai") == "morning"


def test_tanglish_does_not_crash() -> None:
    intent, _ = make().classify_intent("enna pannu pora indru night")
    assert intent in {"chat", "calendar", "system", "browser", "open_app", "exit"}
