"""Attendance: both totals per subject, the trend, the daily record and the Knowledge Pro check."""
import datetime as dt

import pandas as pd
import streamlit as st

from core import calc, charts
from core.rules import CLAIM_STATUSES, STATUSES
from core.timeutil import as_date, as_time
from core.validators import ValidationError
from core.db import DatabaseError
from .common import shortfall_warnings, BAD, CLAIM, GOOD, WARN, Ctx, chart, download, editor_form, highlight, num, pct, read_only_note, saved, show_error


def _state(row) -> str:
    if not row["conducted"]:
        return "No classes yet"
    if not row["ok_with"]:
        return "Below the limit"
    if not row["ok_without"]:
        return "Safe only if claims are accepted"
    if row["can_miss"] <= 1:
        return "Close to the limit"
    return "Safe"


def _short_names(ctx: Ctx) -> dict:
    s = ctx.subjects.set_index("id")
    short = s["abbreviation"].fillna(s["name"]) if "abbreviation" in s else s["name"]
    return {int(i): str(a).split("/")[0].strip() for i, a in short.items()}


def _register(ctx: Ctx, d0: dt.date, d1: dt.date):
    """Day-by-period register; timetabled periods with nothing recorded are empty and red."""
    grid, missing = calc.attendance_register(ctx.tri, ctx.timetable, ctx.att, ctx.holidays, ctx.settings,
                                             _short_names(ctx), d0, d1)
    if grid.empty:
        st.caption("No classes in these dates.")
        return
    style = pd.DataFrame("", index=grid.index, columns=grid.columns)
    for d, t in missing:
        style.loc[d, t] = highlight(BAD)
    for d in grid.index:
        for t in grid.columns:
            if isinstance(grid.loc[d, t], str) and "absent" in grid.loc[d, t]:
                style.loc[d, t] = highlight(WARN)
    view = grid.fillna("—")
    view.index = [f"{d:%a %d %b}" for d in grid.index]
    view.columns = [f"{t:%H:%M}" for t in grid.columns]
    style.index, style.columns = view.index, view.columns
    n = len(missing)
    st.markdown(f"**Register** · {'**:red[' + str(n) + ' period(s) not filled]** — red cells' if n else 'every period filled'}"
                " · amber = absent")
    st.dataframe(view.style.apply(lambda _: style, axis=None), width="stretch",
                 height=min(38 + 35 * len(view), 460))


NOT_MARKED = "Not marked"


def _fill_missing(ctx: Ctx):
    """Every timetabled period so far with nothing recorded, in one table: pick a status, save once."""
    start = as_date(ctx.tri["start_date"])
    end = min(ctx.today, calc.last_class_day(ctx.tri) or ctx.today)
    if not start or end < start:
        return
    sched = calc.scheduled_classes(ctx.timetable, start, end, ctx.tri, ctx.holidays, ctx.settings)
    if sched.empty:
        return
    taken = set() if ctx.att.empty else set(zip(ctx.att["class_date"].map(as_date), ctx.att["start_time"].map(as_time)))
    gaps = sched[[(d, as_time(t)) not in taken for d, t in zip(sched["class_date"], sched["start_time"])]]
    if gaps.empty:
        return
    frame = pd.DataFrame({"Date": gaps["class_date"].map(lambda d: f"{d:%a %d %b}"),
                          "Time": [f"{as_time(s):%H:%M}–{as_time(e):%H:%M}" for s, e in zip(gaps["start_time"], gaps["end_time"])],
                          "Subject": gaps["subject_id"].map(ctx.subject_names), "Status": NOT_MARKED}).reset_index(drop=True)
    with st.expander(f"Fill the {len(frame)} red period(s) here", expanded=True):
        st.caption("Pick a status for each, or use 'Set every unmarked row to'. Cancelled = no class was held "
                   "(left out of the percentage). Change the subject if another one was taught.")
        with st.form(f"fill_missing_{len(frame)}"):
            edited = st.data_editor(frame, hide_index=True, width="stretch", num_rows="fixed", disabled=not ctx.can_edit,
                                    column_config={"Date": st.column_config.TextColumn(disabled=True),
                                                   "Time": st.column_config.TextColumn(disabled=True),
                                                   "Subject": st.column_config.SelectboxColumn(options=sorted(ctx.subject_ids), required=True),
                                                   "Status": st.column_config.SelectboxColumn(options=[NOT_MARKED, *STATUSES], required=True)},
                                    height=min(38 + 35 * len(frame), 420))
            a, b = st.columns([2, 1])
            bulk = a.selectbox("Set every unmarked row to", ["(leave them)", *STATUSES])
            go = b.form_submit_button("Save", type="primary", disabled=not ctx.can_edit, width="stretch")
        if go:
            try:
                rows = []
                for (_, g), (_, e) in zip(gaps.iterrows(), edited.iterrows()):
                    status = e["Status"] if e["Status"] != NOT_MARKED else (bulk if bulk in STATUSES else None)
                    if status:
                        rows.append({"trimester_id": ctx.tid, "subject_id": ctx.subject_id(e["Subject"]),
                                     "class_date": g["class_date"], "start_time": as_time(g["start_time"]),
                                     "end_time": as_time(g["end_time"]), "status": status, "hours": int(g["hours"]),
                                     "is_extra": 0, "source": "Filled in app (missing period)"})
                n = ctx.db.insert_many("attendance", rows) if rows else 0
                saved(f"{n} period(s) saved." if n else "Nothing to save: no status was chosen.")
            except (ValidationError, DatabaseError) as exc:
                show_error(exc)


