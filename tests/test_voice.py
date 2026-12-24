"""Tests for voice modules and voice API endpoints."""

import io
import wave
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from app.api.main import create_app
from app.voice.audio_manager import AudioManager, _rms, raw_to_wav
from app.voice.speech_to_text import SpeechToText, normalize_language
from app.voice.text_to_speech import TextToSpeech


# ------------------------------------------------------------ STT utilities

def test_normalize_language_auto() -> None:
    assert normalize_language("auto") is None
    assert normalize_language(None) is None
    assert normalize_language("") is None


def test_normalize_language_maps_codes() -> None:
    assert normalize_language("en-IN") == "en"
    assert normalize_language("ta") == "ta"
    assert normalize_language("ta-IN") == "ta"
    assert normalize_language("fr") is None  # unsupported → auto


def test_stt_without_key_is_honest() -> None:
    stt = SpeechToText(api_key=None)
    assert stt.is_configured is False
    result = stt.transcribe(b"\x00\x01")
    assert result["success"] is False
    assert "API key" in result["error"]


def test_stt_transcribe_bytes_with_mocked_client() -> None:
    stt = SpeechToText(api_key="sk-test")
    fake = MagicMock()
    fake.audio.transcriptions.create.return_value = SimpleNamespace(
        text="hello world", language="en"
    )
    stt._client = fake

    result = stt.transcribe(b"RIFFfake", filename="a.wav")
    assert result["success"] is True
    assert result["text"] == "hello world"
    # auto language → no language kwarg forced
    kwargs = fake.audio.transcriptions.create.call_args.kwargs
    assert "language" not in kwargs or kwargs["language"] is None


def test_stt_explicit_tamil_language_passed() -> None:
    stt = SpeechToText(api_key="sk-test", language="ta-IN")
    fake = MagicMock()
    fake.audio.transcriptions.create.return_value = SimpleNamespace(text="vanakkam")
    stt._client = fake
    stt.transcribe(b"x")
    assert fake.audio.transcriptions.create.call_args.kwargs["language"] == "ta"


def test_stt_empty_audio_rejected() -> None:
    stt = SpeechToText(api_key="sk-test")
    result = stt.transcribe(b"")
    assert result["success"] is False


# ------------------------------------------------------------ audio manager

def test_raw_to_wav_valid_header() -> None:
    raw = b"\x00\x00" * 1600  # 0.1s silence
    wav = raw_to_wav(raw, 16000, 1)
    with wave.open(io.BytesIO(wav)) as wf:
        assert wf.getframerate() == 16000
        assert wf.getnchannels() == 1
        assert wf.getnframes() == 1600


def test_rms_silence_zero_and_loud_positive() -> None:
    assert _rms(b"\x00\x00" * 100) == 0
    loud = (b"\xff\x7f" * 100)  # max amplitude
    assert _rms(loud) > 30000


def test_audio_status_shape() -> None:
    status = AudioManager().status()
    for key in ("recording", "playing", "capture_available", "playback_available"):
        assert key in status


def test_play_file_uses_ffplay_and_stop_kills(monkeypatch) -> None:
    am = AudioManager()
    procs = []

    class FakeProc:
        def __init__(self):
            self.killed = False

        def poll(self):
            return None if not self.killed else 0

        def kill(self):
            self.killed = True

        def wait(self, timeout=None):
            return 0

    def fake_popen(cmd, **kwargs):
        p = FakeProc()
        procs.append((cmd, p))
        return p

    monkeypatch.setattr("subprocess.Popen", fake_popen)
    # pretend every player is installed, so the result is the same on any PC
    monkeypatch.setattr("app.voice.audio_manager.shutil.which",
                        lambda name: f"/usr/bin/{name}")
    assert am.play_file("/tmp/x.wav") is True
    assert procs[0][0][0] == "ffplay"
    assert am.is_playing is True
    assert am.stop() is True
    assert am.is_playing is False


def _fake_players(monkeypatch, installed):
    """Only the given player names exist; Popen records the command."""
    procs = []

    class FakeProc:
        def poll(self):
            return None

    def fake_popen(cmd, **kwargs):
        procs.append(cmd)
        return FakeProc()

    monkeypatch.setattr("subprocess.Popen", fake_popen)
    monkeypatch.setattr(
        "app.voice.audio_manager.shutil.which",
        lambda name: f"/usr/bin/{name}" if name in installed else None)
    return procs


