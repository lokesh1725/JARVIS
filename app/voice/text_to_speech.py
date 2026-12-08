"""JARVIS Text-to-Speech Module.

Converts text to natural English or Tamil speech using OpenAI TTS or pyttsx3
fallback for offline operation. Optimized for low-RAM systems.
"""

import logging
import asyncio
import os
import openai
from typing import Optional, Dict, Any
import tempfile

logger = logging.getLogger(__name__)


class TextToSpeech:
    """Text-to-speech using OpenAI TTS API with pyttsx3 fallback."""
    
    def __init__(self, voice_language: str = "en-IN"):
        """Initialize text-to-speech.
        
        Args:
            voice_language: Language code for speech output
        """
        self.voice_language = voice_language
        
        # Try OpenAI TTS client (may fail without API key)
        self._openai_tts_available = False
        try:
            self.openai_client = openai.OpenAI()
            self._openai_tts_available = True
        except Exception:
            self.openai_client = None
        
        # Try pyttsx3 as offline fallback
        self._pyttsx3_available = False
        try:
            import pyttsx3
            self._engine = pyttsx3.init()
            self._pyttsx3_available = True
            logger.info("pyttsx3 initialized as offline TTS fallback")
        except ImportError:
            logger.warning("pyttsx3 not available, using OpenAI TTS only")
    
    def speak(self, text: str, language: Optional[str] = None) -> bool:
        """Speak the given text using available TTS engine.
        
        Args:
            text: The text to speak
            language: Language code (overrides self.voice_language)
            
        Returns:
            True if speech was initiated successfully
        """
        if not text or not text.strip():
            logger.warning("Empty text provided to speak()")
            return False
        
        language = language or self.voice_language
        
        # Try OpenAI TTS first (higher quality)
        if self._try_openai_tts(text, language):
            return True
        
        # Fallback to pyttsx3
        if self._pyttsx3_available:
            try:
                engine = self._engine
                engine.say(text)
                engine.runAndWait()
                return True
            except Exception as e:
                logger.error(f"pyttsx3 error: {e}")
        
        logger.info(f"TTS (text would be): {text[:100]}...")
        return False
    
    def _try_openai_tts(self, text: str, language: str) -> bool:
        """Try OpenAI TTS API."""
        try:
            # Map language codes to OpenAI voice API codes
            voice_map = {
                "en-IN": "nova",  # Good English voice
                "ta-IN": "nova",  # OpenAI supports Tamil-ish through multilingual
            }
            
            voice = voice_map.get(language, "nova")
            
            # OpenAI TTS - create speech and play it
            response = self.openai_client.audio.speech.create(
                model="tts-1",
                voice=voice,
                input=text,
            )
            
            # Save to temp file and play
            with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as tmp_file:
                tmp_path = tmp_file.name
                response.stream_to_file(tmp_path)
            
            # Play the audio - this is platform-dependent
            # On Linux, we can use ffplay or afplay
            import subprocess
            try:
                # Try to play with default player
                subprocess.Popen(["ffplay", "-nodisp", "-autoexit", tmp_path])
                return True
            except FileNotFoundError:
                # ffplay not available, just save the file
                logger.info(f"TTS audio saved to {tmp_path}")
                return True
            
        except Exception as e:
            logger.error(f"OpenAI TTS error: {e}")
            return False
    
    def speak_async(self, text: str, language: Optional[str] = None) -> asyncio.Task:
        """Speak text asynchronously.
        
        Args:
            text: The text to speak
            language: Language code
            
        Returns:
            asyncio.Task that can be awaited
        """
        return asyncio.create_task(self._speak_async_impl(text, language))
    
    async def _speak_async_impl(self, text: str, language: str) -> bool:
        """Internal async speech implementation."""
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, self.speak, text, language)