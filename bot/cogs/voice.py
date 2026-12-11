"""Voice chat cog: join/leave VC, humorous expressive TTS replies, and voice-note audio chat."""

from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
import tempfile
import time
from pathlib import Path
from typing import TYPE_CHECKING

import discord
import edge_tts
from discord import app_commands
from discord.ext import commands, tasks

from bot.branding import AIUB_BLUE, apply_aiub_branding
from bot.services.gemini_service import PrivacyViolationError
from bot.services.voice_receiver import LiveVoiceReceiver

if TYPE_CHECKING:
    from bot.main import AIUBStudentBot

logger = logging.getLogger(__name__)

_MARKDOWN_STRIP_RE = re.compile(r"```[\s\S]*?```|`([^`]*)`|\*\*([^*]+)\*\*|\*([^*]+)\*|__([^_]+)__|~~([^~]+)~~")
_URL_RE = re.compile(r"https?://\S+")


def clean_text_for_tts(text: str, max_chars: int = 800) -> str:
    """Convert Discord markdown into clean, natural spoken text for Edge TTS."""
    def _replace(match: re.Match[str]) -> str:
        for group in match.groups():
            if group:
                return group
        return " (check the code in chat) "

    cleaned = _MARKDOWN_STRIP_RE.sub(_replace, text or "")
    cleaned = _URL_RE.sub("link in chat", cleaned)
    cleaned = re.sub(r"[#>*_~`]+", " ", cleaned)
    cleaned = " ".join(cleaned.split())
    if not re.search(r"[A-Za-z0-9]", cleaned):
        return "Check the chat for my reply!"
    if len(cleaned) > max_chars:
        cut = cleaned.rfind(".", 0, max_chars)
        cleaned = cleaned[: cut + 1] if cut > 100 else cleaned[:max_chars] + "..."
    return cleaned


async def synthesize_speech_to_temp_mp3(text: str, voice: str) -> Path:
    """Synthesize expressive neural speech to a temporary MP3 file."""
    spoken = clean_text_for_tts(text)
    if not spoken:
        spoken = "Hey there!"
    fd, tmp_name = tempfile.mkstemp(prefix="aiub_tts_", suffix=".mp3")
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        communicator = edge_tts.Communicate(spoken, voice=voice, rate="+8%")
        await communicator.save(str(tmp_path))
        return tmp_path
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


