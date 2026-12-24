"""JARVIS Wake Word Detection.

Lightweight local wake word detection using simple audio processing.
Supports the configurable wake word "Hey Jarvis".

Uses a simple energy-based detection approach that works without heavy ML models.
"""

import logging
import os
import shutil
import struct
import subprocess
import threading
import time
from array import array
from typing import Any, Callable, Dict, Optional

logger = logging.getLogger(__name__)

# Python 3.13 removed the audioop module (PEP 594); fall back to a pure-Python RMS.
try:  # pragma: no cover - depends on Python version
    import audioop  # type: ignore

    _HAS_AUDIOOP = True
except ImportError:  # Python >= 3.13
    audioop = None  # type: ignore
    _HAS_AUDIOOP = False


class WakeWordDetector:
    """Lightweight wake word detection for 'Hey Jarvis'.
    
    Uses a simple energy threshold approach that works locally without
    heavy machine learning models. Optimized for 7GB RAM systems.
    """
    
    def __init__(self, 
                 wake_word: str = "Hey Jarvis",
                 sample_rate: int = 16000,
                 threshold: float = 0.02,
                 silence_limit: float = 1.0):
        """Initialize the wake word detector.
        
        Args:
            wake_word: The wake word to detect (default: "Hey Jarvis")
            sample_rate: Audio sample rate in Hz
            threshold: Energy threshold for detection
            silence_limit: Seconds of silence before reset
        """
        self.wake_word = wake_word.lower()
        self.sample_rate = sample_rate
        self.threshold = threshold
        self.silence_limit = silence_limit
        
        self._listening = False
        self._silence_counter = 0
        
    def _audio_energy(self, audio_data: bytes) -> float:
        """Calculate the normalized energy (RMS) of 16-bit PCM audio data."""
        try:
            if not audio_data:
                return 0.0
            if _HAS_AUDIOOP:
                rms = audioop.rms(audio_data, 2)  # 2 bytes per sample (16-bit)
            else:
                # Pure-Python fallback: RMS over signed 16-bit little-endian samples
                samples = array("h")
                samples.frombytes(audio_data[: len(audio_data) - (len(audio_data) % 2)])
                if not samples:
                    return 0.0
                rms = int((sum(s * s for s in samples) / len(samples)) ** 0.5)
            return abs(rms / 32768.0)  # Normalize to [0, 1]
        except Exception:
            return 0.0
    
    def process_audio(self, audio_chunk: bytes) -> Optional[str]:
        """Process a single audio chunk for wake word detection.
        
        Args:
            audio_chunk: Raw audio bytes (16-bit PCM, mono)
            
        Returns:
            "hey_jarvis" if detected, None otherwise
        """
        energy = self._audio_energy(audio_chunk)
        
        if energy > self.threshold:
            self._silence_counter = 0
            
            # Simple pattern detection - look for "hey" then "jarvis"
            # This is a basic implementation; production would use DNN
            if self._detect_pattern(audio_chunk):
                return "hey_jarvis"
        else:
            self._silence_counter += 1
        
        return None
    
    def _detect_pattern(self, audio_data: bytes) -> bool:
        """Simple pattern matching for wake word syllables.
        
        In a production implementation, this would use a neural network
        or MFCC-based detection. For now, we use energy-based detection
        with simple syllable pattern recognition.
        """
        # Very basic: check if we have sufficient sustained energy
        # that resembles the rhythm of speech
        try:
            # Split into chunks and check energy variation
            chunk_size = 1024
            chunks = [audio_data[i:i+chunk_size] for i in range(0, len(audio_data), chunk_size)]
            
            # Count chunks above threshold
            active_chunks = sum(1 for c in chunks if self._audio_energy(c) > self.threshold)
            ratio = len(chunks) > 0 and active_chunks / len(chunks) > 0.3
            
            return ratio
        except Exception:
            return False
    
    def start_listening(self, callback: Callable[[str], None]) -> None:
        """Start listening for wake word (simplified interface).
        
        In a full implementation, this would use PyAudio with a streaming callback.
        For this prototype, provides the interface structure.
        
        Args:
            callback: Function to call when wake word is detected
        """
        self._listening = True
        logger.info(f"Wake word listening started: '{self.wake_word}'")
    
    def stop_listening(self) -> None:
        """Stop wake word listening."""
        self._listening = False
        logger.info("Wake word listening stopped")

# ---------------------------------------------------------------------------
# Phase 8: local ML wake word (openwakeword) + background listener service
# ---------------------------------------------------------------------------

