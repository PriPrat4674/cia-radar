"""Writes everything in the database back into a dataset workbook (CIA_Radar_Dataset.xlsx).

The workbook has the same sheets the importer reads, plus a few columns that make the round trip exact
(per-subject weights, extra-class flags, day flags). Importing the exported file into an empty database
gives back the same records, which is how the online app keeps changes across restarts.
"""
import datetime as dt
import io

import pandas as pd
from openpyxl import load_workbook
from openpyxl.utils import get_column_letter

from .db import Database
from .timeutil import as_date, as_time, now_ist

# Settings saved in the Rules sheet: database name -> label in the workbook.
SETTING_LABELS = {
    "third_saturday_holiday": "Third Saturday of every month is a holiday",
    "extra_start": "Daily extra-class slot start",
    "extra_end": "Daily extra-class slot end",
    "extra_daily_from": "Extra classes run every weekday from",
    "extra_daily_until": "Extra classes run every weekday until",
}
SAVED_LABEL = "Last saved by the app"
WEIGHT_COLUMNS = {"w_cia1": "Weight CIA 1", "w_cia2": "Weight CIA 2", "w_cia3": "Weight CIA 3",
                  "w_lab": "Weight lab", "w_att": "Weight attendance"}


def _yes(flag) -> str:
    return "Yes" if flag and not pd.isna(flag) and int(flag) else "No"



def export_frames(db: Database) -> dict:
    """The workbook as a dict of sheet name -> DataFrame."""
    tri = db.table("trimesters", order_by="start_date")
    tri_name = {int(r["id"]): r["name"] for _, r in tri.iterrows()}
    subjects = db.table("subjects", order_by="trimester_id, name")
    sub_name = {int(r["id"]): r["name"] for _, r in subjects.iterrows()}
    sub_code = {int(r["id"]): r["code"] for _, r in subjects.iterrows()}

    def subject(sid):
        return None if sid is None or pd.isna(sid) else sub_name.get(int(sid))

    sheets = {}
    sheets["Trimesters"] = pd.DataFrame({
        "Trimester": tri["name"], "Class": tri["class_name"], "Start date": tri["start_date"],
        "Last teaching day": tri["end_date"], "Exams start": tri["exam_start"]})

    s = pd.DataFrame({
        "Trimester": [tri_name[int(t)] for t in subjects["trimester_id"]], "Subject name": subjects["name"],
        "Timetable abbreviation": subjects["abbreviation"], "Subject code": subjects["code"],
        "Marks type (Theory/Practical)": subjects["marks_type"], "Attendance threshold": subjects["threshold"],
        "Max absent hours (fixed)": subjects["max_absent_hours"],
        "Counts for 85% check": [_yes(c) for c in subjects["counts_for_check"]],
        "Total marks": subjects["total_marks"], "Credits": subjects["credits"],
        "Programme hours": subjects["planned_hours"]})
    for col, label in WEIGHT_COLUMNS.items():
        s[label] = subjects[col]
    sheets["Subjects"] = s

    t = db.table("timetable", order_by="trimester_id, id")
    sheets["Timetable"] = pd.DataFrame({
        "Trimester": [tri_name[int(x)] for x in t["trimester_id"]], "Day": t["day_name"],
        "Start time": t["start_time"], "End time": t["end_time"], "Timetable entry": t["label"],
        "Subject name": [subject(x) for x in t["subject_id"]], "Session type": t["session_type"], "Hours": t["hours"]})

    h = db.table("holidays", order_by="day_date")
    sheets["Holidays"] = pd.DataFrame({"Date": h["day_date"], "Reason": h["reason"]})

    settings = db.settings()
    rows = [{"Setting": label, "Value": settings.get(key, "")} for key, label in SETTING_LABELS.items()]
    for r in rows:
        if r["Setting"].startswith("Third Saturday"):
            r["Value"] = "Yes" if str(r["Value"]) == "1" else "No"
    rows.append({"Setting": SAVED_LABEL, "Value": now_ist().strftime("%d-%m-%Y %H:%M")})
    sheets["Rules"] = pd.DataFrame(rows)

    b = db.table("attendance_bands", order_by="min_pct DESC")
    tops = [100.01] + list(b["min_pct"])[:-1]
    sheets["Attendance_Marks"] = pd.DataFrame({"From % (inclusive)": b["min_pct"], "Below %": tops,
                                               "Marks out of 5": b["marks"]})

    k = db.table("kp_totals", order_by="trimester_id, as_of, subject_id")
    sheets["Attendance_Summary"] = pd.DataFrame({
        "Trimester": [tri_name[int(x)] for x in k["trimester_id"]], "As of": k["as_of"],
        "Subject name": [subject(x) for x in k["subject_id"]], "Conducted": k["conducted"], "Present": k["present"]})

    a = db.table("attendance", order_by="class_date, start_time")
    sheets["Daily_Attendance"] = pd.DataFrame({
        "Date": a["class_date"], "Day": [as_date(d).strftime("%A") for d in a["class_date"]],
        "Start": a["start_time"], "End": a["end_time"], "Course code": [sub_code.get(int(x)) for x in a["subject_id"]],
        "Subject name": [subject(x) for x in a["subject_id"]], "Status": a["status"], "Hours": a["hours"],
        "Extra class": [_yes(x) for x in a["is_extra"]], "Source": a["source"]})

    f = db.table("day_flags", order_by="class_date")
    sheets["Day_Flags"] = pd.DataFrame({"Date": f["class_date"], "No extra class": [_yes(x) for x in f["no_extra"]],
                                        "Working day": [_yes(x) for x in f["working_day"]]})

    k = db.table("tasks", order_by="trimester_id, subject_id, id")
    sheets["Assessments"] = pd.DataFrame({
        "Trimester": [tri_name[int(x)] for x in k["trimester_id"]], "Subject name": [subject(x) for x in k["subject_id"]],
        "Title": k["title"], "Type": k["task_type"], "Assigned (date & time)": k["assigned_at"],
        "Due (date & time)": k["due_at"], "Completed?": [_yes(x) for x in k["completed"]],
        "Completed at (date & time)": k["completed_at"], "Marks obtained": k["marks"], "Max marks": k["max_marks"],
        "Source": k["source"]})
    return sheets


