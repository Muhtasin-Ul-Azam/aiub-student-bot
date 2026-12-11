"""High-resolution PNG Weekly Class Routine image generator for AIUB Student Bot (Zoro).

Renders a crisp, print-ready AIUB-branded timetable PNG entirely in memory (no temp files).
"""

from __future__ import annotations

import hashlib
import io
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from bot.branding import AIUB_LOGO_PATH

_ACCENT_PALETTE = (
    (0, 82, 165),    # AIUB Blue
    (14, 116, 144),  # Teal
    (79, 70, 229),   # Indigo
    (21, 128, 61),   # Emerald
    (180, 83, 9),    # Amber
    (157, 23, 77),   # Rose
    (109, 40, 217),  # Violet
    (3, 105, 161),   # Sky
)

_FONT_BOLD_CANDIDATES = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    r"C:\Windows\Fonts\segoeuib.ttf",
    r"C:\Windows\Fonts\arialbd.ttf",
)

_FONT_REG_CANDIDATES = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    r"C:\Windows\Fonts\segoeui.ttf",
    r"C:\Windows\Fonts\arial.ttf",
)


def _load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = _FONT_BOLD_CANDIDATES if bold else _FONT_REG_CANDIDATES
    for path in candidates:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def _course_accent(course_name: str) -> tuple[int, int, int]:
    digest = hashlib.sha256((course_name or "course").strip().lower().encode("utf-8")).digest()
    return _ACCENT_PALETTE[digest[0] % len(_ACCENT_PALETTE)]


def _truncate_text(draw: ImageDraw.ImageDraw, text: str, font: Any, max_width: int) -> str:
    if draw.textlength(text, font=font) <= max_width:
        return text
    ellipsis = "..."
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if draw.textlength(text[:mid] + ellipsis, font=font) <= max_width:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo] + ellipsis


