"""Academic Class Routine (Laser Print Edition) PNG generator for AIUB Student Bot (Zoro).

Renders a crisp, print-ready A4-style Weekly Timetable Matrix + Course & Classroom Directory
in high resolution entirely in memory (no temp files).
"""

from __future__ import annotations

import datetime as dt
import io
import re
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

_DAY_ORDER = {
    "sunday": 0,
    "monday": 1,
    "tuesday": 2,
    "wednesday": 3,
    "thursday": 4,
    "friday": 5,
    "saturday": 6,
}

_DAY_SHORT = {
    "Sunday": "Sun",
    "Monday": "Mon",
    "Tuesday": "Tue",
    "Wednesday": "Wed",
    "Thursday": "Thu",
    "Friday": "Fri",
    "Saturday": "Sat",
}

_TIME_TOKEN_RE = re.compile(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b", re.IGNORECASE)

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


def _parse_start_minutes(time_str: str) -> int:
    matches = list(_TIME_TOKEN_RE.finditer(time_str or ""))
    if not matches:
        return 9999
    m = matches[0]
    hour = int(m.group(1))
    minute = int(m.group(2) or "0")
    ampm = (m.group(3) or "").lower()
    if not ampm and len(matches) >= 2:
        ampm = (matches[1].group(3) or "").lower()
    if ampm == "pm" and hour < 12:
        hour += 12
    elif ampm == "am" and hour == 12:
        hour = 0
    return hour * 60 + minute


def _detect_session_type(cls: dict[str, Any]) -> str:
    explicit = (cls.get("type") or "").strip()
    if explicit:
        return explicit
    course = (cls.get("course") or "").lower()
    room = (cls.get("room") or "").lower()
    if "lab" in course or "lab" in room or room.startswith("ds02") or room.startswith("de01") or room.startswith("dn02"):
        return "Lab"
    return "Theory"


def _split_time_for_axis(time_str: str) -> tuple[str, str]:
    """Turn '08:00 AM - 09:30 AM' into ('08:00 AM', 'to 09:30 AM')."""
    cleaned = (time_str or "TBA").strip()
    parts = re.split(r"\s*[-–—]\s*|\s+to\s+", cleaned, maxsplit=1, flags=re.IGNORECASE)
    if len(parts) == 2:
        return parts[0].strip(), f"to {parts[1].strip()}"
    return cleaned, ""


def _wrap_text(draw: ImageDraw.ImageDraw, text: str, font: Any, max_width: int, max_lines: int = 2) -> list[str]:
    words = (text or "").split()
    if not words:
        return [""]
    lines: list[str] = []
    cur = words[0]
    for w in words[1:]:
        test = f"{cur} {w}"
        if draw.textlength(test, font=font) <= max_width:
            cur = test
        else:
            lines.append(cur)
            cur = w
            if len(lines) == max_lines - 1:
                break
    remaining_idx = sum(len(l.split()) for l in lines)
    tail = " ".join(words[remaining_idx:])
    if tail:
        while draw.textlength(tail, font=font) > max_width and len(tail) > 4:
            tail = tail[:-4].rstrip() + "..."
        lines.append(tail)
    return lines[:max_lines]


def _truncate(draw: ImageDraw.ImageDraw, text: str, font: Any, max_width: int) -> str:
    if draw.textlength(text, font=font) <= max_width:
        return text
    s = text
    while len(s) > 3 and draw.textlength(s + "...", font=font) > max_width:
        s = s[:-1]
    return s.rstrip() + "..."


def render_routine_png(
    grouped_days: list[tuple[str, list[dict[str, Any]]]],
    *,
    semester: str = "Current Semester",
    student_name: str = "AIUB Student",
) -> bytes:
    """Render an Academic Class Routine (Weekly Timetable Matrix + Course & Classroom Directory) PNG."""
    # Flatten all sessions
    all_sessions: list[dict[str, Any]] = []
    for day_name, items in grouped_days:
        for cls in items:
            entry = dict(cls)
            entry["day"] = day_name
            entry["session_type"] = _detect_session_type(entry)
            all_sessions.append(entry)

    # Determine teaching-cycle day columns (at least Sunday..Wednesday if empty, else cover min..max day or used days)
    used_days = sorted(
        {s["day"] for s in all_sessions},
        key=lambda d: _DAY_ORDER.get(d.lower(), 99),
    )
    if not used_days:
        day_cols = ["Sunday", "Monday", "Tuesday", "Wednesday"]
    else:
        # Include continuous Sunday..Wednesday core if student uses standard AIUB Sun-Wed/Thu days
        min_idx = min(_DAY_ORDER.get(d.lower(), 0) for d in used_days)
        max_idx = max(_DAY_ORDER.get(d.lower(), 3) for d in used_days)
        idx_to_name = {0: "Sunday", 1: "Monday", 2: "Tuesday", 3: "Wednesday", 4: "Thursday", 5: "Friday", 6: "Saturday"}
        if max_idx <= 4 and min_idx == 0:
            day_cols = [idx_to_name[i] for i in range(0, max(3, max_idx) + 1)]
        else:
            day_cols = used_days

    # Group sessions into chronological time-slot rows (merge slots with identical start minute if close)
    slot_groups: dict[int, list[dict[str, Any]]] = {}
    for s in all_sessions:
        start_m = _parse_start_minutes(s.get("time", ""))
        slot_groups.setdefault(start_m, []).append(s)

    sorted_start_keys = sorted(slot_groups.keys())
    time_rows: list[tuple[str, dict[str, list[dict[str, Any]]]]] = []
    for start_m in sorted_start_keys:
        sess_list = slot_groups[start_m]
        unique_times = list(dict.fromkeys((s.get("time") or "TBA").strip() for s in sess_list))
        if len(unique_times) == 1:
            row_label = unique_times[0]
        else:
            # e.g., 12:40 PM - 2:40 PM and 12:40 PM - 3:00 PM -> "12:40 PM to 2:40 / 3:00 PM"
            first_start, _ = _split_time_for_axis(unique_times[0])
            ends = [(_split_time_for_axis(t)[1].removeprefix("to ").strip() or t) for t in unique_times]
            row_label = f"{first_start} to {' / '.join(ends[:2])}"
        by_day: dict[str, list[dict[str, Any]]] = {}
        for s in sess_list:
            by_day.setdefault(s["day"], []).append(s)
        time_rows.append((row_label, by_day))

    # Build Course & Classroom Directory rows
    dir_map: dict[str, dict[str, Any]] = {}
    for s in all_sessions:
        base_course = (s.get("course") or "Course").strip()
        key = base_course.lower()
        rec = dir_map.setdefault(
            key,
            {
                "course": base_course,
                "types": [],
                "section": (s.get("section") or "-").strip() or "-",
                "sessions": [],
                "rooms": [],
            },
        )
        stype = s["session_type"]
        if stype not in rec["types"]:
            rec["types"].append(stype)
        if rec["section"] == "-" and s.get("section"):
            rec["section"] = s["section"].strip()
        rec["sessions"].append((s["day"], (s.get("time") or "TBA").strip(), stype))
        room_val = (s.get("room") or "TBA").strip()
        if (room_val, stype) not in rec["rooms"]:
            rec["rooms"].append((room_val, stype))

    directory_rows = list(dir_map.values())

    # Canvas geometry (A4 crisp portrait print look)
    width = 1654
    margin_x = 84
    table_w = width - 2 * margin_x
    header_top = 64

    # Fonts
    f_h1 = _load_font(44, bold=True)
    f_sub = _load_font(20, bold=False)
    f_pill = _load_font(17, bold=True)
    f_sec_title = _load_font(22, bold=True)
    f_sec_right = _load_font(16, bold=True)
    f_th = _load_font(18, bold=True)
    f_time_b = _load_font(18, bold=True)
    f_time_s = _load_font(16, bold=False)
    f_cell_course = _load_font(19, bold=True)
    f_cell_tag = _load_font(14, bold=True)
    f_cell_time = _load_font(15, bold=True)
    f_dir_course = _load_font(18, bold=True)
    f_dir_txt = _load_font(17, bold=False)
    f_dir_sec = _load_font(17, bold=True)
    f_footer = _load_font(16, bold=True)

    # Dynamic height calculation
    matrix_header_h = 54
    row_h = 152
    matrix_h = matrix_header_h + max(1, len(time_rows)) * row_h

    dir_header_h = 48
    dir_row_heights: list[int] = []
    for drow in directory_rows:
        unique_rooms = list(dict.fromkeys(r for r, _ in drow["rooms"]))
        dir_row_heights.append(88 if len(unique_rooms) >= 2 else 66)
    dir_h = dir_header_h + (sum(dir_row_heights) if dir_row_heights else 70)

    top_block_h = 205
    mid_gap = 68
    bottom_footer_h = 120
    height = max(2100, top_block_h + matrix_h + mid_gap + dir_h + bottom_footer_h)

    # Colors (Monochrome Laser Print Edition)
    WHITE = (255, 255, 255)
    BLACK = (15, 15, 15)
    DARK_GRAY = (55, 65, 81)
    MUTED_GRAY = (115, 115, 115)
    LIGHT_BG = (243, 244, 246)
    BORDER_LIGHT = (180, 180, 180)

    img = Image.new("RGB", (width, height), WHITE)
    draw = ImageDraw.Draw(img)

    # ---- TOP HEADER ----
    draw.text((margin_x, header_top), "ACADEMIC CLASS ROUTINE", fill=BLACK, font=f_h1)
    day_span = f"{day_cols[0]} through {day_cols[-1]}" if len(day_cols) > 1 else day_cols[0]
    subtitle = f"Weekly Class Timetable  •  {day_span} Academic Sessions  •  {semester}"
    draw.text(
        (margin_x, header_top + 54),
        _truncate(draw, subtitle, f_sub, table_w - 520),
        fill=DARK_GRAY,
        font=f_sub,
    )

    # Top-right badges: [ROUTINE MASTER]  [N COURSES • M SESSIONS]
    stats_txt = f"{len(directory_rows)} COURSES  •  {len(all_sessions)} SESSIONS"
    stats_w = int(draw.textlength(stats_txt, font=f_pill)) + 34
    master_txt = "ROUTINE MASTER"
    master_w = int(draw.textlength(master_txt, font=f_pill)) + 34

    bx2 = width - margin_x
    bx1 = bx2 - stats_w
    by1, by2 = header_top + 38, header_top + 78
    draw.rounded_rectangle((bx1, by1, bx2, by2), radius=5, fill=WHITE, outline=BLACK, width=2)
    draw.text((bx1 + 17, by1 + 10), stats_txt, fill=BLACK, font=f_pill)

    mx2 = bx1 - 14
    mx1 = mx2 - master_w
    draw.rounded_rectangle((mx1, by1, mx2, by2), radius=5, fill=BLACK)
    draw.text((mx1 + 17, by1 + 10), master_txt, fill=WHITE, font=f_pill)

    # Thick top divider line
    y = header_top + 100
    draw.line([(margin_x, y), (width - margin_x, y)], fill=BLACK, width=4)

    # ---- SECTION 1: WEEKLY TIMETABLE MATRIX ----
    y += 22
    draw.text((margin_x, y), "WEEKLY TIMETABLE MATRIX", fill=BLACK, font=f_sec_title)
    cycle_txt = f"{len(day_cols)}-DAY TEACHING CYCLE"
    cw = int(draw.textlength(cycle_txt, font=f_sec_right))
    draw.text((width - margin_x - cw, y + 5), cycle_txt, fill=DARK_GRAY, font=f_sec_right)
    y += 34
    draw.line([(margin_x, y), (width - margin_x, y)], fill=BLACK, width=2)
    y += 14

    time_col_w = 215
    day_col_w = (table_w - time_col_w) // len(day_cols)
    col_xs = [margin_x, margin_x + time_col_w]
    for i in range(1, len(day_cols)):
        col_xs.append(col_xs[-1] + day_col_w)
    col_xs.append(width - margin_x)

    # Matrix Header Row
    draw.rectangle((margin_x, y, width - margin_x, y + matrix_header_h), fill=BLACK)
    headers = ["TIME SLOT", *[d.upper() for d in day_cols]]
    for i, htxt in enumerate(headers):
        cx1, cx2 = col_xs[i], col_xs[i + 1]
        tw = int(draw.textlength(htxt, font=f_th))
        draw.text((cx1 + (cx2 - cx1 - tw) // 2, y + 16), htxt, fill=WHITE, font=f_th)

    y_cursor = y + matrix_header_h

    if not time_rows:
        draw.rectangle((margin_x, y_cursor, width - margin_x, y_cursor + row_h), fill=WHITE, outline=BLACK, width=2)
        empty_msg = "No classes added yet — click Add Course to build your weekly routine."
        tw = int(draw.textlength(empty_msg, font=f_cell_course))
        draw.text((margin_x + (table_w - tw) // 2, y_cursor + 60), empty_msg, fill=MUTED_GRAY, font=f_cell_course)
        y_cursor += row_h
    else:
        for row_label, by_day in time_rows:
            r_y1, r_y2 = y_cursor, y_cursor + row_h
            # Time slot cell (light gray)
            draw.rectangle((col_xs[0], r_y1, col_xs[1], r_y2), fill=LIGHT_BG, outline=BLACK, width=2)
            t1, t2 = _split_time_for_axis(row_label)
            t1w = int(draw.textlength(t1, font=f_time_b))
            draw.text((col_xs[0] + (time_col_w - t1w) // 2, r_y1 + (46 if t2 else 62)), t1, fill=BLACK, font=f_time_b)
            if t2:
                t2_disp = _truncate(draw, t2, f_time_s, time_col_w - 18)
                t2w = int(draw.textlength(t2_disp, font=f_time_s))
                draw.text((col_xs[0] + (time_col_w - t2w) // 2, r_y1 + 76), t2_disp, fill=DARK_GRAY, font=f_time_s)

            # Day cells
            for di, day_name in enumerate(day_cols):
                cx1, cx2 = col_xs[di + 1], col_xs[di + 2]
                draw.rectangle((cx1, r_y1, cx2, r_y2), fill=WHITE, outline=BLACK, width=2)
                entries = by_day.get(day_name, [])
                if not entries:
                    dash = "—"
                    dw = int(draw.textlength(dash, font=f_h1))
                    draw.text((cx1 + (cx2 - cx1 - dw) // 2, r_y1 + 52), dash, fill=BORDER_LIGHT, font=f_h1)
                    continue

                # Inner crisp bordered card
                cls = entries[0]
                pad = 10
                ix1, iy1, ix2, iy2 = cx1 + pad, r_y1 + pad, cx2 - pad, r_y2 - pad
                draw.rounded_rectangle((ix1, iy1, ix2, iy2), radius=4, fill=WHITE, outline=BLACK, width=2)

                inner_w = ix2 - ix1 - 22
                course_lines = _wrap_text(draw, cls.get("course") or "Course", f_cell_course, inner_w, max_lines=2)
                ty = iy1 + 10
                for line in course_lines:
                    draw.text((ix1 + 11, ty), line, fill=BLACK, font=f_cell_course)
                    ty += 23

                # Middle badges row: [THEORY • SEC H]   [3105]
                badge_y = iy1 + 60
                sec_val = (cls.get("section") or "").strip()
                stype_up = cls["session_type"].upper()
                tag_txt = f"{stype_up} • SEC {sec_val}" if sec_val else stype_up
                room_txt = (cls.get("room") or "TBA").strip()

                room_w = max(68, int(draw.textlength(room_txt, font=f_cell_tag)) + 20)
                room_x2 = ix2 - 10
                room_x1 = room_x2 - room_w
                draw.rounded_rectangle((room_x1, badge_y, room_x2, badge_y + 28), radius=4, fill=BLACK)
                rw_txt = int(draw.textlength(room_txt, font=f_cell_tag))
                draw.text((room_x1 + (room_w - rw_txt) // 2, badge_y + 6), room_txt, fill=WHITE, font=f_cell_tag)

                tag_max_w = max(70, room_x1 - (ix1 + 11) - 8)
                tag_disp = _truncate(draw, tag_txt, f_cell_tag, tag_max_w - 14)
                tag_w = min(tag_max_w, int(draw.textlength(tag_disp, font=f_cell_tag)) + 16)
                draw.rounded_rectangle((ix1 + 11, badge_y, ix1 + 11 + tag_w, badge_y + 28), radius=4, fill=WHITE, outline=BLACK, width=2)
                draw.text((ix1 + 19, badge_y + 6), tag_disp, fill=BLACK, font=f_cell_tag)

                # Bottom time text
                exact_time = _truncate(draw, (cls.get("time") or "TBA").replace("-", "–"), f_cell_time, inner_w)
                draw.text((ix1 + 11, iy2 - 26), exact_time, fill=DARK_GRAY, font=f_cell_time)

            y_cursor += row_h

    # Outer crisp border around matrix
    draw.rectangle((margin_x, y, width - margin_x, y_cursor), outline=BLACK, width=3)

    # ---- SECTION 2: COURSE & CLASSROOM DIRECTORY ----
    y_dir = y_cursor + 34
    draw.text((margin_x, y_dir), "COURSE & CLASSROOM DIRECTORY", fill=BLACK, font=f_sec_title)
    key_txt = "CLASSROOM, TIMING & SECTION KEY"
    kw = int(draw.textlength(key_txt, font=f_sec_right))
    draw.text((width - margin_x - kw, y_dir + 5), key_txt, fill=DARK_GRAY, font=f_sec_right)
    y_dir += 34
    draw.line([(margin_x, y_dir), (width - margin_x, y_dir)], fill=BLACK, width=2)
    y_dir += 14

    # 5 columns: COURSE TITLE | TYPE | SEC | CLASS TIMINGS & DAYS | ROOM NO.
    d_widths = [540, 170, 95, 455, table_w - (540 + 170 + 95 + 455)]
    d_xs = [margin_x]
    for w in d_widths:
        d_xs.append(d_xs[-1] + w)

    draw.rectangle((margin_x, y_dir, width - margin_x, y_dir + dir_header_h), fill=BLACK)
    d_headers = ["COURSE TITLE", "TYPE", "SEC", "CLASS TIMINGS & DAYS", "ROOM NO."]
    for i, htxt in enumerate(d_headers):
        draw.text((d_xs[i] + 16, y_dir + 14), htxt, fill=WHITE, font=f_th)

    dy = y_dir + dir_header_h
    for idx, drow in enumerate(directory_rows):
        rh = dir_row_heights[idx]
        draw.rectangle((margin_x, dy, width - margin_x, dy + rh), fill=WHITE, outline=BLACK, width=2)
        for col_x in d_xs[1:-1]:
            draw.line([(col_x, dy), (col_x, dy + rh)], fill=BORDER_LIGHT, width=1)

        # Col 0: Course Title
        c_lines = _wrap_text(draw, drow["course"], f_dir_course, d_widths[0] - 28, max_lines=2)
        cy = dy + (14 if len(c_lines) == 2 else (rh - 22) // 2)
        for line in c_lines:
            draw.text((d_xs[0] + 16, cy), line, fill=BLACK, font=f_dir_course)
            cy += 24

        # Col 1: Type
        type_str = " & ".join(drow["types"]) if drow["types"] else "Theory"
        draw.text((d_xs[1] + 16, dy + (rh - 20) // 2), type_str, fill=DARK_GRAY, font=f_dir_txt)

        # Col 2: Sec boxed
        sec_str = drow["section"][:4]
        sw = max(36, int(draw.textlength(sec_str, font=f_dir_sec)) + 16)
        sx = d_xs[2] + (d_widths[2] - sw) // 2
        sy = dy + (rh - 34) // 2
        draw.rounded_rectangle((sx, sy, sx + sw, sy + 34), radius=4, fill=WHITE, outline=BLACK, width=2)
        stw = int(draw.textlength(sec_str, font=f_dir_sec))
        draw.text((sx + (sw - stw) // 2, sy + 7), sec_str, fill=BLACK, font=f_dir_sec)

        # Col 3: Class Timings & Days (group identical times cleanly)
        by_time: dict[tuple[str, str], list[str]] = {}
        for day_name, t_str, stype in drow["sessions"]:
            by_time.setdefault((t_str, stype), []).append(_DAY_SHORT.get(day_name, day_name[:3]))
        timing_lines: list[str] = []
        multi_type = len(drow["types"]) > 1
        for (t_str, stype), dlist in by_time.items():
            days_joined = ", ".join(dict.fromkeys(dlist))
            suffix = f" ({stype})" if multi_type else ""
            timing_lines.append(f"{days_joined} • {t_str.replace('-', '–')}{suffix}")
        ty = dy + (14 if len(timing_lines) > 1 else (rh - 20) // 2)
        for tline in timing_lines[:2]:
            draw.text((d_xs[3] + 16, ty), _truncate(draw, tline, f_dir_txt, d_widths[3] - 26), fill=BLACK, font=f_dir_txt)
            ty += 26

        # Col 4: Room No. (solid black pills)
        unique_rooms = list(dict.fromkeys(drow["rooms"]))[:2]
        ry = dy + (12 if len(unique_rooms) > 1 else (rh - 30) // 2)
        for room_val, stype in unique_rooms:
            rw = max(76, int(draw.textlength(room_val, font=f_pill)) + 24)
            draw.rounded_rectangle((d_xs[4] + 16, ry, d_xs[4] + 16 + rw, ry + 30), radius=4, fill=BLACK)
            rtw = int(draw.textlength(room_val, font=f_pill))
            draw.text((d_xs[4] + 16 + (rw - rtw) // 2, ry + 6), room_val, fill=WHITE, font=f_pill)
            if len(unique_rooms) > 1:
                lbl = "(Th)" if stype == "Theory" else "(Lab)"
                draw.text((d_xs[4] + 24 + rw, ry + 6), lbl, fill=DARK_GRAY, font=f_dir_txt)
            ry += 34

        dy += rh

    draw.rectangle((margin_x, y_dir, width - margin_x, dy), outline=BLACK, width=3)

    # ---- FOOTER ----
    footer_y = height - 76
    draw.line([(margin_x, footer_y - 16), (width - margin_x, footer_y - 16)], fill=BLACK, width=2)
    today_str = dt.datetime.now().strftime("%B %d, %Y")
    left_f = f"Official Academic Routine  •  {student_name}  •  Generated: {today_str}"
    right_f = "AIUB Student Bot (Zoro)  •  Laser Print Edition  •  Page 1 of 1"
    draw.text((margin_x, footer_y), left_f, fill=BLACK, font=f_footer)
    rfw = int(draw.textlength(right_f, font=f_footer))
    draw.text((width - margin_x - rfw, footer_y), right_f, fill=BLACK, font=f_footer)

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()
