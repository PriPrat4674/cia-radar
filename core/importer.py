"""Loads the dataset workbook (CIA_Radar_Dataset.xlsx) into the database.

The importer is driven entirely by what the workbook contains: any number
of trimesters, subjects, timetable slots and records. Adding a trimester
later means adding rows to the workbook and importing again.
"""
import datetime as dt

import pandas as pd

from .db import Database
from .timeutil import as_date, as_datetime, as_time


class ImportReport:
    def __init__(self):
        self.added = {}
        self.skipped = []

    def add(self, what: str, n: int = 1):
        self.added[what] = self.added.get(what, 0) + n

    def skip(self, why: str):
        self.skipped.append(why)


def _num(value):
    return None if value is None or pd.isna(value) else float(value)


def _text(value):
    return None if value is None or pd.isna(value) or not str(value).strip() else str(value).strip()


def _sheet(book: dict, name: str) -> pd.DataFrame:
    frame = book.get(name)
    return pd.DataFrame() if frame is None else frame.dropna(how="all")


def handbook_weights(total_marks, marks_type) -> dict:
    """MCA (trimester) rule, Christite Handbook 2026-27 p. 35: CIA I 20 + CIA II 50 + CIA III 20 = 90 -> 45,
    plus 5 for attendance, out of 50 internal marks (half the course total). Labs are assessed inside CIA I/III.
    50-mark courses are scaled the same way to 25."""
    kind = str(marks_type or "").strip().lower()
    if not total_marks or pd.isna(total_marks) or "not graded" in kind:
        return {"w_cia1": None, "w_cia2": None, "w_cia3": None, "w_lab": None, "w_att": None}
    internal = float(total_marks) / 2                     # CIA is half the course marks (50:50)
    if kind == "practical":
        # Pure practical courses (e.g. Research Methodology, C Programming) have no attendance marks,
        # so the whole internal share comes from CIA I : II : III in the 20 : 50 : 20 ratio.
        return {"w_cia1": round(internal * 20 / 90, 4), "w_cia2": round(internal * 50 / 90, 4),
                "w_cia3": round(internal * 20 / 90, 4), "w_lab": None, "w_att": None}
    f = internal / 50
    return {"w_cia1": 10 * f, "w_cia2": 25 * f, "w_cia3": 10 * f, "w_lab": None, "w_att": 5 * f}


def _default_weights(row) -> dict:
    """Weights of the internal-mark parts: from the workbook if given, otherwise the handbook rule."""
    given = {"w_cia1": _num(row.get("CIA 1 scaled to")), "w_cia2": _num(row.get("CIA 2 scaled to")),
             "w_cia3": _num(row.get("CIA 3 scaled to"))}
    w = handbook_weights(_num(row.get("Total marks")), _text(row.get("Marks type (Theory/Practical)")))
    if w["w_cia2"] is not None:
        w.update({k: v for k, v in given.items() if v})
    return w


class ImportFileError(ValueError):
    """The uploaded file is not the dataset workbook; the message says what to do instead."""


REQUIRED_SHEETS = ["Trimesters", "Subjects", "Timetable"]
# Extra Subjects columns in a workbook saved by the app (core/exporter.py), in database order.
WEIGHT_FIELDS = ["w_cia1", "w_cia2", "w_cia3", "w_lab", "w_att"]
WEIGHT_COLUMNS = ["Weight CIA 1", "Weight CIA 2", "Weight CIA 3", "Weight lab", "Weight attendance"]


def check_workbook(book: dict):
    sheets = set(book)
    if "Assignments" in sheets and "Trimesters" not in sheets:
        raise ImportFileError("This is the assignments file. Upload it in the 'Assignments dataset' box instead.")
    missing = [s for s in REQUIRED_SHEETS if s not in sheets]
    if missing:
        raise ImportFileError("This doesn't look like the dataset workbook (CIA_Radar_Dataset.xlsx). "
                              f"It has no {', '.join(missing)} sheet.")
    columns = {"Trimesters": ["Trimester", "Start date"], "Subjects": ["Trimester", "Subject name"],
               "Timetable": ["Trimester", "Day", "Start time", "End time", "Subject name"]}
    for sheet, needed in columns.items():
        absent = [c for c in needed if c not in book[sheet].columns]
        if absent:
            raise ImportFileError(f"The {sheet} sheet is missing the column(s) {', '.join(absent)}. "
                                  "Check that the headings in the first row were not renamed.")


