"""Direct Message (DM) inbox chat, server general chat (@mention/reply/open channel), and bug reporting."""

from __future__ import annotations

import asyncio
import logging
import random
import re
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from bot.cogs.ai_tutor import chunk_markdown
from bot.services.gemini_service import PrivacyViolationError, QuotaExhaustedError

if TYPE_CHECKING:
    from bot.cogs.voice import VoiceChatCog
    from bot.main import AIUBStudentBot

logger = logging.getLogger(__name__)

_AUDIO_MIME_PREFIXES = ("audio/",)
_AUDIO_EXTS = (".ogg", ".mp3", ".wav", ".m4a", ".webm", ".flac")
_HISTORY_TTL_SECONDS = 30 * 60
_MAX_HISTORY_TURNS = 8


@dataclass
class _ConversationBuffer:
    turns: list[tuple[str, str]] = field(default_factory=list)
    updated_at: float = field(default_factory=time.monotonic)


class ChatCog(commands.Cog):
    """Handles casual, humorous, student-friendly DM & server conversations plus bug reports."""

    def __init__(self, bot: AIUBStudentBot) -> None:
        self.bot = bot
        self._memory: dict[str, _ConversationBuffer] = {}
        self._conv_locks: dict[str, asyncio.Lock] = {}

    def _get_conv_lock(self, key: str) -> asyncio.Lock:
        lock = self._conv_locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._conv_locks[key] = lock
            if len(self._conv_locks) > 500:
                self._conv_locks = {k: v for k, v in self._conv_locks.items() if v.locked()}
        return lock

    def _conv_key(self, message: discord.Message) -> str:
        if message.guild is None:
            return f"dm:{message.author.id}"
        return f"guild:{message.guild.id}:chan:{message.channel.id}:user:{message.author.id}"

    def _get_history(self, key: str) -> list[tuple[str, str]]:
        buf = self._memory.get(key)
        if buf is None:
            return []
        if (time.monotonic() - buf.updated_at) > _HISTORY_TTL_SECONDS:
            self._memory.pop(key, None)
            return []
        return list(buf.turns)

    def _append_history(self, key: str, user_text: str, model_text: str) -> None:
        buf = self._memory.get(key)
        if buf is None:
            buf = _ConversationBuffer()
            self._memory[key] = buf
        buf.turns.append(("user", user_text[:1000]))
        buf.turns.append(("model", model_text[:1000]))
        if len(buf.turns) > _MAX_HISTORY_TURNS * 2:
            buf.turns = buf.turns[-(_MAX_HISTORY_TURNS * 2) :]
        buf.updated_at = time.monotonic()

        # Keep in-memory dictionary bounded
        if len(self._memory) > 500:
            cutoff = time.monotonic() - _HISTORY_TTL_SECONDS
            self._memory = {k: v for k, v in self._memory.items() if v.updated_at >= cutoff}

    @staticmethod
    def _find_audio_attachment(message: discord.Message) -> discord.Attachment | None:
        for att in message.attachments:
            ctype = (att.content_type or "").lower()
            fname = (att.filename or "").lower()
            if ctype.startswith(_AUDIO_MIME_PREFIXES) or fname.endswith(_AUDIO_EXTS):
                return att
        return None

    async def _should_respond(self, message: discord.Message) -> tuple[bool, bool]:
        """Return (should_respond, should_also_speak_in_vc)."""
        if message.author.bot or self.bot.user is None:
            return False, False

        # Ignore prefix commands if someone types !something
        if message.content.strip().startswith("!"):
            return False, False

        # 1. Direct Message (Inbox) — always respond and auto-enroll for AIUB notice alerts!
        if message.guild is None:
            await self.bot.db.ensure_dm_notice_subscriber(message.author.id)
            return True, False

        # Check bot send permissions in this server channel
        me = message.guild.me
        if me is None:
            return False, False
        perms = message.channel.permissions_for(me)
        if not perms.send_messages:
            return False, False

        # If this server requires the Verified AIUB Student role, block unverified existing members from bot chat
        if isinstance(message.author, discord.Member) and not (
            message.author.guild_permissions.administrator or message.author.guild_permissions.manage_guild
        ):
            vcfg = await self.bot.db.get_guild_verification_config(message.guild.id)
            if vcfg and vcfg.get("require_verified_role") and vcfg.get("verified_role_id"):
                req_role = int(vcfg["verified_role_id"])
                if not any(r.id == req_role for r in message.author.roles):
                    return False, False

        # Check if bot is connected to a voice channel in this guild
        vc = message.guild.voice_client
        in_same_vc_text = bool(vc and vc.is_connected() and vc.channel and message.channel.id == vc.channel.id)
        author_in_same_vc = bool(
            vc
            and vc.is_connected()
            and vc.channel
            and isinstance(message.author, discord.Member)
            and message.author.voice
            and message.author.voice.channel
            and message.author.voice.channel.id == vc.channel.id
        )

        # 2. Voice channel built-in text chat while bot is in that VC
        if in_same_vc_text:
            return True, True

        # 3. Direct @mention of the bot in any server channel (e.g., general chat)
        mentioned = self.bot.user in message.mentions
        if mentioned:
            return True, author_in_same_vc

        # 4. Direct reply to one of the bot's messages (handles uncached messages too)
        if message.reference and message.reference.message_id:
            ref_msg = message.reference.resolved
            if ref_msg is None:
                try:
                    ref_msg = await message.channel.fetch_message(message.reference.message_id)
                except discord.HTTPException:
                    ref_msg = None
            if isinstance(ref_msg, discord.Message) and ref_msg.author.id == self.bot.user.id:
                return True, author_in_same_vc

        # 5. Configured open chat channel for this server
        configured_chan = await self.bot.db.get_chat_channel(message.guild.id)
        if configured_chan and message.channel.id == configured_chan:
            return True, author_in_same_vc

        # 6. Creator-configured global wake-word nickname (same everywhere across all servers & DMs)
        nick = await self.bot.db.get_bot_nickname("global")
        if nick and message.content:
            if re.search(rf"(?i)(?:^|\W){re.escape(nick)}(?:$|\W)", message.content):
                return True, author_in_same_vc

        return False, False

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        should_reply, speak_in_vc = await self._should_respond(message)
        if not should_reply or self.bot.user is None:
            return

        # Strip the bot's own @mention from the prompt cleanly
        cleaned_text = re.sub(rf"<@!?{self.bot.user.id}>", "", message.content or "").strip()
        audio_att = self._find_audio_attachment(message)

        if not cleaned_text and audio_att is None:
            bare_pings = (
                "Hey! You pinged me — what's on your mind? Need study help, want to talk about life, or just hanging out?",
                "I'm here! What's going on today?",
                "Yo! You called — study mode, chill chat, or just need someone to talk to?",
                "Listening! Drop your question or tell me how your day's going.",
            )
            await message.reply(random.choice(bare_pings), mention_author=False)
            return

        conv_key = self._conv_key(message)
        display_name = getattr(message.author, "display_name", message.author.name)

        global_nick = await self.bot.db.get_bot_nickname("global")
        aiub_ctx = ""
        async with self._get_conv_lock(conv_key):
            history = self._get_history(conv_key)
            async with message.channel.typing():
                try:
                    if audio_att is not None:
                        if audio_att.size > 10 * 1024 * 1024:
                            await message.reply("Whoa, that voice clip is over 10 MB! Keep it a bit shorter so I can listen.", mention_author=False)
                            return
                        audio_bytes = await audio_att.read()
                        mime = (audio_att.content_type or "audio/ogg").split(";")[0].strip()
                        try:
                            reply = await self.bot.gemini.chat_from_audio(
                                audio_bytes,
                                mime,
                                caption=cleaned_text,
                                history=history,
                                for_voice=speak_in_vc,
                                user_name=display_name,
                                bot_nickname=global_nick or "",
                            )
                        finally:
                            del audio_bytes
                        self._append_history(conv_key, cleaned_text or "[voice message]", reply)
                    else:
                        aiub_ctx = await self.bot.knowledge.build_context_for_query(cleaned_text)
                        reply = await self.bot.gemini.chat(
                            cleaned_text,
                            history=history,
                            for_voice=speak_in_vc,
                            user_name=display_name,
                            aiub_context=aiub_ctx,
                            bot_nickname=global_nick or "",
                        )
                        self._append_history(conv_key, cleaned_text, reply)
                except PrivacyViolationError as exc:
                    await message.reply(f"Heads up for your privacy: {exc}", mention_author=False)
                    return
                except QuotaExhaustedError:
                    await self.bot.owner_notifier.notify_problem(
                        source="AI API Quota / Billing Depleted",
                        summary=(
                            "All configured Gemini API keys returned 402/429. "
                            "Add a free unbilled AI Studio key (GEMINI_API_KEY/GEMINI_API_KEYS) "
                            "or free Groq/OpenRouter key (LLM_FALLBACK_*) in Render Environment."
                        ),
                        user=message.author,
                        guild_name=message.guild.name if message.guild else None,
                        channel_name=getattr(message.channel, "name", None),
                        exc=None,
                    )
                    if aiub_ctx:
                        excerpt = aiub_ctx[:1500].strip()
                        await message.reply(
                            "**Verified AIUB Memory & Knowledge Cache** *(live AI chat is temporarily paused due to API quota)*:\n\n"
                            f"{excerpt}",
                            mention_author=False,
                        )
                    else:
                        await message.reply(
                            "AI chat is temporarily paused because all AI API credits/quotas are exhausted. "
                            "You can still use `/notices`, `/news`, `/memory-search`, `/routine`, `/seat`, and `/grades` right now!",
                            mention_author=False,
                        )
                    return
                except Exception as exc:
                    logger.exception("Error in ChatCog.on_message")
                    await self.bot.owner_notifier.notify_problem(
                        source="DM / Server Chat",
                        summary="Failed to generate a chat reply for a student.",
                        user=message.author,
                        guild_name=message.guild.name if message.guild else None,
                        channel_name=getattr(message.channel, "name", None),
                        exc=exc,
                    )
                    await message.reply(
                        "Ouch, my brain just threw an exception! Don't worry—I already pinged my creator so they can fix it.",
                        mention_author=False,
                    )
                    return

        if self.bot.owner_notifier.has_active_incident("DM / Server Chat"):
            await self.bot.owner_notifier.notify_resolved(
                source="DM / Server Chat",
                summary="DM / Server Chat replies are working normally again.",
            )
        if self.bot.owner_notifier.has_active_incident("AI API Quota / Billing Depleted"):
            await self.bot.owner_notifier.notify_resolved(
                source="AI API Quota / Billing Depleted",
                summary="AI chat and tutoring replies are working normally again.",
            )

        for idx, chunk in enumerate(chunk_markdown(reply)):
            if idx == 0:
                try:
                    await message.reply(chunk, mention_author=False)
                except discord.HTTPException:
                    await message.channel.send(chunk)
            else:
                await message.channel.send(chunk)

        # If the student is in VC with the bot, speak the reply aloud too!
        if speak_in_vc and message.guild is not None:
            voice_cog: VoiceChatCog | None = self.bot.get_cog("VoiceChatCog")  # type: ignore[assignment]
            if voice_cog is not None:
                await voice_cog.speak_in_guild(message.guild, reply, trigger_user=message.author)

    @app_commands.command(
        name="chat-channel",
        description="[Admin] Set or clear a channel where students can chat freely without @mentioning the bot.",
    )
    @app_commands.describe(channel="Text channel for open bot chat. Leave empty to disable.")
    @app_commands.default_permissions(manage_guild=True)
    async def chat_channel(
        self,
        interaction: discord.Interaction,
        channel: discord.TextChannel | None = None,
    ) -> None:
        if interaction.guild_id is None:
            await interaction.response.send_message("This command can only be used in a server.", ephemeral=True)
            return

        if channel is None:
            await self.bot.db.clear_chat_channel(interaction.guild_id)
            await interaction.response.send_message(
                "Cleared the open chat channel. Students can still chat anytime by `@mentioning` me, replying to me, or DMing my inbox!",
                ephemeral=True,
            )
            return

        await self.bot.db.set_chat_channel(interaction.guild_id, channel.id)
        await interaction.response.send_message(
            f"Students can now chat freely with me in {channel.mention} without needing to `@mention` me!",
            ephemeral=True,
        )

    @app_commands.command(
        name="nickname",
        description="[Creator Only] Set the global nickname students use to call the bot everywhere.",
    )
    @app_commands.describe(
        name="Global nickname (applied to all servers, voice, and DMs). Leave empty to view, or 'reset' to clear.",
    )
    @app_commands.default_permissions(administrator=True)
    async def nickname(
        self,
        interaction: discord.Interaction,
        name: str | None = None,
    ) -> None:
        owner = await self.bot.owner_notifier.resolve_owner()
        is_creator = owner is not None and interaction.user.id == owner.id

        # Anyone can view the current nickname if no new name is provided; only the creator can change it
        if name is None or not name.strip():
            current = await self.bot.db.get_bot_nickname("global")
            if current:
                await interaction.response.send_message(
                    f"My global nickname everywhere is **{current}**! Just call me `{current}` in chat or VC text and I'll respond.",
                    ephemeral=True,
                )
            else:
                await interaction.response.send_message(
                    "No global nickname has been set by the creator yet.",
                    ephemeral=True,
                )
            return

        if not is_creator:
            await interaction.response.send_message(
                "Only the bot creator can set or change my global nickname.",
                ephemeral=True,
            )
            return

        cleaned = name.strip()
        if cleaned.lower() in ("reset", "clear", "none"):
            await interaction.response.defer(ephemeral=True, thinking=True)
            await self.bot.db.clear_bot_nickname("global")
            for guild in list(self.bot.guilds):
                if guild.me:
                    try:
                        await guild.me.edit(nick=None)
                    except discord.HTTPException:
                        pass
            await interaction.followup.send(
                "Cleared my global nickname across all servers and DMs.",
                ephemeral=True,
            )
            return

        if len(cleaned) < 2 or len(cleaned) > 32:
            await interaction.response.send_message(
                "Nickname must be between 2 and 32 characters long.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True, thinking=True)
        await self.bot.db.set_bot_nickname("global", cleaned)

        updated_guilds = 0
        for guild in list(self.bot.guilds):
            if guild.me:
                try:
                    await guild.me.edit(nick=cleaned)
                    updated_guilds += 1
                except discord.HTTPException:
                    pass

        await interaction.followup.send(
            f"Global nickname set to **{cleaned}** everywhere (all servers, voice chat, and every user's DM inbox)!\n"
            f"• Updated display nickname in **{updated_guilds}/{len(self.bot.guilds)}** server(s).",
            ephemeral=True,
        )

    @app_commands.command(
        name="chat-reset",
        description="Reset your short-term conversation memory with the bot.",
    )
    async def chat_reset(self, interaction: discord.Interaction) -> None:
        if interaction.guild_id is None:
            key = f"dm:{interaction.user.id}"
        else:
            key = f"guild:{interaction.guild_id}:chan:{interaction.channel_id}:user:{interaction.user.id}"
        self._memory.pop(key, None)
        await interaction.response.send_message(
            "Memory wiped clean! Fresh start—what are we talking about now?",
            ephemeral=True,
        )

    @app_commands.command(
        name="report-bug",
        description="Report any problem or glitch with the bot directly to the creator.",
    )
    @app_commands.describe(issue="Describe what went wrong (do not include your student ID or passwords).")
    async def report_bug(self, interaction: discord.Interaction, issue: str) -> None:
        cleaned = issue.strip()
        if not cleaned:
            await interaction.response.send_message("Please describe the problem you ran into.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True, thinking=True)
        sent = await self.bot.owner_notifier.notify_problem(
            source="Student Bug Report (/report-bug)",
            summary=cleaned,
            user=interaction.user,
            guild_name=interaction.guild.name if interaction.guild else None,
            channel_name=getattr(interaction.channel, "name", None),
            bypass_cooldown=True,
        )
        if sent:
            await interaction.followup.send(
                "Got it! I've notified my creator directly in their DM so they can look into it ASAP. Thanks for reporting!",
                ephemeral=True,
            )
        else:
            await interaction.followup.send(
                "I logged your report locally, though I couldn't DM my creator right now (their DMs may be closed). Thanks for letting us know!",
                ephemeral=True,
            )


async def setup(bot: AIUBStudentBot) -> None:
    await bot.add_cog(ChatCog(bot))
