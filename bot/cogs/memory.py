"""Verified temporary & permanent AIUB memory and fact-checking commands."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands, tasks

from bot.branding import AIUB_BLUE, apply_aiub_branding
from bot.services.memory_verifier import (
    load_permanent_memory_seed,
    save_permanent_memory_seed,
    verify_aiub_fact,
)

if TYPE_CHECKING:
    from bot.main import AIUBStudentBot

logger = logging.getLogger(__name__)


def _compute_expires_at(duration_choice: str) -> tuple[str, str | None]:
    """Return (scope, expires_at_iso) from the slash-command duration value."""
    if duration_choice == "temp_7d":
        exp = (datetime.now(timezone.utc) + timedelta(days=7)).strftime("%Y-%m-%d %H:%M UTC")
        return "temporary", exp
    if duration_choice == "temp_30d":
        exp = (datetime.now(timezone.utc) + timedelta(days=30)).strftime("%Y-%m-%d %H:%M UTC")
        return "temporary", exp
    return "permanent", None


class MemoryCog(commands.Cog):
    """Stores verified temporary & permanent AIUB facts with strict multi-tier truth verification."""

    def __init__(self, bot: AIUBStudentBot) -> None:
        self.bot = bot
        self._seed_loaded = False

    async def cog_load(self) -> None:
        self.purge_expired_memory_loop.start()

    async def cog_unload(self) -> None:
        self.purge_expired_memory_loop.cancel()

    async def _is_creator_or_admin(self, user: discord.abc.User) -> bool:
        owner = await self.bot.owner_notifier.resolve_owner()
        if owner is not None and user.id == owner.id:
            return True
        if isinstance(user, discord.Member):
            return user.guild_permissions.administrator or user.guild_permissions.manage_guild
        return False

    async def _sync_permanent_seed_file(self) -> None:
        """Persist permanent verified AIUB facts so they survive cloud container restarts."""
        all_verified = await self.bot.db.list_aiub_memory(status="verified", limit=200)
        save_permanent_memory_seed(all_verified)

    @tasks.loop(hours=1)
    async def purge_expired_memory_loop(self) -> None:
        """Hourly cleanup of expired temporary AIUB cache entries."""
        try:
            removed = await self.bot.db.purge_expired_memory()
            if removed:
                logger.info("Purged %d expired temporary AIUB memory entry(ies).", removed)
        except Exception:
            logger.exception("Error while purging expired AIUB memory entries")

    @purge_expired_memory_loop.before_loop
    async def before_purge_expired_memory_loop(self) -> None:
        await self.bot.wait_until_ready()
        if not self._seed_loaded:
            self._seed_loaded = True
            try:
                await self._seed_permanent_memory_from_disk()
            except Exception:
                logger.exception("Failed seeding permanent AIUB memory on startup")

    async def _seed_permanent_memory_from_disk(self) -> int:
        entries = load_permanent_memory_seed()
        if not entries:
            return 0
        existing = await self.bot.db.list_aiub_memory(status="verified", limit=500)
        seen = {(" ".join(r["topic"].lower().split()), " ".join(r["fact"].lower().split())) for r in existing}
        added = 0
        for item in entries:
            topic = str(item.get("topic") or "").strip()
            fact = str(item.get("fact") or "").strip()
            if not topic or not fact:
                continue
            key = (" ".join(topic.lower().split()), " ".join(fact.lower().split()))
            if key in seen:
                continue
            await self.bot.db.add_aiub_memory(
                topic,
                fact,
                scope="permanent",
                status="verified",
                source_url=item.get("source_url"),
                verification_note=item.get("verification_note") or "Restored from persistent verified AIUB seed",
                verified_by=None,
                expires_at=None,
            )
            seen.add(key)
            added += 1
        if added:
            logger.info("Restored %d permanent verified AIUB fact(s) into memory.", added)
        return added

    @app_commands.command(
        name="remember",
        description="Submit verified temporary or permanent AIUB information to bot memory.",
    )
    @app_commands.describe(
        topic="Short category/topic (e.g., Library Hours, Add/Drop Rule, Shuttle).",
        fact="Accurate, verifiable AIUB fact (no personal student IDs or passwords).",
        duration="How long the bot should remember this information.",
        source_url="Optional official aiub.edu reference URL.",
    )
    @app_commands.choices(
        duration=[
            app_commands.Choice(name="Temporary (7 days)", value="temp_7d"),
            app_commands.Choice(name="Temporary (30 days)", value="temp_30d"),
            app_commands.Choice(name="Permanent (verified memory)", value="permanent"),
        ]
    )
    async def remember(
        self,
        interaction: discord.Interaction,
        topic: str,
        fact: str,
        duration: str = "temp_30d",
        source_url: str | None = None,
    ) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        is_privileged = await self._is_creator_or_admin(interaction.user)
        verdict = await verify_aiub_fact(
            self.bot.db,
            topic=topic,
            fact=fact,
            source_url=source_url,
            is_admin_or_creator=is_privileged,
        )

        if verdict.status == "rejected":
            await interaction.followup.send(f"**Submission Rejected:** {verdict.reason}", ephemeral=True)
            return

        scope, expires_at = _compute_expires_at(duration)
        mem_id = await self.bot.db.add_aiub_memory(
            topic,
            fact,
            scope=scope,
            status=verdict.status,
            source_url=verdict.corroborated_url or source_url,
            verification_note=verdict.reason,
            submitted_by=interaction.user.id,
            submitted_by_name=str(interaction.user),
            verified_by=interaction.user.id if verdict.status == "verified" else None,
            expires_at=expires_at,
        )

        if verdict.status == "verified":
            if scope == "permanent":
                await self._sync_permanent_seed_file()
            expiry_note = f"expires `{expires_at}`" if expires_at else "stored permanently"
            await interaction.followup.send(
                f"**Verified & Saved (`#{mem_id}`):** {verdict.reason}\n"
                f"• **Topic:** {topic.strip()}\n"
                f"• **Retention:** {scope.title()} ({expiry_note})",
                ephemeral=True,
            )
            return

        # Pending manual creator/admin review -> notify creator cleanly
        await self.bot.owner_notifier.notify_problem(
            source="AIUB Memory Verification Queue",
            summary=(
                f"Pending fact **#{mem_id}** submitted for verification:\n"
                f"• **Topic:** {topic.strip()[:120]}\n"
                f"• **Fact:** {fact.strip()[:450]}\n"
                f"• **Retention:** {scope.title()}\n"
                f"Run `/memory-approve id:{mem_id}` or `/memory-reject id:{mem_id}`."
            ),
            user=interaction.user,
            guild_name=interaction.guild.name if interaction.guild else None,
            exc=None,
            bypass_cooldown=True,
        )
        await interaction.followup.send(
            f"**Submitted for Verification (`#{mem_id}`):**\n{verdict.reason}",
            ephemeral=True,
        )

    @app_commands.command(
        name="memory-search",
        description="Search verified temporary & permanent AIUB facts stored by the bot.",
    )
    @app_commands.describe(query="Keyword to search (leave empty to show latest verified AIUB facts).")
    async def memory_search(self, interaction: discord.Interaction, query: str | None = None) -> None:
        cleaned = (query or "").strip()
        if cleaned:
            rows = await self.bot.db.search_verified_memory(cleaned, limit=8)
        else:
            rows = await self.bot.db.list_aiub_memory(status="verified", limit=8)

        embed = discord.Embed(
            title="Verified AIUB Memory & Cache" + (f" — Query: `{cleaned}`" if cleaned else ""),
            color=AIUB_BLUE,
        )
        if not rows:
            embed.description = (
                "No verified AIUB memory entries matched your search yet.\n"
                "Use `/remember` to submit verifiable AIUB information."
            )
        else:
            for r in rows[:8]:
                scope_tag = "Permanent" if r["scope"] == "permanent" else f"Temp (until {r['expires_at']})"
                src = f"\n[Reference]({r['source_url']})" if r.get("source_url") else ""
                embed.add_field(
                    name=f"#{r['id']} • {r['topic']} ({scope_tag})"[:256],
                    value=f"{r['fact']}{src}"[:1024],
                    inline=False,
                )
        apply_aiub_branding(embed, footer_text="Only verified, non-expired AIUB facts appear here")
        await interaction.response.send_message(embed=embed, ephemeral=False)

    @app_commands.command(
        name="memory-review",
        description="[Admin] List pending AIUB memory submissions awaiting verification.",
    )
    @app_commands.default_permissions(manage_guild=True)
    async def memory_review(self, interaction: discord.Interaction) -> None:
        rows = await self.bot.db.list_aiub_memory(status="pending", limit=15)
        if not rows:
            await interaction.response.send_message("No pending AIUB memory submissions right now.", ephemeral=True)
            return

        embed = discord.Embed(title="Pending AIUB Memory Verification Queue", color=AIUB_BLUE)
        for r in rows[:10]:
            sub = r.get("submitted_by_name") or f"User {r.get('submitted_by')}"
            embed.add_field(
                name=f"#{r['id']} • {r['topic']} [{r['scope']}]"[:256],
                value=f"{r['fact']}\n*Submitted by:* {sub}"[:1024],
                inline=False,
            )
        apply_aiub_branding(embed, footer_text="Approve with /memory-approve or reject with /memory-reject")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(
        name="memory-approve",
        description="[Admin] Verify and approve a pending AIUB memory submission.",
    )
    @app_commands.describe(id="Memory ID number shown in /memory-review.", note="Optional verification note.")
    @app_commands.default_permissions(manage_guild=True)
    async def memory_approve(self, interaction: discord.Interaction, id: int, note: str = "Approved by admin") -> None:
        row = await self.bot.db.update_aiub_memory_status(id, "verified", interaction.user.id, note.strip()[:200])
        if row is None:
            await interaction.response.send_message(f"Memory entry `#{id}` was not found.", ephemeral=True)
            return
        if row.get("scope") == "permanent":
            await self._sync_permanent_seed_file()
        await interaction.response.send_message(
            f"Approved & verified memory **#{id}** (`{row['topic']}` — {row['scope']}).",
            ephemeral=True,
        )

    @app_commands.command(
        name="memory-reject",
        description="[Admin] Reject an unverified or inaccurate AIUB memory submission.",
    )
    @app_commands.describe(id="Memory ID number shown in /memory-review.", reason="Reason for rejection.")
    @app_commands.default_permissions(manage_guild=True)
    async def memory_reject(
        self,
        interaction: discord.Interaction,
        id: int,
        reason: str = "Could not be verified against official AIUB sources",
    ) -> None:
        row = await self.bot.db.update_aiub_memory_status(id, "rejected", interaction.user.id, reason.strip()[:200])
        if row is None:
            await interaction.response.send_message(f"Memory entry `#{id}` was not found.", ephemeral=True)
            return
        await interaction.response.send_message(
            f"Rejected memory **#{id}** (`{row['topic']}`).",
            ephemeral=True,
        )

    @app_commands.command(
        name="memory-delete",
        description="[Admin] Delete any AIUB memory entry by ID.",
    )
    @app_commands.describe(id="Memory ID to permanently delete.")
    @app_commands.default_permissions(manage_guild=True)
    async def memory_delete(self, interaction: discord.Interaction, id: int) -> None:
        deleted = await self.bot.db.delete_aiub_memory(id)
        if not deleted:
            await interaction.response.send_message(f"Memory entry `#{id}` was not found.", ephemeral=True)
            return
        await self._sync_permanent_seed_file()
        await interaction.response.send_message(f"Deleted AIUB memory entry **#{id}**.", ephemeral=True)


async def setup(bot: AIUBStudentBot) -> None:
    await bot.add_cog(MemoryCog(bot))
