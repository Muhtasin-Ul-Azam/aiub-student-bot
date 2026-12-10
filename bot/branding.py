"""Shared AIUB Student Bot visual branding helpers (official AIUB logo & colors)."""

from __future__ import annotations

from pathlib import Path

import discord

AIUB_BLUE = discord.Color.from_rgb(0, 74, 153)
AIUB_LOGO_URL = "https://www.aiub.edu/Files/Templates/NewAIUB/assets/img/aiub144_144.png"
AIUB_LOGO_PATH = Path(__file__).resolve().parent.parent / "assets" / "aiub_logo.png"


def apply_aiub_branding(
    embed: discord.Embed,
    *,
    footer_text: str | None = None,
    show_thumbnail: bool = False,
) -> discord.Embed:
    """Attach the official AIUB logo and branding to any Discord embed."""
    embed.set_author(
        name="AIUB Student Bot",
        url="https://www.aiub.edu",
        icon_url=AIUB_LOGO_URL,
    )
    if show_thumbnail:
        embed.set_thumbnail(url=AIUB_LOGO_URL)
    if footer_text:
        embed.set_footer(text=footer_text, icon_url=AIUB_LOGO_URL)
    return embed


def truncate_lines(lines: list[str], max_chars: int = 1024, overflow_suffix: str = "\n… (more items omitted)") -> str:
    """Join lines without exceeding Discord's field character limit or cutting mid-markdown."""
    if not lines:
        return ""
    out: list[str] = []
    total = 0
    budget = max_chars - len(overflow_suffix)
    for idx, line in enumerate(lines):
        extra = len(line) + (1 if out else 0)
        if total + extra > budget:
            if not out:
                return line[: max_chars - 1] + "…"
            return "\n".join(out) + overflow_suffix
        out.append(line)
        total += extra
    return "\n".join(out)