def test_play_mp3_without_ffplay_uses_gst_play(monkeypatch) -> None:
    """Linux Mint: no ffplay, but gst-play-1.0 plays the edge-tts MP3."""
    procs = _fake_players(monkeypatch, {"gst-play-1.0", "paplay", "aplay"})
    assert AudioManager().play_file("/tmp/reply.mp3") is True
    assert procs[0][0] == "gst-play-1.0"
    assert procs[0][-1] == "/tmp/reply.mp3"


def test_play_mp3_with_only_wav_players_fails_honestly(monkeypatch) -> None:
    """aplay/paplay can't play MP3 — say so instead of 'playing' silence."""
    procs = _fake_players(monkeypatch, {"paplay", "aplay"})
    am = AudioManager()
    assert am.play_file("/tmp/reply.mp3") is False
    assert procs == []
    assert am.play_file("/tmp/reply.wav") is True
    assert procs[0][0] == "paplay"


def test_stop_without_playback_is_safe() -> None:
    assert AudioManager().stop() is False


# ------------------------------------------------------------------ TTS

def test_tts_without_engines_is_honest(monkeypatch) -> None:
    tts = TextToSpeech(api_key=None, edge_enabled=False)
    monkeypatch.setattr(
        tts,
        "_speak_pyttsx3",
        lambda text: {"success": False, "error": "pyttsx3 not installed."},
    )
    result = tts.speak("hello")
    assert result["success"] is False
    assert "No TTS engine" in result["error"] or "pyttsx3" in result["error"]


def test_tts_empty_text() -> None:
    tts = TextToSpeech(api_key=None)
    assert tts.speak("   ")["success"] is False


def test_tts_openai_path_with_mocked_client(monkeypatch) -> None:
    audio = AudioManager()
    monkeypatch.setattr(audio, "play_wav", lambda data: True)

    tts = TextToSpeech(api_key="sk-test", audio=audio)
    fake = MagicMock()
    fake.audio.speech.create.return_value = SimpleNamespace(content=b"RIFFwav")
    tts._client = fake

    result = tts.speak("hello there")
    assert result["success"] is True
    assert result["method"] == "openai"
    kwargs = fake.audio.speech.create.call_args.kwargs
    assert kwargs["response_format"] == "wav"


# --------------------------------------------------- edge-tts (female voice)

def test_edge_voice_language_mapping() -> None:
    tts = TextToSpeech(api_key=None, edge_voice="en-IN-NeerjaNeural")
    assert tts._edge_voice("ta-IN") == "ta-IN-PallaviNeural"
    assert tts._edge_voice("ta") == "ta-IN-PallaviNeural"
    assert tts._edge_voice("hi-IN") == "hi-IN-SwaraNeural"
    assert tts._edge_voice("en-IN") == "en-IN-NeerjaNeural"
    assert tts._edge_voice(None) == "en-IN-NeerjaNeural"
    assert tts._edge_voice("fr-FR") == "en-IN-NeerjaNeural"  # → default


def test_edge_rate_from_speed() -> None:
    assert TextToSpeech(speed=0.85)._edge_rate() == "-15%"
    assert TextToSpeech(speed=1.0)._edge_rate() == "+0%"
    assert TextToSpeech(speed=1.5)._edge_rate() == "+50%"


def test_tts_prefers_edge_when_no_openai(monkeypatch) -> None:
    tts = TextToSpeech(api_key=None)
    monkeypatch.setattr(
        tts,
        "_speak_edge",
        lambda text, language=None: {"success": True, "method": "edge-tts"},
    )
    monkeypatch.setattr(
        tts,
        "_speak_pyttsx3",
        lambda text: {"success": False, "error": "should not be reached"},
    )
    result = tts.speak("hello")
    assert result["success"] is True
    assert result["method"] == "edge-tts"


def test_tts_edge_disabled_falls_back_to_pyttsx3(monkeypatch) -> None:
    tts = TextToSpeech(api_key=None, edge_enabled=False)
    monkeypatch.setattr(
        tts,
        "_speak_pyttsx3",
        lambda text: {"success": True, "method": "pyttsx3"},
    )
    result = tts.speak("hello")
    assert result["method"] == "pyttsx3"


def test_tts_from_settings_passes_voice() -> None:
    from app.core.config import settings

    tts = TextToSpeech.from_settings(settings)
    assert tts.edge_voice == getattr(settings, "tts_voice", "en-IN-NeerjaNeural")
    assert tts.edge_enabled == getattr(settings, "tts_edge_enabled", True)


