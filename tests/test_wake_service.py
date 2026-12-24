"""Tests for Phase 8 wake word service (model loaded, no mic stream)."""

import numpy as np
import pytest

from app.voice.wake_word import OpenWakeWordDetector, WakeService


def test_detector_loads_hey_jarvis_model() -> None:
    d = OpenWakeWordDetector(sensitivity=0.5)
    if d.error and "not downloaded" in d.error:
        pytest.skip("hey_jarvis model not downloaded (one-time step, see requirements.txt)")
    assert d.ready is True, f"model failed: {d.error}"
    assert d.error is None


def test_detector_silence_does_not_fire() -> None:
    d = OpenWakeWordDetector(sensitivity=0.5)
    silence = np.zeros(1600, dtype=np.int16).tobytes()
    for _ in range(5):
        assert d.process_chunk(silence) is False


def test_detector_empty_chunk_safe() -> None:
    d = OpenWakeWordDetector()
    assert d.process_chunk(b"") is False
    assert d.process_chunk(b"\x00") is False  # odd length handled


def test_detector_reset_safe() -> None:
    d = OpenWakeWordDetector()
    d.reset()


def test_not_ready_detector_is_inert(monkeypatch) -> None:
    d = OpenWakeWordDetector.__new__(OpenWakeWordDetector)
    d.sensitivity = 0.5
    d._model = None
    d._error = "missing"
    assert d.ready is False
    assert d.process_chunk(b"\x00\x00") is False
    d.reset()  # must not raise


def test_wake_service_status_shape() -> None:
    svc = WakeService(on_wake=lambda: None)
    status = svc.status()
    assert status["enabled"] is False
    assert status["mode"] in {"openwakeword", "manual"}
    assert status["wake_count"] == 0
    assert "model_ready" in status


def test_wake_service_start_stop_without_arecord(monkeypatch) -> None:
    monkeypatch.setattr("app.voice.wake_word.shutil.which", lambda c: None)
    svc = WakeService(on_wake=lambda: None)
    assert svc.start() is False  # honest failure when capture missing
    svc.stop()  # safe no-op
