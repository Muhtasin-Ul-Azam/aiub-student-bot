"""Shared AIUB Student Bot visual branding helpers (official AIUB logo & colors)."""

from __future__ import annotations

from pathlib import Path

import discord

AIUB_BLUE = discord.Color.from_rgb(0, 74, 153)
AIUB_LOGO_URL = "https://www.aiub.edu/Files/Templates/NewAIUB/assets/img/aiub144_144.png"
AIUB_LOGO_PATH = Path(__file__).resolve().parent.parent / "assets" / "aiub_logo.png"

# Runtime override populated with the bot's Discord CDN avatar URL in on_ready()
# so Discord embeds never hit broken external proxy links.
_runtime_logo_url: str | None = None


def set_runtime_logo_url(url: str | None) -> None:
    """Set the Discord-CDN-hosted AIUB logo URL once the bot logs in."""
    global _runtime_logo_url
    _runtime_logo_url = url.strip() if url else None


def get_logo_url() -> str:
    return _runtime_logo_url or AIUB_LOGO_URL


def apply_aiub_branding(
    embed: discord.Embed,
    *,
    footer_text: str | None = None,
    show_thumbnail: bool = False,
) -> discord.Embed:
    """Attach the official AIUB logo and branding to any Discord embed."""
    logo = get_logo_url()
    embed.set_author(
        name="AIUB Student Bot",
        url="https://www.aiub.edu",
        icon_url=logo,
    )
    if show_thumbnail:
        embed.set_thumbnail(url=logo)
    if footer_text:
        embed.set_footer(text=footer_text, icon_url=logo)
    return embed


def truncate_lines(lines: list[str], max_chars: int = 1024, overflow_suffix: str = "\n… (more items omitted)") -> str:
    """Join lines without exceeding Discord's field character limit or cutting mid-markdown."""
    if not lines:
        return ""
    out: list[str] = []
    total = 0
    budget = max_chars - len(overflow_suffix)
    for line in lines:
        extra = len(line) + (1 if out else 0)
        if total + extra > budget:
            if not out:
                return line[: max_chars - 1] + "…"
            return "\n".join(out) + overflow_suffix
        out.append(line)
        total += extra
    return "\n".join(out)
