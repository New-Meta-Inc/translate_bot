import openai
import logging
from config import Config

logger = logging.getLogger(__name__)

# Human-readable language names for translation prompts
LANG_NAMES = {
    "ja": "Japanese",
    "ko": "Korean",
    "pt": "Portuguese",
}

class Translator:
    def __init__(self):
        self.client = openai.AsyncOpenAI(api_key=Config.OPENAI_API_KEY)
        self.model = Config.OPENAI_MODEL

    async def translate(self, text: str, source_lang: str = None, target_lang: str = None, replacements: dict = None, context: list = None) -> str:
        """
        Translate text using OpenAI API.
        source_lang: source language code (e.g. 'ja', 'ko', 'en')
        target_lang: target language code (e.g. 'ja', 'ko', 'en')
        replacements: dict of {source_word: target_word} to force translation.
        context: list of recent conversation entries for context-aware translation.
                 Each entry is a dict with keys: user, language, text.
        """
        if not text or not text.strip():
            return ""

        # Apply manual replacements if provided (simple substitution)
        if replacements:
            for source_word, target_word in replacements.items():
                if source_word in text and target_word:
                    text = text.replace(source_word, target_word)

        # Determine target language name
        target_lang_name = LANG_NAMES.get(target_lang, "English")
        
        # Construct system prompt
        system_prompt = (
            f"You are a professional translator for League of Legends players. "
            f"Translate the received text to {target_lang_name}. "
            "Output ONLY the translated text, no explanations."
        )

        # Append conversation context if available
        if context:
            context_lines = []
            for entry in context:
                lang_label = LANG_NAMES.get(entry.get("language", ""), entry.get("language", ""))
                context_lines.append(f"[{entry['user']} ({lang_label})]: {entry['text']}")
            context_block = "\n".join(context_lines)
            system_prompt += (
                f"\n\nRecent conversation for context (use this to understand "
                f"pronouns, topics, and maintain consistency):\n{context_block}"
            )

        try:
            logger.debug(f"Requesting translation ({source_lang} -> {target_lang_name}): {text}")
            response = await self.client.chat.completions.create(
                model=self.model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": text}
                ],
                temperature=0.3
            )
            
            translated_text = response.choices[0].message.content.strip()
            logger.debug(f"Translation result: {translated_text}")
            return translated_text

        except Exception as e:
            logger.error(f"Translation error: {e}", exc_info=True)
            return "[Translation Error]"

    async def close(self):
        await self.client.close()
