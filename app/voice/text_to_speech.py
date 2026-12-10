"""JARVIS Text-to-Speech.

Natural speech output with three engines (first available wins):
1. OpenAI TTS (gpt-4o-mini-tts) → WAV → local playback (ffplay/aplay)
2. edge-tts neural voices (free, no API key) → MP3 → ffplay — the default
   female voice (en-IN-NeerjaNeural) since Gemini has no /audio/speech
3. pyttsx3 offline fallback (no network required)

Playback is interruptible: speak() starts a background process and
stop() kills it. Single speech stream at a time.
"""

import logging
import os
import tempfile
import threading
import time
from typing import Any, Dict, Optional

from app.voice.audio_manager import AudioManager

logger = logging.getLogger(__name__)

# edge-tts voice per language hint (all female)
_EDGE_LANG_VOICES = {
    "ta": "ta-IN-PallaviNeural",     # Tamil
    "hi": "hi-IN-SwaraNeural",       # Hindi
    "en": "",                        # → configured default voice
}


class TextToSpeech:
    """Interruptible text-to-speech engine."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: str = "gpt-4o-mini-tts",
        voice: str = "nova",
        audio: Optional[AudioManager] = None,
        base_url: Optional[str] = None,
        speed: float = 1.0,
        edge_voice: str = "en-IN-NeerjaNeural",
        edge_enabled: bool = True,
    ) -> None:
        self.model = model
        self.voice = voice
        self.edge_voice = edge_voice
        self.edge_enabled = edge_enabled
        self.speed = min(max(speed, 0.25), 4.0)
        self.audio = audio or AudioManager()
        self._client = None
        base_url = (base_url or "https://api.openai.com/v1").rstrip("/")
        # OpenAI's /audio/speech has no equivalent on compatible providers
        # (Gemini, Groq) — skip straight to the offline fallbacks.
        if api_key and "api.openai.com" in base_url:
            import openai

            self._client = openai.OpenAI(api_key=api_key, base_url=base_url)

        self._pyttsx3 = None  # lazy: only loaded if other engines unavailable

    @classmethod
    def from_settings(cls, settings: Any, audio: Optional[AudioManager] = None) -> "TextToSpeech":
        return cls(
            api_key=getattr(settings, "openai_api_key", "") or None,
            model=getattr(settings, "openai_tts_model", "gpt-4o-mini-tts"),
            voice="nova",
            audio=audio,
            base_url=getattr(settings, "openai_base_url", None),
            speed=getattr(settings, "tts_speed", 1.0),
            edge_voice=getattr(settings, "tts_voice", "en-IN-NeerjaNeural"),
            edge_enabled=bool(getattr(settings, "tts_edge_enabled", True)),
        )

    @property
    def is_playing(self) -> bool:
        return self.audio.is_playing

    @property
    def is_configured(self) -> bool:
        """True when at least one speech engine can possibly work."""
        if self._client is not None or self.edge_enabled:
            return True
        try:
            import pyttsx3  # noqa: F401

            return True
        except ImportError:
            return False

    def speak(self, text: str, language: Optional[str] = None) -> Dict[str, Any]:
        """Speak text using the best available engine.

        Args:
            text: Text to speak.
            language: Optional language hint (en-IN / ta-IN).

        Returns:
            {"success", "method", ...} — playback is non-blocking.
        """
        text = (text or "").strip()
        if not text:
            return {"success": False, "error": "Nothing to speak."}

        # 1) OpenAI TTS (natural, multilingual — handles Tamil & Tanglish)
        if self._client is not None:
            result = self._speak_openai(text)
            if result.get("success"):
                return result

        # 2) edge-tts neural voice (free, female, needs internet)
        if self.edge_enabled:
            result = self._speak_edge(text, language)
            if result.get("success"):
                return result

        # 3) Offline fallback
        result = self._speak_pyttsx3(text)
        if result.get("success"):
            return result

        return {
            "success": False,
            "error": "No TTS engine available (OpenAI key missing and pyttsx3 unavailable).",
        }

    def _speak_openai(self, text: str) -> Dict[str, Any]:
        try:
            response = self._client.audio.speech.create(
                model=self.model,
                voice=self.voice,
                input=text[:4000],
                response_format="wav",
                speed=self.speed,
            )
            wav_bytes = response.content
            if not wav_bytes:
                return {"success": False, "error": "Empty TTS response."}
            ok = self.audio.play_wav(wav_bytes)
            if ok:
                return {"success": True, "method": "openai", "engine": self.model}
            # API worked but no local player — keep the audio for the client
            return self._save_for_client(wav_bytes)
        except Exception as exc:
            logger.warning("OpenAI TTS failed: %s", exc)
            return {"success": False, "error": str(exc)}

    @staticmethod
    def _save_for_client(wav_bytes: bytes) -> Dict[str, Any]:
        """Persist TTS audio so the web UI can play it via URL."""
        try:
            from app.core.config import settings as cfg

            out_dir = cfg.logs_dir.parent / "data" / "tts"
            out_dir.mkdir(parents=True, exist_ok=True)

            path = out_dir / f"tts_{int(time.time() * 1000)}.wav"
            path.write_bytes(wav_bytes)
            return {
                "success": True,
                "method": "openai",
                "played": False,
                "audio_url": f"/voice/audio/{path.name}",
            }
        except Exception as exc:
            logger.error("Could not save TTS audio: %s", exc)
            return {"success": False, "error": str(exc)}

    def _edge_voice(self, language: Optional[str] = None) -> str:
        """Pick the neural voice for a language hint (all female)."""
        lang = (language or "").strip().lower()
        if lang:
            prefix = lang.split("-")[0].split("_")[0]
            mapped = _EDGE_LANG_VOICES.get(prefix)
            if mapped:
                return mapped
        return self.edge_voice

    def _edge_rate(self) -> str:
        """TTS_SPEED 0.85 → '-15%'; 1.0 → '+0%' (edge-tts rate syntax)."""
        return f"{int(round((self.speed - 1.0) * 100)):+d}%"

    def _speak_edge(self, text: str,
                    language: Optional[str] = None) -> Dict[str, Any]:
        """Free Microsoft neural voice (edge-tts) → MP3 → ffplay."""
        try:
            import asyncio

            import edge_tts
        except ImportError:
            return {"success": False, "error": "edge-tts not installed."}
        voice = self._edge_voice(language)
        rate = self._edge_rate()
        fd, path = tempfile.mkstemp(suffix=".mp3")
        os.close(fd)
        try:
            communicate = edge_tts.Communicate(text[:4000], voice, rate=rate)
            asyncio.run(communicate.save(path))
            if not os.path.exists(path) or os.path.getsize(path) == 0:
                raise RuntimeError("edge-tts returned no audio.")
            if not self.audio.play_file(path):
                os.unlink(path)
                return {"success": False, "error": "No audio player available."}
            self._schedule_cleanup(path)
            return {"success": True, "method": "edge-tts", "voice": voice}
        except Exception as exc:
            logger.warning("edge-tts failed (%s): %s", voice, exc)
            try:
                os.unlink(path)
            except OSError:
                pass
            return {"success": False, "error": str(exc)}

    def _schedule_cleanup(self, path: str) -> None:
        """Delete the temp MP3 once playback finishes."""

        def _cleanup() -> None:
            for _ in range(600):  # up to ~5 min
                if not self.audio.is_playing:
                    break
                time.sleep(0.5)
            try:
                os.unlink(path)
            except OSError:
                pass

        threading.Thread(target=_cleanup, daemon=True).start()

    def _speak_pyttsx3(self, text: str) -> Dict[str, Any]:
        try:
            import pyttsx3
        except ImportError:
            return {"success": False, "error": "pyttsx3 not installed."}
        try:
            if self._pyttsx3 is None:
                self._pyttsx3 = pyttsx3.init()
                self._pyttsx3.setProperty("rate", int(200 * self.speed))
            engine = self._pyttsx3
            engine.say(text)
            engine.runAndWait()
            return {"success": True, "method": "pyttsx3"}
        except Exception as exc:
            logger.warning("pyttsx3 failed: %s", exc)
            return {"success": False, "error": str(exc)}

    def stop(self) -> bool:
        """Interrupt current speech."""
        return self.audio.stop()
