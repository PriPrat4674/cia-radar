"""Imports the assignments dataset (Assignments_Dataset.xlsx) in two steps.

1. plan_import() reads the file and works out, row by row, what would happen:
   a new task, an update to a task already in the app, no change, or a problem.
   Nothing is written. The app shows this plan as a preview.
2. apply_import() writes the plan. Tasks already in the app (same trimester,
   subject and title) are updated automatically; empty cells in the file never
   erase what the app already has.
"""
import datetime as dt
import re

import pandas as pd

from .db import Database
from .timeutil import as_date, as_datetime, as_time
from .validators import TASK_TYPES

SHEET = "Assignments"
COLUMNS = ["Trimester", "Subject", "Title", "Type", "Assigned date", "Assigned time", "Due date", "Due time",
           "Submitted date", "Submitted time", "Marks", "Max marks", "Notes"]
# A date without a time gets these, and the preview says so.
DEFAULT_TIME = {"assigned": dt.time(0, 0), "due": dt.time(23, 59), "submitted": dt.time(23, 59)}
FIELDS = ["task_type", "assigned_at", "due_at", "completed", "completed_at", "marks", "max_marks"]


class AssignmentFileError(ValueError):
    """The file is not the assignments dataset, or a column is missing."""


def normalise_title(text) -> str:
    """'Lab  5 ', 'lab5' and 'Lab-5' match: lower case, letters and digits only."""
    return re.sub(r"[^a-z0-9]", "", str(text or "").lower())


def _blank(value) -> bool:
    return value is None or (isinstance(value, float) and pd.isna(value)) or (isinstance(value, str) and not value.strip()) \
        or value is pd.NaT


def _when(day, time, kind, notes):
    """Combine a date cell and a time cell. Returns None when there is no date."""
    d = None if _blank(day) else as_date(day)
    if d is None:
        if not _blank(time):
            notes.append(f"{kind} time given without a date (ignored)")
        return None
    t = None if _blank(time) else as_time(time)
    if t is None:
        t = DEFAULT_TIME[kind]
        notes.append(f"no {kind} time, {t:%H:%M} used")
    return dt.datetime.combine(d, t)


def read_assignments(source) -> pd.DataFrame:
    try:
        book = pd.read_excel(source, sheet_name=None)
    except Exception as exc:
        raise AssignmentFileError("This file could not be opened as an Excel workbook (.xlsx).") from exc
    if SHEET not in book:
        if "Trimesters" in book:
            raise AssignmentFileError("This is the main dataset workbook. Upload it in the 'Main dataset workbook' "
                                      "box further down instead.")
        raise AssignmentFileError("This doesn't look like the assignments file (Assignments_Dataset.xlsx): "
                                  f"it has no '{SHEET}' sheet.")
    frame = book[SHEET]
    missing = [c for c in COLUMNS[:4] if c not in frame.columns]
    if missing:
        raise AssignmentFileError("The Assignments sheet is missing the column(s) " + ", ".join(missing) +
                                  ". Check that the headings in the first row were not renamed.")
    for col in COLUMNS:
        if col not in frame.columns:
            frame[col] = None
    frame = frame.dropna(how="all", subset=COLUMNS[:12])
    frame.index = frame.index + 2          # spreadsheet row numbers, for messages
    return frame


