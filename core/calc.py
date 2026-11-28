"""All the numbers the app shows, worked out with NumPy and Pandas.

Functions here take DataFrames and return DataFrames; they never touch the
database or Streamlit, which keeps them easy to test.
"""
import datetime as dt
import math

import numpy as np
import pandas as pd

from .rules import CLAIM_STATUSES, NOT_COUNTED, PlannedHoursRule, SubjectPolicy, band_marks, miss_budget
from .timeutil import DAY_NAMES, as_date, as_time, is_third_saturday, minutes, week_start


# --------------------------------------------------------------------------
# Calendar
# --------------------------------------------------------------------------
def last_class_day(tri):
    """Last day on which classes run: the earlier of the last teaching day and the day before exams."""
    end = as_date(tri.get("end_date"))
    exam = as_date(tri.get("exam_start"))
    candidates = [d for d in (end, exam - dt.timedelta(days=1) if exam else None) if d]
    return min(candidates) if candidates else None



def day_off_reason(d: dt.date, tri, holidays: pd.DataFrame, settings: dict):
    """Why there are no classes on d, or None if it is a working day."""
    start, last = as_date(tri["start_date"]), last_class_day(tri)
    if d < start:
        return "Before the trimester starts"
    if last and d > last:
        return "After the last teaching day"
    if d.weekday() == 6:
        return "Sunday"
    if not holidays.empty:
        match = holidays[holidays["day_date"].map(as_date) == d]
        if not match.empty:
            return match.iloc[0]["reason"] or "Holiday"
    if (settings.get("third_saturday_holiday", "1") == "1" and is_third_saturday(d)
            and d.isoformat() not in str(settings.get("working_days", "")).split(",")):
        return "Third Saturday"
    return None


def scheduled_classes(timetable: pd.DataFrame, d0: dt.date, d1: dt.date, tri, holidays, settings) -> pd.DataFrame:
    """Every class the timetable says should happen between d0 and d1 (inclusive)."""
    cols = ["class_date", "subject_id", "start_time", "end_time", "hours", "label", "session_type"]
    slots = timetable[timetable["subject_id"].notna() & (timetable["hours"] > 0)] if not timetable.empty else timetable
    rows = []
    d = d0
    while d <= d1 and not slots.empty:
        if day_off_reason(d, tri, holidays, settings) is None:
            for _, s in slots[slots["day_name"] == DAY_NAMES[d.weekday()]].iterrows():
                rows.append([d, int(s["subject_id"]), s["start_time"], s["end_time"], int(s["hours"]),
                             s["label"], s["session_type"]])
        d += dt.timedelta(days=1)
    return pd.DataFrame(rows, columns=cols)


# --------------------------------------------------------------------------
# Attendance
# --------------------------------------------------------------------------
def gets_attendance_marks(subject) -> bool:
    kind = str(subject.get("marks_type") or "").strip().lower()
    return kind not in ("practical",) and "not graded" not in kind


