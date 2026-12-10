"""Local parsers for exam seat plans, student grade reports, and class schedules.

All uploaded bytes are parsed in memory (using BytesIO) so original student files
are never persisted to disk.
"""

from __future__ import annotations

import csv
import io
import json
import re
from typing import Any

import openpyxl
import pdfplumber

from bot.services.privacy import extract_student_ids, normalize_student_id

_ID_RANGE_RE = re.compile(
    r"(\d{2}\s*[-–—]\s*\d{5}\s*[-–—]\s*[1-3])\s*(?:to|–|—|-|~)\s*(\d{2}\s*[-–—]\s*\d{5}\s*[-–—]\s*[1-3])",
    re.IGNORECASE,
)

_GRADE_LINE_RE = re.compile(
    r"(?P<code>[A-Z]{2,4}\s?\d{4})\s*[-–:|]?\s*(?P<title>.+?)\s+"
    r"(?P<grade>A\+|A|B\+|B|C\+|C|D\+|D|F|W|I|UW)\b",
    re.IGNORECASE,
)

_CGPA_RE = re.compile(r"(?i)\bcgpa\s*[:=]?\s*([0-4](?:\.\d{1,2})?)")


def _clean(val: Any) -> str:
    if val is None:
        return ""
    return " ".join(str(val).strip().split())


def _find_col(headers: list[str], candidates: tuple[str, ...]) -> int | None:
    """Match column headers accurately using exact -> word-boundary -> safe-substring precedence."""
    lowered = [_clean(h).lower() for h in headers]

    # Pass 1: exact match
    for cand in candidates:
        for idx, h in enumerate(lowered):
            if h == cand:
                return idx

    # Pass 2: whole-word / token match (avoids 'id' matching 'building' or 'cr' matching 'description')
    for cand in candidates:
        pattern = re.compile(rf"(?:^|[\s_\-/]){re.escape(cand)}(?:$|[\s_\-/])")
        for idx, h in enumerate(lowered):
            if pattern.search(h):
                return idx

    # Pass 3: substring match ONLY for longer, unambiguous keywords (len >= 4)
    for cand in candidates:
        if len(cand) < 4:
            continue
        for idx, h in enumerate(lowered):
            if cand in h:
                return idx

    return None


# ==============================================================================
# Exam Seat Plan Parsers (CSV, XLSX, PDF)
# ==============================================================================


def parse_seat_plan_bytes(filename: str, data: bytes) -> list[dict[str, Any]]:
    """Parse an official exam seat plan from CSV, XLSX, or PDF bytes."""
    lower = filename.lower()
    try:
        if lower.endswith(".csv"):
            return _parse_seat_plan_csv(data)
        if lower.endswith(".xlsx") or lower.endswith(".xlsm"):
            return _parse_seat_plan_xlsx(data)
        if lower.endswith(".pdf"):
            return _parse_seat_plan_pdf(data)
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError(f"Could not read `{filename}` (file may be corrupted or password-protected): {exc}") from exc

    raise ValueError("Unsupported file format. Please upload a .pdf, .xlsx, or .csv file.")


