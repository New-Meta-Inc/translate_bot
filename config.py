import os
import json
import logging
from dotenv import load_dotenv

# Load environment variables from .env file
load_dotenv()

logger = logging.getLogger(__name__)

class Config:
    # Read DISCORD_TOKEN
    _raw_token = os.getenv("DISCORD_TOKEN", "")
    DISCORD_TOKEN = _raw_token.split(",")[0].strip() if _raw_token else None
    
    # OpenAI Settings
    OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
    OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
    
    # Language-Role configuration loaded from roles.json
    # Format: { "en": {"role_ids": [...], "targets": ["ja", "ko"]}, ... }
    LANGUAGE_ROLES = {}

    @staticmethod
    def _load_language_roles():
        """Load the language-role configuration from roles.json."""
        json_path = os.path.join(os.path.dirname(__file__), 'roles.json')
        if not os.path.exists(json_path):
            logger.warning("roles.json not found, no language roles configured.")
            return {}

        try:
            with open(json_path, 'r', encoding='utf-8') as f:
                data = json.load(f)

            roles = {}
            for lang, config in data.items():
                if isinstance(config, dict):
                    # New format: {"role_ids": [...], "targets": [...]}
                    roles[lang] = {
                        "role_ids": [int(rid) for rid in config.get("role_ids", [])],
                        "targets": config.get("targets", []),
                    }
                elif isinstance(config, list):
                    # Legacy format: {"ja": [role_id, ...]}  — auto-migrate
                    roles[lang] = {
                        "role_ids": [int(rid) for rid in config],
                        "targets": [],
                    }
            return roles
        except Exception as e:
            logger.error(f"Error parsing roles.json: {e}")
            return {}

    @classmethod
    def reload_roles(cls):
        """Reload roles from roles.json (can be called at runtime)."""
        cls.LANGUAGE_ROLES = cls._load_language_roles()
        logger.info(f"Loaded language roles: {list(cls.LANGUAGE_ROLES.keys())}")

    @classmethod
    def get_user_language(cls, user_role_ids: list) -> str | None:
        """Determine a user's source language from their Discord role IDs.
        Returns the language code (e.g. 'ja', 'ko', 'en') or None."""
        for lang, cfg in cls.LANGUAGE_ROLES.items():
            if any(rid in cfg["role_ids"] for rid in user_role_ids):
                return lang
        return None

    @classmethod
    def get_target_languages(cls, source_lang: str) -> list:
        """Get the list of target language codes for a given source language."""
        cfg = cls.LANGUAGE_ROLES.get(source_lang)
        if cfg:
            return cfg.get("targets", [])
        return []

    # Backward-compatible accessors (used in audio_processing.py write filter)
    @classmethod
    def get_all_role_ids(cls) -> set:
        """Return a flat set of all configured role IDs across all languages."""
        ids = set()
        for cfg in cls.LANGUAGE_ROLES.values():
            ids.update(cfg["role_ids"])
        return ids

    # Model settings
    WHISPER_MODEL_SIZE = "deepdml/faster-whisper-large-v3-turbo-ct2"
    # Windows + NVIDIA GPU settings
    WHISPER_DEVICE = "cuda" 
    WHISPER_COMPUTE_TYPE = "int8_float16" # Optimized for RTX cards
    
    # Performance & Latency
    WHISPER_BEAM_SIZE = 1
    SILENCE_THRESHOLD = 0.5
    MIN_DURATION = 1.0
    
    # LoL Terminology for prompting
    LOL_TERMS = "League of Legends, LoL, Gank, Baron, Dragon, Rift Herald, Turret, Inhibitor, Nexus, Ult, Flash, Teleport, Smite, Ignite, Exhaust, Top, Jungle, Mid, ADC, Support, Bot, Scrim, Dive, Peel, Engage, Disengage, Vision, Ward"
    
    # Context-aware translation: number of recent utterances to include
    CONTEXT_MAX_SIZE = 10
    
    # Logging
    from datetime import datetime
    TRANSCRIPT_LOG_FILE = f"transcript_{datetime.now().strftime('%Y-%m-%d')}.txt"

    @classmethod
    def validate(cls):
        if not cls.DISCORD_TOKEN:
            raise ValueError("DISCORD_TOKEN is not set in .env")
        if not cls.OPENAI_API_KEY:
            raise ValueError("OPENAI_API_KEY is not set in .env")

# Load roles on import
Config.LANGUAGE_ROLES = Config._load_language_roles()
