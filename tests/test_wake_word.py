"""Tests for wake-word detection (Python 3.13 compatible)."""

import math
import struct

from app.voice import wake_word
from app.voice.wake_word import WakeWordDetector


def _silence(seconds: float = 0.1, rate: int = 16000) -> bytes:
    return b"\x00\x00" * int(rate * seconds)


def _loud_tone(seconds: float = 0.1, rate: int = 16000, freq: float = 440.0,
               amplitude: float = 0.8) -> bytes:
    frames = []
    n = int(rate * seconds)
    for i in range(n):
        sample = int(amplitude * 32767 * math.sin(2 * math.pi * freq * i / rate))
        frames.append(struct.pack("<h", sample))
    return b"".join(frames)


def test_module_imports_without_audioop() -> None:
    """audioop was removed in Python 3.13; module must still import."""
    assert hasattr(wake_word, "_HAS_AUDIOOP")
    detector = WakeWordDetector()
    assert detector.wake_word == "hey jarvis"


def test_silence_has_zero_energy() -> None:
    d = WakeWordDetector()
    assert d._audio_energy(_silence()) == 0.0


def test_loud_tone_has_high_energy() -> None:
    d = WakeWordDetector()
    energy = d._audio_energy(_loud_tone())
    assert energy > d.threshold


def test_process_audio_ignores_silence() -> None:
    d = WakeWordDetector()
    assert d.process_audio(_silence()) is None


def test_detect_pattern_true_for_sustained_energy() -> None:
    d = WakeWordDetector()
    assert d._detect_pattern(_loud_tone(seconds=0.3)) is True
    assert d._detect_pattern(_silence()) is False


def test_start_stop_listening() -> None:
    d = WakeWordDetector()
    d.start_listening(lambda x: None)
    d.stop_listening()
    assert d._listening is False