def attendance_table(att, subjects, bands, kp, upto=None) -> pd.DataFrame:
    """One row per subject with both totals: claims not counted, and claims counted as present."""
    if upto is not None and not att.empty:
        att = att[att["class_date"].map(as_date) <= upto]
    counted = att[~att["status"].isin(NOT_COUNTED)] if not att.empty else att
    rows = []
    for _, sub in subjects.iterrows():
        mine = counted[counted["subject_id"] == sub["id"]] if not counted.empty else counted
        source = "Daily record"
        if mine.empty:
            totals = kp[kp["subject_id"] == sub["id"]] if not kp.empty else kp
            if totals.empty:
                conducted = attended = claimed = 0
                source = "No classes yet"
            else:  # no day-by-day record: fall back to the Knowledge Pro totals
                conducted, attended, claimed = int(totals.iloc[-1]["conducted"]), int(totals.iloc[-1]["present"]), 0
                source = "Knowledge Pro totals"
        else:
            hours = mine.groupby("status")["hours"].sum()
            conducted = int(hours.sum())
            attended = int(hours.get("Present", 0))
            claimed = int(hours.reindex(CLAIM_STATUSES).fillna(0).sum())
        pending = 0 if att.empty else int(att[(att["subject_id"] == sub["id"]) & (att["status"] == "Pending")]["hours"].sum())
        policy = SubjectPolicy.for_subject(sub)
        without, with_claims = policy.evaluate(conducted, attended), policy.evaluate(conducted, attended + claimed)
        pct_without = attended / conducted * 100 if conducted else np.nan
        pct_with = (attended + claimed) / conducted * 100 if conducted else np.nan
        rows.append({
            "subject_id": int(sub["id"]), "subject": sub["name"], "code": sub["code"],
            "counts_for_check": int(sub["counts_for_check"]),
            "conducted": conducted, "attended": attended, "claimed": claimed,
            "absent": conducted - attended - claimed, "pending": pending,
            "pct_without": pct_without, "pct_with": pct_with,
            # Pure practical subjects (and ungraded ones) carry no attendance marks.
            "marks_without": band_marks(pct_without, bands) if gets_attendance_marks(sub) else np.nan,
            "marks_with": band_marks(pct_with, bands) if gets_attendance_marks(sub) else np.nan,
            "ok_without": without.ok, "ok_with": with_claims.ok,
            "can_miss": without.can_miss, "can_miss_with": with_claims.can_miss,
            "must_attend": without.must_attend, "must_attend_with": with_claims.must_attend,
            "rule": policy.describe(), "source": source,
        })
    return pd.DataFrame(rows)


def overall(table: pd.DataFrame) -> dict:
    """Aggregate across the subjects that count for the attendance check."""
    t = table[table["counts_for_check"] == 1]
    conducted = t["conducted"].sum()
    if not conducted:
        return {"conducted": 0, "pct_without": np.nan, "pct_with": np.nan, "claimed": 0}
    return {"conducted": int(conducted), "claimed": int(t["claimed"].sum()),
            "pct_without": t["attended"].sum() / conducted * 100,
            "pct_with": (t["attended"].sum() + t["claimed"].sum()) / conducted * 100}


def remaining_hours(timetable, tri, holidays, settings, after: dt.date) -> pd.Series:
    """Timetabled hours per subject from the day after `after` to the last teaching day."""
    last = last_class_day(tri)
    if last is None or after >= last:
        return pd.Series(dtype=float)
    sched = scheduled_classes(timetable, after + dt.timedelta(days=1), last, tri, holidays, settings)
    return sched.groupby("subject_id")["hours"].sum()


def add_budget(table, subjects, remaining: pd.Series, projection: pd.DataFrame = None) -> pd.DataFrame:
    """Add 'classes left' and 'can miss by the end of the trimester' to the attendance table.

    With `projection` (from hours_projection), the planned-hours rule (e.g. 64 of 75) is checked against the
    Knowledge Pro + daily-record count instead of the daily record alone, which misses unrecorded days.
    """
    table = table.copy()
    left, budget, budget_with = [], [], []
    by_id = subjects.set_index("id")
    proj = projection.set_index("subject_id") if projection is not None and not projection.empty else None
    for _, row in table.iterrows():
        r = float(remaining.get(row["subject_id"], 0))
        policy = SubjectPolicy.for_subject(by_id.loc[row["subject_id"]])
        cap = None
        has_planned_rule = any(isinstance(x, PlannedHoursRule) for x in policy.rules)   # theory + practical only
        if has_planned_rule and proj is not None and row["subject_id"] in proj.index:
            p = proj.loc[row["subject_id"]]
            cap = max(0, int(p["attended"] + p["still_timetabled"] - p["need_to_attend"]))
            policy = SubjectPolicy([x for x in policy.rules if not isinstance(x, PlannedHoursRule)])
        left.append(int(r))
        b = miss_budget(policy, row["conducted"], row["attended"], r)
        bw = miss_budget(policy, row["conducted"], row["attended"] + row["claimed"], r)
        budget.append(b if cap is None else min(b, cap))
        budget_with.append(bw if cap is None else min(bw, cap))
    table["classes_left"], table["budget"], table["budget_with"] = left, budget, budget_with
    return table


