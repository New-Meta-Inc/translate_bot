import discord
from discord.ext import commands, voice_recv
import asyncio
import os
from config import Config
from translator import Translator
from audio_processing import TranscribingSink
from term_manager import TermManager
from context_manager import ConversationContext

import ctypes.util
import logging
from datetime import datetime

    # Remove specific logger level setting as we will configure root logger
    # logging.getLogger('discord.ext.voice_recv').setLevel(logging.WARNING)

# Configure Logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(name)s: %(message)s',
    handlers=[
        logging.FileHandler("bot_debug.log", encoding='utf-8'),
        logging.StreamHandler()
    ]
)

# Silence noisy libraries
logging.getLogger('discord').setLevel(logging.WARNING)
logging.getLogger('discord.ext.voice_recv').setLevel(logging.WARNING)
logging.getLogger('httpx').setLevel(logging.WARNING)
logging.getLogger('httpcore').setLevel(logging.WARNING)

logger = logging.getLogger(__name__)

# Cross-platform libopus loading
if not discord.opus.is_loaded():
    if os.name == 'nt': # Windows
        # Try to load opus.dll from current directory or system path
        try:
            discord.opus.load_opus('opus.dll')
        except Exception:
            try:
                # Try finding it in the current directory explicitly
                discord.opus.load_opus(os.path.abspath('opus.dll'))
            except Exception as e:
                logger.error(f"Failed to load opus.dll: {e}")
                logger.error("Please download opus.dll and place it in the same directory as main.py")
    else: # Mac / Linux
        opus_path = ctypes.util.find_library('opus')
        if not opus_path:
            # Fallback for common Homebrew path on Apple Silicon
            if os.path.exists('/opt/homebrew/lib/libopus.dylib'):
                opus_path = '/opt/homebrew/lib/libopus.dylib'
        
        if opus_path:
            try:
                discord.opus.load_opus(opus_path)
                logger.info(f"Loaded libopus from {opus_path}")
            except Exception as e:
                logger.error(f"Failed to load libopus: {e}")

# Shared resources
translator = Translator()
term_manager = TermManager()
conversation_context = ConversationContext(max_size=Config.CONTEXT_MAX_SIZE)

# Monkey Patch: DAVE E2EE decryption + Opus safety for discord-ext-voice-recv
# discord-ext-voice-recv does NOT support DAVE E2EE (as of 0.5.3a).
# It decrypts the transport layer (NaCl) but feeds DAVE-encrypted audio to Opus,
# causing "corrupted stream" errors. This patch intercepts _decode_packet to
# decrypt DAVE frames using davey.DaveSession before Opus decoding.
try:
    import davey
    _has_davey = True
except ImportError:
    _has_davey = False

from discord.ext.voice_recv.opus import PacketDecoder as _PacketDecoder

_original_decode_packet = _PacketDecoder._decode_packet

def _dave_decode_packet(self, packet):
    """Patched _decode_packet that strips DAVE E2EE before Opus decoding."""
    assert self._decoder is not None

    if packet and _has_davey:
        # Get the voice client and its DAVE session
        vc = self.sink.voice_client
        dave_session = getattr(vc._connection, 'dave_session', None) if vc else None

        if dave_session and dave_session.ready:
            # Look up the Discord user ID from the SSRC
            user_id = vc._get_id_from_ssrc(self.ssrc) if vc else None

            if user_id and packet.decrypted_data:
                try:
                    decrypted = dave_session.decrypt(user_id, davey.MediaType.audio, packet.decrypted_data)
                    if decrypted is not None:
                        packet.decrypted_data = decrypted
                except Exception as e:
                    logger.debug(f"DAVE decrypt failed for user {user_id}: {e}")

    # Now call Opus decode (with safety wrapper)
    try:
        return _original_decode_packet(self, packet)
    except Exception as e:
        if "corrupted stream" in str(e):
            logger.debug(f"Opus decode error (returning silence): {e}")
        else:
            logger.warning(f"Opus decode error (returning silence): {e}")
        return packet, b'\x00' * 3840

_PacketDecoder._decode_packet = _dave_decode_packet

def get_flag(lang_code):
    flags = {'ja': '🇯🇵', 'ko': '🇰🇷'}
    return flags.get(lang_code, '🌐')

