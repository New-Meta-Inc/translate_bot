import time
import asyncio
import io
import wave
import collections
import numpy as np
import logging
from faster_whisper import WhisperModel
from config import Config

# discord-ext-voice-recv imports
from discord.ext import voice_recv

logger = logging.getLogger(__name__)

class AudioBuffer:
    def __init__(self, user, callback):
        self.user = user
        self.callback = callback
        self.buffer = io.BytesIO()
        self.last_packet_time = time.time()
        self.active = False
        self.start_time = 0
        self.language = None  # Source language code (e.g. 'ja', 'ko', 'en')

    def write(self, data):
        self.buffer.write(data)
        self.last_packet_time = time.time()
        if not self.active:
            self.active = True
            self.start_time = time.time()

    def get_data(self):
        return self.buffer.getvalue()

    def clear(self):
        self.buffer = io.BytesIO()
        self.active = False

import threading

_model_lock = threading.Lock()

class TranscribingSink(voice_recv.AudioSink):
    _model = None

    @classmethod
    def get_model(cls):
        if cls._model is None:
            with _model_lock:
                if cls._model is None:
                    logger.info("Loading Whisper model...")
                    cls._model = WhisperModel(Config.WHISPER_MODEL_SIZE, device=Config.WHISPER_DEVICE, compute_type=Config.WHISPER_COMPUTE_TYPE)
                    logger.info("Whisper model loaded.")
        return cls._model

    def __init__(self, callback_func, term_manager=None):
        super().__init__()
        self.callback_func = callback_func
        self.term_manager = term_manager
        self.user_buffers = {}
        
        self.running = True
        self.processing_task = None
        
        # Settings
        self.silence_threshold = Config.SILENCE_THRESHOLD
        self.min_duration = Config.MIN_DURATION

    def __del__(self):
        self.running = False

    def wants_opus(self) -> bool:
        return False  # We want PCM

    def write(self, user, data):
        try:
            # Determine language from roles using Config helper
            if hasattr(user, 'roles'):
                role_ids = [r.id for r in user.roles]
                user_lang = Config.get_user_language(role_ids)
                
                # Skip users without any configured language role
                if user_lang is None:
                    return
            else:
                return  # No roles info, skip

            if user not in self.user_buffers:
                logger.debug(f"Created new AudioBuffer for user: {user.display_name}")
                buf = AudioBuffer(user, self.callback_func)
                buf.language = user_lang
                self.user_buffers[user] = buf
                logger.debug(f"Detected language for {user.display_name}: {user_lang}")
            
            self.user_buffers[user].write(data.pcm)
        except Exception as e:
            logger.error(f"Error writing audio data: {e}", exc_info=True)

    def cleanup(self):
        self.running = False
        if self.processing_task:
            self.processing_task.cancel()

    async def process_loop(self):
        logger.info("Started audio processing loop")
        loop = asyncio.get_running_loop()
        while self.running:
            now = time.time()
            # Iterate over copy of keys to avoid modification issues
            for user_id, buffer in list(self.user_buffers.items()):
                if buffer.active:
                    # Check for silence
                    if now - buffer.last_packet_time > self.silence_threshold:
                        # Process audio
                        audio_data = buffer.get_data()
                        duration = now - buffer.start_time 
                        
                        # Only process if long enough
                        if len(audio_data) > 48000 * 2 * self.min_duration:
                            logger.debug(f"Processing audio chunk for {buffer.user.display_name} (duration: {duration:.2f}s)")
                            # Fire and forget (concurrent processing)
                            loop.create_task(self.run_transcription(buffer.user, audio_data, getattr(buffer, 'language', None), loop))
                        else:
                            # Too short
                            pass
                        
                        buffer.clear()
            
            await asyncio.sleep(0.1)

    async def run_transcription(self, user, audio_data, language, loop):
        """Wrapper to run blocking transcription in a separate thread."""
        await asyncio.to_thread(self.transcribe_and_callback, user, audio_data, language, loop)

    def transcribe_and_callback(self, user, pcm_data, language, loop):
        try:
            # Convert PCM (48kHz stereo 16-bit) to Float32 Mono 16kHz for Whisper
            # 1. From bytes to numpy int16
            audio_np = np.frombuffer(pcm_data, dtype=np.int16)
            
            # 2. Reshape to stereo (L, R)
            audio_np = audio_np.reshape(-1, 2)
            
            # 3. Convert to mono (average)
            audio_mono = audio_np.mean(axis=1)
            
            # 4. Resample 48kHz -> 16kHz
            # Simple decimation by 3
            audio_16k = audio_mono[::3]
            
            # 5. Normalize to float32 [-1, 1]
            audio_float = audio_16k.astype(np.float32) / 32768.0

            # Select model and construct prompt based on language
            selected_model = self.get_model()
            
            # Build language-specific Whisper prompt
            if language == 'ko':
                prompt = f"This is a conversation in Korean on a League of Legends Discord scrim server. It contains game terminology, abbreviations, and strategy discussions. Terminology: {Config.LOL_TERMS}. Do not censor, include swear words."
            else:
                # Default to JA prompt
                prompt = f"This is a conversation in Japanese on a League of Legends Discord scrim server. It contains game terminology, abbreviations, and strategy discussions. Terminology: {Config.LOL_TERMS}. Do not censor, include swear words."

            if self.term_manager:
                custom_terms = self.term_manager.get_prompt_string()
                if custom_terms:
                    prompt += f", {custom_terms}"

            # Transcribe
            # Note: faster-whisper is thread-safe
            segments, info = selected_model.transcribe(
                audio_float, 
                beam_size=Config.WHISPER_BEAM_SIZE, 
                initial_prompt=prompt,
                language=language, # Use forced language if detected from role
                vad_filter=True, # Enable VAD to skip silence processing
                vad_parameters=dict(min_silence_duration_ms=500)
            )

            text = " ".join([segment.text for segment in segments]).strip()
            
            if text:
                # Filter out hallucination phrases
                hallucinations = ["Thank you for watching", "MBC", "Subtitles by", "視聴ありがとうございました"]
                if any(h.lower() in text.lower() for h in hallucinations):
                    logger.info(f"Ignored [Hallucination phrase]: {text}")
                    return

                logger.info(f"Detected [{info.language}]: {text}")
                # Callback with result
                asyncio.run_coroutine_threadsafe(
                    self.callback_func(user, text, language), 
                    loop
                )

        except Exception as e:
            logger.error(f"Error processing audio for {user}: {e}", exc_info=True)
