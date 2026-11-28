"""Daily screen: mark the day's classes (all at once or one by one), swap a subject, add an extra class."""
import datetime as dt

import pandas as pd
import streamlit as st

from core import calc
from core.db import DatabaseError
from core.rules import CLAIM_STATUSES, STATUSES
from core.timeutil import as_date, as_time, minutes
from core.validators import ValidationError
from .common import show_error, BAD, Ctx, highlight, num, pct, read_only_note, rev_key, saved

NOT_MARKED = "Not marked"


FREE = "Library / free period"


def _free_periods(ctx: Ctx, day: dt.date, taken: set) -> pd.DataFrame:
    """Timetable periods with no subject (Library) on this weekday that nothing has been recorded for yet."""
    t = ctx.timetable
    if t.empty:
        return t
    t = t[t["subject_id"].isna() & (t["day_name"] == calc.DAY_NAMES[day.weekday()])]
    return t[~t["start_time"].map(as_time).isin(taken)]


def _mark_all_present(ctx: Ctx, day: dt.date, unmarked: pd.DataFrame, source: str) -> int:
    rows = [{"trimester_id": ctx.tid, "subject_id": int(r["subject_id"]), "class_date": day,
             "start_time": r["start_time"], "end_time": r["end_time"], "status": "Present",
             "hours": int(r["hours"]), "is_extra": 0, "source": source} for _, r in unmarked.iterrows()]
    return ctx.db.insert_many("attendance", rows)



def _set_no_extra(ctx: Ctx, day: dt.date):
    ctx.db.set_day_flag(day, no_extra=1)


def _add_extra(ctx: Ctx, day, subject_name, start, end, status, taken):
    if subject_name is None:
        raise ValidationError("Choose the subject of the extra class.")
    if end <= start:
        raise ValidationError("The end time must be after the start time.")
    if start in taken:
        raise ValidationError(f"A class starting at {start:%H:%M} is already recorded for this day.")
    hours = max(1, round((minutes(end) - minutes(start)) / 60))
    ctx.db.insert("attendance", {"trimester_id": ctx.tid, "subject_id": ctx.subject_ids[subject_name],
                                 "class_date": day, "start_time": start, "end_time": end, "status": status,
                                 "hours": hours, "is_extra": 1, "source": "Extra class (app)"})


def _extra_prompt(ctx: Ctx, day, scheduled, recorded, taken):
    """The daily question: which subject was the extra class? Shown until it is answered."""
    slot_start, slot_end = as_time(ctx.settings["extra_start"]), as_time(ctx.settings["extra_end"])
    timetabled = set(scheduled["start_time"].map(as_time)) if not scheduled.empty else set()
    has_extra = (not recorded.empty) and bool((recorded["is_extra"] == 1).any())
    if (has_extra or slot_start in timetabled or slot_start in taken
            or not calc.extra_class_expected(day, ctx.tri, ctx.holidays, ctx.settings, ctx.no_extra_days)):
        return
    with st.container(border=True):
        st.markdown(f"**Extra class, {slot_start:%H:%M}–{slot_end:%H:%M}.** Which subject was it today?")
        with st.form(rev_key("extra_prompt")):
            a, b = st.columns([3, 2])
            subject = a.selectbox("Subject", sorted(ctx.subject_ids), index=None, placeholder="Choose the subject",
                                  label_visibility="collapsed")
            status = b.selectbox("Status", STATUSES, index=0, label_visibility="collapsed")
            c, d = st.columns(2)
            add = c.form_submit_button("Save extra class", type="primary", disabled=not ctx.can_edit, width="stretch")
            none = d.form_submit_button("No extra class today", disabled=not ctx.can_edit, width="stretch")
        try:
            if add:
                _add_extra(ctx, day, subject, slot_start, slot_end, status, taken)
                saved(f"Extra class saved: {subject.title()}.")
            if none:
                _set_no_extra(ctx, day)
                saved("Noted: no extra class today.")
        except (ValidationError, DatabaseError) as exc:
            show_error(exc)