def create_bot():
    intents = discord.Intents.default()
    intents.message_content = True
    bot = commands.Bot(command_prefix=commands.when_mentioned_or('!'), intents=intents)
    
    # Attach active_sinks to the bot instance
    bot.active_sinks = {}

    @bot.event
    async def on_ready():
        logger.info(f'Logged in as {bot.user} (ID: {bot.user.id})')
        Config.validate()
        # Preload the Whisper model in a separate thread so it doesn't block later
        asyncio.create_task(asyncio.to_thread(TranscribingSink.get_model))

    @bot.command()
    async def join(ctx):
        """Join the user's voice channel and start recording."""
        if not ctx.author.voice:
            await ctx.send("You are not in a voice channel.")
            return

        channel = ctx.author.voice.channel
        logger.info(f"Joining channel: {channel.name} in guild: {ctx.guild.name}")
        
        # Connect with VoiceRecvClient
        if ctx.voice_client:
            if ctx.voice_client.is_connected():
                vc = ctx.voice_client
                if ctx.voice_client.channel != channel:
                    await ctx.voice_client.move_to(channel)
            else:
                logger.warning("Existing voice client is broken (not connected). Cleaning up...")
                await ctx.voice_client.disconnect(force=True)
                ctx.voice_client.cleanup()
                
        if not ctx.voice_client or not ctx.voice_client.is_connected():
            for attempt in range(3):
                try:
                    vc = await channel.connect(cls=voice_recv.VoiceRecvClient, timeout=60.0)
                    break
                except asyncio.TimeoutError:
                    logger.warning(f"Connection timed out. Retrying ({attempt+1}/3)...")
                    if attempt == 2:
                        logger.error("Failed to connect to voice channel after 3 attempts.")
                        await ctx.send("Failed to join voice channel due to timeout. Please try again later.")
                        if ctx.voice_client:
                            await ctx.voice_client.disconnect(force=True)
                        return
                    await asyncio.sleep(1)
                except Exception as e:
                    logger.error(f"Failed to connect: {e}", exc_info=True)
                    await ctx.send(f"An error occurred while connecting: {e}")
                    if ctx.voice_client:
                        await ctx.voice_client.disconnect(force=True)
                    return
        
        # Define callback with context
        async def callback(user, text, language):
            if not text: return
            source_flag = get_flag(language)
            
            # Get configured target languages for this source language
            target_langs = Config.get_target_languages(language)
            if not target_langs:
                logger.warning(f"No target languages configured for {language}")
                return

            logger.info(f"Translating for {user.display_name} ({language}): {text}")
            
            # Get recent conversation context for this guild
            context = conversation_context.get_context(ctx.guild.id)
            
            # Translate to each target language concurrently
            translations = {}
            tasks = {
                tl: translator.translate(text, source_lang=language, target_lang=tl, context=context)
                for tl in target_langs
            }
            for tl, coro in tasks.items():
                try:
                    translations[tl] = await coro
                except Exception as e:
                    logger.error(f"Translation to {tl} failed: {e}")
                    translations[tl] = "[Translation Error]"
            
            # Add this utterance to context AFTER translation
            conversation_context.add_entry(
                guild_id=ctx.guild.id,
                user_name=user.display_name,
                language=language,
                text=text
            )
            
            # Build message with all translations
            lines = [f"**{user.display_name}**: {source_flag} {text}"]
            for tl in target_langs:
                target_flag = get_flag(tl)
                lines.append(f"➡️ {target_flag} {translations[tl]}")
            
            message_content = "\n".join(lines)
            await ctx.send(message_content)
            
            # Log to file
            try:
                timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                trans_summary = " | ".join([f"{tl}: {translations[tl]}" for tl in target_langs])
                log_entry = f"[{timestamp}] {user.display_name} ({language}): {text} -> {trans_summary}\n"
                with open(Config.TRANSCRIPT_LOG_FILE, "a", encoding="utf-8") as f:
                    f.write(log_entry)
            except Exception as e:
                logger.error(f"Failed to log transcript: {e}")

        # Start listening
        sink = TranscribingSink(callback, term_manager)
        vc.listen(sink)
        
        # Start the processing loop
        bot.loop.create_task(sink.process_loop())
        
        bot.active_sinks[ctx.guild.id] = sink
        await ctx.send(f"Joined {channel.name} and started translating!")

    @bot.command()
    async def term_add(ctx, name: str, translation: str = None):
        """Add a proper noun to the registry. Usage: !term_add <name> [translation]"""
        term_manager.add_term(name, translation)
        msg = f"Added term '{name}'"
        if translation:
            msg += f" (Translation: {translation})"
        await ctx.send(msg)
        logger.info(f"Term added by {ctx.author}: {name} -> {translation}")

    @bot.command()
    async def term_remove(ctx, name: str):
        """Remove a proper noun from the registry. Usage: !term_remove <name>"""
        if term_manager.remove_term(name):
            await ctx.send(f"Removed term '{name}'")
            logger.info(f"Term removed by {ctx.author}: {name}")
        else:
            await ctx.send(f"Term '{name}' not found.")

    @bot.command()
    async def term_list(ctx):
        """List all registered proper nouns. Usage: !term_list"""
        terms = term_manager.get_terms_list()
        if terms:
            await ctx.send(f"Registered terms: {', '.join(terms)}")
        else:
            await ctx.send("No terms registered.")

    @bot.command()
    async def leave(ctx):
        """Stop recording and leave the voice channel."""
        if ctx.voice_client:
            if ctx.guild.id in bot.active_sinks:
                bot.active_sinks[ctx.guild.id].cleanup()
                del bot.active_sinks[ctx.guild.id]
            
            await ctx.voice_client.disconnect()
            await ctx.send("Disconnected.")
            logger.info(f"Left channel in guild: {ctx.guild.name}")
        else:
            await ctx.send("I am not in a voice channel.")
            
    return bot


async def main():
    if not Config.DISCORD_TOKEN:
        logger.error("No Discord token found in .env (DISCORD_TOKEN)")
        return

    bot = create_bot()
    
    logger.info("Starting bot instance...")
    try:
        await bot.start(Config.DISCORD_TOKEN)
    except discord.LoginFailure:
        logger.error("Failed to login. Please check your .env file.")
    except Exception as e:
        logger.error(f"An unexpected error occurred: {e}", exc_info=True)

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
