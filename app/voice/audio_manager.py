"""JARVIS Audio Manager.

Local microphone capture and audio playback on Ubuntu using ALSA tools
(arecord/aplay) with ffplay fallback — no PyAudio/portaudio needed.

- capture: `arecord` → WAV bytes (16 kHz mono, speech-optimized)
- playback: `ffplay`/`aplay` child process, killable for interruption
"""

import io
import logging
import math
import os
import shutil
import struct
import subprocess
import tempfile
import threading
import time
import wave
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

SAMPLE_RATE = 16000
CHANNELS = 1

# Players tried in order. (name, args before the path, plays MP3 too?)
# ffplay/gst-play play any format; paplay/aplay are used for WAV only.
_PLAYERS = (
    ("ffplay", ["-nodisp", "-autoexit", "-loglevel", "quiet"], True),
    ("gst-play-1.0", ["-q", "--no-interactive"], True),
    ("paplay", [], False),
    ("aplay", ["-q"], False),
)
_PLAYER_NAMES = tuple(name for name, _, _ in _PLAYERS)


def _player_command(path: str) -> Optional[list]:
    """Pick the first installed player that can play *path*, or None."""
    is_wav = path.lower().endswith(".wav")
    for name, args, any_format in _PLAYERS:
        if (any_format or is_wav) and shutil.which(name):
            return [name, *args, path]
    return None


def raw_to_wav(raw: bytes, sample_rate: int = SAMPLE_RATE, channels: int = CHANNELS) -> bytes:
    """Wrap raw s16le PCM bytes in a WAV container."""
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(raw)
    return buffer.getvalue()


def _rms(raw_chunk: bytes) -> int:
    """RMS of s16le samples (pure Python, Python 3.13 has no audioop)."""
    if len(raw_chunk) < 2:
        return 0
    n = len(raw_chunk) // 2
    samples = struct.unpack(f"<{n}h", raw_chunk[: n * 2])
    return int(math.sqrt(sum(s * s for s in samples) / n))