def render_routine_png(
    grouped_days: list[tuple[str, list[dict[str, Any]]]],
    *,
    semester: str = "Current Semester",
    student_name: str = "AIUB Student",
) -> bytes:
    """Render a high-resolution AIUB Weekly Class Routine PNG and return its raw bytes."""
    width = 1440
    pad_x = 48
    header_h = 150
    day_header_h = 46
    card_h = 74
    card_gap = 12
    day_gap = 24
    footer_h = 56

    # Compute exact dynamic canvas height
    content_h = 32
    if not grouped_days:
        content_h += 140
    else:
        for _, items in grouped_days:
            content_h += day_header_h + 12 + len(items) * (card_h + card_gap) + day_gap

    height = max(560, header_h + content_h + footer_h)

    img = Image.new("RGB", (width, height), (241, 245, 249))  # Slate-100 background
    draw = ImageDraw.Draw(img)

    # Fonts
    f_title = _load_font(36, bold=True)
    f_sub = _load_font(19, bold=False)
    f_badge = _load_font(17, bold=True)
    f_day = _load_font(22, bold=True)
    f_course = _load_font(21, bold=True)
    f_meta = _load_font(17, bold=False)
    f_time = _load_font(18, bold=True)
    f_footer = _load_font(15, bold=False)

    # Top Header Banner (AIUB Deep Navy -> Blue vertical gradient)
    for y in range(header_h):
        ratio = y / max(header_h - 1, 1)
        r = int(7 + (0 - 7) * ratio)
        g = int(28 + (82 - 28) * ratio)
        b = int(68 + (165 - 68) * ratio)
        draw.line([(0, y), (width, y)], fill=(r, g, b))

    # Official AIUB logo circle in header
    text_x = pad_x
    if AIUB_LOGO_PATH.exists():
        try:
            logo = Image.open(AIUB_LOGO_PATH).convert("RGBA").resize((86, 86), Image.Resampling.LANCZOS)
            circle_bg = Image.new("RGBA", (96, 96), (255, 255, 255, 0))
            cdraw = ImageDraw.Draw(circle_bg)
            cdraw.ellipse((0, 0, 95, 95), fill=(255, 255, 255, 255))
            circle_bg.paste(logo, (5, 5), logo)
            img.paste(circle_bg, (pad_x, 27), circle_bg)
            text_x = pad_x + 116
        except Exception:
            pass

    total_classes = sum(len(items) for _, items in grouped_days)
    draw.text((text_x, 30), "WEEKLY CLASS ROUTINE", fill=(255, 255, 255), font=f_title)
    subtitle = f"{semester}  •  {student_name}  •  American International University-Bangladesh"
    draw.text(
        (text_x, 80),
        _truncate_text(draw, subtitle, f_sub, width - text_x - 240),
        fill=(219, 234, 254),
        font=f_sub,
    )

    # Summary pill on top-right
    pill_text = f"{total_classes} Class{'es' if total_classes != 1 else ''} / {len(grouped_days)} Day{'s' if len(grouped_days) != 1 else ''}"
    pill_w = int(draw.textlength(pill_text, font=f_badge)) + 36
    pill_x = width - pad_x - pill_w
    draw.rounded_rectangle((pill_x, 52, width - pad_x, 94), radius=21, fill=(255, 255, 255, 40), outline=(147, 197, 253), width=2)
    draw.text((pill_x + 18, 63), pill_text, fill=(255, 255, 255), font=f_badge)

    # Render each day section
    cursor_y = header_h + 28
    card_w = width - 2 * pad_x

    if not grouped_days:
        draw.rounded_rectangle(
            (pad_x, cursor_y, width - pad_x, cursor_y + 110),
            radius=14,
            fill=(255, 255, 255),
            outline=(203, 213, 225),
            width=2,
        )
        draw.text(
            (pad_x + 28, cursor_y + 42),
            "No classes scheduled yet. Use /routine to add your weekly courses!",
            fill=(71, 85, 105),
            font=f_course,
        )
    else:
        for day_label, items in grouped_days:
            # Day Header Strip
            draw.rounded_rectangle(
                (pad_x, cursor_y, width - pad_x, cursor_y + day_header_h),
                radius=10,
                fill=(15, 45, 102),
            )
            draw.text((pad_x + 20, cursor_y + 10), day_label.upper(), fill=(255, 255, 255), font=f_day)
            cnt_txt = f"{len(items)} slot{'s' if len(items) != 1 else ''}"
            cnt_w = int(draw.textlength(cnt_txt, font=f_meta))
            draw.text((width - pad_x - cnt_w - 20, cursor_y + 13), cnt_txt, fill=(191, 219, 254), font=f_meta)
            cursor_y += day_header_h + 12

            for cls in items:
                course = cls.get("course") or "Course"
                section = (cls.get("section") or "").strip()
                time_txt = (cls.get("time") or "TBA").strip()
                room = (cls.get("room") or "TBA").strip()
                accent = _course_accent(course)

                # Card body
                draw.rounded_rectangle(
                    (pad_x, cursor_y, width - pad_x, cursor_y + card_h),
                    radius=12,
                    fill=(255, 255, 255),
                    outline=(203, 213, 225),
                    width=2,
                )
                # Left color accent bar
                draw.rounded_rectangle(
                    (pad_x, cursor_y, pad_x + 12, cursor_y + card_h),
                    radius=6,
                    fill=accent,
                )

                # Time pill
                time_box_x = pad_x + 28
                time_box_w = 270
                draw.rounded_rectangle(
                    (time_box_x, cursor_y + 15, time_box_x + time_box_w, cursor_y + card_h - 15),
                    radius=8,
                    fill=(239, 246, 255),
                    outline=(191, 219, 254),
                    width=1,
                )
                t_disp = _truncate_text(draw, time_txt, f_time, time_box_w - 20)
                t_w = int(draw.textlength(t_disp, font=f_time))
                draw.text(
                    (time_box_x + (time_box_w - t_w) // 2, cursor_y + 26),
                    t_disp,
                    fill=(30, 58, 138),
                    font=f_time,
                )

                # Course Title (+ Section)
                course_x = time_box_x + time_box_w + 26
                room_box_w = 250
                max_course_w = card_w - (course_x - pad_x) - room_box_w - 36
                course_label = f"{course}  [{section}]" if section else course
                draw.text(
                    (course_x, cursor_y + 24),
                    _truncate_text(draw, course_label, f_course, max_course_w),
                    fill=(15, 23, 42),
                    font=f_course,
                )

                # Room Badge on right
                room_x = width - pad_x - room_box_w - 18
                draw.rounded_rectangle(
                    (room_x, cursor_y + 17, width - pad_x - 18, cursor_y + card_h - 17),
                    radius=8,
                    fill=(248, 250, 252),
                    outline=(203, 213, 225),
                    width=1,
                )
                room_label = _truncate_text(draw, f"Room: {room}", f_meta, room_box_w - 20)
                r_w = int(draw.textlength(room_label, font=f_meta))
                draw.text(
                    (room_x + (room_box_w - r_w) // 2, cursor_y + 27),
                    room_label,
                    fill=(51, 65, 85),
                    font=f_meta,
                )

                cursor_y += card_h + card_gap

            cursor_y += day_gap - card_gap

    # Footer
    footer_y = height - footer_h + 16
    draw.line([(pad_x, footer_y - 10), (width - pad_x, footer_y - 10)], fill=(203, 213, 225), width=1)
    footer_text = "Generated by AIUB Student Bot (Zoro)  •  Private Weekly Routine"
    draw.text((pad_x, footer_y), footer_text, fill=(100, 116, 139), font=f_footer)

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()