class VoiceChatCog(commands.Cog):
    """Enables humorous, expressive voice chat in Discord voice channels."""

    def __init__(self, bot: AIUBStudentBot) -> None:
        self.bot = bot
        self._guild_locks: dict[int, asyncio.Lock] = {}
        self._last_activity: dict[int, float] = {}
        self._receivers: dict[int, LiveVoiceReceiver] = {}
        self._listening_locks: dict[int, asyncio.Lock] = {}
        self._ffmpeg_path: str | None = shutil.which("ffmpeg")

    def _stop_receiver(self, guild_id: int) -> None:
        rx = self._receivers.pop(guild_id, None)
        if rx is not None:
            rx.stop()

    def _start_receiver(self, guild: discord.Guild, vc: discord.VoiceClient) -> None:
        self._stop_receiver(guild.id)

        async def _on_utterance(user_id: int, wav_bytes: bytes) -> None:
            await self._handle_live_mic_utterance(guild, user_id, wav_bytes)

        rx = LiveVoiceReceiver(vc, _on_utterance)
        rx.start()
        self._receivers[guild.id] = rx

    async def _handle_live_mic_utterance(self, guild: discord.Guild, user_id: int, wav_bytes: bytes) -> None:
        """Process a decrypted live microphone utterance from a user in VC."""
        listen_lock = self._listening_locks.setdefault(guild.id, asyncio.Lock())
        if listen_lock.locked():
            return  # Skip overlapping utterances while processing one

        async with listen_lock:
            vc = guild.voice_client
            if vc is None or not vc.is_connected() or vc.is_playing():
                return

            member = guild.get_member(user_id)
            if member is not None and member.bot:
                return
            user_name = member.display_name if member is not None else "friend"

            global_nick = await self.bot.db.get_bot_nickname("global") or "Zoro"
            vc_key = f"vc:{guild.id}:user:{user_id}"
            chat_cog = self.bot.get_cog("ChatCog")
            history = chat_cog._get_history(vc_key) if chat_cog is not None else []

            try:
                reply = await self.bot.gemini.listen_in_vc(
                    wav_bytes,
                    user_name=user_name,
                    bot_nickname=global_nick,
                    history=history,
                )
            except Exception as exc:
                logger.exception("Error processing live VC mic utterance in guild %s", guild.id)
                await self.bot.owner_notifier.notify_problem(
                    source="Live Voice Mic Listening",
                    summary="Failed to process live VC microphone audio.",
                    user=member,
                    guild_name=guild.name,
                    exc=exc,
                )
                return

            if not reply:
                return

            logger.info("Live VC mic reply to %s in %s: %s", user_name, guild.name, reply[:100])
            if chat_cog is not None:
                chat_cog._append_history(vc_key, f"[{user_name} spoke in VC]", reply)

            self._last_activity[guild.id] = time.monotonic()
            await self.speak_in_guild(guild, reply, trigger_user=member)

    def _get_lock(self, guild_id: int) -> asyncio.Lock:
        lock = self._guild_locks.get(guild_id)
        if lock is None:
            lock = asyncio.Lock()
            self._guild_locks[guild_id] = lock
        return lock

    async def cog_load(self) -> None:
        self.idle_voice_cleanup.start()

    async def cog_unload(self) -> None:
        self.idle_voice_cleanup.cancel()
        for gid in list(self._receivers):
            self._stop_receiver(gid)
        for vc in list(self.bot.voice_clients):
            try:
                await vc.disconnect(force=True)
            except Exception:
                pass

    @tasks.loop(seconds=45)
    async def idle_voice_cleanup(self) -> None:
        """Auto-disconnect from empty or idle voice channels so the bot never hangs."""
        now = time.monotonic()
        timeout = self.bot.settings.voice_idle_timeout_seconds
        for vc in list(self.bot.voice_clients):
            if not vc.is_connected() or vc.guild is None:
                continue
            guild_id = vc.guild.id
            channel = vc.channel
            non_bot_members = [m for m in getattr(channel, "members", []) if not m.bot]
            last_active = self._last_activity.get(guild_id, now)
            if (not non_bot_members and not vc.is_playing()) or ((now - last_active) > timeout and not vc.is_playing()):
                try:
                    self._stop_receiver(guild_id)
                    await vc.disconnect(force=False)
                    self._last_activity.pop(guild_id, None)
                    logger.info("Auto-disconnected from idle/empty voice channel in guild %s", guild_id)
                except Exception:
                    logger.warning("Error auto-disconnecting voice client in guild %s", guild_id)

    @idle_voice_cleanup.before_loop
    async def before_idle_voice_cleanup(self) -> None:
        await self.bot.wait_until_ready()

    async def speak_in_guild(
        self,
        guild: discord.Guild,
        text: str,
        *,
        trigger_user: discord.abc.User | None = None,
    ) -> bool:
        """Synthesize and play speech in the guild's connected voice channel (serialized per guild)."""
        vc = guild.voice_client
        if vc is None or not vc.is_connected():
            return False

        if not self._ffmpeg_path:
            self._ffmpeg_path = shutil.which("ffmpeg")
        if not self._ffmpeg_path:
            await self.bot.owner_notifier.notify_problem(
                source="Voice Chat (FFmpeg Missing)",
                summary="FFmpeg was not found on PATH; cannot play voice chat audio.",
                user=trigger_user,
                guild_name=guild.name,
            )
            return False

        lock = self._get_lock(guild.id)
        async with lock:
            vc = guild.voice_client
            if vc is None or not vc.is_connected():
                return False

            tmp_path: Path | None = None
            try:
                tmp_path = await synthesize_speech_to_temp_mp3(text, self.bot.settings.voice_tts_voice)
                self._last_activity[guild.id] = time.monotonic()

                loop = asyncio.get_running_loop()
                finished = asyncio.Event()
                play_error: list[Exception] = []

                def _after(err: Exception | None) -> None:
                    if err is not None:
                        play_error.append(err)
                    loop.call_soon_threadsafe(finished.set)

                # Check for server mute or stage channel suppression
                me_voice = guild.me.voice if guild.me else None
                if me_voice is not None and me_voice.mute:
                    logger.warning("Bot is SERVER MUTED in guild %s — audio cannot be heard by users!", guild.name)
                if me_voice is not None and me_voice.suppress:
                    try:
                        await guild.me.edit(suppress=False)
                    except discord.HTTPException:
                        logger.warning("Bot is SUPPRESSED in stage channel in guild %s!", guild.name)

                raw_source = discord.FFmpegPCMAudio(
                    str(tmp_path),
                    executable=self._ffmpeg_path,
                    before_options="-probesize 32768 -analyzeduration 0",
                    options="-vn -loglevel error",
                )
                source = discord.PCMVolumeTransformer(raw_source, volume=1.5)
                if not vc.is_connected():
                    return False
                if vc.is_playing():
                    vc.stop()
                dave_ver = getattr(vc._connection, "dave_protocol_version", None)
                can_enc = getattr(vc._connection, "can_encrypt", None)
                logger.info(
                    "Starting voice playback in guild %s (channel=%s, voice=%s, dave_v=%s, can_encrypt=%s, muted=%s, self_deaf=%s)",
                    guild.name,
                    vc.channel.name if vc.channel else "?",
                    self.bot.settings.voice_tts_voice,
                    dave_ver,
                    can_enc,
                    me_voice.mute if me_voice else None,
                    me_voice.self_deaf if me_voice else None,
                )
                vc.play(source, after=_after, bitrate=128, signal_type="voice")
                try:
                    await asyncio.wait_for(finished.wait(), timeout=90)
                except asyncio.TimeoutError:
                    if vc.is_playing():
                        vc.stop()
                    raise RuntimeError("Voice playback timed out after 90 seconds.")
                self._last_activity[guild.id] = time.monotonic()

                if play_error:
                    raise play_error[0]
                return True
            except Exception as exc:
                logger.exception("Voice playback error in guild %s", guild.id)
                await self.bot.owner_notifier.notify_problem(
                    source="Voice Chat Playback",
                    summary="Voice TTS playback failed in a Discord voice channel.",
                    user=trigger_user,
                    guild_name=guild.name,
                    exc=exc,
                )
                return False
            finally:
                if tmp_path is not None:
                    # Wait briefly on Windows for FFmpeg subprocess to release file handle
                    for _ in range(5):
                        try:
                            tmp_path.unlink(missing_ok=True)
                            break
                        except PermissionError:
                            await asyncio.sleep(0.15)

    async def _ensure_connected_to_user_vc(self, interaction: discord.Interaction) -> discord.VoiceClient | None:
        if interaction.guild is None or not isinstance(interaction.user, discord.Member):
            await interaction.followup.send("Voice chat only works inside a Discord server!", ephemeral=True)
            return None

        if interaction.user.voice is None or interaction.user.voice.channel is None:
            await interaction.followup.send(
                "Hop into a voice channel first, then run this command so I can join you!",
                ephemeral=True,
            )
            return None

        target_channel = interaction.user.voice.channel
        me = interaction.guild.me
        if me is None:
            await interaction.followup.send("Still syncing server permissions—try again in a second!", ephemeral=True)
            return None
        perms = target_channel.permissions_for(me)
        if not (perms.connect and perms.speak):
            await interaction.followup.send(
                f"I don't have **Connect** and **Speak** permissions in {target_channel.mention}. "
                "Ask a server admin to allow voice permissions for me!",
                ephemeral=True,
            )
            return None

        vc = interaction.guild.voice_client
        try:
            fresh_connect = False
            if vc is None or not vc.is_connected():
                vc = await target_channel.connect(timeout=20.0, self_deaf=False, self_mute=False)
                fresh_connect = True
            elif vc.channel != target_channel:
                await vc.move_to(target_channel)
                fresh_connect = True
            # Ensure the bot is never shown as deafened (crossed-out headphone) or muted
            await interaction.guild.change_voice_state(channel=target_channel, self_mute=False, self_deaf=False)
            if fresh_connect:
                # Wait up to 3s for Discord DAVE E2EE key exchange (can_encrypt) to become ready
                for _ in range(15):
                    if getattr(vc._connection, "can_encrypt", False):
                        break
                    await asyncio.sleep(0.15)
                self._start_receiver(interaction.guild, vc)
            elif interaction.guild.id not in self._receivers:
                self._start_receiver(interaction.guild, vc)
            self._last_activity[interaction.guild.id] = time.monotonic()
            return vc
        except Exception as exc:
            logger.exception("Failed to connect to voice channel %s", target_channel.id)
            await self.bot.owner_notifier.notify_problem(
                source="Voice Chat Connect",
                summary=f"Could not connect to voice channel #{target_channel.name}.",
                user=interaction.user,
                guild_name=interaction.guild.name,
                channel_name=target_channel.name,
                exc=exc,
            )
            await interaction.followup.send(
                "Oof, I couldn't connect to that voice channel right now—I've notified my creator to check it!",
                ephemeral=True,
            )
            return None

    @app_commands.command(
        name="voice-join",
        description="Invite AIUB Student Bot into your current voice channel to hang out and talk!",
    )
    async def voice_join(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(thinking=True)
        vc = await self._ensure_connected_to_user_vc(interaction)
        if vc is None or interaction.guild is None:
            return

        greeting = (
            f"Hey {interaction.user.display_name}! AIUB Student Bot has entered the voice channel! "
            "Drop a message here in the voice chat text or use slash voice-chat, and let's survive semester life together!"
        )
        embed = discord.Embed(
            title=f"Joined {vc.channel.name}!",
            description=(
                "I'm live in voice chat! Here's how to talk with me:\n"
                "• Type or send a **Discord Voice Message** right in this voice channel's text chat\n"
                "• Use `/voice-chat` to chat and hear me reply out loud\n"
                "• Use `/voice-talk` to send an audio clip for me to listen and respond to\n"
                "• Use `/voice-leave` whenever you want me to hop out"
            ),
            color=AIUB_BLUE,
        )
        apply_aiub_branding(embed, footer_text="Auto-leaves after inactivity or when everyone leaves.")
        await interaction.followup.send(embed=embed)
        await self.speak_in_guild(interaction.guild, greeting, trigger_user=interaction.user)

    @app_commands.command(
        name="voice-chat",
        description="Chat with AIUB Student Bot and hear its humorous, expressive reply in voice chat!",
    )
    @app_commands.describe(message="What do you want to talk about? (No student IDs, grades, or passwords)")
    async def voice_chat(self, interaction: discord.Interaction, message: str) -> None:
        cleaned = message.strip()
        if not cleaned:
            await interaction.response.send_message("Say something so I have something to reply to!", ephemeral=True)
            return

        await interaction.response.defer(thinking=True)
        vc = await self._ensure_connected_to_user_vc(interaction)
        if vc is None or interaction.guild is None:
            return

        vc_key = f"vc:{interaction.guild.id}:user:{interaction.user.id}"
        chat_cog = self.bot.get_cog("ChatCog")
        history = chat_cog._get_history(vc_key) if chat_cog is not None else []

        try:
            aiub_ctx = await self.bot.knowledge.build_context_for_query(cleaned)
            global_nick = await self.bot.db.get_bot_nickname("global") or ""
            reply = await self.bot.gemini.chat(
                cleaned,
                history=history,
                for_voice=True,
                user_name=interaction.user.display_name,
                aiub_context=aiub_ctx,
                bot_nickname=global_nick,
            )
            if chat_cog is not None:
                chat_cog._append_history(vc_key, cleaned, reply)
        except PrivacyViolationError as exc:
            await interaction.followup.send(f"Privacy protection: {exc}", ephemeral=True)
            return
        except Exception as exc:
            logger.exception("Error in /voice-chat")
            await self.bot.owner_notifier.notify_problem(
                source="/voice-chat",
                summary="Gemini error during /voice-chat.",
                user=interaction.user,
                guild_name=interaction.guild.name,
                channel_name=vc.channel.name if vc.channel else None,
                exc=exc,
            )
            await interaction.followup.send(
                "Uh-oh, my voice brain hit a snag! I've alerted my creator so they can check it.",
                ephemeral=True,
            )
            return

        await interaction.followup.send(f"**{interaction.user.display_name}:** {cleaned}\n\n{reply[:1800]}")
        await self.speak_in_guild(interaction.guild, reply, trigger_user=interaction.user)

    @app_commands.command(
        name="voice-talk",
        description="Upload a voice clip (.ogg/.mp3/.wav/.m4a) so the bot listens and replies in voice chat!",
    )
    @app_commands.describe(
        audio="Your voice recording or audio clip (max 10 MB).",
        note="Optional text note alongside your audio.",
    )
    async def voice_talk(
        self,
        interaction: discord.Interaction,
        audio: discord.Attachment,
        note: str | None = None,
    ) -> None:
        await interaction.response.defer(thinking=True)

        if audio.size > 10 * 1024 * 1024:
            await interaction.followup.send("Audio clip is too large (max 10 MB).", ephemeral=True)
            return

        ctype = (audio.content_type or "").lower()
        fname = (audio.filename or "").lower()
        if not (ctype.startswith("audio/") or fname.endswith((".ogg", ".mp3", ".wav", ".m4a", ".webm", ".flac"))):
            await interaction.followup.send(
                "Please upload a valid audio file (`.ogg`, `.mp3`, `.wav`, `.m4a`, `.webm`, or `.flac`).",
                ephemeral=True,
            )
            return

        vc = await self._ensure_connected_to_user_vc(interaction)
        if vc is None or interaction.guild is None:
            return

        audio_bytes = await audio.read()
        mime = (audio.content_type or "audio/ogg").split(";")[0].strip()
        try:
            global_nick = await self.bot.db.get_bot_nickname("global") or ""
            reply = await self.bot.gemini.chat_from_audio(
                audio_bytes,
                mime,
                caption=(note or "").strip(),
                for_voice=True,
                user_name=interaction.user.display_name,
                bot_nickname=global_nick,
            )
        except PrivacyViolationError as exc:
            await interaction.followup.send(f"Privacy protection: {exc}", ephemeral=True)
            return
        except Exception as exc:
            logger.exception("Error in /voice-talk")
            await self.bot.owner_notifier.notify_problem(
                source="/voice-talk",
                summary="Audio understanding failed in /voice-talk.",
                user=interaction.user,
                guild_name=interaction.guild.name,
                channel_name=vc.channel.name if vc.channel else None,
                exc=exc,
            )
            await interaction.followup.send(
                "Sorry, I had trouble listening to that audio clip! I've notified my creator.",
                ephemeral=True,
            )
            return
        finally:
            del audio_bytes

        await interaction.followup.send(f"**Voice Reply to {interaction.user.display_name}:**\n{reply[:1800]}")
        await self.speak_in_guild(interaction.guild, reply, trigger_user=interaction.user)

    @app_commands.command(
        name="voice-test",
        description="Run a loud audio test in your voice channel and show voice diagnostics.",
    )
    async def voice_test(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(thinking=True)
        vc = await self._ensure_connected_to_user_vc(interaction)
        if vc is None or interaction.guild is None:
            return

        me_voice = interaction.guild.me.voice if interaction.guild.me else None
        dave_ver = getattr(vc._connection, "dave_protocol_version", None)
        can_enc = getattr(vc._connection, "can_encrypt", None)
        test_phrase = (
            f"Hey {interaction.user.display_name}! It's Zoro! Audio test one, two, three! "
            "If you can hear my voice right now, AIUB Student Bot voice chat is officially loud and clear!"
        )
        ok = await self.speak_in_guild(interaction.guild, test_phrase, trigger_user=interaction.user)

        warnings: list[str] = []
        if me_voice and me_voice.mute:
            warnings.append("⚠️ I am **Server Muted** — right-click me in VC and uncheck **Server Mute**!")
        if me_voice and me_voice.suppress:
            warnings.append("⚠️ I am **Suppressed** (Stage Channel) — invite me to speak!")
        if not warnings:
            warnings.append(
                "If you still didn't hear audio, right-click **Zoro** in the voice channel "
                "and check that **User Volume** is at 100% and **Mute** is unchecked, and check your Discord Output Device."
            )

        embed = discord.Embed(
            title="Voice Audio Test Complete",
            description=(
                f"• **Playback Succeeded:** `{ok}`\n"
                f"• **Voice Model:** `{self.bot.settings.voice_tts_voice}`\n"
                f"• **Voice Channel:** `{vc.channel.name if vc.channel else '?'}`\n"
                f"• **Server Muted:** `{me_voice.mute if me_voice else False}` | "
                f"**Self Deaf:** `{me_voice.self_deaf if me_voice else False}`\n"
                f"• **Discord DAVE E2EE:** `v{dave_ver}` (encrypt ready: `{can_enc}`)\n\n"
                + "\n".join(warnings)
            ),
            color=AIUB_BLUE,
        )
        apply_aiub_branding(embed, footer_text="AIUB Student Bot • Voice Diagnostics")
        await interaction.followup.send(embed=embed)

    @app_commands.command(
        name="voice-leave",
        description="Disconnect AIUB Student Bot from the voice channel.",
    )
    async def voice_leave(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None or interaction.guild.voice_client is None:
            await interaction.response.send_message("I'm not in a voice channel right now!", ephemeral=True)
            return

        vc = interaction.guild.voice_client
        self._stop_receiver(interaction.guild.id)
        await vc.disconnect(force=False)
        self._last_activity.pop(interaction.guild.id, None)
        await interaction.response.send_message("Catch you later! Ping me anytime you want to hang out in VC again.")


async def setup(bot: AIUBStudentBot) -> None:
    await bot.add_cog(VoiceChatCog(bot))