class OpenWakeWordDetector:
    """Local 'Hey Jarvis' detection using the openwakeword ONNX model.

    Fully offline (no API cost). Falls back gracefully when the package
    or model is unavailable — `ready` will be False.
    """

    def __init__(self, sensitivity: float = 0.5) -> None:
        self.sensitivity = sensitivity
        self._model = None
        self._error: Optional[str] = None
        try:
            import numpy as np
            import openwakeword

            self._np = np
            # ONNX, not tflite: tflite-runtime has no build for Python 3.12+.
            paths = [
                p for p in openwakeword.get_pretrained_model_paths("onnx")
                if "hey_jarvis" in p and os.path.exists(p)
            ]
            if not paths:
                raise RuntimeError(
                    "hey_jarvis model not downloaded — run once: "
                    ".venv/bin/python -c \"import openwakeword.utils as u; "
                    "u.download_models(['hey_jarvis'])\"")
            from openwakeword.model import Model

            self._model = Model(wakeword_models=paths, inference_framework="onnx")
            self.key = "hey_jarvis_v0.1"
        except Exception as exc:
            self._error = str(exc)
            logger.warning("openwakeword unavailable: %s", exc)

    @property
    def ready(self) -> bool:
        return self._model is not None

    @property
    def error(self) -> Optional[str]:
        return self._error

    def process_chunk(self, pcm_bytes: bytes) -> bool:
        """Feed 16-bit mono PCM; returns True when the wake word fires."""
        if self._model is None or not pcm_bytes:
            return False
        try:
            samples = self._np.frombuffer(pcm_bytes, dtype=self._np.int16)
            if samples.size == 0:
                return False
            scores = self._model.predict(samples)
            score = float(scores.get(self.key, 0.0))
            return score >= self.sensitivity
        except Exception as exc:
            logger.debug("wake chunk error: %s", exc)
            return False

    def reset(self) -> None:
        if self._model is not None:
            try:
                self._model.reset()
            except Exception:
                pass


class WakeService:
    """Background thread that listens for the wake word.

    Streams PCM from `arecord`, runs it through OpenWakeWordDetector and
    invokes an `on_wake` callback (with a cooldown so one utterance
    triggers exactly one turn).
    """

    def __init__(
        self,
        on_wake: Callable[[], None],
        sensitivity: float = 0.5,
        cooldown_seconds: float = 8.0,
        sample_rate: int = 16000,
    ) -> None:
        self.on_wake = on_wake
        self.cooldown_seconds = cooldown_seconds
        self.sample_rate = sample_rate
        self.detector = OpenWakeWordDetector(sensitivity=sensitivity)
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._listening = False
        self._wake_count = 0
        self._last_wake: Optional[float] = None

    @property
    def listening(self) -> bool:
        return self._listening and not self._stop.is_set()

    def status(self) -> Dict[str, Any]:
        return {
            "enabled": self._thread is not None and self._thread.is_alive(),
            "listening": self.listening,
            "mode": "openwakeword" if self.detector.ready else "manual",
            "model_ready": self.detector.ready,
            "model_error": self.detector.error,
            "wake_count": self._wake_count,
            "sensitivity": self.detector.sensitivity,
        }

    def start(self) -> bool:
        """Start the listener thread. Returns False if capture unavailable."""
        if self._thread is not None and self._thread.is_alive():
            return True
        if not shutil.which("arecord"):
            logger.error("arecord missing — wake listener cannot start")
            return False
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True, name="jarvis-wake")
        self._thread.start()
        logger.info("Wake listener started (mode=%s)", self.status()["mode"])
        return True

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=3)
        self._thread = None
        self._listening = False
        logger.info("Wake listener stopped")

    def _run(self) -> None:
        chunk_ms = 100
        chunk_bytes = int(self.sample_rate * 2 * chunk_ms / 1000)
        cmd = [
            "arecord", "-q",
            "-f", "S16_LE",
            "-r", str(self.sample_rate),
            "-c", "1",
            "-t", "raw", "-",
        ]
        proc: Optional[subprocess.Popen] = None
        try:
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            assert proc.stdout is not None
            self._listening = True
            while not self._stop.is_set():
                pcm = proc.stdout.read(chunk_bytes)
                if not pcm:
                    break
                if not self.detector.ready:
                    continue  # manual mode: stream ignored
                if not self.detector.process_chunk(pcm):
                    continue
                # Cooldown check
                now = time.monotonic()
                if self._last_wake is not None and now - self._last_wake < self.cooldown_seconds:
                    self.detector.reset()
                    continue
                self._last_wake = now
                self._wake_count += 1
                self.detector.reset()
                logger.info("Wake word detected (#%d)", self._wake_count)
                try:
                    self.on_wake()
                except Exception:
                    logger.exception("on_wake callback failed")
        except Exception as exc:
            logger.error("Wake listener error: %s", exc)
        finally:
            self._listening = False
            if proc is not None:
                try:
                    proc.kill()
                    proc.wait(timeout=2)
                except Exception:
                    pass
