"""Subject analytics: every subject side by side, then one subject in detail."""
import pandas as pd
import streamlit as st

from core import calc, charts
from .common import Ctx, chart, download, num, pct


def _hours(value) -> str:
    if value is None or pd.isna(value):
        return "—"
    return f"{value:.1f} h" if abs(value) < 48 else f"{value / 24:.1f} days"


def render(ctx: Ctx):
    st.title("Subject analytics")
    limits = calc.intensity_limits(ctx.settings)
    tasks = calc.enrich_tasks(ctx.tasks, ctx.subjects, limits, ctx.now)
    table = calc.attendance_table(ctx.att, ctx.subjects, ctx.bands, ctx.kp)
    load = calc.daily_load(ctx.tri, ctx.timetable, ctx.att, tasks, ctx.holidays, ctx.settings, ctx.today,
                           ctx.no_extra_days)
    summary = calc.subject_summary(table, tasks, ctx.subjects, load)
    core = summary[summary["counts_for_check"] == 1]
    pairs = calc.time_pairs(tasks)
    st.caption("How each subject is going: attendance, how you handle its work, its marks and its share of your week. "
               f"Timing figures use the {len(pairs)} task(s) that have both an assigned and a submitted time.")

    compare, detail, timing = st.tabs(["Compare subjects", "One subject", "Time given and taken"])

    with compare:
        show = pd.DataFrame({
            "Subject": core["subject"].str.title(),
            "Attendance (not counted)": core["pct_without"].map(lambda v: pct(v, 1)),
            "Attendance (counted)": core["pct_with"].map(lambda v: pct(v, 1)),
            "Claimed hours": core["claimed"].astype(int),
            "Share of class hours": core["load_share"].map(lambda v: pct(v, 0)),
            "Tasks": core["tasks"], "Done": core["done"],
            "On time": core["on_time"].map(lambda v: pct(v, 0)),
            "Extreme + high intensity": core["high"],
            "Avg time given": core["avg_given"].map(_hours), "Avg time taken": core["avg_taken"].map(_hours),
            "Typical time to spare": core["avg_spare"].map(_hours),
            "Lab average /10": (core["lab_avg"] / 10).map(lambda v: num(v, 2)),
        })
        st.dataframe(show, hide_index=True, width="stretch")
        st.caption("'Typical time to spare' is the median gap between submitting and the deadline; negative means late.")
        download(show, "subject_comparison")
        labs = ctx.tasks[(ctx.tasks["task_type"] == "Lab") & ctx.tasks["marks"].notna() & (ctx.tasks["max_marks"] > 0)].copy()
        labs["mark10"] = labs["marks"] / labs["max_marks"] * 10
        labs["subject"] = labs["subject_id"].map(ctx.subject_names)
        chart(charts.lab_violin, labs)

        if not core.empty:
            short = ctx.subjects.set_index("id")["abbreviation"].fillna("").map(lambda a: a.split("/")[0].strip())
            label = lambda row: short.get(row["subject_id"]) or row["subject"].title()
            c1, c2, c3 = st.columns(3)
            busiest = core.sort_values("class_hours_total", ascending=False).iloc[0]
            c1.metric("Most class hours", label(busiest), pct(busiest["load_share"], 0) + " of all hours",
                      delta_color="off", delta_arrow="off", help=busiest["subject"].title())
            lowest = core.sort_values("pct_without").iloc[0]
            c2.metric("Lowest attendance", label(lowest), pct(lowest["pct_without"], 1) + " without claims",
                      delta_color="off", delta_arrow="off", help=lowest["subject"].title())
            most_tasks = core.sort_values("tasks", ascending=False).iloc[0]
            c3.metric("Most tasks", label(most_tasks), f"{int(most_tasks['tasks'])} tasks",
                      delta_color="off", delta_arrow="off", help=most_tasks["subject"].title())

    with detail:
        if core.empty:
            st.info("No subjects yet.")
        else:
            name = st.selectbox("Subject", list(core["subject"]), format_func=str.title)
            row = core[core["subject"] == name].iloc[0]
            sid = int(row["subject_id"])
            c1, c2, c3, c4 = st.columns(4)
            c1.metric("Attendance", pct(row["pct_with"], 1),
                      f"{pct(row['pct_without'], 1)} without claims" if row["claimed"] else None,
                      delta_color="off", delta_arrow="off")
            c2.metric("Classes held", int(row["conducted"]))
            c3.metric("Tasks done", f"{int(row['done'])} / {int(row['tasks'])}")
            c4.metric("Submitted on time", pct(row["on_time"], 0))
            chart(charts.subject_radar, row)
            mine = ctx.att[ctx.att["subject_id"] == sid] if not ctx.att.empty else ctx.att
            weekly = calc.weekly_attendance(mine, ctx.subjects[ctx.subjects["id"] == sid])
            chart(charts.attendance_trend, weekly)
            st.subheader("This subject's tasks")
            t = tasks[tasks["subject_id"] == sid].sort_values("due_at", na_position="last")
            if t.empty:
                st.caption("No tasks for this subject.")
            else:
                st.dataframe(pd.DataFrame({
                    "Task": t["title"], "Type": t["task_type"],
                    "Due": t["due_at"].dt.strftime("%d %b %Y, %H:%M").fillna("—"), "State": t["state"],
                    "Time given": t["hours_given"].map(_hours), "Time taken": t["hours_taken"].map(_hours),
                    "Intensity": t["intensity"].replace("", "—"),
                    "Marks": [f"{m:g} / {x:g}" if pd.notna(m) and pd.notna(x) else "—" for m, x in zip(t["marks"], t["max_marks"])],
                }), hide_index=True, width="stretch")

    with timing:
        chart(charts.time_scatter, pairs, limits)
        if not pairs.empty:
            late = pairs[pairs["completed_at"] > pairs["due_at"]]
            c1, c2, c3 = st.columns(3)
            c1.metric("Tasks plotted", len(pairs))
            c2.metric("Finished after the deadline", len(late))
            share = (pairs["hours_taken"] / pairs["hours_given"]).median() * 100
            c3.metric("Typical share of the time used", pct(share, 0),
                      help="Median of (time taken ÷ time given). 100% means finishing right at the deadline.")
        st.caption("Each dot is one task. Dots above the dashed line were submitted after the deadline; dots left of "
                   "the solid red line were extreme (under {:g} h), and left of the dotted one high (under {:g} h).".format(*limits[:2]))