def plan_import(db: Database, source) -> pd.DataFrame:
    """Work out what each row of the file would do. Writes nothing."""
    frame = read_assignments(source)
    trimesters = {r["name"]: int(r["id"]) for _, r in db.table("trimesters").iterrows()}
    subjects = db.query("SELECT id, trimester_id, name FROM subjects")
    subject_id = {(int(r["trimester_id"]), str(r["name"]).strip().upper()): int(r["id"]) for _, r in subjects.iterrows()}
    tasks = db.query("SELECT * FROM tasks")
    existing = {(int(r["trimester_id"]), int(r["subject_id"]), normalise_title(r["title"])): r for _, r in tasks.iterrows()}

    rows, seen = [], set()
    for row_no, r in frame.iterrows():
        notes, problems = [], []
        tri = "" if _blank(r["Trimester"]) else str(r["Trimester"]).strip()
        subject = "" if _blank(r["Subject"]) else str(r["Subject"]).strip()
        title = r["Title"]
        task_type = None if _blank(r["Type"]) else str(r["Type"]).strip()
        if tri not in trimesters:
            problems.append(f"trimester '{tri}' is not in the app")
        tid = trimesters.get(tri)
        sid = subject_id.get((tid, subject.upper())) if tid else None
        if tid and not subject:
            problems.append("no subject")
        elif tid and sid is None:
            problems.append(f"subject '{subject}' is not in {tri}")
        if _blank(title):
            problems.append("no title")
        if task_type and task_type not in TASK_TYPES:
            problems.append(f"type '{task_type}' is not one of {', '.join(TASK_TYPES)}")
        assigned = _when(r["Assigned date"], r["Assigned time"], "assigned", notes)
        due = _when(r["Due date"], r["Due time"], "due", notes)
        submitted = _when(r["Submitted date"], r["Submitted time"], "submitted", notes)
        if assigned and due and due <= assigned:
            problems.append("due before it was assigned")
        if assigned and submitted and submitted < assigned:
            problems.append("submitted before it was assigned")
        marks = None if _blank(r["Marks"]) else float(r["Marks"])
        top = None if _blank(r["Max marks"]) else float(r["Max marks"])
        if marks is not None and (top is None or top <= 0 or not 0 <= marks <= top):
            problems.append("marks must be between 0 and the maximum marks")
        key = (tid, sid, normalise_title(title))
        if not problems and key in seen:
            problems.append("same task appears twice in the file")
        seen.add(key)

        new = {"task_type": task_type, "assigned_at": assigned, "due_at": due,
               "completed": 1 if submitted else None, "completed_at": submitted, "marks": marks, "max_marks": top}
        action, changes, task_id = "Problem", "", None
        if not problems:
            old = existing.get(key)
            if old is None:
                action = "Add"
                new["task_type"] = new["task_type"] or "Assignment"
                new["completed"] = new["completed"] or 0
            else:
                task_id = int(old["id"])
                # Only fill in what the file has; never blank out what the app already knows.
                diff = {f: v for f, v in new.items() if v is not None and not _equal(v, old[f])}
                new = diff
                action = "Update" if diff else "No change"
                changes = ", ".join(_LABEL[f] for f in diff)
        rows.append({"row": row_no, "action": action, "trimester": tri, "subject": subject, "title": title,
                     "trimester_id": tid, "subject_id": sid, "task_id": task_id, "values": new,
                     "changes": changes, "notes": "; ".join(problems or notes)})
    return pd.DataFrame(rows, columns=["row", "action", "trimester", "subject", "title", "trimester_id", "subject_id",
                                       "task_id", "values", "changes", "notes"])


_LABEL = {"task_type": "type", "assigned_at": "assigned", "due_at": "due", "completed": "done",
          "completed_at": "submitted", "marks": "marks", "max_marks": "max marks"}


def _equal(new, old) -> bool:
    if old is None or (not isinstance(old, str) and pd.isna(old)):
        return False
    if isinstance(new, dt.datetime):
        return as_datetime(old) == new
    if isinstance(new, (int, float)):
        return abs(float(new) - float(old)) < 1e-9
    return new == old


def apply_import(db: Database, plan: pd.DataFrame) -> dict:
    """Write the 'Add' and 'Update' rows of a plan. Returns counts."""
    added = updated = 0
    for _, p in plan.iterrows():
        if p["action"] == "Add":
            db.insert("tasks", {"trimester_id": p["trimester_id"], "subject_id": p["subject_id"],
                                "title": re.sub(r"\s+", " ", str(p["title"])).strip(),
                                "source": "Assignments dataset", **p["values"]})
            added += 1
        elif p["action"] == "Update":
            db.update("tasks", p["task_id"], p["values"])
            updated += 1
    return {"added": added, "updated": updated,
            "unchanged": int((plan["action"] == "No change").sum()), "problems": int((plan["action"] == "Problem").sum())}