def export_workbook(db: Database) -> bytes:
    """The workbook as .xlsx bytes: plain formatting, dates as DD-MM-YYYY and times as HH:MM."""
    buffer = io.BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        for name, frame in export_frames(db).items():
            frame.to_excel(writer, sheet_name=name, index=False)
    buffer.seek(0)
    wb = load_workbook(buffer)
    for ws in wb:
        ws.freeze_panes = "A2"
        for col in ws.columns:
            width = max((len(str(c.value)) for c in col if c.value is not None), default=0)
            ws.column_dimensions[get_column_letter(col[0].column)].width = min(max(width + 2, 8), 45)
            for c in col[1:]:
                v = c.value
                if isinstance(v, str) and len(v) == 8 and v[2] == ":" and v[5] == ":" and v.replace(":", "").isdigit():
                    c.value = as_time(v)
                    v = c.value
                if isinstance(v, dt.datetime):
                    c.number_format = "DD-MM-YYYY" if v.time() == dt.time(0) else "DD-MM-YYYY HH:MM"
                elif isinstance(v, dt.date):
                    c.number_format = "DD-MM-YYYY"
                elif isinstance(v, dt.time):
                    c.number_format = "HH:MM"
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def is_app_saved(source) -> bool:
    """True for a workbook written by export_workbook (it already holds every task, so the
    separate assignments file must not be applied on top of it)."""
    try:
        rules = pd.read_excel(source, sheet_name="Rules")
    except Exception:
        return False
    return "Setting" in rules.columns and (rules["Setting"] == SAVED_LABEL).any()
