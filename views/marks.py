"""Internal marks: scaled CIA parts, lab average, attendance marks and what is still needed."""
import pandas as pd
import streamlit as st

from core import calc, charts
from core.rules import InternalMarks
from core.timeutil import round_up
from core.validators import TASK_TYPES, ValidationError, check_name
from .common import Ctx, chart, download, editor_form, num, read_only_note

GRADED = ["CIA 1", "CIA 2", "CIA 3", "Lab"]


def render(ctx: Ctx):
    st.title("Internal marks")
    st.caption("MCA rule (Christite Handbook 2026-27, p. 35): CIA I (20) + CIA II mid-term (50) + CIA III (20) = 90, "
               "scaled to 45, plus 5 for attendance = 50 internal marks; 50-mark courses are halved. For theory + "
               "practical subjects the labs are assessed inside CIA I and CIA III, so until those marks are revealed "
               "the app estimates them from your lab average (this matches your Trimester 1 marks card exactly). "
               "Marks with decimals are always rounded up to the next whole mark. "
               "Weights can be changed per subject in Setup.")
    basis = st.radio("Attendance marks based on", ["Claims counted as present", "Claims not counted"], horizontal=True)
    column = "marks_with" if basis.startswith("Claims counted") else "marks_without"
    table = calc.attendance_table(ctx.att, ctx.subjects, ctx.bands, ctx.kp).set_index("subject_id")

    summary, details, unset = [], {}, []
    for _, sub in ctx.subjects.iterrows():
        engine = InternalMarks(sub)
        if not engine.configured:
            if (ctx.tasks["subject_id"] == sub["id"]).any() and sub["counts_for_check"] == 1:
                unset.append(sub["name"].title())
            continue
        result = engine.evaluate(ctx.tasks[ctx.tasks["subject_id"] == sub["id"]], table.loc[sub["id"], column])
        details[sub["name"]] = result
        summary.append({"subject": sub["name"], "earned": result["earned_rounded"], "known_weight": result["known_weight"],
                        "total_weight": result["total_weight"], "pending_weight": result["pending_weight"],
                        "estimated_weight": result["estimated_weight"]})
    summary = pd.DataFrame(summary)

    overview, enter = st.tabs(["Marks so far", "Enter marks"])
    with overview:
        if summary.empty:
            st.info("No subject has mark weights yet. Set them in Setup, under Subjects.")
        else:
            show = pd.DataFrame({
                "Subject": summary["subject"].str.title(),
                "Earned so far": summary["earned"].map(num),
                "Out of (decided so far)": summary["known_weight"].map(lambda v: f"{v:g}"),
                "Of which estimated from labs": summary["estimated_weight"].map(lambda v: f"{v:g}" if v else "—"),
                "Still to come": summary["pending_weight"].map(lambda v: f"{v:g}"),
                "Internal total": summary["total_weight"].map(lambda v: f"{v:g}"),
                "Final": [num(e) if p == 0 else "—" for e, p in zip(summary["earned"], summary["pending_weight"])]})
            st.dataframe(show, hide_index=True, width="stretch")
            download(show, "internal_marks")
            left, right = st.columns([2, 1])
            with left:
                chart(charts.marks_progress, summary[summary["known_weight"] > 0])
            with right:
                labs = ctx.tasks[(ctx.tasks["task_type"] == "Lab") & ctx.tasks["marks"].notna() & (ctx.tasks["max_marks"] > 0)]
                chart(charts.lab_histogram, labs["marks"] / labs["max_marks"] * 10)
            st.subheader("Part by part")
            for name, result in details.items():
                with st.expander(f"{name.title()}: {result['earned_rounded']:g} of {result['known_weight']:g} decided so far"):
                    parts = pd.DataFrame([{"Part": r.name, "Worth": f"{r.weight:g}",
                                           "Your marks": r.detail,
                                           "Scaled (exact)": "—" if r.earned is None else f"{r.earned:.2f} / {r.weight:g}"}
                                          for r in result["results"]])
                    st.dataframe(parts, hide_index=True, width="stretch")
                    if result["pending_weight"] > 0:
                        target = st.number_input("Target internal marks", min_value=0.0, max_value=float(result["total_weight"]),
                                                 value=float(round(result["total_weight"] * 0.8)), step=1.0, key=f"target_{name}")
                        # The total is rounded up, so anything above target - 1 is enough; marks needed round up too.
                        need = round_up(max(0.0, target - 1 - result["earned"] + 0.01))
                        share = need / result["pending_weight"] * 100
                        if result["earned_rounded"] >= target:
                            st.success(f"You already have enough for {target:g}.")
                        elif share > 100:
                            st.error(f"{target:g} is out of reach: it needs {need:g} of the remaining {result['pending_weight']:g} marks.")
                        else:
                            st.info(f"To reach {target:g} you need {need:g} of the remaining {result['pending_weight']:g} "
                                    f"marks ({share:.0f}%) across the parts still to come.")
        if unset:
            st.warning("Weights are not set for: " + ", ".join(unset) + ". Their marks are stored but not totalled, because "
                       "the formula for these subjects has not been confirmed. Set the weights in Setup, under Subjects.")

    with enter:
        read_only_note(ctx)
        st.caption("Enter the marks exactly as given (for example 24 out of 30). The app does the scaling.")
        chosen = st.selectbox("Subject", sorted(ctx.subject_ids))
        t = ctx.tasks[(ctx.tasks["subject_id"] == ctx.subject_ids[chosen]) & ctx.tasks["task_type"].isin(GRADED)]
        frame = pd.DataFrame({"id": t["id"], "Title": t["title"], "Type": t["task_type"], "Marks": t["marks"],
                              "Max marks": t["max_marks"]}).reset_index(drop=True)

        def prepare(row):
            title = check_name(row["Title"] if isinstance(row["Title"], str) else "", "Title")
            marks, top = row["Marks"], row["Max marks"]
            if pd.notna(marks) and (pd.isna(top) or top <= 0 or marks < 0 or marks > top):
                raise ValidationError(f"'{title}': marks must be between 0 and the maximum marks.")
            if row["Type"] not in TASK_TYPES:
                raise ValidationError(f"'{title}': choose a type.")
            return {"title": title, "task_type": row["Type"], "marks": marks, "max_marks": top}

        editor_form(ctx, f"marks_{ctx.subject_ids[chosen]}", "tasks", frame, {
            "Title": st.column_config.TextColumn(required=True, width="large"),
            "Type": st.column_config.SelectboxColumn(options=GRADED, required=True, default="Lab"),
            "Marks": st.column_config.NumberColumn(min_value=0.0, step=0.5),
            "Max marks": st.column_config.NumberColumn(min_value=0.0, step=1.0)},
            prepare, {"trimester_id": ctx.tid, "subject_id": ctx.subject_ids[chosen], "completed": 1,
                      "source": "Marks entered in app"})