def _normalize_seat_table(headers: list[str], rows: list[list[str]]) -> list[dict[str, Any]]:
    col_sid = _find_col(headers, ("student id", "student_id", "id range", "id_range", "id"))
    col_start = _find_col(headers, ("start id", "start_id", "from id", "id start", "from"))
    col_end = _find_col(headers, ("end id", "end_id", "to id", "id end", "to"))
    col_course = _find_col(headers, ("course", "course code", "subject", "code"))
    col_date = _find_col(headers, ("exam date", "date"))
    col_time = _find_col(headers, ("time slot", "time", "slot"))
    col_building = _find_col(headers, ("building", "annex", "campus", "block"))
    col_room = _find_col(headers, ("room", "room no", "hall", "lab"))
    col_seat = _find_col(headers, ("seat number", "seat no", "seat", "bench", "column"))

    parsed: list[dict[str, Any]] = []
    for raw in rows:
        cells = [_clean(c) for c in raw]
        if not any(cells):
            continue

        def get_cell(idx: int | None) -> str:
            if idx is None or idx >= len(cells):
                return ""
            return cells[idx]

        student_id: str | None = None
        id_range_start: str | None = None
        id_range_end: str | None = None
        is_ambiguous = False

        if col_start is not None and col_end is not None:
            s_val = normalize_student_id(get_cell(col_start))
            e_val = normalize_student_id(get_cell(col_end))
            if s_val and e_val:
                id_range_start, id_range_end = s_val, e_val
            else:
                is_ambiguous = True
        elif col_sid is not None:
            sid_text = get_cell(col_sid)
            range_match = _ID_RANGE_RE.search(sid_text)
            if range_match:
                id_range_start = normalize_student_id(range_match.group(1))
                id_range_end = normalize_student_id(range_match.group(2))
                if not (id_range_start and id_range_end):
                    is_ambiguous = True
            else:
                single = normalize_student_id(sid_text)
                if single:
                    student_id = single
                else:
                    ids_found = extract_student_ids(sid_text)
                    if len(ids_found) == 1:
                        student_id = ids_found[0]
                    elif len(ids_found) == 2:
                        id_range_start, id_range_end = ids_found[0], ids_found[1]
                    else:
                        is_ambiguous = True
        else:
            joined = " ".join(cells)
            range_match = _ID_RANGE_RE.search(joined)
            if range_match:
                id_range_start = normalize_student_id(range_match.group(1))
                id_range_end = normalize_student_id(range_match.group(2))
            else:
                ids_found = extract_student_ids(joined)
                if len(ids_found) == 1:
                    student_id = ids_found[0]
                else:
                    is_ambiguous = True

        course = get_cell(col_course) or "Unknown Course"
        exam_date = get_cell(col_date) or "TBA"
        time_slot = get_cell(col_time) or "TBA"
        building = get_cell(col_building) or "TBA"
        room = get_cell(col_room) or "TBA"
        seat_raw = get_cell(col_seat)
        seat_number = seat_raw if seat_raw and seat_raw.lower() not in ("n/a", "none", "-", "tba", "null") else None

        if room == "TBA" or course == "Unknown Course":
            is_ambiguous = True

        parsed.append(
            {
                "student_id": student_id,
                "id_range_start": id_range_start,
                "id_range_end": id_range_end,
                "course": course,
                "exam_date": exam_date,
                "time_slot": time_slot,
                "building": building,
                "room": room,
                "seat_number": seat_number,
                "is_ambiguous": is_ambiguous,
                "raw_row": " | ".join(cells)[:500],
            }
        )

    return parsed


def _parse_seat_plan_csv(data: bytes) -> list[dict[str, Any]]:
    text = data.decode("utf-8-sig", errors="replace")
    reader = [r for r in csv.reader(io.StringIO(text)) if any(_clean(c) for c in r)]
    if len(reader) < 2:
        return []
    return _normalize_seat_table(reader[0], reader[1:])


def _parse_seat_plan_xlsx(data: bytes) -> list[dict[str, Any]]:
    wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    all_rows: list[dict[str, Any]] = []
    try:
        for sheet in wb.worksheets:
            raw_rows = [list(r) for r in sheet.iter_rows(values_only=True)]
            non_empty = [r for r in raw_rows if any(_clean(c) for c in r)]
            if len(non_empty) < 2:
                continue
            headers = [_clean(c) for c in non_empty[0]]
            body = [[_clean(c) for c in r] for r in non_empty[1:]]
            all_rows.extend(_normalize_seat_table(headers, body))
    finally:
        wb.close()
    return all_rows


