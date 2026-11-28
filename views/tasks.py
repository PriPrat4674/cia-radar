"""Tasks and deadlines: add, list, mark done, edit and delete."""
import datetime as dt

import pandas as pd
import streamlit as st

from core import calc
from core.db import DatabaseError
from core.assignments import normalise_title
from core.timeutil import as_datetime
from core.validators import TASK_TYPES, ValidationError, check_name, parse_quick_task
from .common import show_error, BAD, GOOD, WARN, Ctx, download, editor_form, highlight, read_only_note, rev_key, saved


def _aliases(ctx: Ctx) -> dict:
    """Short names a task line can start with: 'pp', 'dsa', 'python programming', ..."""
    names = {}
    for _, s in ctx.subjects.iterrows():
        names[s["name"].lower()] = int(s["id"])
        if isinstance(s["code"], str):
            names[s["code"].lower()] = int(s["id"])
        for part in str(s["abbreviation"] or "").split("/"):
            part = part.strip().lower()
            if part and not part.endswith(" lab"):
                names[part] = int(s["id"])
    return names


def _hours(value) -> str:
    if pd.isna(value):
        return "—"
    return f"{value:.1f} h" if abs(value) < 48 else f"{value / 24:.1f} days"


def _short_names(ctx: Ctx) -> dict:
    """Subject id -> short label for the radio buttons ('PP', 'DSA', ...)."""
    labels = {}
    for _, s in ctx.subjects[ctx.subjects["counts_for_check"] == 1].iterrows():
        short = str(s["abbreviation"] or "").split("/")[0].strip()
        labels[int(s["id"])] = short or s["name"].title()
    return labels


