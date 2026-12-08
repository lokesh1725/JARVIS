"""JARVIS Speech-to-Text Module.

Converts English and Tamil speech into text using OpenAI Whisper API.
Supports code-mixed Tamil-English (Tanglish) input.
"""

import logging
import asyncio
from typing import Optional, Dict, Any
import openai

logger = logging.getLogger(__name__)


class SpeechToText:
    """Speech recognition using OpenAI Whisper API."""
    
    def __init__(self, language: str = "en-IN"):
        """Initialize STT with language configuration.
        
        Args:
            language: Language code for Whisper API (en-IN, ta-IN, etc.)
        """
        self.language = language
        self.client = openai.OpenAI()
        
    def transcribe_audio(self, audio_file_path: str) -> Dict[str, Any]:
        """Transcribe audio file using OpenAI Whisper.
        
        Args:
            audio_file_path: Path to the audio file (WAV format recommended)
            
        Returns:
            Dictionary with transcription results and metadata
        """
        try:
            with open(audio_file_path, "rb") as audio_file:
                transcript = self.client.audio.transcriptions.create(
                    model="whisper-1",
                    file=audio_file,
                    language=self.language,
                    response_format="json",
                )
            
            result = {
                "text": transcript.text if hasattr(transcript, 'text') else str(transcript),
                "language": self.language,
                "success": True,
            }
            
            # Post-process for Tamil/Tanglish detection
            result["processed"] = self._post_process_tamil(result["text"])
            
            return result
            
        except openai.APIError as e:
            logger.error(f"OpenAI STT API error: {e}")
            return {"text": "", "language": self.language, "success": False, "error": str(e)}
        except Exception as e:
            logger.error(f"STT transcription error: {e}")
            return {"text": "", "language": self.language, "success": False, "error": str(e)}
    
    def _post_process_tamil(self, text: str) -> Dict[str, Any]:
        """Post-process transcription for Tamil/Tanglish handling.
        
        Handles code-mixed Tamil-English text that commonly occurs
        when users speak Tamil with English words.
        """
        if not text:
            return {"original": "", "cleaned": "", "tamil_entities": {}}
        
        text_lower = text.lower()
        tamil_to_english = {
            "அ calculus": "calculus",
            "english": "English",
            "tamil": "Tamil",
        }
        
        cleaned = text
        tamil_entities = {}
        
        for tamil_word, english_equiv in tamil_to_english.items():
            if tamil_word in text_lower:
                cleaned = cleaned.replace(tamil_word, english_equiv)
                tamil_entities[tamil_word] = english_equiv
        
        return {
            "original": text,
            "cleaned": cleaned.strip(),
            "tamil_entities": tamil_entities,
        }
    
    async def transcribe_streaming(self, audio_generator) -> str:
        """Streaming transcription (placeholder for future implementation).
        
        Args:
            audio_generator: Async generator yielding audio chunks
            
        Returns:
            Transcribed text
        """
        # Whisper supports file-based transcription; streaming would require
        # a different approach or buffer accumulation
        chunks = []
        async for chunk in audio_generator:
            chunks.append(chunk)
        
        if chunks:
            # Write accumulated audio to temporary file
            import tempfile
            import os
            tmp_fd, tmp_path = tempfile.mkstemp(suffix=".wav")
            try:
                with os.fdopen(tmp_fd, 'wb') as f:
                    for chunk in chunks:
                        f.write(chunk)
                
                result = self.transcribe_audio(tmp_path)
                return result.get("text", "")
            finally:
                try:
                    os.unlink(tmp_path)
                except:
                    pass
        
        return ""


class TamilEnglishParser:
    """Parse code-mixed Tamil-English (Tanglish) text.
    
    Handles common code-switching patterns where users mix Tamil and English
    in the same sentence, which is typical for Tamil speakers.
    """
    
    # Tamil words that commonly appear in Tanglish
    TAMIL_TO_ENGLISH = {
        "kovil": "temple",
        "poda": "go away (colloquial)",
        "enna": "what",
        "inga": "here",
        "apdi": "how",
        "machan": "friend",
        "akka": "elder sister",
        "tayi": "elder brother",
        "saar": "sir (colloquial Tamil-English)",
        "anna": "brother",
        "amma": "mother",
        "appa": "father",
    }
    
    @classmethod
    def parse_tanglish(cls, text: str) -> Dict[str, str]:
        """Convert Tanglish to structured interpretation.
        
        Args:
            text: Input text in Tanglish or mixed script
            
        Returns:
            Dictionary with original text and parsed entities
        """
        if not text:
            return {"original": "", "parsed": {}}
        
        parsed = {"original": text}
        cleaned = text
        
        # Replace common Tanglish words
        for tamil, english in cls.TAMIL_TO_ENGLISH.items():
            # Case-insensitive replacement
            import re
            pattern = re.compile(re.escape(tamil), re.IGNORECASE)
            cleaned = pattern.sub(english, cleaned)
        
        parsed["parsed"] = {"cleaned_tanglish": cleaned.strip()}
        
        return parsed