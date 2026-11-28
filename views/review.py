"""Weekly performance review: work due against work done, attendance and time at college."""
import pandas as pd
import streamlit as st

from core import calc, charts
from core.timeutil import fmt_duration, week_start
from .common import Ctx, attendance_metric, chart, download, num, pct


def render(ctx: Ctx):
    st.title("Weekly review")
    tasks = calc.enrich_tasks(ctx.tasks, ctx.subjects, calc.intensity_limits(ctx.settings), ctx.now)
    review = calc.weekly_review(ctx.tri, ctx.att, tasks, ctx.subjects, ctx.today)
    if review.empty:
        st.info("The review starts once the trimester has begun.")
        return
    labels = {f"Week of {w:%d %B %Y}": w for w in review["week"][::-1]}
    picked = st.selectbox("Week", list(labels))
    row = review[review["week"] == labels[picked]].iloc[0]
    if labels[picked] == week_start(ctx.today):
        st.caption("This week is still in progress.")
    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("Tasks done / due", f"{int(row['tasks_done'])} / {int(row['tasks_due'])}")
    attendance_metric(c2, "Attendance", row["pct_with"], row["pct_without"])
    c3.metric("Time at college", fmt_duration(row["college_minutes"]) if row["college_minutes"] else "—")
    c4.metric("Extreme + high intensity", int(row["high_intensity"]))
    c5.metric("Heaviest day", row["heaviest_day"] or "—")
    if row["extracurricular"]:
        st.caption(f"Extracurricular hours this week: {int(row['extracurricular'])} (shown here only; not part of the 85% check).")
    if row["claimed"]:
        st.markdown(f":orange-background[{int(row['claimed'])} claimed hour(s) this week]")

    tab_work, tab_load, tab_time = st.tabs(["Work due and done", "Workload per week", "Time at college"])
    with tab_work:
        chart(charts.due_vs_done, review, week_start(ctx.today))
    with tab_load:
        st.caption("Load = class hours + extra-class hours + tasks due. Weeks well above the usual are marked 'heavy'.")
        load = calc.daily_load(ctx.tri, ctx.timetable, ctx.att, tasks, ctx.holidays, ctx.settings, ctx.today,
                               ctx.no_extra_days)
        chart(charts.workload, calc.weekly_load(load, float(ctx.settings["task_weight"])), week_start(ctx.today),
              float(ctx.settings["task_weight"]))
    with tab_time:
        days = calc.college_minutes(ctx.att)
        chart(charts.college_hours, days.tail(14))
        st.caption("Estimated from the first and the last class you attended each day.")

    with st.expander("All weeks in a table"):
        out = pd.DataFrame({
            "Week starting": review["week"], "Tasks due": review["tasks_due"].astype(int),
            "Tasks done": review["tasks_done"].astype(int), "Done %": review["completion"].map(lambda v: pct(v, 0)),
            "Extreme + high intensity": review["high_intensity"].astype(int), "Class hours": review["class_hours"].astype(int),
            "Attendance % (not counted)": review["pct_without"].map(lambda v: pct(v, 1)),
            "Attendance % (counted)": review["pct_with"].map(lambda v: pct(v, 1)),
            "Claimed hours": review["claimed"].astype(int), "Extracurricular hours": review["extracurricular"].astype(int),
            "Hours at college": (review["college_minutes"] / 60).map(lambda v: num(v, 1)),
            "Heaviest day": review["heaviest_day"]})
        st.dataframe(out, hide_index=True, width="stretch")
        download(out, "weekly_review")

    with st.expander("Hours attended per subject, per week"):
        pivot = calc.hours_by_week_and_subject(ctx.att, ctx.subjects)
        if pivot.empty:
            st.caption("No daily record yet.")
        else:
            pivot.index = [f"{w:%d %b}" for w in pivot.index]
            st.dataframe(pivot, width="stretch")
