"""Tests for the allowlisted folder opener."""

import subprocess

import pytest

from app.system.file_manager import (
    FOLDER_ALLOWLIST,
    list_folder,
    open_folder,
    resolve_folder,
)


@pytest.fixture
def captured_popen(monkeypatch):
    calls = []

    def fake(cmd, *a, **k):
        calls.append(cmd)

        class P:
            pid = 1

        return P()

    monkeypatch.setattr(subprocess, "Popen", fake)
    return calls


def test_allowlist_contains_user_folders() -> None:
    for key in ("home", "downloads", "documents", "workspace"):
        assert key in FOLDER_ALLOWLIST


def test_resolve_known_existing_folder() -> None:
    path = resolve_folder("downloads")
    assert path is not None and path.is_dir()


def test_resolve_unknown_key_rejected() -> None:
    assert resolve_folder("../../etc") is None
    assert resolve_folder("secrets") is None


def test_resolve_raw_path_injection_rejected() -> None:
    assert resolve_folder("/etc/shadow") is None


def test_open_folder_uses_filemanager(captured_popen) -> None:
    r = open_folder("downloads")
    assert r["success"] is True
    assert captured_popen[0][0].endswith(("caja", "nemo", "nautilus", "thunar"))
    assert captured_popen[0][1].endswith("Downloads")


def test_open_folder_unknown_key_honest_error() -> None:
    r = open_folder("not-a-folder")
    assert r["success"] is False
    assert "allowlist" in r["error"]


def test_list_folder_returns_entries() -> None:
    r = list_folder("home")
    assert r["success"] is True
    assert isinstance(r["entries"], list)