def what_if_missed(table, subjects, bands, todays: pd.DataFrame) -> pd.DataFrame:
    """Effect of missing today's classes, per subject, for both totals. `todays` has subject_id and hours."""
    if todays.empty or table.empty:
        return pd.DataFrame()
    by_id = subjects.set_index("id")
    rows = []
    for subject_id, hours in todays.groupby("subject_id")["hours"].sum().items():
        row = table[table["subject_id"] == subject_id]
        if row.empty:
            continue
        row = row.iloc[0]
        policy = SubjectPolicy.for_subject(by_id.loc[subject_id])
        new_total = row["conducted"] + hours
        out = {"subject": row["subject"], "hours_today": int(hours), "rule": policy.describe()}
        for label, present in (("without", row["attended"]), ("with", row["attended"] + row["claimed"])):
            now = present / row["conducted"] * 100 if row["conducted"] else np.nan
            missed = present / new_total * 100
            out[f"now_{label}"] = now
            out[f"missed_{label}"] = missed
            marks = gets_attendance_marks(by_id.loc[subject_id])
            out[f"marks_now_{label}"] = band_marks(now, bands) if marks else np.nan
            out[f"marks_missed_{label}"] = band_marks(missed, bands) if marks else np.nan
            out[f"ok_{label}"] = policy.evaluate(new_total, present).ok
        rows.append(out)
    return pd.DataFrame(rows)


def kp_comparison(att, subjects, kp) -> pd.DataFrame:
    """Daily record against the Knowledge Pro totals, up to the date of the Knowledge Pro report."""
    if kp.empty:
        return pd.DataFrame()
    rows = []
    names = subjects.set_index("id")["name"]
    for _, k in kp.iterrows():
        as_of = as_date(k["as_of"])
        mine = att[(att["subject_id"] == k["subject_id"]) & (att["class_date"].map(as_date) <= as_of)
                   & ~att["status"].isin(NOT_COUNTED)] if not att.empty else att
        recorded = int(mine["hours"].sum()) if not mine.empty else 0
        rows.append({"subject": names.get(k["subject_id"], "?"), "as_of": as_of,
                     "kp_conducted": int(k["conducted"]), "kp_present": int(k["present"]),
                     "in_daily_record": recorded, "gap": int(k["conducted"]) - recorded})
    return pd.DataFrame(rows)


def weekly_attendance(att, subjects) -> pd.DataFrame:
    """Attendance per week, both totals, for subjects that count for the check."""
    if att.empty:
        return pd.DataFrame()
    counting = subjects[subjects["counts_for_check"] == 1]["id"]
    a = att[att["subject_id"].isin(counting) & ~att["status"].isin(NOT_COUNTED)].copy()
    if a.empty:
        return pd.DataFrame()
    a["week"] = a["class_date"].map(lambda d: week_start(as_date(d)))
    a["attended"] = np.where(a["status"] == "Present", a["hours"], 0)
    a["claimed"] = np.where(a["status"].isin(CLAIM_STATUSES), a["hours"], 0)
    g = a.groupby("week")[["hours", "attended", "claimed"]].sum()
    g["pct_without"] = g["attended"] / g["hours"] * 100
    g["pct_with"] = (g["attended"] + g["claimed"]) / g["hours"] * 100
    # Running totals show how the trimester percentage moved week by week.
    c = g[["hours", "attended", "claimed"]].cumsum()
    g["running_without"] = c["attended"] / c["hours"] * 100
    g["running_with"] = (c["attended"] + c["claimed"]) / c["hours"] * 100
    return g.reset_index()