def _whole_day(ctx: Ctx, day, scheduled, recorded, unmarked):
    """Mark the whole day at once: a holiday, cancelled classes, or an event where attendance is given."""
    events = ctx.subjects[ctx.subjects["counts_for_check"] == 0]
    with st.expander("Whole day: holiday, cancelled or event"):
        st.caption("Holiday: no classes, the day is skipped everywhere. Cancelled: the day's classes are kept as "
                   "'Cancelled' and left out of the percentage. Event: classes are cancelled and the event hours are "
                   "recorded as present under a subject outside the 85% check (for example Extracurricular).")
        with st.form(rev_key("whole_day")):
            kind = st.radio("What happened", ["Holiday", "Classes cancelled", "Event, attendance given"], horizontal=True)
            reason = st.text_input("Reason", placeholder="e.g. Auditorium programme")
            a, b, c = st.columns(3)
            event_subject = a.selectbox("Event recorded under", list(events["name"]) or ["(none)"])
            start = b.time_input("Event from", value=dt.time(9, 45), step=900)
            end = c.time_input("Event until", value=dt.time(15, 45), step=900)
            sure = st.checkbox(f"Apply this to all classes on {day:%A %d %B}")
            if st.form_submit_button("Apply to the whole day", disabled=not ctx.can_edit):
                try:
                    if not sure:
                        raise ValidationError("Tick the box to confirm the whole day.")
                    if kind == "Holiday":
                        ctx.db.insert("holidays", {"day_date": day, "reason": reason or "Holiday"})
                    for _, r in recorded.iterrows():
                        if r["status"] != "Cancelled":
                            ctx.db.update("attendance", int(r["id"]), {"status": "Cancelled"})
                    if kind != "Holiday":
                        ctx.db.insert_many("attendance", [{
                            "trimester_id": ctx.tid, "subject_id": int(r["subject_id"]), "class_date": day,
                            "start_time": r["start_time"], "end_time": r["end_time"], "status": "Cancelled",
                            "hours": int(r["hours"]), "is_extra": 0, "source": reason or kind}
                            for _, r in unmarked.iterrows()])
                    if kind == "Event, attendance given":
                        if events.empty:
                            raise ValidationError("Add a subject outside the 85% check (Setup > Subjects) to record events.")
                        if end <= start:
                            raise ValidationError("The event must end after it starts.")
                        hours = max(1, round((minutes(end) - minutes(start)) / 60))
                        ctx.db.insert_many("attendance", [{
                            "trimester_id": ctx.tid, "subject_id": ctx.subject_ids[event_subject], "class_date": day,
                            "start_time": dt.time((minutes(start) + 60 * i) // 60, (minutes(start) + 60 * i) % 60),
                            "end_time": dt.time((minutes(start) + 60 * (i + 1)) // 60 % 24, (minutes(start) + 60 * (i + 1)) % 60),
                            "status": "Present", "hours": 1, "is_extra": 0, "source": reason or "Event"}
                            for i in range(hours)])
                    _set_no_extra(ctx, day)
                    saved(f"{day:%A %d %B} marked: {kind.lower()}.")
                except (ValidationError, DatabaseError) as exc:
                    show_error(exc)


def render(ctx: Ctx):
    st.title("Today")
    day = st.date_input("Day", value=ctx.today, format="DD-MM-YYYY",
                        help="Pick an earlier date to fill in or correct a day you missed.")
    is_today = day == ctx.today
    reason = calc.day_off_reason(day, ctx.tri, ctx.holidays, ctx.settings)
    recorded = ctx.att[ctx.att["class_date"].map(as_date) == day] if not ctx.att.empty else ctx.att
    listed = ctx.holidays[ctx.holidays["day_date"].map(as_date) == day] if not ctx.holidays.empty else ctx.holidays
    third_saturday = calc.is_third_saturday(day) and reason is not None and (
        reason == "Third Saturday" or str(reason).startswith("Third Saturday"))
    if reason and (recorded.empty or third_saturday):
        st.info(f"**{day:%A %d %B %Y}: no classes.** {reason}.")
        if third_saturday:
            if st.button("This third Saturday was a working day", disabled=not ctx.can_edit,
                         help="Classes were held: the timetable applies to this day."):
                for _, h in listed.iterrows():
                    ctx.db.delete("holidays", int(h["id"]))
                ctx.db.set_day_flag(day, working_day=1)
                saved(f"{day:%d %B} is now a working day.")
        elif not listed.empty and st.button("This was not a holiday: remove it", disabled=not ctx.can_edit):
            for _, h in listed.iterrows():
                ctx.db.delete("holidays", int(h["id"]))
            saved(f"{day:%d %B} is a working day again.")
        if recorded.empty:
            return
    if reason:
        st.info(f"{day:%A %d %B %Y} is marked as: {reason}. Classes recorded for it are shown below.")
    read_only_note(ctx)

    scheduled = calc.scheduled_classes(ctx.timetable, day, day, ctx.tri, ctx.holidays, ctx.settings)
    taken = set(recorded["start_time"].map(as_time)) if not recorded.empty else set()
    unmarked = scheduled[~scheduled["start_time"].map(as_time).isin(taken)] if not scheduled.empty else scheduled
    free = _free_periods(ctx, day, taken) if reason is None else pd.DataFrame()

    # ---- what if I miss today? ------------------------------------------------
    if not unmarked.empty:
        before = calc.attendance_table(ctx.att, ctx.subjects, ctx.bands, ctx.kp)
        effect = calc.what_if_missed(before, ctx.subjects, ctx.bands, unmarked)
        with st.expander("What if I miss today's classes?", expanded=is_today and recorded.empty):
            st.caption("Nothing is saved here. It shows each subject after today if you attend nothing, for both totals.")
            show = pd.DataFrame({
                "Subject": effect["subject"].str.title(), "Hours today": effect["hours_today"],
                "Now (claims not counted)": effect["now_without"].map(pct),
                "If missed (claims not counted)": effect["missed_without"].map(pct),
                "Now (claims counted)": effect["now_with"].map(pct),
                "If missed (claims counted)": effect["missed_with"].map(pct),
                "Attendance marks": [f"{num(a)} → {num(b)}" for a, b in zip(effect["marks_now_with"], effect["marks_missed_with"])],
                "After missing": ["Still within the limit" if ok else "Below the limit" for ok in effect["ok_without"]],
            })
            st.dataframe(show.style.map(lambda v: highlight(BAD) if v == "Below the limit" else "", subset=["After missing"]),
                         hide_index=True, width="stretch")

    if reason is None:
        _whole_day(ctx, day, scheduled, recorded, unmarked)
        _extra_prompt(ctx, day, scheduled, recorded, taken)

    # ---- one tap for a normal day ---------------------------------------------------
    if not unmarked.empty:
        st.markdown(f":red-background[**{len(unmarked)} class(es) not marked yet**] — "
                    + ", ".join(f"{as_time(r['start_time']):%H:%M} {ctx.subject_names.get(int(r['subject_id']), '?').title()}"
                                for _, r in unmarked.sort_values("start_time").iterrows()))
        if st.button("Attended all classes", type="primary", disabled=not ctx.can_edit,
                     help="Marks every class still unmarked for this day as Present. Change any single class below."):
            try:
                n = _mark_all_present(ctx, day, unmarked, "Attended all")
                saved(f"{n} class(es) marked present for {day:%d %B}.")
            except DatabaseError as exc:
                show_error(exc)
    elif not recorded.empty:
        st.caption("Every class for this day is marked.")

    # ---- the day's classes --------------------------------------------------------
    st.subheader(f"Classes on {day:%A %d %B}")
    names = ctx.subject_names
    rows = []
    for _, r in recorded.iterrows():
        rows.append({"id": int(r["id"]), "Start": as_time(r["start_time"]), "End": as_time(r["end_time"]),
                     "Subject": names.get(int(r["subject_id"])), "Status": r["status"], "Hours": int(r["hours"]),
                     "Extra class": bool(r["is_extra"])})
    for _, r in unmarked.iterrows():
        rows.append({"id": None, "Start": as_time(r["start_time"]), "End": as_time(r["end_time"]),
                     "Subject": names.get(int(r["subject_id"])), "Status": NOT_MARKED, "Hours": int(r["hours"]),
                     "Extra class": False})
    for _, r in free.iterrows():
        rows.append({"id": None, "Start": as_time(r["start_time"]), "End": as_time(r["end_time"]),
                     "Subject": FREE, "Status": NOT_MARKED, "Hours": 1, "Extra class": False})
    if not rows:
        st.caption("No classes on the timetable or in the record for this day.")
    else:
        frame = pd.DataFrame(rows).sort_values("Start").reset_index(drop=True)
        st.caption("Subject: pick what was actually taught (e.g. Library → Operating System). "
                   "Status: Absent, a claim, or Cancelled.")
        with st.form(rev_key("day")):
            edited = st.data_editor(
                frame, hide_index=True, width="stretch", num_rows="fixed", disabled=not ctx.can_edit,
                key=rev_key("day_editor"),
                column_config={"id": None,
                               "Start": st.column_config.TimeColumn(format="HH:mm", disabled=True),
                               "End": st.column_config.TimeColumn(format="HH:mm", disabled=True),
                               "Subject": st.column_config.SelectboxColumn(options=[*sorted(ctx.subject_ids), FREE],
                                                                           required=True),
                               "Status": st.column_config.SelectboxColumn(options=[NOT_MARKED, *STATUSES], required=True),
                               "Hours": st.column_config.NumberColumn(disabled=True),
                               "Extra class": st.column_config.CheckboxColumn(disabled=True)})
            if st.form_submit_button("Save the day", type="primary", disabled=not ctx.can_edit):
                try:
                    changed = 0
                    for (_, old), (_, new) in zip(frame.iterrows(), edited.iterrows()):
                        if new["Subject"] == FREE:
                            if pd.isna(old["id"]):
                                continue            # a free period that stayed free
                            raise ValidationError("A recorded class cannot become a free period. Set it to Cancelled.")
                        subject_id = ctx.subject_id(new["Subject"])
                        if pd.isna(old["id"]):
                            if new["Status"] == NOT_MARKED and old["Subject"] == FREE:
                                raise ValidationError(f"{old['Start']:%H:%M}: you chose {new['Subject'].title()} — "
                                                      "also set its status (e.g. Present).")
                            if new["Status"] != NOT_MARKED:
                                ctx.db.insert("attendance", {
                                    "trimester_id": ctx.tid, "subject_id": subject_id, "class_date": day,
                                    "start_time": old["Start"], "end_time": old["End"], "status": new["Status"],
                                    "hours": int(old["Hours"]), "is_extra": 0,
                                    "source": "Swapped in for a free period" if old["Subject"] == FREE else "Marked in app"})
                                changed += 1
                        elif new["Status"] == NOT_MARKED:
                            raise ValidationError("A recorded class cannot go back to 'Not marked'. Choose Pending or Cancelled.")
                        elif new["Status"] != old["Status"] or new["Subject"] != old["Subject"]:
                            ctx.db.update("attendance", int(old["id"]), {"status": new["Status"], "subject_id": subject_id})
                            changed += 1
                    saved(f"{changed} class(es) updated." if changed else "No changes to save.")
                except (ValidationError, DatabaseError) as exc:
                    show_error(exc)
        claims = frame[frame["Status"].isin(CLAIM_STATUSES)]
        if not claims.empty:
            st.markdown(f":orange-background[**{len(claims)} claimed class(es) today:**] "
                        + ", ".join(f"{r['Subject'].title()} ({r['Status']})" for _, r in claims.iterrows()))

    # ---- an extra class that did not actually happen ------------------------------------
    extras = recorded[recorded["is_extra"] == 1] if not recorded.empty else recorded
    if not extras.empty:
        names = ctx.subject_names
        listed = ", ".join(f"{names.get(int(r['subject_id']), '?').title()} {as_time(r['start_time']):%H:%M}"
                           for _, r in extras.iterrows())
        c1, c2 = st.columns([3, 1])
        c1.caption(f"Extra class recorded for this day: {listed}. If it did not take place, remove it.")
        if c2.button("Remove extra class", disabled=not ctx.can_edit, width="stretch", key=rev_key("rm_extra")):
            try:
                for _, r in extras.iterrows():
                    ctx.db.delete("attendance", int(r["id"]))
                _set_no_extra(ctx, day)
                saved(f"Extra class removed for {day:%d %B}; the app will not ask about it again.")
            except DatabaseError as exc:
                show_error(exc)

    # ---- any other extra class (a different time, or a second one) ------------------
    slot_start, slot_end = as_time(ctx.settings["extra_start"]), as_time(ctx.settings["extra_end"])
    with st.expander("Add another extra class"):
        with st.form(rev_key("extra")):
            e1, e2, e3, e4 = st.columns([3, 1, 1, 2])
            subject = e1.selectbox("Subject", sorted(ctx.subject_ids), index=None, placeholder="Choose the subject")
            start = e2.time_input("Start", value=slot_start, step=300)
            end = e3.time_input("End", value=slot_end, step=300)
            status = e4.selectbox("Status", STATUSES, index=0)
            if st.form_submit_button("Add extra class", disabled=not ctx.can_edit):
                try:
                    _add_extra(ctx, day, subject, start, end, status, taken)
                    saved(f"Extra class added: {subject.title()}, {start:%H:%M}–{end:%H:%M}.")
                except (ValidationError, DatabaseError) as exc:
                    show_error(exc)
    if not recorded.empty and (recorded["status"] == "Pending").any():
        st.markdown(f":orange-background[{int((recorded['status'] == 'Pending').sum())} class(es) are Pending] "
                    "and are left out of the percentage until you set their status.")
