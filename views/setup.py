"""Setup: trimesters, subjects, timetable, holidays, rules and the workbook import."""
import pandas as pd
import streamlit as st

from core.assignments import AssignmentFileError, apply_import, plan_import
from core.db import Database, DatabaseError
from core.exporter import export_workbook
from core.importer import ImportFileError, import_workbook
from core.timeutil import DAY_NAMES, as_date, as_time
from core.validators import ValidationError, check_name, check_subject_code
from .common import show_error, BAD, GOOD, WARN, Ctx, editor_form, highlight, read_only_note, rev_key, saved

SESSION_TYPES = ["Theory", "Lab", "Practical", "Library"]
MARK_TYPES = ["Theory", "Practical", "Theory and Practical", "Not graded"]


def _wrap(exc: Exception) -> ImportFileError:
    err = ImportFileError("Something in this workbook could not be read. Check that dates, times and numbers are "
                          "in the right columns, then try again.")
    err.detail = f"{type(exc).__name__}: {exc}"
    return err


def _import_box(db: Database, can_edit: bool, key: str):
    with st.form(rev_key(key)):
        file = st.file_uploader("Workbook (CIA_Radar_Dataset.xlsx)", type=["xlsx"],
                                help="Trimesters already in the app are left unchanged, so you can add a new "
                                     "trimester to the workbook and import it again.")
        replace = st.checkbox("Replace trimesters that already exist (deletes everything recorded in them)")
        sure = st.checkbox("I understand that replacing cannot be undone")
        if st.form_submit_button("Import", type="primary", disabled=not can_edit):
            try:
                if file is None:
                    raise ValidationError("Choose the workbook file first.")
                if replace and not sure:
                    raise ValidationError("Tick the second box to confirm replacing existing trimesters.")
                report = import_workbook(db, file, replace=replace)
                added = ", ".join(f"{n} {what}" for what, n in report.added.items() if n) or "nothing new"
                saved(f"Import finished. Added: {added}." + (" Notes: " + " ".join(report.skipped) if report.skipped else ""))
            except (ValidationError, DatabaseError) as exc:
                show_error(exc)
            except ImportFileError as exc:
                show_error(exc)
            except Exception as exc:          # anything unexpected in the file's contents
                show_error(_wrap(exc))


def _assignments_box(db: Database, can_edit: bool):
    """Assignments dataset: upload, see what would change, then apply."""
    file = st.file_uploader("Assignments file (Assignments_Dataset.xlsx)", type=["xlsx"], key=rev_key("assign_file"),
                            help="You first see what each row would do; nothing changes until you click Apply. "
                                 "Tasks already in the app (same trimester, subject and title) are updated; "
                                 "blank cells never erase what the app already has.")
    if file is None:
        return
    try:
        plan = plan_import(db, file)
    except (AssignmentFileError, DatabaseError) as exc:
        show_error(exc)
        return
    if plan.empty:
        st.info("The Assignments sheet has no filled rows yet.")
        return
    counts = plan["action"].value_counts()
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("New tasks", int(counts.get("Add", 0)))
    c2.metric("Updates", int(counts.get("Update", 0)))
    c3.metric("No change", int(counts.get("No change", 0)))
    c4.metric("Problems", int(counts.get("Problem", 0)))
    show = pd.DataFrame({"Row": plan["row"], "What happens": plan["action"], "Trimester": plan["trimester"],
                         "Subject": plan["subject"].str.title(), "Title": plan["title"],
                         "Changes": plan["changes"], "Notes": plan["notes"]})
    colours = {"Problem": BAD, "Add": GOOD, "Update": WARN}
    st.dataframe(show.style.map(lambda v: highlight(colours[v]) if v in colours else "", subset=["What happens"]),
                 hide_index=True, width="stretch", height=min(460, 36 * (len(show) + 1) + 3))
    if counts.get("Problem", 0):
        st.warning("Rows marked 'Problem' are skipped. Fix them in the file and upload it again to include them.")
    todo = int(counts.get("Add", 0) + counts.get("Update", 0))
    if st.button(f"Apply {todo} change(s)", type="primary", disabled=not can_edit or todo == 0):
        try:
            result = apply_import(db, plan)
            saved(f"Assignments imported: {result['added']} added, {result['updated']} updated, "
                  f"{result['unchanged']} unchanged, {result['problems']} skipped.")
        except DatabaseError as exc:
            show_error(exc)