def _parse_seat_plan_pdf(data: bytes) -> list[dict[str, Any]]:
    all_rows: list[dict[str, Any]] = []
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        for page in pdf.pages:
            tables = page.extract_tables() or []
            if tables:
                for table in tables:
                    cleaned = [[_clean(c) for c in r] for r in table if r and any(_clean(c) for c in r)]
                    if len(cleaned) >= 2:
                        all_rows.extend(_normalize_seat_table(cleaned[0], cleaned[1:]))
            else:
                text = page.extract_text() or ""
                for line in text.splitlines():
                    line_clean = _clean(line)
                    if not line_clean:
                        continue
                    range_match = _ID_RANGE_RE.search(line_clean)
                    ids = extract_student_ids(line_clean)
                    if range_match or ids:
                        all_rows.append(
                            {
                                "student_id": ids[0] if (ids and not range_match and len(ids) == 1) else None,
                                "id_range_start": normalize_student_id(range_match.group(1)) if range_match else None,
                                "id_range_end": normalize_student_id(range_match.group(2)) if range_match else None,
                                "course": "Needs Review",
                                "exam_date": "TBA",
                                "time_slot": "TBA",
                                "building": "TBA",
                                "room": "TBA",
                                "seat_number": None,
                                "is_ambiguous": True,
                                "raw_row": line_clean[:500],
                            }
                        )
    return all_rows


# ==============================================================================
# Student Grade Report & Class Schedule Parsers (Local, In-Memory Only)
# ==============================================================================


def parse_grades_bytes(filename: str, data: bytes) -> dict[str, Any]:
    """Parse a student-uploaded grade report (CSV, XLSX, JSON, or PDF) in memory."""
    lower = filename.lower()
    courses: list[dict[str, str]] = []
    cgpa: str | None = None

    try:
        if lower.endswith(".json"):
            obj = json.loads(data.decode("utf-8-sig"))
            if not isinstance(obj, dict):
                raise ValueError("JSON grade report must be an object with a 'courses' list.")
            cgpa = str(obj.get("cgpa")) if obj.get("cgpa") is not None else None
            raw_courses = obj.get("courses", [])
            if not isinstance(raw_courses, list):
                raise ValueError("'courses' in JSON grade report must be a list.")
            for item in raw_courses:
                if not isinstance(item, dict):
                    continue
                courses.append(
                    {
                        "code": _clean(item.get("code", "")),
                        "title": _clean(item.get("title", "")),
                        "credits": _clean(item.get("credits", "")),
                        "grade": _clean(item.get("grade", "")),
                    }
                )
            return {"cgpa": cgpa, "courses": courses}

        if lower.endswith(".csv"):
            rows = list(csv.reader(io.StringIO(data.decode("utf-8-sig", errors="replace"))))
            return _extract_grades_from_table(rows)

        if lower.endswith(".xlsx") or lower.endswith(".xlsm"):
            wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
            try:
                sheet = wb.active
                rows = [[_clean(c) for c in r] for r in sheet.iter_rows(values_only=True)]
            finally:
                wb.close()
            return _extract_grades_from_table(rows)

        if lower.endswith(".pdf"):
            with pdfplumber.open(io.BytesIO(data)) as pdf:
                full_text_parts: list[str] = []
                for page in pdf.pages:
                    full_text_parts.append(page.extract_text() or "")
                    for table in page.extract_tables() or []:
                        extracted = _extract_grades_from_table(table)
                        if extracted["cgpa"] and not cgpa:
                            cgpa = extracted["cgpa"]
                        courses.extend(extracted["courses"])
                full_text = "\n".join(full_text_parts)

            if not cgpa:
                cgpa_match = _CGPA_RE.search(full_text)
                if cgpa_match:
                    cgpa = cgpa_match.group(1)

            if not courses:
                for line in full_text.splitlines():
                    m = _GRADE_LINE_RE.search(line)
                    if m:
                        courses.append(
                            {
                                "code": _clean(m.group("code")).upper(),
                                "title": _clean(m.group("title")),
                                "credits": "",
                                "grade": _clean(m.group("grade")).upper(),
                            }
                        )
            return {"cgpa": cgpa, "courses": courses}
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError(f"Could not read `{filename}`: {exc}") from exc

    raise ValueError("Unsupported file format. Upload .csv, .xlsx, .pdf, or .json.")