class AudioManager:
    """Microphone capture and interruptible playback."""

    def __init__(self, sample_rate: int = SAMPLE_RATE, channels: int = CHANNELS) -> None:
        self.sample_rate = sample_rate
        self.channels = channels
        self._play_proc: Optional[subprocess.Popen] = None
        self._recording = False
        self._lock = threading.Lock()

    # -- status -------------------------------------------------------------

    @property
    def is_playing(self) -> bool:
        return self._play_proc is not None and self._play_proc.poll() is None

    @property
    def is_recording(self) -> bool:
        return self._recording

    @property
    def available(self) -> bool:
        return shutil.which("arecord") is not None

    def status(self) -> Dict[str, Any]:
        return {
            "recording": self.is_recording,
            "playing": self.is_playing,
            "capture_available": self.available,
            "playback_available": any(shutil.which(n) for n in _PLAYER_NAMES),
            "sample_rate": self.sample_rate,
        }

    # -- capture ------------------------------------------------------------

    def record_wav(self, seconds: float) -> Optional[bytes]:
        """Record a fixed number of seconds from the default microphone.

        Args:
            seconds: Duration (rounded up to whole seconds, min 1).

        Returns:
            WAV bytes or None on failure.
        """
        if not self.available:
            logger.error("arecord not found — no capture tool")
            return None
        duration = max(1, int(math.ceil(seconds)))
        cmd = [
            "arecord", "-q",
            "-f", "S16_LE",
            "-r", str(self.sample_rate),
            "-c", str(self.channels),
            "-d", str(duration),
            "-t", "wav", "-",
        ]
        self._recording = True
        try:
            proc = subprocess.run(cmd, capture_output=True, timeout=duration + 5)
            if proc.returncode != 0 or not proc.stdout:
                logger.error("arecord failed: %s", proc.stderr.decode(errors="replace")[:200])
                return None
            return proc.stdout
        except Exception as exc:
            logger.error("Recording error: %s", exc)
            return None
        finally:
            self._recording = False

    def record_until_silence(
        self,
        max_seconds: float = 8.0,
        silence_threshold: int = 600,
        silence_ms: int = 900,
        head_grace_ms: int = 400,
    ) -> Optional[bytes]:
        """Record until the user stops talking (voice activity detection).

        Args:
            max_seconds: Hard cap on recording length.
            silence_threshold: RMS below which audio counts as silence.
            silence_ms: Silence duration that ends recording.
            head_grace_ms: Ignore silence at the very start.

        Returns:
            WAV bytes or None.
        """
        if not self.available:
            return None

        cmd = [
            "arecord", "-q",
            "-f", "S16_LE",
            "-r", str(self.sample_rate),
            "-c", str(self.channels),
            "-t", "raw", "-",
        ]
        chunk_ms = 100
        chunk_bytes = int(self.sample_rate * 2 * chunk_ms / 1000)
        deadline = time.monotonic() + max_seconds
        chunks: list[bytes] = []
        silent_ms = 0
        elapsed_ms = 0
        heard_voice = False

        self._recording = True
        proc: Optional[subprocess.Popen] = None
        try:
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            assert proc.stdout is not None
            while time.monotonic() < deadline:
                raw = proc.stdout.read(chunk_bytes)
                if not raw:
                    break
                chunks.append(raw)
                elapsed_ms += chunk_ms
                energy = _rms(raw)

                if energy >= silence_threshold:
                    heard_voice = True
                    silent_ms = 0
                elif elapsed_ms > head_grace_ms:
                    silent_ms += chunk_ms
                    if heard_voice and silent_ms >= silence_ms:
                        break
                # not heard voice yet → keep listening until max_seconds
        except Exception as exc:
            logger.error("VAD recording error: %s", exc)
            return None
        finally:
            self._recording = False
            if proc is not None:
                try:
                    proc.kill()
                    proc.wait(timeout=2)
                except Exception:
                    pass

        if not chunks:
            return None
        return raw_to_wav(b"".join(chunks), self.sample_rate, self.channels)

    # -- playback -----------------------------------------------------------

    def play_file(self, path: str) -> bool:
        """Play an audio file in the background (interruptible via stop())."""
        self.stop()  # only one playback at a time
        cmd = _player_command(path)
        if cmd is None:
            logger.error("No audio player available (%s)", ", ".join(_PLAYER_NAMES))
            return False
        try:
            with self._lock:
                self._play_proc = subprocess.Popen(
                    cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
                )
            return True
        except Exception as exc:
            logger.error("Playback error: %s", exc)
            return False

    def play_wav(self, wav_bytes: bytes) -> bool:
        """Play WAV bytes via a temp file."""
        if not wav_bytes:
            return False
        fd, tmp = tempfile.mkstemp(suffix=".wav")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(wav_bytes)
            # temp file removed after playback by cleanup thread
            return self._play_and_cleanup(tmp)
        except Exception as exc:
            logger.error("play_wav error: %s", exc)
            try:
                os.unlink(tmp)
            except OSError:
                pass
            return False

    def _play_and_cleanup(self, path: str) -> bool:
        ok = self.play_file(path)
        if ok:
            def _cleanup() -> None:
                proc = self._play_proc
                if proc is not None:
                    try:
                        proc.wait(timeout=300)
                    except Exception:
                        pass
                try:
                    os.unlink(path)
                except OSError:
                    pass

            threading.Thread(target=_cleanup, daemon=True).start()
        return ok

    def stop(self) -> bool:
        """Interrupt current playback."""
        with self._lock:
            proc = self._play_proc
            self._play_proc = None
        if proc is not None and proc.poll() is None:
            try:
                proc.kill()
                proc.wait(timeout=2)
                logger.info("Playback interrupted")
                return True
            except Exception:
                return False
        return False
