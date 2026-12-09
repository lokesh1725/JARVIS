"""JARVIS Speech-to-Text.

Converts English, Tamil and code-mixed (Tanglish) speech to text using
the OpenAI Whisper API.

Language handling:
- "auto" (default) → no language hint; Whisper auto-detects English,
  Tamil and code-mixed speech (best for Tanglish).
- explicit codes (en, ta, en-IN, ta-IN) → mapped to ISO-639-1.
"""

import logging
from typing import Any, Dict, Optional, Union

import openai

logger = logging.getLogger(__name__)


def normalize_language(language: Optional[str]) -> Optional[str]:
    """Map UI language codes to Whisper ISO-639-1 codes.

    Args:
        language: e.g. "en-IN", "ta", "auto", None.

    Returns:
        "en" | "ta" | None (None = auto-detect).
    """
    if not language or language.lower() in {"auto", "none", ""}:
        return None
    base = language.split("-")[0].lower()
    if base in {"en", "ta"}:
        return base
    return None


class SpeechToText:
    """Speech recognition via OpenAI Whisper — or an OpenAI-compatible
    provider's chat endpoint (Gemini accepts audio as input_audio blocks)."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: str = "whisper-1",
        language: Optional[str] = "auto",
        base_url: Optional[str] = None,
        chat_model: Optional[str] = None,
    ) -> None:
        self.model = model
        self.language = language
        self.base_url = (base_url or "https://api.openai.com/v1").rstrip("/")
        # Model to use on the chat-completions audio path (non-OpenAI providers)
        self.chat_model = chat_model or model
        self._client: Optional[openai.OpenAI] = None
        if api_key:
            self._client = openai.OpenAI(api_key=api_key, base_url=self.base_url)

    @property
    def _is_openai(self) -> bool:
        return "api.openai.com" in self.base_url

    @classmethod
    def from_settings(cls, settings: Any) -> "SpeechToText":
        return cls(
            api_key=getattr(settings, "openai_api_key", "") or None,
            model=getattr(settings, "openai_stt_model", "whisper-1"),
            language=getattr(settings, "voice_language", "auto"),
            base_url=getattr(settings, "openai_base_url", None),
            chat_model=getattr(settings, "openai_model", None),
        )

    @property
    def is_configured(self) -> bool:
        return self._client is not None

    def transcribe(
        self,
        audio: Union[bytes, str],
        filename: str = "audio.wav",
        language: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Transcribe audio bytes or a file path.

        Args:
            audio: Raw audio bytes or path to an audio file.
            filename: Suffix hint for bytes uploads (webm/wav/mp3 all OK).
            language: Overrides the instance language for this call.

        Returns:
            {"success", "text", "language", ...} — never raises.
        """
        if self._client is None:
            return {
                "success": False,
                "error": "OpenAI API key not configured — cannot transcribe speech.",
            }

        lang = normalize_language(language or self.language)

        # Build a file-like object for the API
        if isinstance(audio, str):
            try:
                with open(audio, "rb") as f:
                    file_obj = (filename, f.read())
            except OSError as exc:
                return {"success": False, "error": f"Cannot read audio file: {exc}"}
        else:
            if not audio:
                return {"success": False, "error": "Empty audio data."}
            file_obj = (filename, audio)

        if not self._is_openai:
            return self._transcribe_via_chat(file_obj[1], filename, lang)

        kwargs: Dict[str, Any] = {
            "model": self.model,
            "file": file_obj,
            "response_format": "json",
        }
        if lang:
            kwargs["language"] = lang  # None → Whisper auto-detects

        try:
            transcript = self._client.audio.transcriptions.create(**kwargs)
            text = (getattr(transcript, "text", None) or str(transcript)).strip()
            return {
                "success": True,
                "text": text,
                "language": lang or "auto",
                "detected_language": getattr(transcript, "language", None),
            }
        except openai.APIStatusError as exc:
            if exc.status_code in (404, 405, 501):
                # Endpoint not offered by this provider → chat audio path
                return self._transcribe_via_chat(file_obj[1], filename, lang)
            if isinstance(exc, openai.AuthenticationError):
                return {"success": False, "error": "OpenAI API key rejected."}
            logger.error("STT API error: %s", exc)
            return {"success": False, "error": f"Transcription failed: {exc}"}
        except openai.AuthenticationError:
            return {"success": False, "error": "OpenAI API key rejected."}
        except openai.APIError as exc:
            logger.error("STT API error: %s", exc)
            return {"success": False, "error": f"Transcription failed: {exc}"}
        except Exception as exc:
            logger.exception("STT error")
            return {"success": False, "error": str(exc)}

    @staticmethod
    def _convert_to_wav(audio: bytes, fmt: str) -> Optional[bytes]:
        """Convert audio to 16 kHz mono WAV via ffmpeg.

        Gemini's chat-audio path only accepts wav/mp3; the browser
        MediaRecorder produces webm. Returns None on failure.
        """
        import subprocess
        import tempfile
        from pathlib import Path

        src_path = None
        dst_path = None
        try:
            with tempfile.NamedTemporaryFile(suffix=f".{fmt}", delete=False) as src:
                src.write(audio)
                src_path = src.name
            dst_path = src_path + ".wav"
            proc = subprocess.run(
                [
                    "ffmpeg", "-y", "-i", src_path,
                    "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le",
                    dst_path,
                ],
                capture_output=True,
                timeout=30,
            )
            if proc.returncode != 0:
                logger.warning(
                    "ffmpeg convert failed: %s",
                    proc.stderr.decode(errors="replace")[-300:],
                )
                return None
            return Path(dst_path).read_bytes()
        except Exception:
            logger.debug("Audio conversion failed", exc_info=True)
            return None
        finally:
            for p in (src_path, dst_path):
                if p:
                    try:
                        Path(p).unlink(missing_ok=True)
                    except OSError:
                        pass

    def _transcribe_via_chat(
        self, audio: bytes, filename: str, lang: Optional[str]
    ) -> Dict[str, Any]:
        """Transcribe by sending audio as an input_audio block on chat.completions.

        Used for OpenAI-compatible providers without /audio/transcriptions
        (e.g. Google Gemini).
        """
        import base64

        ext = (filename.rsplit(".", 1)[-1] if "." in filename else "wav").lower()
        fmt = ext if ext in {"wav", "mp3", "webm", "ogg", "flac", "m4a", "mp4"} else "wav"

        # Gemini accepts only wav/mp3 — convert browser webm (and others) first.
        if fmt not in {"wav", "mp3"}:
            wav = self._convert_to_wav(audio, fmt)
            if wav:
                audio, fmt = wav, "wav"
            else:
                return {
                    "success": False,
                    "error": (
                        f"Audio format '{fmt}' is not supported by the API "
                        "and conversion to wav failed (is ffmpeg installed?)."
                    ),
                }

        prompt = "Transcribe this speech to plain text. Output only the transcript."
        if lang:
            prompt += f" Language: {lang}."
        content: list = [
            {"type": "text", "text": prompt},
            {
                "type": "input_audio",
                "input_audio": {
                    "data": base64.b64encode(audio).decode("ascii"),
                    "format": fmt,
                },
            },
        ]
        try:
            response = self._client.chat.completions.create(
                model=self.chat_model,
                messages=[{"role": "user", "content": content}],
                max_tokens=600,
            )
            text = (response.choices[0].message.content or "").strip()
            if not text:
                return {"success": False, "error": "Transcription returned no text."}
            return {
                "success": True,
                "text": text,
                "language": lang or "auto",
                "detected_language": None,
            }
        except openai.AuthenticationError:
            return {"success": False, "error": "API key rejected."}
        except openai.APIError as exc:
            logger.error("STT chat-audio error: %s", exc)
            return {"success": False, "error": f"Transcription failed: {exc}"}
        except Exception as exc:
            logger.exception("STT chat-audio error")
            return {"success": False, "error": str(exc)}