# --------------------------------------------------------------------------
# Tasks
# --------------------------------------------------------------------------
# Intensity of a task, from the hours between being posted and being due. The limits come from
# your own Classroom history (Nov 2026): 26 tasks had under 3 hours (work finished in class),
# only 6 had 3-12 hours, 27 had 12-24 hours (posted in the morning, due at midnight), the rest a day or more.
INTENSE = {"Extreme", "High"}


def intensity_limits(settings: dict) -> tuple:
    """(extreme, high, moderate) upper limits in hours."""
    return (float(settings.get("intensity_extreme", 3)), float(settings.get("intensity_high", 12)),
            float(settings.get("intensity_moderate", 24)))


def classify_intensity(hours, limits) -> str:
    if hours is None or pd.isna(hours):
        return ""
    extreme, high, moderate = limits
    return "Extreme" if hours < extreme else "High" if hours < high else "Moderate" if hours < moderate else "Normal"


def enrich_tasks(tasks, subjects, limits, now: dt.datetime) -> pd.DataFrame:
    """Add subject name, time given, time taken, intensity and state to each task.

    `limits` is the (extreme, high, moderate) tuple from intensity_limits().
    """
    t = tasks.copy()
    if t.empty:
        for col in ["subject", "hours_given", "hours_taken", "intensity", "state", "hours_left"]:
            t[col] = pd.Series(dtype=object)
        return t
    t["subject"] = t["subject_id"].map(subjects.set_index("id")["name"])
    for col in ["assigned_at", "due_at", "completed_at"]:
        t[col] = pd.to_datetime(t[col])
    t["hours_given"] = (t["due_at"] - t["assigned_at"]).dt.total_seconds() / 3600
    t["hours_taken"] = (t["completed_at"] - t["assigned_at"]).dt.total_seconds() / 3600
    t["intensity"] = t["hours_given"].map(lambda h: classify_intensity(h, limits))
    t["hours_left"] = (t["due_at"] - pd.Timestamp(now)).dt.total_seconds() / 3600
    done = t["completed"] == 1
    due_today = t["due_at"].dt.date == now.date()
    t["state"] = np.select(
        [done, t["due_at"].isna(), t["hours_left"] < 0, due_today],
        ["Done", "No deadline", "Overdue", "Due today"], "Upcoming")
    return t


def deadline_clashes(tasks: pd.DataFrame) -> pd.DataFrame:
    """Days with two or more open deadlines."""
    t = tasks[tasks["due_at"].notna() & (tasks["completed"] != 1)] if not tasks.empty else tasks
    if t.empty:
        return pd.DataFrame(columns=["date", "count", "tasks"])
    t = t.assign(date=t["due_at"].dt.date, what=t["subject"].str.title() + ": " + t["title"])
    g = t.groupby("date").agg(count=("id", "size"), tasks=("what", " · ".join)).reset_index()
    return g[g["count"] >= 2]


# --------------------------------------------------------------------------
# Workload
# --------------------------------------------------------------------------
def extra_class_expected(d: dt.date, tri, holidays, settings, no_extra_days=()) -> bool:
    """Is the daily extra class (time and subject decided on the day) expected on d?"""
    start, until = as_date(settings.get("extra_daily_from") or None), as_date(settings.get("extra_daily_until") or None)
    return (start is not None and d >= start and (until is None or d <= until) and d.weekday() < 5
            and d not in set(no_extra_days) and day_off_reason(d, tri, holidays, settings) is None)