# ------------------------------------------------------------- voice API

@pytest.fixture
def client():
    app = create_app(assistant=object.__new__(  # minimal fake assistant
        type("A", (), {"process": lambda self, t: None})
    ))
    # give it a real async process method
    class FakeAssistant:
        async def process(self, text):
            from app.core.assistant import AssistantResponse

            return AssistantResponse(text=f"echo: {text}")

    app = create_app(assistant=FakeAssistant())
    with TestClient(app) as c:
        yield c


def test_voice_status_endpoint(client: TestClient) -> None:
    r = client.get("/voice/status")
    assert r.status_code == 200
    body = r.json()
    assert "recording" in body
    assert "playing" in body
    assert body["wake_word"]["enabled"] is False


def test_transcribe_empty_upload(client: TestClient) -> None:
    r = client.post(
        "/voice/transcribe",
        files={"file": ("a.wav", b"", "audio/wav")},
    )
    assert r.status_code == 200
    assert r.json()["success"] is False


def test_transcribe_without_api_key_honest(monkeypatch) -> None:
    # Force the no-key state regardless of local .env contents
    from app.core.config import settings

    monkeypatch.setattr(settings, "openai_api_key", "")

    class FakeAssistant:
        async def process(self, text):
            from app.core.assistant import AssistantResponse

            return AssistantResponse(text="ok")

    app = create_app(assistant=FakeAssistant())
    with TestClient(app) as c:
        r = c.post(
            "/voice/transcribe",
            files={"file": ("a.wav", b"RIFFdata", "audio/wav")},
        )
        body = r.json()
        assert body["success"] is False
        assert "API key" in body["error"]


def test_speak_endpoint_without_engines(client: TestClient, monkeypatch) -> None:
    from app.voice.text_to_speech import TextToSpeech

    monkeypatch.setattr(
        TextToSpeech,
        "speak",
        lambda self, text, language=None: {
            "success": False,
            "error": "No TTS engine available (OpenAI key missing and pyttsx3 unavailable).",
        },
    )
    r = client.post("/voice/speak", json={"text": "hello"})
    body = r.json()
    assert body["success"] is False  # no key + no pyttsx3 → honest failure


def test_speak_rejects_empty_text(client: TestClient) -> None:
    r = client.post("/voice/speak", json={"text": ""})
    assert r.status_code == 422


def test_voice_stop_endpoint(client: TestClient) -> None:
    r = client.post("/voice/stop")
    assert r.status_code == 200
    assert r.json()["interrupted"] is False


def test_tts_audio_path_traversal_blocked(client: TestClient) -> None:
    r = client.get("/voice/audio/..%2F..%2F.env")
    assert r.status_code in (400, 404)


# ------------------------------------------- non-OpenAI providers (Gemini etc.)

def test_stt_non_openai_uses_chat_audio_path() -> None:
    stt = SpeechToText(
        api_key="AIza-test",
        base_url="https://generativelanguage.googleapis.com/v1beta/openai",
        chat_model="gemini-3.8-flash",
    )
    assert stt._is_openai is False

    from types import SimpleNamespace as SN
    captured = {}

    class FakeCompletions:
        def create(self, **kwargs):  # sync: openai.OpenAI client is sync
            captured.update(kwargs)
            return SN(choices=[SN(message=SN(content="hello world", tool_calls=None))])

    stt._client = SN(chat=SN(completions=FakeCompletions()))
    result = stt.transcribe(b"RIFF....fake-wav....", "rec.wav")
    assert result["success"] is True
    assert result["text"] == "hello world"
    assert captured["model"] == "gemini-3.8-flash"
    content = captured["messages"][0]["content"]
    assert content[0]["type"] == "text"
    assert content[1]["type"] == "input_audio"
    assert content[1]["input_audio"]["format"] == "wav"


def test_stt_openai_path_still_used_by_default() -> None:
    stt = SpeechToText(api_key="sk-test")  # default base_url
    assert stt._is_openai is True


def test_tts_skips_openai_client_for_compatible_provider() -> None:
    from app.voice.text_to_speech import TextToSpeech

    tts = TextToSpeech(
        api_key="AIza-test",
        base_url="https://generativelanguage.googleapis.com/v1beta/openai",
    )
    assert tts._client is None  # → pyttsx3 fallback

    tts_openai = TextToSpeech(api_key="sk-test", base_url="https://api.openai.com/v1")
    assert tts_openai._client is not None
