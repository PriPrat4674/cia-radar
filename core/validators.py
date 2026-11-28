"""Input checks built on regular expressions (the `re` module)."""
import datetime as dt
import re


class ValidationError(ValueError):
    """Raised when something the user typed cannot be accepted."""


# MCA411-2, STA407-2, CPCG368A, HED
SUBJECT_CODE = re.compile(r"^[A-Z]{2,5}(\d{3}[A-Z]?(-\d)?)?$")
# 25-11-2026, 25/11/2026, optionally followed by 23:59
DATE_TEXT = re.compile(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})(?:\s+(?:at\s+)?(\d{1,2})[:.](\d{2}))?")
TASK_TYPES = ["CIA 1", "CIA 2", "CIA 3", "Lab", "Assignment", "Homework"]
TYPE_WORDS = [
    (re.compile(r"\bcia\s*-?\s*1\b", re.I), "CIA 1"),
    (re.compile(r"\bcia\s*-?\s*2\b|\bmid\s*-?\s*term\b", re.I), "CIA 2"),
    (re.compile(r"\bcia\s*-?\s*3\b", re.I), "CIA 3"),
    (re.compile(r"\blab\b", re.I), "Lab"),
    (re.compile(r"\bhome\s*work\b", re.I), "Homework"),
]


def check_subject_code(code: str) -> str:
    code = (code or "").strip().upper()
    if code and not SUBJECT_CODE.match(code):
        raise ValidationError(f"'{code}' is not a valid subject code. Expected something like MCA411-2.")
    return code


def check_name(text: str, what: str = "Name") -> str:
    text = re.sub(r"\s+", " ", (text or "")).strip()
    if not text:
        raise ValidationError(f"{what} cannot be empty.")
    return text


def parse_due(text: str):
    """Find a date (and optional time) inside free text. Returns a datetime or None."""
    m = DATE_TEXT.search(text or "")
    if not m:
        return None
    day, month, year = int(m.group(1)), int(m.group(2)), int(m.group(3))
    hour, minute = (int(m.group(4)), int(m.group(5))) if m.group(4) else (23, 59)
    try:
        return dt.datetime(year, month, day, hour, minute)
    except ValueError as exc:
        raise ValidationError(f"'{m.group(0)}' is not a real date.") from exc


def parse_quick_task(text: str, subjects: dict) -> dict:
    """Turn 'PP Lab 10 due 25-11-2026 23:59' into a task.

    `subjects` maps an abbreviation or name (lower case) to a subject id.
    """
    text = check_name(text, "Task text")
    due = parse_due(text)
    subject_id = None
    # Longest alias first, so 'dsa lab' wins over 'dsa'.
    for alias in sorted(subjects, key=len, reverse=True):
        if re.search(rf"(?<![A-Za-z]){re.escape(alias)}(?![A-Za-z])", text, re.I):
            subject_id = subjects[alias]
            text = re.sub(rf"(?<![A-Za-z]){re.escape(alias)}(?![A-Za-z])", "", text, count=1, flags=re.I)
            break
    if subject_id is None:
        raise ValidationError("Could not find a subject. Start with its short name, e.g. 'PP Lab 10 due 25-11-2026'.")
    task_type = "Assignment"
    for pattern, name in TYPE_WORDS:
        if pattern.search(text):
            task_type = name
            break
    title = DATE_TEXT.sub("", text)
    title = re.sub(r"\b(due|by|on|for)\b\s*$", "", title.strip(), flags=re.I)
    title = re.sub(r"\s+", " ", title).strip(" -:,")
    return {"subject_id": subject_id, "title": check_name(title, "Task title"), "task_type": task_type, "due_at": due}