def daily_load(tri, timetable, att, tasks, holidays, settings, today: dt.date, no_extra_days=()) -> pd.DataFrame:
    """Class hours, extra-class hours and tasks due for every day of the trimester.

    Past days use what was actually recorded; days after the last record use the timetable.
    """
    start = as_date(tri["start_date"])
    last = last_class_day(tri) or max(today, start) + dt.timedelta(days=28)
    recorded = att[att["status"] != "Cancelled"].copy() if not att.empty else att
    last_recorded = max(recorded["class_date"].map(as_date)) if not recorded.empty else start - dt.timedelta(days=1)
    sched = scheduled_classes(timetable, max(start, last_recorded + dt.timedelta(days=1)), last, tri, holidays, settings)
    frames = []
    if not recorded.empty:
        r = recorded.assign(date=recorded["class_date"].map(as_date))
        frames.append(pd.DataFrame({"date": r["date"], "subject_id": r["subject_id"],
                                    "class_hours": np.where(r["is_extra"] == 1, 0, r["hours"]),
                                    "extra_hours": np.where(r["is_extra"] == 1, r["hours"], 0)}))
    if not sched.empty:
        frames.append(pd.DataFrame({"date": sched["class_date"], "subject_id": sched["subject_id"],
                                    "class_hours": sched["hours"], "extra_hours": 0}))
    # A daily extra-class slot whose subject is only known on the day.
    extra_from = settings.get("extra_daily_from") or ""
    if extra_from:
        span = minutes(as_time(settings["extra_end"])) - minutes(as_time(settings["extra_start"]))
        d = max(as_date(extra_from), last_recorded + dt.timedelta(days=1))
        planned = []
        while d <= last:
            if extra_class_expected(d, tri, holidays, settings, no_extra_days):
                planned.append({"date": d, "subject_id": np.nan, "class_hours": 0, "extra_hours": span / 60})
            d += dt.timedelta(days=1)
        if planned:
            frames.append(pd.DataFrame(planned))
    if tasks is not None and not tasks.empty:
        due = tasks[tasks["due_at"].notna()]
        if not due.empty:
            frames.append(pd.DataFrame({"date": due["due_at"].dt.date, "subject_id": due["subject_id"],
                                        "class_hours": 0, "extra_hours": 0, "tasks_due": 1}))
    if not frames:
        return pd.DataFrame(columns=["date", "subject_id", "class_hours", "extra_hours", "tasks_due", "week"])
    load = pd.concat(frames, ignore_index=True)
    load["tasks_due"] = load.get("tasks_due", pd.Series(0, index=load.index)).fillna(0)
    load = load[(load["date"] >= start) & (load["date"] <= last)]
    load["week"] = load["date"].map(week_start)
    return load


def weekly_load(load: pd.DataFrame, task_weight: float = 1.0) -> pd.DataFrame:
    """One row per week with a load score and a 'heavy week' flag."""
    if load.empty:
        return pd.DataFrame(columns=["week", "class_hours", "extra_hours", "tasks_due", "score", "heavy"])
    w = load.groupby("week")[["class_hours", "extra_hours", "tasks_due"]].sum()
    every_week = pd.date_range(w.index.min(), w.index.max(), freq="7D").date     # keep holiday weeks as zero rows
    w = w.reindex(every_week, fill_value=0).rename_axis("week").reset_index()
    w["score"] = w["class_hours"] + w["extra_hours"] + task_weight * w["tasks_due"]
    scores = w["score"].to_numpy(dtype=float)
    limit = scores.mean() + scores.std()            # NumPy: one standard deviation above the average week
    w["heavy"] = (scores > limit) | (w["tasks_due"].to_numpy() >= 3)
    return w


# --------------------------------------------------------------------------
# Weekly performance review
# --------------------------------------------------------------------------
def college_minutes(att) -> pd.DataFrame:
    """Minutes at college per day, estimated from the first and the last class attended."""
    rows = {}
    if not att.empty:
        a = att[~att["status"].isin(["Cancelled", "Absent"])]
        for d, g in a.groupby(a["class_date"].map(as_date)):
            first = min(minutes(as_time(t)) for t in g["start_time"])
            last = max(minutes(as_time(t)) for t in g["end_time"])
            rows[d] = {"date": d, "minutes": last - first}
    return pd.DataFrame(sorted(rows.values(), key=lambda r: r["date"]), columns=["date", "minutes"])


