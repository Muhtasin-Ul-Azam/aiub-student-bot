"""Admin-controlled AIUB Department & Course Sections with Persistent Guided Learning Hubs.

Admins decide which AIUB departments and courses to enable or disable in their server.
Each course channel gets a pinned Guided Learning Hub with persistent interactive buttons
(Course Roadmap, Guided Lesson, Practice Quiz, Ask a Doubt) powered by Gemini + AIUB KB.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

import discord
from discord import app_commands
from discord.ext import commands

from bot.branding import AIUB_BLUE, apply_aiub_branding
from bot.services.gemini_service import PrivacyViolationError

if TYPE_CHECKING:
    from bot.main import AIUBStudentBot

logger = logging.getLogger(__name__)

_CATALOG_PATH = Path(__file__).resolve().parent.parent.parent / "data" / "aiub_courses_catalog.json"
_SLUG_CLEAN_RE = re.compile(r"[^a-z0-9-]+")


def load_courses_catalog() -> dict[str, dict[str, Any]]:
    """Load the official AIUB department & course catalog JSON."""
    return json.loads(_CATALOG_PATH.read_text(encoding="utf-8"))


def slugify_course_name(name: str) -> str:
    raw = re.sub(r"[\s_/]+", "-", (name or "").strip().lower())
    cleaned = _SLUG_CLEAN_RE.sub("", raw).strip("-")
    return (cleaned or "aiub-course")[:90]


def find_course_by_slug(catalog: dict[str, dict[str, Any]], slug: str) -> tuple[str, dict[str, Any], dict[str, Any]] | None:
    target = slug.strip().lower()
    for dept_key, dept in catalog.items():
        for course in dept.get("courses", []):
            if course["slug"].lower() == target:
                return dept_key, dept, course
    return None


def build_guided_learning_view(slug: str) -> discord.ui.View:
    """Create a persistent stateless button bar for a course's Guided Learning Hub."""
    view = discord.ui.View(timeout=None)
    view.add_item(
        discord.ui.Button(
            label="Course Roadmap",
            emoji="📖",
            style=discord.ButtonStyle.primary,
            custom_id=f"guided:roadmap:{slug}"[:100],
        )
    )
    view.add_item(
        discord.ui.Button(
            label="Guided Lesson",
            emoji="🧠",
            style=discord.ButtonStyle.success,
            custom_id=f"guided:lesson:{slug}"[:100],
        )
    )
    view.add_item(
        discord.ui.Button(
            label="Practice Quiz",
            emoji="📝",
            style=discord.ButtonStyle.secondary,
            custom_id=f"guided:quiz:{slug}"[:100],
        )
    )
    view.add_item(
        discord.ui.Button(
            label="Ask a Doubt",
            emoji="❓",
            style=discord.ButtonStyle.secondary,
            custom_id=f"guided:ask:{slug}"[:100],
        )
    )
    return view


def build_course_hub_embed(dept_name: str, faculty: str, course: dict[str, Any]) -> discord.Embed:
    embed = discord.Embed(
        title=f"📚 {course['title']} ({course.get('code', 'AIUB')})",
        description=(
            f"**Faculty:** {faculty}  •  **Department:** {dept_name}\n"
            f"**Core Syllabus Topics:** {course.get('topics', 'Full AIUB course curriculum')}\n\n"
            "**Interactive Guided Learning Hub:**\n"
            "• Click **📖 Course Roadmap** for a topic-by-topic study plan.\n"
            "• Click **🧠 Guided Lesson** for a step-by-step interactive lesson on any topic.\n"
            "• Click **📝 Practice Quiz** for an AIUB midterm/final-style practice problem.\n"
            "• Click **❓ Ask a Doubt** (or mention **Zoro** in this channel) in English or Bangla."
        ),
        color=AIUB_BLUE,
    )
    apply_aiub_branding(
        embed,
        footer_text=f"Guided Learning • {course.get('code', 'AIUB')} • AIUB Student Bot (Zoro)",
        show_thumbnail=True,
    )
    return embed