def _log_submission(ctx: Ctx):
    """Record a task as it is posted or turned in; time given, time taken and intensity are worked out live."""
    st.subheader("Log a submission")
    st.caption("Pick the subject, enter when it was posted, when it is due and when you turned it in. "
               "The figures below update as you type; nothing is saved until you click Save.")
    labels = _short_names(ctx)
    if not labels:
        st.info("Add subjects in Setup first.")
        return
    key = rev_key("log")
    sid = st.radio("Subject", list(labels), format_func=lambda i: labels[i], horizontal=True, key=key + "_subject")
    a, b = st.columns([3, 1])
    title = a.text_input("Title", placeholder="e.g. Lab 11", key=key + "_title")
    task_type = b.selectbox("Type", TASK_TYPES, index=TASK_TYPES.index("Lab"), key=key + "_type")

    st.markdown("**Given (posted)**")
    g1, g2 = st.columns(2)
    # Default: posted two hours ago (so the defaults never contradict each other, whatever the time of day).
    start = (ctx.now - dt.timedelta(hours=2)).replace(minute=(ctx.now.minute // 5) * 5, second=0, microsecond=0)
    given_day = g1.date_input("Posted on", value=start.date(), format="DD-MM-YYYY", key=key + "_gd")
    given_time = g2.time_input("Posted at", value=start.time(), step=300, key=key + "_gt")
    has_due = st.checkbox("It has a deadline", value=True, key=key + "_hasdue")
    if has_due:
        d1, d2 = st.columns(2)
        due_day = d1.date_input("Due on", value=max(ctx.today, start.date()), format="DD-MM-YYYY", key=key + "_dd")
        due_time = d2.time_input("Due at", value=dt.time(23, 59), step=60, key=key + "_dt")
    turned = st.checkbox("I have turned it in", value=True, key=key + "_done")
    if turned:
        t1, t2 = st.columns(2)
        sub_day = t1.date_input("Turned in on", value=ctx.today, format="DD-MM-YYYY", key=key + "_sd")
        sub_time = t2.time_input("Turned in at", value=ctx.now.time().replace(second=0, microsecond=0), step=60,
                                 key=key + "_st")

    given = dt.datetime.combine(given_day, given_time)
    due = dt.datetime.combine(due_day, due_time) if has_due else None
    submitted = dt.datetime.combine(sub_day, sub_time) if turned else None
    hours_given = (due - given).total_seconds() / 3600 if due else None
    hours_taken = (submitted - given).total_seconds() / 3600 if submitted else None
    level = calc.classify_intensity(hours_given, calc.intensity_limits(ctx.settings))

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Time given", _hours(hours_given) if hours_given is not None else "No deadline")
    m2.metric("Time taken", _hours(hours_taken) if hours_taken is not None else "—")
    m3.metric("Intensity", level or "—")
    if submitted and due:
        spare = (due - submitted).total_seconds() / 3600
        m4.metric("Before the deadline" if spare >= 0 else "After the deadline", _hours(abs(spare)))
    else:
        m4.metric("Before the deadline", "—")

    problems = []
    if due and due <= given:
        problems.append("The deadline must be after the time it was posted.")
    if submitted and submitted < given:
        problems.append("It cannot be turned in before it was posted.")
    for p in problems:
        st.error(p)
    if st.button("Save", type="primary", disabled=not ctx.can_edit or bool(problems), key=key + "_save"):
        try:
            name = check_name(title, "Title")
            values = {"task_type": task_type, "assigned_at": given, "due_at": due, "completed": int(bool(submitted)),
                      "completed_at": submitted}
            mine = ctx.tasks[(ctx.tasks["subject_id"] == sid)] if not ctx.tasks.empty else ctx.tasks
            same = mine[mine["title"].map(normalise_title) == normalise_title(name)] if not mine.empty else mine
            if not same.empty:                 # already in the app (e.g. added when it was posted): update it
                ctx.db.update("tasks", int(same.iloc[0]["id"]), values)
                saved(f"Updated '{name}' ({labels[sid]}).")
            else:
                ctx.db.insert("tasks", {"trimester_id": ctx.tid, "subject_id": sid, "title": name,
                                        "source": "Logged in app", **values})
                saved(f"Saved '{name}' ({labels[sid]}).")
        except (ValidationError, DatabaseError) as exc:
            show_error(exc)


def render(ctx: Ctx):
    st.title("Tasks and deadlines")
    limits = calc.intensity_limits(ctx.settings)
    tasks = calc.enrich_tasks(ctx.tasks, ctx.subjects, limits, ctx.now)
    open_tasks = tasks[tasks["completed"] != 1]
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Open", len(open_tasks))
    c2.metric("Due today", int((open_tasks["state"] == "Due today").sum()))
    c3.metric("Overdue", int((open_tasks["state"] == "Overdue").sum()))
    c4.metric("Extreme + high intensity (all)", int(tasks["intensity"].isin(calc.INTENSE).sum()),
              help="Extreme: under {:g} h between being posted and being due. High: under {:g} h.".format(*limits[:2]))
    read_only_note(ctx)

    add_tab, list_tab, edit_tab = st.tabs(["Add", "List", "Edit or delete"])

    with add_tab:
        st.subheader("Quick add")
        st.caption("Type one line: short subject name, title, then the due date. Example: `PP Lab 10 due 25-11-2026 23:59`")
        with st.form(rev_key("quick")):
            line = st.text_input("Task", placeholder="DSA Lab 7 due 24-11-2026 17:00")
            if st.form_submit_button("Add", disabled=not ctx.can_edit):
                try:
                    task = parse_quick_task(line, _aliases(ctx))
                    ctx.db.insert("tasks", {"trimester_id": ctx.tid, "assigned_at": ctx.now, "completed": 0,
                                            "source": "Quick add", **task})
                    due = f", due {task['due_at']:%d %b %H:%M}" if task["due_at"] else ", no deadline found in the text"
                    saved(f"Added '{task['title']}' ({task['task_type']}){due}.")
                except (ValidationError, DatabaseError) as exc:
                    show_error(exc)
        _log_submission(ctx)

    with list_tab:
        f1, f2, f3 = st.columns(3)
        subjects = f1.multiselect("Subject", sorted(tasks["subject"].dropna().unique()), placeholder="All subjects")
        types = f2.multiselect("Type", TASK_TYPES, placeholder="All types")
        states = f3.multiselect("State", ["Due today", "Upcoming", "Overdue", "No deadline", "Done"],
                                default=["Due today", "Upcoming", "Overdue", "No deadline"])
        t = tasks.copy()
        if subjects:
            t = t[t["subject"].isin(subjects)]
        if types:
            t = t[t["task_type"].isin(types)]
        if states:
            t = t[t["state"].isin(states)]
        t = t.sort_values(["completed", "due_at"], na_position="last")
        if t.empty:
            st.caption("No tasks match these filters.")
        else:
            show = pd.DataFrame({
                "Subject": t["subject"].str.title(), "Task": t["title"], "Type": t["task_type"],
                "Due": t["due_at"].dt.strftime("%a %d %b %Y, %H:%M").fillna("—"), "State": t["state"],
                "Time left": [_hours(h) if s in ("Upcoming", "Due today") else "—" for h, s in zip(t["hours_left"], t["state"])],
                "Time given": t["hours_given"].map(_hours), "Time taken": t["hours_taken"].map(_hours),
                "Intensity": t["intensity"].replace("", "—"),
                "Marks": [f"{m:g} / {x:g}" if pd.notna(m) and pd.notna(x) else "—" for m, x in zip(t["marks"], t["max_marks"])]})
            colours = {"Extreme": BAD, "High": WARN, "Overdue": BAD, "Due today": WARN, "Done": GOOD}
            st.dataframe(show.style.map(lambda v: highlight(colours[v]) if v in colours else "", subset=["State", "Intensity"]),
                         hide_index=True, width="stretch", height=min(420, 38 * (len(show) + 1) + 3))
            st.caption(f"{len(show)} task(s). Time given and time taken need the assigned time; imported tasks often lack it.")
            download(show, "tasks")
        if not open_tasks.empty:
            st.subheader("Mark as done")
            labels = {f"{r['subject'].title()}: {r['title']}": int(r["id"]) for _, r in open_tasks.sort_values("due_at").iterrows()}
            with st.form(rev_key("done")):
                a, b, c = st.columns([3, 1, 1])
                picked = a.multiselect("Tasks", list(labels), placeholder="Choose the tasks you finished")
                done_day = b.date_input("Finished on", value=ctx.today, format="DD-MM-YYYY")
                done_time = c.time_input("at", value=ctx.now.time().replace(second=0), step=300)
                if st.form_submit_button("Mark done", disabled=not ctx.can_edit):
                    try:
                        for label in picked:
                            ctx.db.update("tasks", labels[label], {"completed": 1,
                                                                    "completed_at": dt.datetime.combine(done_day, done_time)})
                        saved(f"{len(picked)} task(s) marked done." if picked else "No task chosen.")
                    except DatabaseError as exc:
                        show_error(exc)

    with edit_tab:
        st.caption("Edit any cell, add a row at the bottom, or select rows and delete them. Then save.")
        t = tasks.sort_values(["completed", "due_at"], na_position="last")
        frame = pd.DataFrame({
            "id": t["id"], "Subject": t["subject"], "Title": t["title"], "Type": t["task_type"],
            "Assigned": t["assigned_at"], "Due": t["due_at"], "Completed?": t["completed"].astype(bool),
            "Completed at": t["completed_at"], "Marks": t["marks"], "Max marks": t["max_marks"]}).reset_index(drop=True)

        def prepare(row):
            assigned, due, done_at = as_datetime(row["Assigned"]), as_datetime(row["Due"]), as_datetime(row["Completed at"])
            title = check_name(row["Title"] if isinstance(row["Title"], str) else "", "Title")
            if assigned and due and due <= assigned:
                raise ValidationError(f"'{title}': the deadline must be after the assigned time.")
            marks, top = row["Marks"], row["Max marks"]
            if pd.notna(marks) and (pd.isna(top) or top <= 0 or marks < 0 or marks > top):
                raise ValidationError(f"'{title}': marks must be between 0 and the maximum marks.")
            if row["Type"] not in TASK_TYPES:
                raise ValidationError(f"'{title}': choose a type.")
            done = bool(row["Completed?"]) if not pd.isna(row["Completed?"]) else False
            return {"subject_id": ctx.subject_id(row["Subject"]), "title": title, "task_type": row["Type"],
                    "assigned_at": assigned, "due_at": due, "completed": int(done),
                    "completed_at": done_at if done else None, "marks": marks, "max_marks": top}

        editor_form(ctx, "tasks_edit", "tasks", frame, {
            "Subject": st.column_config.SelectboxColumn(options=sorted(ctx.subject_ids), required=True),
            "Title": st.column_config.TextColumn(required=True, width="large"),
            "Type": st.column_config.SelectboxColumn(options=TASK_TYPES, required=True, default="Assignment"),
            "Assigned": st.column_config.DatetimeColumn(format="DD-MM-YYYY HH:mm", step=60),
            "Due": st.column_config.DatetimeColumn(format="DD-MM-YYYY HH:mm", step=60),
            "Completed?": st.column_config.CheckboxColumn(default=False),
            "Completed at": st.column_config.DatetimeColumn(format="DD-MM-YYYY HH:mm", step=60),
            "Marks": st.column_config.NumberColumn(min_value=0.0, step=0.5),
            "Max marks": st.column_config.NumberColumn(min_value=0.0, step=1.0)},
            prepare, {"trimester_id": ctx.tid, "source": "Entered in app"}, height=460)
