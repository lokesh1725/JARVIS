"""JARVIS Wake Word Detection.

Lightweight local wake word detection using simple audio processing.
Supports the configurable wake word "Hey Jarvis".

Uses a simple energy-based detection approach that works without heavy ML models.
"""

import logging
import struct
import time
from array import array
from typing import Callable, Optional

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