def weekly_review(tri, att, tasks, subjects, today: dt.date) -> pd.DataFrame:
    """Per week: tasks due and done, both attendance totals, hours at college, heaviest day."""
    start = as_date(tri["start_date"])
    this_week = week_start(max(start, min(today, last_class_day(tri) or today)))
    weeks = pd.date_range(week_start(start), this_week, freq="7D").date
    out = pd.DataFrame({"week": weeks}).set_index("week")
    for col in ["tasks_due", "tasks_done", "high_intensity", "class_hours", "attended", "claimed", "extracurricular"]:
        out[col] = 0.0
    out["heaviest_day"] = ""
    if not tasks.empty:
        t = tasks[tasks["due_at"].notna()].copy()
        if not t.empty:
            t["week"] = t["due_at"].dt.date.map(week_start)
            g = t.groupby("week").agg(tasks_due=("id", "size"), tasks_done=("completed", "sum"),
                                      high_intensity=("intensity", lambda s: s.isin(INTENSE).sum()))
            out.update(g)
    if not att.empty:
        a = att[~att["status"].isin(NOT_COUNTED)].copy()
        a["date"] = a["class_date"].map(as_date)
        a["week"] = a["date"].map(week_start)
        counts = a["subject_id"].map(subjects.set_index("id")["counts_for_check"]) == 1
        core = a[counts]
        # Hierarchical index (week, status) -> one column per status.
        by_status = core.groupby(["week", "status"])["hours"].sum().unstack(fill_value=0)
        frame = pd.DataFrame({
            "class_hours": by_status.sum(axis=1),
            "attended": by_status.get("Present", 0),
            "claimed": by_status.reindex(columns=CLAIM_STATUSES, fill_value=0).sum(axis=1),
        })
        out.update(frame)
        out.update(a[~counts].groupby("week")["hours"].sum().rename("extracurricular"))
        per_day = a.groupby(["week", "date"])["hours"].sum()
        heaviest = per_day.groupby(level="week").idxmax().map(lambda key: f"{key[1]:%a %d %b}")
        out.update(heaviest.rename("heaviest_day"))
    mins = college_minutes(att)
    out["college_minutes"] = 0.0
    if not mins.empty:
        out.update(mins.assign(week=mins["date"].map(week_start)).groupby("week")["minutes"].sum().rename("college_minutes"))
    with np.errstate(divide="ignore", invalid="ignore"):
        out["pct_without"] = np.where(out["class_hours"] > 0, out["attended"] / out["class_hours"] * 100, np.nan)
        out["pct_with"] = np.where(out["class_hours"] > 0,
                                   (out["attended"] + out["claimed"]) / out["class_hours"] * 100, np.nan)
        out["completion"] = np.where(out["tasks_due"] > 0, out["tasks_done"] / out["tasks_due"] * 100, np.nan)
    return out.reset_index()


def hours_by_week_and_subject(att, subjects) -> pd.DataFrame:
    """Pivot built from a hierarchical (week, subject) index: hours attended per subject per week."""
    if att.empty:
        return pd.DataFrame()
    a = att[att["status"] == "Present"].copy()
    a["week"] = a["class_date"].map(lambda d: week_start(as_date(d)))
    a["subject"] = a["subject_id"].map(subjects.set_index("id")["abbreviation"].fillna(subjects.set_index("id")["name"]))
    return a.groupby(["week", "subject"])["hours"].sum().unstack(fill_value=0)