STATE_COLOURS = {"Below the limit": BAD, "Safe only if claims are accepted": WARN, "Close to the limit": WARN, "Safe": GOOD}


def render(ctx: Ctx):
    st.title("Attendance")
    table = calc.attendance_table(ctx.att, ctx.subjects, ctx.bands, ctx.kp)
    last_day = max(ctx.att["class_date"].map(as_date)) if not ctx.att.empty else ctx.today
    remaining = calc.remaining_hours(ctx.timetable, ctx.tri, ctx.holidays, ctx.settings, max(last_day, ctx.today - dt.timedelta(days=1)))
    projection = calc.hours_projection(ctx.att, ctx.subjects, ctx.kp, ctx.timetable, ctx.tri, ctx.holidays,
                                       ctx.settings, ctx.today)
    table = calc.add_budget(table, ctx.subjects, remaining, projection)
    table["state"] = table.apply(_state, axis=1)
    core = table[table["counts_for_check"] == 1]
    total = calc.overall(table)

    st.caption("Two totals are shown everywhere. **Claims not counted**: only classes you sat in count as present. "
               "**Claims counted**: co-curricular, medical and placement classes count as present too.")
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Overall, claims not counted", pct(total["pct_without"], 2))
    c2.metric("Overall, claims counted", pct(total["pct_with"], 2))
    c3.metric("Claimed hours", int(total["claimed"]))
    c4.metric("Subjects below the limit", int((~core["ok_with"]).sum()))

    shortfall_warnings(ctx, projection)

    by_subject, planned_tab, trend, daily, claims, kp_tab = st.tabs(
        ["By subject", "Planned hours", "Trend", "Daily record", "Claims", "Missing days and Knowledge Pro"])

    with planned_tab:
        if projection.empty:
            st.info("No subject has planned hours yet. Add them in Setup, under Subjects (e.g. 75 for Python and DSA).")
        else:
            st.caption("Planned hours come from the programme structure. 'Held so far' starts from the Knowledge Pro "
                       "totals and adds the daily record after that date. 'Still timetabled' counts the regular "
                       "timetable up to the last teaching day; daily extra classes are not included because their "
                       "subject is only known on the day.")
            last = calc.last_class_day(ctx.tri)
            out = pd.DataFrame({
                "Subject": projection["subject"].str.title(), "Planned": projection["planned"],
                "Held so far": projection["held"], "Attended so far": projection["attended"],
                f"Still timetabled (to {last:%d %b})" if last else "Still timetabled": projection["still_timetabled"],
                "Projected total": projection["projected"], "Short of plan": projection["shortfall"],
                "85% of plan": projection["need_to_attend"], "Still to attend for that": projection["still_to_attend"]})
            st.dataframe(out.style.map(lambda v: highlight(WARN) if isinstance(v, (int, float)) and v > 0 else "",
                                       subset=["Short of plan"]), hide_index=True, width="stretch")
            download(out, "planned_hours")

    with by_subject:
        show = pd.DataFrame({
            "Subject": table["subject"].str.title(), "Held": table["conducted"], "Attended": table["attended"],
            "Claimed": table["claimed"], "Absent": table["absent"], "Pending": table["pending"],
            "% claims not counted": table["pct_without"].map(lambda v: pct(v, 2)),
            "% claims counted": table["pct_with"].map(lambda v: pct(v, 2)),
            "Attendance marks /5 (not counted / counted)": [f"{num(a)} / {num(b)}" for a, b in zip(table["marks_without"], table["marks_with"])],
            "Status": [s if c else "Not part of the check" for s, c in zip(table["state"], table["counts_for_check"])],
            "Classes left": table["classes_left"], "Can miss": table["budget"],
            "Must attend in a row": table["must_attend"],
            "Rule": table["rule"], "Based on": table["source"],
        })
        st.dataframe(show.style.map(lambda v: highlight(STATE_COLOURS[v]) if v in STATE_COLOURS else "", subset=["Status"]),
                     hide_index=True, width="stretch")
        st.caption("Can miss = classes you can skip and still stay at 85% (claims not counted).")
        download(show, "attendance_by_subject")
        thresholds = ctx.subjects["threshold"].dropna()
        chart(charts.attendance_bars, core, float(thresholds.mode().iloc[0]) * 100 if not thresholds.empty else 85.0)
    with trend:
        weekly = calc.weekly_attendance(ctx.att, ctx.subjects)
        chart(charts.attendance_trend, weekly)
        if not weekly.empty:
            out = pd.DataFrame({"Week starting": weekly["week"], "Hours held": weekly["hours"].astype(int),
                                "Attended": weekly["attended"].astype(int), "Claimed": weekly["claimed"].astype(int),
                                "Week % (not counted)": weekly["pct_without"].round(2),
                                "Week % (counted)": weekly["pct_with"].round(2),
                                "So far % (not counted)": weekly["running_without"].round(2),
                                "So far % (counted)": weekly["running_with"].round(2)})
            st.dataframe(out, hide_index=True, width="stretch")
            download(out, "attendance_by_week")

    with daily:
        read_only_note(ctx)
        if ctx.att.empty:
            st.info("There is no day-by-day record for this trimester yet. Totals above come from Knowledge Pro. "
                    "Use the Today screen, or import the daily record, to start one.")
        f1, f2 = st.columns([1, 2])
        start = as_date(ctx.tri["start_date"]) or ctx.today
        end = min(ctx.today, calc.last_class_day(ctx.tri) or ctx.today)
        period = f1.date_input("Dates", value=(max(start, end - dt.timedelta(days=13)), end), format="DD-MM-YYYY")
        chosen = f2.multiselect("Subjects", sorted(ctx.subject_ids), placeholder="All subjects")
        if isinstance(period, tuple) and len(period) == 2:
            _register(ctx, *period)
        _fill_missing(ctx)
        a = ctx.att.copy()
        if isinstance(period, tuple) and len(period) == 2 and not a.empty:
            a = a[(a["class_date"].map(as_date) >= period[0]) & (a["class_date"].map(as_date) <= period[1])]
        if chosen and not a.empty:
            a = a[a["subject_id"].isin([ctx.subject_ids[c] for c in chosen])]
        frame = pd.DataFrame({
            "id": a["id"], "Date": pd.to_datetime(a["class_date"]), "Start": a["start_time"], "End": a["end_time"],
            "Subject": a["subject_id"].map(ctx.subject_names), "Status": a["status"], "Hours": a["hours"],
            "Extra class": a["is_extra"].astype(bool), "Source": a["source"]}).reset_index(drop=True)

        def prepare(row):
            day, start, end = as_date(row["Date"]), as_time(row["Start"]), as_time(row["End"])
            if not day or not start or not end:
                raise ValidationError("Every row needs a date, a start time and an end time.")
            if end <= start:
                raise ValidationError(f"{day:%d-%m-%Y}: the end time must be after the start time.")
            if row["Status"] not in STATUSES:
                raise ValidationError("Choose a status for every row.")
            hours = row["Hours"]
            return {"class_date": day, "start_time": start, "end_time": end, "subject_id": ctx.subject_id(row["Subject"]),
                    "status": row["Status"], "hours": 1 if pd.isna(hours) else int(hours),
                    "is_extra": int(bool(row["Extra class"])) if not pd.isna(row["Extra class"]) else 0,
                    "source": row["Source"] if isinstance(row["Source"], str) else "Entered in app"}

        editor_form(ctx, "att_daily", "attendance", frame, {
            "Date": st.column_config.DateColumn(format="DD-MM-YYYY", required=True),
            "Start": st.column_config.TimeColumn(format="HH:mm", required=True),
            "End": st.column_config.TimeColumn(format="HH:mm", required=True),
            "Subject": st.column_config.SelectboxColumn(options=sorted(ctx.subject_ids), required=True),
            "Status": st.column_config.SelectboxColumn(options=STATUSES, required=True),
            "Hours": st.column_config.NumberColumn(min_value=0, max_value=6, step=1, default=1),
            "Extra class": st.column_config.CheckboxColumn(default=False),
            "Source": st.column_config.TextColumn(disabled=True)}, prepare, {"trimester_id": ctx.tid}, height=420)
        st.caption(f"{len(frame)} of {len(ctx.att)} recorded periods shown.")
        download(frame.drop(columns="id").assign(Date=frame["Date"].dt.strftime("%d-%m-%Y")), "attendance_daily_record")

    with claims:
        c = ctx.att[ctx.att["status"].isin(CLAIM_STATUSES)] if not ctx.att.empty else ctx.att
        if c.empty:
            st.info("No claimed classes. Mark a class as Co-curricular, Medical or Placement on the Today screen to claim it.")
        else:
            st.markdown(f":orange-background[**{int(c['hours'].sum())} claimed hour(s)**] count as present only in the "
                        "'claims counted' total.")
            by_type = c.groupby("status")["hours"].sum()
            cols = st.columns(len(CLAIM_STATUSES))
            for col, kind in zip(cols, CLAIM_STATUSES):
                col.metric(kind, int(by_type.get(kind, 0)))
            out = pd.DataFrame({"Date": c["class_date"].map(lambda d: f"{as_date(d):%a %d-%m-%Y}"),
                                "Time": [f"{as_time(s):%H:%M}–{as_time(e):%H:%M}" for s, e in zip(c["start_time"], c["end_time"])],
                                "Subject": c["subject_id"].map(ctx.subject_names).str.title(),
                                "Claim type": c["status"], "Hours": c["hours"]})
            st.dataframe(out.style.map(lambda v: highlight(CLAIM), subset=["Claim type"]), hide_index=True, width="stretch")
            download(out, "attendance_claims")

    with kp_tab:
        cmp = calc.kp_comparison(ctx.att, ctx.subjects, ctx.kp)
        if cmp.empty:
            st.info("No Knowledge Pro totals have been imported for this trimester.")
        else:
            st.caption(f"Knowledge Pro totals as of {cmp['as_of'].iloc[0]:%d %B %Y}, against the daily record up to the same date. "
                       "A positive gap means Knowledge Pro counted classes that are not in the daily record.")
            out = pd.DataFrame({"Subject": cmp["subject"].str.title(), "Knowledge Pro held": cmp["kp_conducted"],
                                "Knowledge Pro present": cmp["kp_present"], "In daily record": cmp["in_daily_record"],
                                "Gap": cmp["gap"]})
            st.dataframe(out.style.map(lambda v: highlight(WARN) if v != 0 else "", subset=["Gap"]),
                         hide_index=True, width="stretch")
            missing = int(cmp["gap"].clip(lower=0).sum())
            if missing:
                st.warning(f"{missing} period(s) that Knowledge Pro counted are not in the daily record.")
        st.subheader("Days missing from the daily record")
        days = calc.unrecorded_days(ctx.tri, ctx.timetable, ctx.att, ctx.holidays, ctx.settings,
                                    min(ctx.today, calc.last_class_day(ctx.tri) or ctx.today))
        if days.empty:
            st.success("Every timetabled class so far is in the daily record.")
        else:
            short = ctx.subjects.set_index("id")["abbreviation"].fillna(ctx.subjects.set_index("id")["name"])
            short = short.map(lambda a: str(a).split("/")[0].strip())
            out = pd.DataFrame({
                "Date": days["date"].map(lambda d: f"{d:%a %d %b %Y}"), "State": days["state"],
                "Timetabled hours": days["timetabled"], "Recorded": days["recorded"], "Missing": days["missing"],
                "Timetable says": days["subject_ids"].map(lambda ids: ", ".join(short.get(i, "?") for i in ids))})
            st.dataframe(out, hide_index=True, width="stretch")
            st.caption("To fill a day: Record → Today → pick the date, set each class to what the portal shows "
                       "(or swap the subject if it was different), then Save the day. 'Partly recorded' days may "
                       "simply have had a class cancelled — mark it Cancelled so it stops showing here.")
            download(out.assign(Date=days["date"].map(lambda d: f"{d:%d-%m-%Y}")), "missing_days")
