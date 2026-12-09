"""Tests for SQLite memory database and memory manager."""

from app.memory.database import MemoryDatabase
from app.memory.memory_manager import MemoryManager


def test_conversation_roundtrip(tmp_path) -> None:
    db = MemoryDatabase(str(tmp_path / "t.db"))
    db.add_conversation("user", "hello")
    db.add_conversation("assistant", "hi there")
    history = db.get_conversation_history(limit=10)
    assert len(history) == 2
    assert history[0]["role"] in {"user", "assistant"}
    db.close()


def test_preferences_roundtrip(tmp_path) -> None:
    db = MemoryDatabase(str(tmp_path / "t.db"))
    db.set_preference("language", "ta")
    assert db.get_preference("language") == "ta"
    assert db.get_preference("missing", "fallback") == "fallback"
    db.close()


def test_manager_json_preferences(tmp_path) -> None:
    m = MemoryManager(str(tmp_path / "t.db"))
    m.initialize()
    m.set_user_preference("launch_keys", ["firefox", "code"])
    assert m.get_user_preference("launch_keys") == ["firefox", "code"]
    m.close()


def test_reminders_crud(tmp_path) -> None:
    m = MemoryManager(str(tmp_path / "t.db"))
    rid = m.add_reminder("Submit MED-133", "review", due_at="2026-12-09T10:00:00")
    assert isinstance(rid, int) and rid > 0

    upcoming = m.get_upcoming_reminders()
    assert any(r["title"] == "Submit MED-133" for r in upcoming)

    m.db.mark_reminder_completed(rid)
    assert all(r["id"] != rid for r in m.get_upcoming_reminders())
    m.close()


def test_add_reminder_without_due_at_does_not_crash(tmp_path) -> None:
    """Regression: parameter used to shadow the datetime module."""
    m = MemoryManager(str(tmp_path / "t.db"))
    rid = m.add_reminder("no time given")
    assert rid > 0
    m.close()


def test_app_usage_tracking(tmp_path) -> None:
    m = MemoryManager(str(tmp_path / "t.db"))
    m.track_app_usage("firefox")
    m.track_app_usage("firefox")
    m.track_app_usage("code", "editor")
    apps = m.get_tracked_apps()
    assert apps[0]["app_name"] == "firefox"
    assert apps[0]["usage_count"] == 2
    m.close()


def test_projects(tmp_path) -> None:
    m = MemoryManager(str(tmp_path / "t.db"))
    pid = m.add_project_info("JARVIS", "desktop assistant")
    assert pid > 0
    assert any(p["project_name"] == "JARVIS" for p in m.get_all_projects())
    m.close()