# --------------------------------------------------------------------------
# Subject analytics
# --------------------------------------------------------------------------
def subject_summary(att_table: pd.DataFrame, tasks: pd.DataFrame, subjects: pd.DataFrame, load: pd.DataFrame) -> pd.DataFrame:
    """One row per subject: attendance, task habits, marks and its share of the workload.

    `tasks` must come from enrich_tasks (it needs hours_given, hours_taken and intensity).
    """
    t = tasks.copy()
    if not t.empty:
        has_both = t["completed_at"].notna() & t["due_at"].notna()
        t["on_time"] = np.where(has_both, t["completed_at"] <= t["due_at"], np.nan)
        # Hours to spare at submission: positive = early, negative = late.
        t["spare_hours"] = (t["due_at"] - t["completed_at"]).dt.total_seconds() / 3600
        t["lab_pct"] = np.where((t["task_type"] == "Lab") & (t["max_marks"] > 0), t["marks"] / t["max_marks"] * 100, np.nan)
        g = t.groupby("subject_id").agg(
            tasks=("id", "size"), done=("completed", "sum"), on_time=("on_time", "mean"),
            avg_given=("hours_given", "mean"), avg_taken=("hours_taken", "mean"),
            avg_spare=("spare_hours", "median"),
            high=("intensity", lambda s: s.isin(INTENSE).sum()), lab_avg=("lab_pct", "mean"))
    else:
        g = pd.DataFrame()
    hours = load.groupby("subject_id")["class_hours"].sum() if not load.empty else pd.Series(dtype=float)
    out = att_table[["subject_id", "subject", "counts_for_check", "conducted", "attended", "claimed",
                     "pct_without", "pct_with"]].set_index("subject_id")
    out = out.join(g, how="left")
    out["class_hours_total"] = hours.reindex(out.index).fillna(0)
    total = out.loc[out["counts_for_check"] == 1, "class_hours_total"].sum()
    out["load_share"] = np.where(total > 0, out["class_hours_total"] / total * 100, np.nan)
    for col in ["tasks", "done", "high"]:
        out[col] = out[col].fillna(0).astype(int)
    out["on_time"] = out["on_time"] * 100
    return out.reset_index()


def time_pairs(tasks: pd.DataFrame) -> pd.DataFrame:
    """Tasks that have both 'time given' and 'time taken', for the scatter chart."""
    if tasks.empty:
        return tasks
    return tasks[tasks["hours_given"].notna() & tasks["hours_taken"].notna() & (tasks["hours_given"] > 0)]


# --------------------------------------------------------------------------
# Planned hours (e.g. 75 for theory + practical subjects) and missing days
# --------------------------------------------------------------------------
def hours_projection(att, subjects, kp, timetable, tri, holidays, settings, today: dt.date) -> pd.DataFrame:
    """For each subject with planned hours: held so far, still timetabled, projected total and any shortfall.

    'Held so far' starts from the Knowledge Pro totals (the official count) and adds the daily record after
    that date, so periods missing from the daily record do not make the projection look worse than it is.
    """
    rows = []
    last_day = last_class_day(tri)
    for _, sub in subjects[subjects["planned_hours"].notna()].iterrows():
        sid = int(sub["id"])
        mine = att[(att["subject_id"] == sid) & ~att["status"].isin(NOT_COUNTED)] if not att.empty else att
        dates = mine["class_date"].map(as_date) if not mine.empty else pd.Series(dtype=object)
        k = kp[kp["subject_id"] == sid] if not kp.empty else kp
        if not k.empty:
            k = k.sort_values("as_of").iloc[-1]
            since = as_date(k["as_of"])
            after = mine[dates > since] if not mine.empty else mine
            held = int(k["conducted"]) + (int(after["hours"].sum()) if not after.empty else 0)
            attended = int(k["present"]) + (int(after[after["status"] == "Present"]["hours"].sum()) if not after.empty else 0)
            known_until = max([since, *dates]) if not mine.empty else since
            basis = "Knowledge Pro + daily record"
        else:
            held = int(mine["hours"].sum()) if not mine.empty else 0
            attended = int(mine[mine["status"] == "Present"]["hours"].sum()) if not mine.empty else 0
            known_until = max(dates) if not mine.empty else as_date(tri["start_date"]) - dt.timedelta(days=1)
            basis = "Daily record"
        left = 0
        if last_day and known_until < last_day:
            sched = scheduled_classes(timetable, known_until + dt.timedelta(days=1), last_day, tri, holidays, settings)
            left = int(sched[sched["subject_id"] == sid]["hours"].sum()) if not sched.empty else 0
        planned = int(sub["planned_hours"])
        threshold = float(sub["threshold"]) if pd.notna(sub.get("threshold")) else 0.85
        need = math.ceil(threshold * planned - 1e-9)
        rows.append({"subject_id": sid, "subject": sub["name"], "planned": planned, "held": held, "attended": attended,
                     "still_timetabled": left, "projected": held + left, "shortfall": max(0, planned - held - left),
                     "need_to_attend": need, "still_to_attend": max(0, need - attended),
                     "reachable": attended + left >= need, "basis": basis})
    return pd.DataFrame(rows)