class GuidedQuestionModal(discord.ui.Modal):
    """Modal for Guided Lesson topic selection or Ask a Doubt inside a course channel."""

    prompt_input = discord.ui.TextInput(
        label="Topic or Question (English / বাংলা)",
        style=discord.TextStyle.paragraph,
        placeholder="e.g., Explain Polymorphism with a Java example  OR  leave blank for Topic 1",
        max_length=500,
        required=False,
    )

    def __init__(self, cog: CoursesCog, mode: str, course_title: str, course_code: str, topics: str) -> None:
        modal_title = f"Guided Lesson — {course_title}" if mode == "lesson" else f"Ask a Doubt — {course_title}"
        super().__init__(title=modal_title[:45])
        self.cog = cog
        self.mode = mode
        self.course_title = course_title
        self.course_code = course_code
        self.topics = topics

    async def on_submit(self, interaction: discord.Interaction) -> None:
        user_text = str(self.prompt_input.value or "").strip()
        await interaction.response.defer(ephemeral=True, thinking=True)
        await self.cog.run_guided_ai_response(
            interaction=interaction,
            mode=self.mode,
            course_title=self.course_title,
            course_code=self.course_code,
            topics=self.topics,
            user_prompt=user_text,
        )


_DEPT_CHOICES = [
    app_commands.Choice(name="FST — CSE (Computer Science & Engg)", value="cse"),
    app_commands.Choice(name="FST — Data Science", value="data_science"),
    app_commands.Choice(name="FST — CNCS (Network & Cyber Security)", value="cncs"),
    app_commands.Choice(name="FE — EEE (Electrical & Electronic Engg)", value="eee"),
    app_commands.Choice(name="FE — CoE (Computer Engineering)", value="coe"),
    app_commands.Choice(name="FE — IPE (Industrial & Production Engg)", value="ipe"),
    app_commands.Choice(name="FE — Architecture (B.Arch)", value="arch"),
    app_commands.Choice(name="FE — Mechanical Engineering", value="me"),
    app_commands.Choice(name="FBA — BBA (Business Administration)", value="bba"),
    app_commands.Choice(name="FASS — English (BA / MA)", value="english"),
    app_commands.Choice(name="FASS — Law (LL.B / LL.M)", value="law"),
    app_commands.Choice(name="FASS — Economics (BSS)", value="economics"),
    app_commands.Choice(name="FASS — MMC (Media & Mass Comm.)", value="mmc"),
    app_commands.Choice(name="FHLS — Pharmacy (B.Pharm)", value="pharmacy"),
    app_commands.Choice(name="FHLS — Biochemistry & Molecular Biology", value="biochemistry"),
    app_commands.Choice(name="FHLS — Microbiology", value="microbiology"),
]


def _find_dept_categories(guild: discord.Guild, base_cat_name: str) -> list[discord.CategoryChannel]:
    """Return all categories belonging to a department (including '(Part 2)', '(Part 3)' overflow categories)."""
    base_low = base_cat_name.lower()
    return [
        c
        for c in guild.categories
        if c.name.lower() == base_low or c.name.lower().startswith(f"{base_low} (part ")
    ]