def _extract_grades_from_table(rows: list[list[Any]]) -> dict[str, Any]:
    non_empty = [[_clean(c) for c in r] for r in rows if any(_clean(c) for c in r)]
    if len(non_empty) < 2:
        return {"cgpa": None, "courses": []}

    headers = non_empty[0]
    col_code = _find_col(headers, ("course code", "course_code", "course id", "code"))
    col_title = _find_col(headers, ("course title", "course name", "title", "course"))
    col_credits = _find_col(headers, ("credits", "credit", "cr"))
    col_grade = _find_col(headers, ("grade", "letter grade", "letter", "result"))

    courses: list[dict[str, str]] = []
    cgpa: str | None = None
    for row in non_empty[1:]:
        joined = " ".join(row)
        if cgpa is None:
            m = _CGPA_RE.search(joined)
            if m:
                cgpa = m.group(1)
                continue

        def get(idx: int | None) -> str:
            return row[idx] if (idx is not None and idx < len(row)) else ""

        code = get(col_code)
        title = get(col_title)
        grade = get(col_grade)
        if not (code or title) or not grade:
            continue
        courses.append(
            {
                "code": code,
                "title": title,
                "credits": get(col_credits),
                "grade": grade,
            }
        )
    return {"cgpa": cgpa, "courses": courses}


def parse_schedule_bytes(filename: str, data: bytes) -> dict[str, Any]:
    """Parse a student-uploaded class schedule (CSV, XLSX, JSON, or PDF) in memory."""
    lower = filename.lower()
    try:
        if lower.endswith(".json"):
            obj = json.loads(data.decode("utf-8-sig"))
            if isinstance(obj, dict):
                classes = obj.get("classes", [])
            elif isinstance(obj, list):
                classes = obj
            else:
                raise ValueError("JSON schedule must be an object with 'classes' or a list.")
            return {
                "classes": [
                    {
                        "course": _clean(c.get("course", "")),
                        "section": _clean(c.get("section", "")),
                        "day": _clean(c.get("day", "")),
                        "time": _clean(c.get("time", "")),
                        "room": _clean(c.get("room", "")),
                    }
                    for c in classes
                    if isinstance(c, dict) and _clean(c.get("course", ""))
                ]
            }

        if lower.endswith(".csv"):
            rows = list(csv.reader(io.StringIO(data.decode("utf-8-sig", errors="replace"))))
            return _extract_schedule_from_table(rows)

        if lower.endswith(".xlsx") or lower.endswith(".xlsm"):
            wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
            try:
                sheet = wb.active
                rows = [[_clean(c) for c in r] for r in sheet.iter_rows(values_only=True)]
            finally:
                wb.close()
            return _extract_schedule_from_table(rows)

        if lower.endswith(".pdf"):
            classes_out: list[dict[str, str]] = []
            with pdfplumber.open(io.BytesIO(data)) as pdf:
                for page in pdf.pages:
                    for table in page.extract_tables() or []:
                        extracted = _extract_schedule_from_table(table)
                        classes_out.extend(extracted["classes"])
            return {"classes": classes_out}
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError(f"Could not read `{filename}`: {exc}") from exc

    raise ValueError("Unsupported file format. Upload .csv, .xlsx, .pdf, or .json.")


def _extract_schedule_from_table(rows: list[list[Any]]) -> dict[str, Any]:
    non_empty = [[_clean(c) for c in r] for r in rows if any(_clean(c) for c in r)]
    if len(non_empty) < 2:
        return {"classes": []}

    headers = non_empty[0]
    col_course = _find_col(headers, ("course", "course title", "subject", "title"))
    col_section = _find_col(headers, ("section", "sec"))
    col_day = _find_col(headers, ("day", "days", "weekday"))
    col_time = _find_col(headers, ("time", "time slot", "slot"))
    col_room = _find_col(headers, ("room", "room no", "lab", "building"))

    classes: list[dict[str, str]] = []
    for row in non_empty[1:]:
        def get(idx: int | None) -> str:
            return row[idx] if (idx is not None and idx < len(row)) else ""

        course = get(col_course)
        if not course:
            continue
        classes.append(
            {
                "course": course,
                "section": get(col_section),
                "day": get(col_day),
                "time": get(col_time),
                "room": get(col_room),
            }
        )
    return {"classes": classes}