def import_workbook(db: Database, source, replace: bool = False) -> ImportReport:
    """Import every trimester found in the workbook.

    A trimester that is already in the database is left alone unless `replace`
    is True, in which case it is deleted (with everything in it) and loaded again.
    """
    report = ImportReport()
    try:
        book = pd.read_excel(source, sheet_name=None)
    except Exception as exc:
        raise ImportFileError("This file could not be opened as an Excel workbook (.xlsx).") from exc
    check_workbook(book)
    rules = _sheet(book, "Rules")
    rule = {str(r["Setting"]): r["Value"] for _, r in rules.iterrows()} if not rules.empty else {}
    exam_start = as_date(rule.get("University (theory) exams start"))

    # ---- settings and bands ---------------------------------------------
    for key, name in [("Daily extra-class slot start", "extra_start"), ("Daily extra-class slot end", "extra_end")]:
        if as_time(rule.get(key)):
            db.set_setting(name, as_time(rule[key]).strftime("%H:%M"))
    for key, name in [("Extra classes run every weekday from", "extra_daily_from"),
                      ("Extra classes run every weekday until", "extra_daily_until")]:
        if as_date(rule.get(key)):
            db.set_setting(name, as_date(rule[key]).isoformat())
    if "Third Saturday of every month is a holiday" in rule:
        db.set_setting("third_saturday_holiday", "1" if str(rule["Third Saturday of every month is a holiday"]).lower() == "yes" else "0")
    bands = _sheet(book, "Attendance_Marks")
    if not bands.empty and db.table("attendance_bands").empty:
        db.insert_many("attendance_bands", [{"min_pct": float(r.iloc[0]), "marks": float(r.iloc[2])} for _, r in bands.iterrows()])
        report.add("attendance bands", len(bands))

    # ---- holidays (shared by all trimesters) ------------------------------
    # A row whose reason starts with "Working day" is the opposite: a third Saturday that had classes.
    holidays = _sheet(book, "Holidays")
    is_working = lambda r: (_text(r.get("Reason")) or "").lower().startswith("working day")
    for _, r in holidays.iterrows():
        day = as_date(r.get("Date"))
        if day and is_working(r):
            db.execute("DELETE FROM holidays WHERE day_date = %s", [day])
            db.set_day_flag(day, working_day=1)
            report.add("working days")
    existing = {as_date(d) for d in db.table("holidays")["day_date"]}
    new = [{"day_date": as_date(r["Date"]), "reason": _text(r.get("Reason"))} for _, r in holidays.iterrows()
           if as_date(r.get("Date")) and as_date(r["Date"]) not in existing and not is_working(r)]
    report.add("holidays", db.insert_many("holidays", new))

    # ---- trimesters -------------------------------------------------------
    trimesters = _sheet(book, "Trimesters").sort_values("Start date")
    in_db = db.table("trimesters")
    starts = [as_date(d) for d in trimesters["Start date"]]
    tri_ids, fresh = {}, set()
    for i, (_, t) in enumerate(trimesters.iterrows()):
        name = _text(t["Trimester"])
        match = in_db[in_db["name"] == name]
        if not match.empty and not replace:
            tri_ids[name] = int(match.iloc[0]["id"])
            # Already there: keep everything recorded, but fill in dates that were blank before.
            end = as_date(t.get("Last teaching day"))
            if end and as_date(match.iloc[0]["end_date"]) != end:
                db.update("trimesters", tri_ids[name], {"end_date": end})
                report.add("trimester dates updated")
            report.skip(f"{name} was already in the app, so its records were kept; only missing details were filled in.")
            continue
        if not match.empty:
            db.delete("trimesters", int(match.iloc[0]["id"]))
        start = as_date(t["Start date"])
        next_start = starts[i + 1] if i + 1 < len(starts) else None
        exam = exam_start if exam_start and start <= exam_start and (next_start is None or exam_start < next_start) else None
        if "Exams start" in trimesters.columns:        # a workbook saved by the app gives it per trimester
            exam = as_date(t.get("Exams start"))
        end = as_date(t.get("Last teaching day"))
        if end is None and next_start is not None:
            # Not given in the workbook: classes cannot run past the day before the next trimester starts.
            end = next_start - dt.timedelta(days=1)
            report.skip(f"{name} has no last teaching day in the workbook, so {end:%d-%m-%Y} was used. Change it in Setup.")
        tri_ids[name] = db.insert("trimesters", {"name": name, "class_name": _text(t.get("Class")), "start_date": start,
                                                "end_date": end, "exam_start": exam})
        fresh.add(name)
        report.add("trimesters")

    def trimester_of(day: dt.date):
        """The trimester a date belongs to: the latest one that started on or before it."""
        chosen = None
        for (_, t), start in zip(trimesters.iterrows(), starts):
            if start <= day:
                chosen = _text(t["Trimester"])
        return chosen

    # ---- subjects ---------------------------------------------------------
    subject_ids = {}
    for _, s in _sheet(book, "Subjects").iterrows():
        tri = _text(s["Trimester"])
        planned = _num(s.get("Programme hours"))
        if tri not in fresh:
            if tri in tri_ids:                  # existing trimester: fill in details that are blank or changed
                found = db.query("SELECT * FROM subjects WHERE trimester_id = %s AND name = %s",
                                 [tri_ids[tri], _text(s["Subject name"])])
                if not found.empty:
                    old = found.iloc[0]
                    changes = {}
                    if planned and pd.isna(old["planned_hours"]):
                        changes["planned_hours"] = int(planned)
                    kind = _text(s.get("Marks type (Theory/Practical)"))
                    if kind and kind != old["marks_type"]:
                        changes["marks_type"] = kind
                    weights = _default_weights(s)
                    no_weights = all(pd.isna(old[k]) for k in ("w_cia1", "w_cia2", "w_cia3", "w_lab", "w_att"))
                    practical_with_att = str(kind or "").strip().lower() == "practical" and pd.notna(old["w_att"])
                    if no_weights or practical_with_att:
                        changes.update(weights)
                    if changes:
                        db.update("subjects", int(old["id"]), changes)
                        report.add("subject details filled in")
            continue
        counts = (_text(s.get("Counts for 85% check")) or "Yes").lower() == "yes"
        data = {"trimester_id": tri_ids[tri], "name": _text(s["Subject name"]), "code": _text(s.get("Subject code")),
                "abbreviation": _text(s.get("Timetable abbreviation")),
                "marks_type": _text(s.get("Marks type (Theory/Practical)")),
                "total_marks": _num(s.get("Total marks")), "credits": _num(s.get("Credits")),
                "threshold": _num(s.get("Attendance threshold")) if counts else None,
                "max_absent_hours": _num(s.get("Max absent hours (fixed)")),
                "counts_for_check": int(counts), "planned_hours": int(planned) if planned else None,
                **_default_weights(s)}
        if WEIGHT_COLUMNS[0] in s.index:              # a workbook saved by the app: the exact weights
            data.update({col: _num(s.get(label)) for col, label in zip(WEIGHT_FIELDS, WEIGHT_COLUMNS)})
        subject_ids[(tri, data["name"])] = db.insert("subjects", data)
        report.add("subjects")
    for name, tid in tri_ids.items():           # subjects of trimesters that were left unchanged
        if name not in fresh:
            for _, s in db.table("subjects", tid).iterrows():
                subject_ids[(name, s["name"])] = int(s["id"])

    # ---- timetable --------------------------------------------------------
    rows = []
    for _, r in _sheet(book, "Timetable").iterrows():
        tri = _text(r["Trimester"])
        if tri not in fresh:
            continue
        rows.append({"trimester_id": tri_ids[tri], "day_name": _text(r["Day"]), "start_time": as_time(r["Start time"]),
                     "end_time": as_time(r["End time"]), "subject_id": subject_ids.get((tri, _text(r["Subject name"]))),
                     "label": _text(r.get("Timetable entry")), "session_type": _text(r.get("Session type")),
                     "hours": int(_num(r.get("Hours")) or 0)})
    report.add("timetable slots", db.insert_many("timetable", rows))

    # ---- Knowledge Pro totals ----------------------------------------------
    rows = []
    for _, r in _sheet(book, "Attendance_Summary").iterrows():
        tri, key = _text(r["Trimester"]), (_text(r["Trimester"]), _text(r["Subject name"]))
        if tri in fresh and key in subject_ids:
            rows.append({"trimester_id": tri_ids[tri], "subject_id": subject_ids[key], "as_of": as_date(r["As of"]),
                         "conducted": int(r["Conducted"]), "present": int(r["Present"])})
    report.add("Knowledge Pro totals", db.insert_many("kp_totals", rows))

    # ---- daily attendance -------------------------------------------------
    # New trimesters get every row. A trimester already in the app only gets periods it does not have yet
    # (same date and start time), so nothing recorded in the app is ever overwritten.
    recorded = set()
    for name in tri_ids:
        if name not in fresh:
            att = db.table("attendance", tri_ids[name])
            recorded |= {(as_date(d), as_time(t)) for d, t in zip(att["class_date"], att["start_time"])} if not att.empty else set()
    rows, seen, unfilled = [], {}, 0
    for _, r in _sheet(book, "Daily_Attendance").iterrows():
        day = as_date(r["Date"])
        tri = trimester_of(day) if day else None
        if tri not in tri_ids or (tri not in fresh and (day, as_time(r["Start"])) in recorded):
            continue
        if not _text(r.get("Status")):
            unfilled += 1                       # a red row still waiting for its status
            continue
        key = (tri, _text(r["Subject name"]))
        if key not in subject_ids:
            report.skip(f"Attendance on {day:%d-%m-%Y}: subject '{key[1]}' is not in {tri}.")
            continue
        seen[(day, as_time(r["Start"]))] = len(rows)
        rows.append({"trimester_id": tri_ids[tri], "subject_id": subject_ids[key], "class_date": day,
                     "start_time": as_time(r["Start"]), "end_time": as_time(r["End"]), "status": _text(r["Status"]),
                     "hours": int(_num(r.get("Hours")) or 1), "source": _text(r.get("Source")),
                     "is_extra": int((_text(r.get("Extra class")) or "").lower() == "yes")})
    extras = _sheet(book, "Extra_Classes")
    first_extra = None
    for _, r in extras.iterrows():
        day = as_date(r.get("Date"))
        if not day:
            continue
        first_extra = min(first_extra, day) if first_extra else day
        if (_text(r.get("Present?")) or "").lower() == "no class":
            db.set_day_flag(day, no_extra=1)            # no extra class that day: the app stops asking
            continue
        tri, subject = trimester_of(day), _text(r.get("Subject name"))
        if tri not in tri_ids or not subject or (tri, subject) not in subject_ids:
            continue                                    # subject not known yet: chosen in the app on the day
        slot = (day, as_time(r["Start time"]))
        if slot in seen:
            rows[seen[slot]]["is_extra"] = 1          # already in the daily record: just flag it
            continue
        if slot in recorded:
            continue                                    # already in the app
        answer = (_text(r.get("Present?")) or "").lower()
        rows.append({"trimester_id": tri_ids[tri], "subject_id": subject_ids[(tri, subject)], "class_date": day,
                     "start_time": slot[1], "end_time": as_time(r["End time"]),
                     "status": {"yes": "Present", "no": "Absent"}.get(answer, "Pending"),
                     "hours": int(_num(r.get("Hours")) or 1), "is_extra": 1, "source": "Workbook: Extra_Classes"})
    report.add("attendance periods", db.insert_many("attendance", rows))
    if unfilled:
        report.skip(f"{unfilled} red period(s) in Daily_Attendance have no status yet, so they were left out. "
                    "Fill them in the workbook and import again, or mark them in Record → Today.")
    # Day-level answers saved by the app (no extra class that day, a third Saturday that was a working day).
    for _, r in _sheet(book, "Day_Flags").iterrows():
        day = as_date(r.get("Date"))
        if day:
            db.set_day_flag(day, no_extra=int((_text(r.get("No extra class")) or "").lower() == "yes"),
                            working_day=int((_text(r.get("Working day")) or "").lower() == "yes"))
            report.add("day flags")
    if first_extra and not db.settings().get("extra_daily_from"):
        db.set_setting("extra_daily_from", first_extra.isoformat())

    # ---- tasks and marks ----------------------------------------------------
    rows = []
    for _, r in _sheet(book, "Assessments").iterrows():
        tri, subject, title = _text(r.get("Trimester")), _text(r.get("Subject name")), _text(r.get("Title"))
        if tri not in fresh or not subject or not title:
            continue
        if (tri, subject) not in subject_ids:
            report.skip(f"Task '{title}': subject '{subject}' is not in {tri}.")
            continue
        rows.append({"trimester_id": tri_ids[tri], "subject_id": subject_ids[(tri, subject)], "title": title,
                     "task_type": _text(r.get("Type")) or "Assignment",
                     "assigned_at": as_datetime(r.get("Assigned (date & time)")),
                     "due_at": as_datetime(r.get("Due (date & time)")),
                     "completed": int((_text(r.get("Completed?")) or "").lower() == "yes"),
                     "completed_at": as_datetime(r.get("Completed at (date & time)")),
                     "marks": _num(r.get("Marks obtained")), "max_marks": _num(r.get("Max marks")),
                     "source": (_text(r.get("Source")) or "")[:80]})
    report.add("tasks", db.insert_many("tasks", rows))
    return report