class CoursePermissionPickerView(discord.ui.View):
    """Paginated admin checklist supporting unlimited courses per department (50 courses/page, 25/menu)."""

    def __init__(
        self,
        cog: CoursesCog,
        guild: discord.Guild,
        dept: dict[str, Any],
        admin_id: int,
        existing_slugs: set[str],
        page: int = 0,
    ) -> None:
        super().__init__(timeout=600)
        self.cog = cog
        self.guild = guild
        self.dept = dept
        self.admin_id = admin_id
        self.all_courses: list[dict[str, Any]] = list(dept.get("courses", []))
        self.page_size = 50
        self.total_pages = max(1, (len(self.all_courses) + self.page_size - 1) // self.page_size)
        self.page = max(0, min(page, self.total_pages - 1))

        page_start = self.page * self.page_size
        page_courses = self.all_courses[page_start : page_start + self.page_size]
        chunks = [page_courses[i : i + 25] for i in range(0, len(page_courses), 25)]

        for chunk_idx, chunk in enumerate(chunks):
            start_n = page_start + chunk_idx * 25 + 1
            end_n = start_n + len(chunk) - 1
            options = [
                discord.SelectOption(
                    label=f"{c['title']}"[:100],
                    value=c["slug"][:100],
                    description=f"{c.get('code', 'AIUB')} — {c.get('topics', '')}"[:100],
                    default=(slugify_course_name(c["slug"]) in existing_slugs),
                )
                for c in chunk
            ]
            placeholder = (
                f"Permit courses {start_n}–{end_n} of {len(self.all_courses)}..."
                if len(self.all_courses) > 25
                else "Select which individual course sections to permit in this server..."
            )
            sel = discord.ui.Select(
                placeholder=placeholder,
                min_values=0,
                max_values=len(options),
                options=options,
                row=chunk_idx,
            )
            sel.callback = self._make_callback(sel, chunk)
            self.add_item(sel)

        if self.total_pages > 1:
            prev_btn = discord.ui.Button(
                label="◀ Prev Page",
                style=discord.ButtonStyle.secondary,
                disabled=(self.page == 0),
                row=2,
            )
            page_btn = discord.ui.Button(
                label=f"Page {self.page + 1} / {self.total_pages}",
                style=discord.ButtonStyle.secondary,
                disabled=True,
                row=2,
            )
            next_btn = discord.ui.Button(
                label="Next Page ▶",
                style=discord.ButtonStyle.secondary,
                disabled=(self.page >= self.total_pages - 1),
                row=2,
            )

            async def _go_page(interaction: discord.Interaction, delta: int) -> None:
                cats = _find_dept_categories(self.guild, self.dept["category_name"])
                cur_slugs = {ch.name.lower() for cat in cats for ch in cat.text_channels}
                new_view = CoursePermissionPickerView(
                    self.cog, self.guild, self.dept, self.admin_id, cur_slugs, page=self.page + delta
                )
                await interaction.response.edit_message(
                    content=(
                        f"**Admin Section Permission Control — {self.dept['name']} (`{self.dept['faculty']}`)**\n"
                        f"Currently active sections: **{len(cur_slugs)}** / **{len(self.all_courses)}** "
                        f"(Showing Page **{new_view.page + 1}/{new_view.total_pages}**).\n"
                        "Select the exact individual course sections you want to **permit** below:"
                    ),
                    view=new_view,
                )

            async def _on_prev(interaction: discord.Interaction) -> None:
                await _go_page(interaction, -1)

            async def _on_next(interaction: discord.Interaction) -> None:
                await _go_page(interaction, 1)

            prev_btn.callback = _on_prev
            next_btn.callback = _on_next
            self.add_item(prev_btn)
            self.add_item(page_btn)
            self.add_item(next_btn)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.admin_id:
            await interaction.response.send_message(
                "Only the server admin who opened this panel can change section permissions.",
                ephemeral=True,
            )
            return False
        return True

    def _make_callback(self, select: discord.ui.Select[Any], chunk: list[dict[str, Any]]):
        async def _on_select_change(interaction: discord.Interaction) -> None:
            await interaction.response.defer(ephemeral=True, thinking=True)
            selected_slugs = {slugify_course_name(v) for v in select.values}
            chunk_slugs = {slugify_course_name(c["slug"]) for c in chunk}
            guild = self.guild
            dept = self.dept
            cat_name = dept["category_name"]
            verified_role = discord.utils.find(lambda r: r.name.lower() == "verified aiub student", guild.roles)

            created, removed = 0, 0
            dept_cats = _find_dept_categories(guild, cat_name)

            # Remove unselected courses in this chunk across any part category
            for cat in list(dept_cats):
                for ch in list(cat.text_channels):
                    if ch.name.lower() in chunk_slugs and ch.name.lower() not in selected_slugs:
                        try:
                            await ch.delete(reason=f"Admin revoked course section #{ch.name}")
                            removed += 1
                            await asyncio.sleep(0.2)
                        except discord.HTTPException:
                            pass

            # Create newly permitted courses (automatically overflowing to Part 2/3 if a category hits 48 channels)
            for course in chunk:
                if slugify_course_name(course["slug"]) in selected_slugs:
                    try:
                        target_cat = await self.cog._get_writable_dept_category(guild, cat_name, verified_role, course["slug"])
                        _, was_created = await self.cog._create_course_channel_with_hub(
                            guild, target_cat, dept["name"], dept["faculty"], course, verified_role
                        )
                        if was_created:
                            created += 1
                        await asyncio.sleep(0.3)
                    except discord.HTTPException:
                        pass

            # Clean up any empty categories
            for cat in _find_dept_categories(guild, cat_name):
                if not cat.channels:
                    try:
                        await cat.delete(reason=f"Admin revoked all sections in {cat.name}")
                    except discord.HTTPException:
                        pass

            total_active = sum(len(c.text_channels) for c in _find_dept_categories(guild, cat_name))
            await interaction.followup.send(
                f"Updated **{dept['name']}** section permissions!\n"
                f"• Newly Created: **{created}** | Removed: **{removed}** | Total Active in Department: **{total_active}**\n"
                "• Every permitted section has its pinned **Guided Learning Hub** and is locked behind **`Verified AIUB Student`**.",
                ephemeral=True,
            )

        return _on_select_change


class CoursesCog(commands.Cog):
    """Admin-permitted AIUB department & course sections with Guided Learning hubs."""

    def __init__(self, bot: AIUBStudentBot) -> None:
        self.bot = bot
        self.catalog = load_courses_catalog()

    def _resolve_course_from_channel(self, channel: discord.abc.GuildChannel | None, slug: str) -> tuple[str, str, str]:
        """Return (course_title, course_code, topics) from catalog or fallback to channel topic."""
        found = find_course_by_slug(self.catalog, slug)
        if found is not None:
            _, _, course = found
            return course["title"], course.get("code", "AIUB"), course.get("topics", "")
        if isinstance(channel, discord.TextChannel):
            title = channel.name.replace("-", " ").title()
            topic = channel.topic or "AIUB course curriculum"
            return title, "AIUB", topic
        return slug.replace("-", " ").title(), "AIUB", "AIUB course curriculum"

    async def run_guided_ai_response(
        self,
        *,
        interaction: discord.Interaction,
        mode: str,
        course_title: str,
        course_code: str,
        topics: str,
        user_prompt: str = "",
    ) -> None:
        aiub_ctx = await self.bot.knowledge.build_context_for_query(f"{course_title} {course_code} {user_prompt}")
        if mode == "roadmap":
            question = (
                f"Create a clear, structured Guided Learning study roadmap for the AIUB course "
                f"'{course_title} ({course_code})'. Core syllabus topics: {topics}. "
                "Group into Week-by-Week / Module milestones (Midterm vs Final focus) with practical study tips."
            )
        elif mode == "lesson":
            focus = user_prompt or f"the foundational first topic of {course_title}"
            question = (
                f"Teach an interactive, step-by-step Guided Learning lesson for AIUB course '{course_title} ({course_code})' "
                f"focused on: {focus}. Syllabus reference: {topics}. "
                "Include: (1) intuitive explanation, (2) concrete worked example, and (3) a quick check-your-understanding question at the end."
            )
        elif mode == "quiz":
            question = (
                f"Generate 2 AIUB midterm/final-style practice questions for '{course_title} ({course_code})' "
                f"(covering topics from: {topics}). Give a short hint for each, and hide the worked answers inside Discord spoiler tags `||like this||`."
            )
        else:
            question = (
                f"A student in the AIUB course '{course_title} ({course_code})' (topics: {topics}) asks:\n"
                f"{user_prompt or 'Give me a quick overview of how to ace this course!'}\n"
                "Answer in Guided Learning style, matching the student's language and script (English, Bangla, or Romanized Bengali)."
            )

        try:
            reply = await self.bot.gemini.ask_tutor(
                question=question,
                topic=f"{course_code} — {course_title}",
                step_by_step=(mode != "quiz"),
                aiub_context=aiub_ctx,
            )
        except PrivacyViolationError as exc:
            await interaction.followup.send(f"Privacy protection: {exc}", ephemeral=True)
            return
        except Exception as exc:
            logger.exception("Guided Learning error for %s", course_title)
            await self.bot.owner_notifier.notify_problem(
                source=f"Guided Learning ({course_title})",
                summary=f"Failed to generate guided learning response ({mode}).",
                user=interaction.user,
                guild_name=interaction.guild.name if interaction.guild else None,
                exc=exc,
            )
            await interaction.followup.send(
                "Oops! Couldn't generate that guided lesson right now—I've notified my creator.",
                ephemeral=True,
            )
            return

        header = f"**📚 Guided Learning — {course_title} ({course_code})**\n\n"
        full_text = header + reply
        if len(full_text) <= 2000:
            await interaction.followup.send(full_text, ephemeral=True)
        else:
            await interaction.followup.send(full_text[:1990] + "…", ephemeral=True)

    @commands.Cog.listener()
    async def on_interaction(self, interaction: discord.Interaction) -> None:
        """Handle persistent Guided Learning Hub buttons across restarts."""
        if interaction.type != discord.InteractionType.component:
            return
        data = interaction.data or {}
        cid = str(data.get("custom_id") or "")
        if not cid.startswith("guided:"):
            return

        parts = cid.split(":", 2)
        if len(parts) != 3:
            return
        _, mode, slug = parts
        course_title, course_code, topics = self._resolve_course_from_channel(
            interaction.channel if isinstance(interaction.channel, discord.abc.GuildChannel) else None,
            slug,
        )

        if mode in ("lesson", "ask"):
            await interaction.response.send_modal(
                GuidedQuestionModal(self, mode, course_title, course_code, topics)
            )
            return

        await interaction.response.defer(ephemeral=True, thinking=True)
        await self.run_guided_ai_response(
            interaction=interaction,
            mode=mode,
            course_title=course_title,
            course_code=course_code,
            topics=topics,
        )

    async def _get_writable_dept_category(
        self,
        guild: discord.Guild,
        base_cat_name: str,
        verified_role: discord.Role | None,
        course_slug: str = "",
    ) -> discord.CategoryChannel:
        """Return existing category holding course_slug, or a department category with < 48 channels (auto Part 2/3)."""
        cats = _find_dept_categories(guild, base_cat_name)
        slug_low = slugify_course_name(course_slug) if course_slug else ""
        if slug_low:
            for cat in cats:
                if any(c.name.lower() == slug_low for c in cat.text_channels):
                    return cat
        for cat in cats:
            if len(cat.channels) < 48:
                return cat

        part_num = len(cats) + 1
        new_name = base_cat_name if part_num == 1 else f"{base_cat_name} (Part {part_num})"
        overwrites: dict[discord.Role | discord.Member, discord.PermissionOverwrite] = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False, send_messages=False),
        }
        if verified_role is not None:
            overwrites[verified_role] = discord.PermissionOverwrite(
                view_channel=True, send_messages=True, read_message_history=True
            )
        if guild.me is not None:
            overwrites[guild.me] = discord.PermissionOverwrite(
                view_channel=True, send_messages=True, embed_links=True, manage_channels=True, manage_messages=True
            )
        return await guild.create_category(name=new_name, overwrites=overwrites, reason=f"AIUB department {base_cat_name}")

    async def _create_course_channel_with_hub(
        self,
        guild: discord.Guild,
        category: discord.CategoryChannel,
        dept_name: str,
        faculty: str,
        course: dict[str, Any],
        verified_role: discord.Role | None,
    ) -> tuple[discord.TextChannel, bool]:
        slug = slugify_course_name(course["slug"])
        existing = discord.utils.find(lambda c: c.name.lower() == slug, category.text_channels)
        created = False
        if existing is None:
            overwrites: dict[discord.Role | discord.Member, discord.PermissionOverwrite] = {
                guild.default_role: discord.PermissionOverwrite(view_channel=False, send_messages=False),
            }
            if verified_role is not None:
                overwrites[verified_role] = discord.PermissionOverwrite(
                    view_channel=True,
                    send_messages=True,
                    read_message_history=True,
                )
            if guild.me is not None:
                overwrites[guild.me] = discord.PermissionOverwrite(
                    view_channel=True,
                    send_messages=True,
                    embed_links=True,
                    manage_messages=True,
                )
            existing = await guild.create_text_channel(
                name=slug,
                category=category,
                overwrites=overwrites,
                topic=f"Guided Learning • {course.get('code', 'AIUB')} {course['title']} — {course.get('topics', '')}"[:1024],
                reason=f"AIUB Guided Learning course section ({dept_name})",
            )
            created = True

        # Post & pin the Guided Learning Hub if not already pinned
        already_pinned = False
        try:
            pins = await existing.pins()
            if self.bot.user and any(p.author.id == self.bot.user.id and p.embeds for p in pins):
                already_pinned = True
        except discord.HTTPException:
            pass

        if not already_pinned:
            embed = build_course_hub_embed(dept_name, faculty, course)
            view = build_guided_learning_view(slug)
            msg = await existing.send(embed=embed, view=view)
            try:
                await msg.pin(reason="Pin AIUB Guided Learning Hub")
            except discord.HTTPException:
                pass

        return existing, created

    @app_commands.command(
        name="setup-courses",
        description="[Admin] Enable or disable an AIUB department's Guided Learning course sections.",
    )
    @app_commands.describe(
        department="Select which AIUB department to permit or remove in this server.",
        action="Enable (create course channels + Guided Learning hubs) or Disable (remove).",
    )
    @app_commands.choices(
        department=_DEPT_CHOICES,
        action=[
            app_commands.Choice(name="Choose Individual Course Sections (Admin Permit)", value="pick"),
            app_commands.Choice(name="Enable All Courses in Department", value="enable"),
            app_commands.Choice(name="Disable / Remove Entire Department", value="disable"),
        ],
    )
    @app_commands.default_permissions(manage_guild=True)
    async def setup_courses(
        self,
        interaction: discord.Interaction,
        department: app_commands.Choice[str],
        action: app_commands.Choice[str],
    ) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("This command can only be used inside a server.", ephemeral=True)
            return

        me = interaction.guild.me
        if me is None or not me.guild_permissions.manage_channels:
            await interaction.response.send_message(
                "I need the **Manage Channels** permission to create or remove department course sections.",
                ephemeral=True,
            )
            return

        dept = self.catalog.get(department.value)
        if not dept:
            await interaction.response.send_message("Unknown AIUB department.", ephemeral=True)
            return

        guild = interaction.guild
        cat_name = dept["category_name"]
        dept_cats = _find_dept_categories(guild, cat_name)

        if action.value == "pick":
            existing_slugs = {c.name.lower() for cat in dept_cats for c in cat.text_channels}
            view = CoursePermissionPickerView(self, guild, dept, interaction.user.id, existing_slugs, page=0)
            await interaction.response.send_message(
                f"**Admin Section Permission Control — {dept['name']} (`{dept['faculty']}`)**\n"
                f"Currently active sections: **{len(existing_slugs)}** / **{len(dept.get('courses', []))}**"
                + (f" (Page **1/{view.total_pages}**)" if view.total_pages > 1 else "")
                + ".\nSelect the exact individual course sections you want to **permit** in this server below (unchecked courses will be removed):",
                view=view,
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True, thinking=True)

        if action.value == "disable":
            if not dept_cats:
                await interaction.followup.send(
                    f"**{dept['name']}** is not currently enabled in this server.",
                    ephemeral=True,
                )
                return
            removed = 0
            for cat in list(dept_cats):
                for ch in list(cat.channels):
                    try:
                        await ch.delete(reason=f"Admin disabled AIUB department {dept['name']}")
                        removed += 1
                        await asyncio.sleep(0.2)
                    except discord.HTTPException:
                        pass
                try:
                    await cat.delete(reason=f"Admin disabled AIUB department {dept['name']}")
                except discord.HTTPException:
                    pass
            await interaction.followup.send(
                f"Disabled **{dept['name']}** and removed **{removed}** course section(s) from this server.",
                ephemeral=True,
            )
            return

        # Enable department: create category (+ Part 2/3 overflow if > 48 courses) & all course sections
        verified_role = discord.utils.find(lambda r: r.name.lower() == "verified aiub student", guild.roles)
        created_count = 0
        total_count = 0
        for course in dept.get("courses", []):
            try:
                target_cat = await self._get_writable_dept_category(guild, cat_name, verified_role, course["slug"])
                _, was_created = await self._create_course_channel_with_hub(
                    guild,
                    target_cat,
                    dept["name"],
                    dept["faculty"],
                    course,
                    verified_role,
                )
                total_count += 1
                if was_created:
                    created_count += 1
                await asyncio.sleep(0.35)
            except discord.HTTPException:
                logger.warning("Could not create course channel %s in guild %s", course["slug"], guild.name)

        await interaction.followup.send(
            f"Enabled **{dept['name']}** (`{dept['faculty']}`)!\n"
            f"• Category: **`{cat_name}`** (auto-split into Part 2/3 if > 48 channels)\n"
            f"• Course Sections Ready: **{total_count}** (**{created_count}** newly created) — each pinned with an interactive **Guided Learning Hub**!\n"
            f"• Access: Locked behind **`Verified AIUB Student`**.\n"
            "*(Use `/setup-courses action:Choose Individual Course Sections` to pick specific courses, or `Disable` to remove!)*",
            ephemeral=True,
        )

    @app_commands.command(
        name="course-add",
        description="[Admin] Add any custom AIUB course channel with a Guided Learning Hub.",
    )
    @app_commands.describe(
        department="Department category where this course belongs.",
        course_title="Course name (e.g., Computer Graphics or Business Law).",
        course_code="Optional AIUB course code (e.g., CSC 4118).",
        topics="Optional syllabus topics for Guided Learning.",
    )
    @app_commands.choices(department=_DEPT_CHOICES)
    @app_commands.default_permissions(manage_guild=True)
    async def course_add(
        self,
        interaction: discord.Interaction,
        department: app_commands.Choice[str],
        course_title: str,
        course_code: str | None = None,
        topics: str | None = None,
    ) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("This command can only be used inside a server.", ephemeral=True)
            return

        dept = self.catalog.get(department.value)
        if not dept:
            await interaction.response.send_message("Unknown AIUB department.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True, thinking=True)
        guild = interaction.guild
        verified_role = discord.utils.find(lambda r: r.name.lower() == "verified aiub student", guild.roles)
        category = discord.utils.find(lambda c: c.name.lower() == dept["category_name"].lower(), guild.categories)
        if category is None:
            cat_overwrites: dict[discord.Role | discord.Member, discord.PermissionOverwrite] = {
                guild.default_role: discord.PermissionOverwrite(view_channel=False, send_messages=False),
            }
            if verified_role is not None:
                cat_overwrites[verified_role] = discord.PermissionOverwrite(view_channel=True, send_messages=True)
            category = await guild.create_category(name=dept["category_name"], overwrites=cat_overwrites)

        course = {
            "slug": slugify_course_name(course_title),
            "code": (course_code or dept["faculty"]).strip()[:20],
            "title": course_title.strip()[:100],
            "topics": (topics or f"Full AIUB syllabus and concepts for {course_title.strip()}").strip()[:400],
        }
        chan, _ = await self._create_course_channel_with_hub(
            guild, category, dept["name"], dept["faculty"], course, verified_role
        )
        await interaction.followup.send(
            f"Created Guided Learning course section {chan.mention} under **`{category.name}`**!",
            ephemeral=True,
        )


async def setup(bot: AIUBStudentBot) -> None:
    await bot.add_cog(CoursesCog(bot))