STATUS_MARK = {"Present": "✓", "Absent": "✗ absent", "Co-curricular": "claim", "Medical": "medical",
               "Placement": "placement", "Cancelled": "cancelled", "Pending": "pending"}
MISSING = ""


def attendance_register(tri, timetable, att, holidays, settings, short: dict, d0: dt.date, d1: dt.date):
    """A register: one row per working day, one column per period start time.

    Each cell is 'subject + mark' from the daily record. A period the timetable expects but nothing was
    recorded for is left empty, and returned in `missing` as (row label, column) so it can be shown in red.
    """
    sched = scheduled_classes(timetable, d0, d1, tri, holidays, settings)
    a = att if att.empty else att[(att["class_date"].map(as_date) >= d0) & (att["class_date"].map(as_date) <= d1)]
    cells, missing = {}, set()
    for _, r in a.iterrows():
        d, t = as_date(r["class_date"]), as_time(r["start_time"])
        label = f"{short.get(int(r['subject_id']), '?')} {STATUS_MARK.get(r['status'], r['status'])}"
        day = cells.setdefault(d, {})
        day[t] = f"{day[t]} / {label}" if t in day else label
    for _, r in sched.iterrows():
        d, t = r["class_date"], as_time(r["start_time"])
        if t not in cells.get(d, {}):
            cells.setdefault(d, {})[t] = MISSING
            missing.add((d, t))
    if not cells:
        return pd.DataFrame(), set()
    times = sorted({t for row in cells.values() for t in row})
    frame = pd.DataFrame([[cells[d].get(t) for t in times] for d in sorted(cells)],
                         index=sorted(cells), columns=times)
    return frame, missing


def unrecorded_days(tri, timetable, att, holidays, settings, upto: dt.date) -> pd.DataFrame:
    """Working days up to `upto` whose timetabled classes are missing from the daily record."""
    start = as_date(tri["start_date"])
    last = min(upto, last_class_day(tri) or upto)
    sched = scheduled_classes(timetable, start, last, tri, holidays, settings)
    if sched.empty:
        return pd.DataFrame(columns=["date", "timetabled", "recorded", "missing", "subject_ids", "state"])
    rec = att[~att["is_extra"].astype(bool)] if not att.empty else att
    recorded = rec.groupby(rec["class_date"].map(as_date))["hours"].sum() if not rec.empty else pd.Series(dtype=float)
    rows = []
    for d, g in sched.groupby("class_date"):
        have = int(recorded.get(d, 0))
        want = int(g["hours"].sum())
        if have < want:
            rows.append({"date": d, "timetabled": want, "recorded": have, "missing": want - have,
                         "subject_ids": list(g["subject_id"]),
                         "state": "Nothing recorded" if have == 0 else "Partly recorded"})
    return pd.DataFrame(rows, columns=["date", "timetabled", "recorded", "missing", "subject_ids", "state"])