def _new_trimester(db: Database, can_edit: bool, key: str):
    with st.form(rev_key(key)):
        a, b = st.columns(2)
        name = a.text_input("Name", placeholder="Trimester 3")
        class_name = b.text_input("Class", placeholder="3MCA A")
        c, d, e = st.columns(3)
        start = c.date_input("First day", value=None, format="DD-MM-YYYY")
        end = d.date_input("Last teaching day", value=None, format="DD-MM-YYYY")
        exam = e.date_input("Exams start", value=None, format="DD-MM-YYYY")
        if st.form_submit_button("Create trimester", disabled=not can_edit):
            try:
                if start is None:
                    raise ValidationError("The first day is needed.")
                if end and end <= start:
                    raise ValidationError("The last teaching day must be after the first day.")
                db.insert("trimesters", {"name": check_name(name, "Name"), "class_name": class_name, "start_date": start,
                                         "end_date": end, "exam_start": exam})
                saved(f"{name} created. Choose it in the sidebar, then add its subjects and timetable.")
            except (ValidationError, DatabaseError) as exc:
                show_error(exc)


def _export_box(db: Database, can_edit: bool):
    """Everything in the app as CIA_Radar_Dataset.xlsx: the same layout the import reads."""
    if st.button("Prepare the workbook", key="export_prepare",
                 help="Holds every trimester, subject, timetable slot, holiday, attendance period and task. "
                      "Importing it into an empty app gives back the same data (this is how the online app "
                      "keeps your changes)."):
        try:
            st.session_state["_export"] = export_workbook(db)
        except DatabaseError as exc:
            show_error(exc)
    if st.session_state.get("_export"):
        st.download_button("Download CIA_Radar_Dataset.xlsx", st.session_state["_export"],
                           file_name="CIA_Radar_Dataset.xlsx", type="primary",
                           mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    if db.sync is not None and st.button("Save to GitHub now", key="export_sync", disabled=not can_edit):
        db.sync.changed()
        db.sync.flush()
        state = db.sync.status
        (st.success if state["state"] == "saved" else st.error)(
            "Saved to the workbook on GitHub." if state["state"] == "saved" else state["error"])


def render_first_run(db: Database, can_edit: bool):
    left, right = st.columns(2)
    with left:
        st.subheader("Import the dataset workbook")
        _import_box(db, can_edit, "first_import")
    with right:
        st.subheader("Or start from scratch")
        _new_trimester(db, can_edit, "first_trimester")


def render(ctx: Ctx):
    st.title("Setup")
    read_only_note(ctx)
    tabs = st.tabs(["Trimester", "Subjects", "Timetable", "Holidays", "Rules", "Import"])

    # ---- trimester -----------------------------------------------------------
    with tabs[0]:
        st.subheader(ctx.tri["name"])
        with st.form(rev_key("tri")):
            a, b = st.columns(2)
            name = a.text_input("Name", value=ctx.tri["name"])
            class_name = b.text_input("Class", value=ctx.tri["class_name"] or "")
            c, d, e = st.columns(3)
            start = c.date_input("First day", value=as_date(ctx.tri["start_date"]), format="DD-MM-YYYY")
            end = d.date_input("Last teaching day", value=as_date(ctx.tri["end_date"]), format="DD-MM-YYYY")
            exam = e.date_input("Exams start", value=as_date(ctx.tri["exam_start"]), format="DD-MM-YYYY",
                                help="No classes are expected from this date.")
            if ctx.ended:
                st.caption("This trimester has ended. Its dates can still be corrected; everything else is view-only.")
            if st.form_submit_button("Save trimester", type="primary", disabled=not ctx.passcode_ok):
                try:
                    if end and end <= start:
                        raise ValidationError("The last teaching day must be after the first day.")
                    ctx.db.update("trimesters", ctx.tid, {"name": check_name(name, "Name"), "class_name": class_name,
                                                          "start_date": start, "end_date": end, "exam_start": exam})
                    saved("Trimester saved.")
                except (ValidationError, DatabaseError) as exc:
                    show_error(exc)
        with st.expander("Add another trimester"):
            _new_trimester(ctx.db, ctx.passcode_ok, "new_trimester")
        with st.expander("Delete this trimester"):
            st.caption(f"Deletes {ctx.tri['name']} with its {len(ctx.subjects)} subjects, {len(ctx.att)} attendance periods "
                       f"and {len(ctx.tasks)} tasks. This cannot be undone.")
            typed = st.text_input("Type the trimester name to confirm", key=rev_key("del_tri"))
            if st.button("Delete trimester", disabled=not ctx.can_edit or typed != ctx.tri["name"]):
                try:
                    ctx.db.delete("trimesters", ctx.tid)
                    saved(f"{ctx.tri['name']} deleted.")
                except DatabaseError as exc:
                    show_error(exc)

    # ---- subjects ------------------------------------------------------------
    with tabs[1]:
        st.caption("Weights are the marks each part is worth in the internal total. Leave them blank if the formula for a "
                   "subject is not confirmed. 'Max absent hours' is for subjects with a fixed allowance; the stricter rule applies.")
        s = ctx.subjects
        frame = pd.DataFrame({
            "id": s["id"], "Subject": s["name"], "Code": s["code"], "Short name": s["abbreviation"],
            "Marks type": s["marks_type"], "Total marks": s["total_marks"], "Credits": s["credits"],
            "Threshold %": s["threshold"] * 100, "Max absent hours": s["max_absent_hours"],
            "In 85% check": s["counts_for_check"].astype(bool), "CIA 1": s["w_cia1"], "CIA 2": s["w_cia2"],
            "CIA 3": s["w_cia3"], "Labs": s["w_lab"], "Attendance": s["w_att"],
            "Planned hours": s["planned_hours"]}).reset_index(drop=True)

        def prepare(row):
            name = check_name(row["Subject"] if isinstance(row["Subject"], str) else "", "Subject name")
            code = check_subject_code(row["Code"] if isinstance(row["Code"], str) else "")
            threshold = row["Threshold %"]
            if pd.notna(threshold) and not 0 < threshold <= 100:
                raise ValidationError(f"{name}: the threshold must be between 1 and 100.")
            counts = True if pd.isna(row["In 85% check"]) else bool(row["In 85% check"])
            if counts and pd.isna(threshold) and pd.isna(row["Max absent hours"]):
                threshold = 85.0
            return {"name": name, "code": code or None, "abbreviation": row["Short name"],
                    "marks_type": row["Marks type"], "total_marks": row["Total marks"], "credits": row["Credits"],
                    "threshold": None if pd.isna(threshold) else threshold / 100,
                    "max_absent_hours": row["Max absent hours"], "counts_for_check": int(counts),
                    "w_cia1": row["CIA 1"], "w_cia2": row["CIA 2"], "w_cia3": row["CIA 3"], "w_lab": row["Labs"],
                    "w_att": row["Attendance"],
                    "planned_hours": None if pd.isna(row["Planned hours"]) else int(row["Planned hours"])}

        weight = lambda label: st.column_config.NumberColumn(label, min_value=0.0, step=1.0, help="Marks this part is worth")
        editor_form(ctx, "subjects", "subjects", frame, {
            "Subject": st.column_config.TextColumn(required=True, width="medium"),
            "Code": st.column_config.TextColumn(help="For example MCA411-2"),
            "Marks type": st.column_config.SelectboxColumn(options=sorted(set(MARK_TYPES) | set(s["marks_type"].dropna()))),
            "Total marks": st.column_config.NumberColumn(min_value=0, step=25),
            "Credits": st.column_config.NumberColumn(min_value=0, step=1),
            "Threshold %": st.column_config.NumberColumn(min_value=1.0, max_value=100.0, step=1.0),
            "Max absent hours": st.column_config.NumberColumn(min_value=0, step=1),
            "In 85% check": st.column_config.CheckboxColumn(default=True),
            "CIA 1": weight("CIA 1"), "CIA 2": weight("CIA 2"), "CIA 3": weight("CIA 3"), "Labs": weight("Labs"),
            "Attendance": weight("Attendance"),
            "Planned hours": st.column_config.NumberColumn(min_value=0, step=1,
                                                           help="Hours in the programme structure, e.g. 75")},
            prepare, {"trimester_id": ctx.tid})
        st.caption("Deleting a subject also deletes its timetable slots, attendance and tasks.")

    # ---- timetable -------------------------------------------------------------
    with tabs[2]:
        t = ctx.timetable
        if not t.empty:
            grid = t.assign(slot=[f"{as_time(a):%H:%M}–{as_time(b):%H:%M}" for a, b in zip(t["start_time"], t["end_time"])])
            grid = grid.pivot_table(index="day_name", columns="slot", values="label", aggfunc=" / ".join)
            grid = grid.reindex([d for d in DAY_NAMES if d in grid.index]).fillna("")
            grid.index.name = "Day"
            st.dataframe(grid, width="stretch")
        st.caption("One row per period. A two-period lab is two rows. Library periods have no subject and count as 0 hours.")
        order = {d: i for i, d in enumerate(DAY_NAMES)}
        t = t.assign(_o=t["day_name"].map(order)).sort_values(["_o", "start_time"]) if not t.empty else t
        frame = pd.DataFrame({
            "id": t["id"], "Day": t["day_name"], "Start": t["start_time"], "End": t["end_time"],
            "Subject": t["subject_id"].map(ctx.subject_names), "Label": t["label"], "Type": t["session_type"],
            "Hours": t["hours"]}).reset_index(drop=True)

        def prepare_slot(row):
            start, end = as_time(row["Start"]), as_time(row["End"])
            if row["Day"] not in DAY_NAMES[:6] or not start or not end:
                raise ValidationError("Every timetable row needs a day, a start time and an end time.")
            if end <= start:
                raise ValidationError(f"{row['Day']} {start:%H:%M}: the end time must be after the start time.")
            subject = row["Subject"] if isinstance(row["Subject"], str) else None
            library = row["Type"] == "Library" or subject is None
            hours = 0 if library else (1 if pd.isna(row["Hours"]) else int(row["Hours"]))
            return {"day_name": row["Day"], "start_time": start, "end_time": end,
                    "subject_id": None if library else ctx.subject_id(subject),
                    "label": row["Label"] if isinstance(row["Label"], str) else (subject or "Library"),
                    "session_type": row["Type"] if isinstance(row["Type"], str) else "Theory", "hours": hours}

        editor_form(ctx, "timetable", "timetable", frame, {
            "Day": st.column_config.SelectboxColumn(options=DAY_NAMES[:6], required=True),
            "Start": st.column_config.TimeColumn(format="HH:mm", required=True, step=300),
            "End": st.column_config.TimeColumn(format="HH:mm", required=True, step=300),
            "Subject": st.column_config.SelectboxColumn(options=sorted(ctx.subject_ids)),
            "Label": st.column_config.TextColumn(help="What the printed timetable says, e.g. PP LAB"),
            "Type": st.column_config.SelectboxColumn(options=SESSION_TYPES, default="Theory"),
            "Hours": st.column_config.NumberColumn(min_value=0, max_value=4, step=1, default=1)},
            prepare_slot, {"trimester_id": ctx.tid}, height=420)

    # ---- holidays ----------------------------------------------------------------
    with tabs[3]:
        third = st.toggle("Every third Saturday is a holiday", value=ctx.settings["third_saturday_holiday"] == "1",
                          disabled=not ctx.passcode_ok)
        if ctx.passcode_ok and third != (ctx.settings["third_saturday_holiday"] == "1"):
            ctx.db.set_setting("third_saturday_holiday", "1" if third else "0")
            saved("Third-Saturday rule updated.")
        st.caption("Add any other day without classes: a holiday, a cancelled day or an event. Holidays apply to every trimester.")
        h = ctx.holidays
        frame = pd.DataFrame({"id": h["id"], "Date": pd.to_datetime(h["day_date"]), "Reason": h["reason"]}).reset_index(drop=True)

        def prepare_holiday(row):
            day = as_date(row["Date"])
            if not day:
                raise ValidationError("Every holiday needs a date.")
            return {"day_date": day, "reason": row["Reason"] if isinstance(row["Reason"], str) else "Holiday"}

        editor_form(ctx, "holidays", "holidays", frame, {
            "Date": st.column_config.DateColumn(format="DD-MM-YYYY", required=True),
            "Reason": st.column_config.TextColumn(width="large")}, prepare_holiday, can_edit=ctx.passcode_ok)

    # ---- rules -------------------------------------------------------------------
    with tabs[4]:
        s = ctx.settings
        with st.form(rev_key("rules")):
            st.markdown("**Daily extra class**")
            c, d, e = st.columns(3)
            extra_start = c.time_input("Starts", value=as_time(s["extra_start"]), step=300)
            extra_end = d.time_input("Ends", value=as_time(s["extra_end"]), step=300)
            extra_from = e.date_input("Extra classes run every weekday from", value=as_date(s["extra_daily_from"] or None),
                                      format="DD-MM-YYYY", help="Leave empty if there is no daily extra class.")
            extra_until = st.date_input("…until (leave empty if not announced)", value=as_date(s["extra_daily_until"] or None),
                                        format="DD-MM-YYYY")
            if st.form_submit_button("Save", type="primary", disabled=not ctx.passcode_ok):
                try:
                    if extra_end <= extra_start:
                        raise ValidationError("The extra class must end after it starts.")
                    for name, value in [("extra_start", f"{extra_start:%H:%M}"), ("extra_end", f"{extra_end:%H:%M}"),
                                        ("extra_daily_from", extra_from.isoformat() if extra_from else ""),
                                        ("extra_daily_until", extra_until.isoformat() if extra_until else "")]:
                        ctx.db.set_setting(name, value)
                    saved("Rules saved.")
                except (ValidationError, DatabaseError) as exc:
                    show_error(exc)
        st.subheader("Attendance marks")
        st.caption("Marks out of 5 for each attendance band. The percentage is rounded half up first, so 94.5% counts as 95%.")
        bands = ctx.bands
        frame = pd.DataFrame({"id": bands["id"], "From %": bands["min_pct"], "Marks": bands["marks"]}).reset_index(drop=True)

        def prepare_band(row):
            if pd.isna(row["From %"]) or pd.isna(row["Marks"]) or not 0 <= row["From %"] <= 100 or not 0 <= row["Marks"] <= 5:
                raise ValidationError("Each band needs a percentage from 0 to 100 and marks from 0 to 5.")
            return {"min_pct": float(row["From %"]), "marks": float(row["Marks"])}

        editor_form(ctx, "bands", "attendance_bands", frame, {
            "From %": st.column_config.NumberColumn(min_value=0.0, max_value=100.0, step=1.0, required=True),
            "Marks": st.column_config.NumberColumn(min_value=0.0, max_value=5.0, step=1.0, required=True)}, prepare_band, can_edit=ctx.passcode_ok)

    # ---- import --------------------------------------------------------------------
    with tabs[5]:
        st.subheader("Assignments dataset")
        _assignments_box(ctx.db, ctx.passcode_ok)
        st.divider()
        st.subheader("Main dataset workbook")
        _import_box(ctx.db, ctx.passcode_ok, "import")
        st.divider()
        st.subheader("Save all data as a workbook")
        _export_box(ctx.db, ctx.passcode_ok)
