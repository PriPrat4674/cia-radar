"""Overview: the one-glance dashboard (layout from the Theme Studio mock-up).

Heading → one "needs attention" box → four key figures → weekly chart beside what is coming up →
attendance by subject → "what if I miss the next class day?". Detail lives on the other pages.
"""
import datetime as dt
import html

import pandas as pd
import streamlit as st

from core import calc, charts
from core.timeutil import as_date, week_start
from .common import Ctx, chart, num, theme_mode

# Theme tokens (Classic Blue & Adobe), light and dark.
TOKENS = {
    "light": {"surface": "#FBF8F3", "line": "#DDD3C4", "fg": "#0F2340", "muted": "#5A6478", "accent": "#0F4C81",
              "soft": "#DCE6F1", "due": "#D9D0C2", "ok": "#2F6E5A", "warn": "#9A5F14", "high": "#B34B1A",
              "ext": "#A8231F", "mod": "#9A5F14", "norm": "#5A6478",
              "series": ["#0F4C81", "#C8561F", "#3E7B6E", "#6B5A8E", "#4E86B8", "#8A6A3A", "#A8231F"]},
    "dark": {"surface": "#12243F", "line": "#213656", "fg": "#EDE5D8", "muted": "#A3AEC2", "accent": "#F08A4B",
             "soft": "#33291F", "due": "#233A5C", "ok": "#7CC4A8", "warn": "#E7B65A", "high": "#F08A4B",
             "ext": "#F2877F", "mod": "#E7B65A", "norm": "#A3AEC2",
             "series": ["#7FB0E0", "#F08A4B", "#7CC4B2", "#B9A8E6", "#9CC7EE", "#D9B47F", "#F2877F"]},
}


def _css(t: dict) -> str:
    return f"""<style>
.cr-head h1{{font-family:'Inter Tight',system-ui,sans-serif;font-weight:700;letter-spacing:-.02em;margin:0;font-size:2rem;color:{t['fg']}}}
.cr-head .flair{{font-style:italic;font-weight:500;color:{t['accent']}}}
.cr-head p{{margin:.2rem 0 0;color:{t['muted']}}}
.cr-tag{{display:inline-block;font-size:.78rem;padding:3px 10px;border-radius:999px;border:1px solid {t['line']};color:{t['muted']}}}
.cr-kpis{{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px}}
@media (max-width:900px){{.cr-kpis{{grid-template-columns:repeat(2,minmax(0,1fr))}}}}
.cr-card{{background:{t['surface']};border:1px solid {t['line']};border-radius:6px;padding:14px 16px;min-width:0}}
.cr-card h4{{margin:0 0 8px;font-size:.72rem;letter-spacing:.12em;text-transform:uppercase;color:{t['muted']};font-weight:600}}
.cr-card .v{{font-family:'Inter Tight',system-ui,sans-serif;font-size:1.9rem;font-weight:700;line-height:1.05;color:{t['fg']};font-variant-numeric:tabular-nums}}
.cr-card .s{{font-size:.84rem;color:{t['muted']};margin-top:4px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}}
.cr-card.alert{{border-color:{t['high']}}} .cr-card.alert .v{{color:{t['high']}}}
.cr-task{{display:grid;grid-template-columns:10px minmax(0,1fr) auto;gap:10px;align-items:center;padding:9px 0;border-top:1px solid {t['line']}}}
.cr-task:first-of-type{{border-top:0}}
.cr-task b{{display:block;font-weight:600;font-size:.92rem;color:{t['fg']};overflow:hidden;text-overflow:ellipsis;white-space:nowrap}}
.cr-task small{{color:{t['muted']};font-size:.8rem}}
.cr-dot{{width:10px;height:10px;border-radius:50%;display:inline-block}}
.cr-pill{{font-size:.68rem;font-weight:700;letter-spacing:.05em;padding:3px 9px;border-radius:999px;border:1px solid currentColor;white-space:nowrap}}
.cr-pill.Extreme{{background:{t['ext']};border-color:{t['ext']};color:{t['surface']}}}
.cr-pill.High{{color:{t['high']}}} .cr-pill.Moderate{{color:{t['mod']}}} .cr-pill.Normal{{color:{t['norm']}}}
.cr-clash{{margin-top:8px;padding:8px 11px;border-radius:6px;border:1px dashed {t['warn']};color:{t['warn']};font-size:.85rem}}
.cr-row .pc small{{display:block;font-weight:400;font-size:.72rem;color:{t['muted']}}}
.cr-row{{display:grid;grid-template-columns:minmax(0,200px) minmax(0,1fr) 112px 150px;gap:12px;align-items:center;font-size:.88rem;padding:5px 0;color:{t['fg']}}}
.cr-row .nm{{display:flex;gap:8px;align-items:center;min-width:0}} .cr-row .nm span{{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}}
.cr-track{{position:relative;height:8px;border-radius:99px;background:{t['due']}}}
.cr-track .fill{{position:absolute;inset:0 auto 0 0;border-radius:99px}}
.cr-track .l85{{position:absolute;top:-4px;bottom:-4px;width:2px;left:50%;background:{t['fg']};opacity:.5}}
.cr-row .pc{{text-align:right;font-variant-numeric:tabular-nums;font-weight:600}}
.cr-row .miss{{text-align:right;font-size:.78rem;color:{t['muted']}}} .cr-row .miss.tight{{color:{t['warn']};font-weight:600}}
@media (max-width:640px){{.cr-row{{grid-template-columns:minmax(0,1fr) 60px}} .cr-row .cr-track,.cr-row .miss{{grid-column:1/-1;text-align:left}}}}
.cr-whatif{{background:{t['soft']};border-color:transparent}}
.cr-whatif p{{margin:0;color:{t['fg']}}}
</style>"""


def _e(text) -> str:
    return html.escape(str(text))


def _short(subjects: pd.DataFrame) -> pd.Series:
    """Subject id -> short label ('PP', 'DSA', ...)."""
    s = subjects.set_index("id")
    return s["abbreviation"].fillna("").map(lambda a: a.split("/")[0].strip()).where(
        lambda x: x != "", s["name"].str.title())


def _hours(h) -> str:
    if h is None or pd.isna(h):
        return "—"
    return f"{h:.0f} h" if h < 48 else f"{h / 24:.0f} days"


def _go(section: str, page: str):
    st.session_state["nav_section"] = section
    st.session_state["nav_page"] = page


def _attention(ctx, tasks, weeks, table, this_week) -> tuple:
    """Everything that needs action, most important first: (urgent items, other items)."""
    urgent, other = [], []
    graded = ctx.subjects[ctx.subjects["counts_for_check"] == 1]
    if not graded.empty and graded["planned_hours"].isna().all():
        urgent.append("Re-import **CIA_Radar_Dataset.xlsx** (Record → Setup → Import, without 'Replace') to add "
                      "planned hours and the handbook marks rules.")
    if not ctx.ended and not ctx.tasks.empty and ctx.tasks["assigned_at"].isna().all():
        urgent.append("Import **Assignments_Dataset.xlsx** (Record → Setup → Import → Assignments dataset).")
    below = table[(table["counts_for_check"] == 1) & (~table["ok_with"])]
    if not below.empty:
        urgent.append("**Attendance below the limit:** " + ", ".join(s.title() for s in below["subject"]))
    overdue = tasks[(tasks["completed"] != 1) & (tasks["state"] == "Overdue")]
    if not overdue.empty:
        urgent.append(f"**{len(overdue)} overdue:** " + "; ".join(f"{r['subject'].title()} – {r['title']}"
                                                                 for _, r in overdue.head(3).iterrows()))
    if not ctx.ended:
        gaps = calc.unrecorded_days(ctx.tri, ctx.timetable, ctx.att, ctx.holidays, ctx.settings,
                                    ctx.today - dt.timedelta(days=1))
        if not gaps.empty:
            recent = gaps[gaps["date"] >= ctx.today - dt.timedelta(days=7)]
            text = f"**{len(gaps)} day(s) not fully marked**"
            if not recent.empty:
                text += " (last 7 days: " + ", ".join(f"{d:%a %d}" for d in recent["date"]) + ")"
            other.append(text + ". Record → Today.")
    proj = calc.hours_projection(ctx.att, ctx.subjects, ctx.kp, ctx.timetable, ctx.tri, ctx.holidays,
                                 ctx.settings, ctx.today)
    if not proj.empty and (proj["shortfall"] > 0).any():
        short = proj[proj["shortfall"] > 0]
        other.append("**Planned hours at risk:** " + ", ".join(
            f"{r['subject'].title()} {r['projected']}/{r['planned']}" for _, r in short.iterrows()))
    heavy = weeks[(weeks["heavy"]) & (weeks["week"] > this_week)]
    if not heavy.empty:
        other.append("**Heavy weeks ahead:** " + ", ".join(f"week of {w:%d %b}" for w in heavy["week"]))
    return urgent, other


def render(ctx: Ctx):
    t = TOKENS[theme_mode()]
    st.html(_css(t))
    limits = calc.intensity_limits(ctx.settings)
    tasks = calc.enrich_tasks(ctx.tasks, ctx.subjects, limits, ctx.now)
    load = calc.daily_load(ctx.tri, ctx.timetable, ctx.att, tasks, ctx.holidays, ctx.settings, ctx.today,
                           ctx.no_extra_days)
    weeks = calc.weekly_load(load, float(ctx.settings["task_weight"]))
    table = calc.attendance_table(ctx.att, ctx.subjects, ctx.bands, ctx.kp)
    core = table[(table["counts_for_check"] == 1) & (table["conducted"] > 0)]
    short = _short(ctx.subjects)
    colour = {sid: t["series"][i % len(t["series"])] for i, sid in enumerate(core["subject_id"])}

    # ---- heading ---------------------------------------------------------------
    start = as_date(ctx.tri["start_date"])
    shown_day = min(ctx.today, calc.last_class_day(ctx.tri) or ctx.today)
    this_week = week_start(shown_day)
    week_no = (this_week - week_start(start)).days // 7 + 1
    last = calc.last_class_day(ctx.tri)
    sub = f"{this_week:%a %d} – {this_week + dt.timedelta(days=5):%a %d %B %Y}"
    if last and not ctx.ended:
        weeks_left = max(0, (last - ctx.today).days) // 7
        sub += f" · {weeks_left} week{'s' if weeks_left != 1 else ''} to the last teaching day"
    elif ctx.ended:
        sub += f" · {ctx.tri['name']} ended on {last:%d %B %Y}"
    off = calc.day_off_reason(ctx.today, ctx.tri, ctx.holidays, ctx.settings)
    tag = f'<span class="cr-tag">Today: {_e(off)}</span>' if off and not ctx.ended else ""
    st.html(f'<div class="cr-head"><h1>Week {week_no} <span class="flair">at a glance</span></h1>'
            f'<p>{_e(sub)} &nbsp;{tag}</p></div>')

    # ---- one attention box ---------------------------------------------------------
    urgent, other = _attention(ctx, tasks, weeks, table, this_week)
    if urgent or other:
        box = st.error if urgent else st.warning
        lines = urgent + other
        box("\n".join(f"- {x}" for x in lines[:3]))
        if len(lines) > 3:
            with st.expander(f"{len(lines) - 3} more to look at"):
                st.markdown("\n".join(f"- {x}" for x in lines[3:]))

    # ---- four key figures ----------------------------------------------------------
    open_tasks = tasks[(tasks["completed"] != 1) & tasks["due_at"].notna()]
    upcoming = open_tasks[open_tasks["hours_left"] >= 0].sort_values("due_at")
    cards = []
    if upcoming.empty:
        cards.append(("Next deadline", "None", "Nothing due", False))
    else:
        n = upcoming.iloc[0]
        cards.append(("Next deadline", _hours(n["hours_left"]),
                      f"{short.get(n['subject_id'], '')} · {n['title']} · {n['due_at']:%a %H:%M}",
                      n["hours_left"] < 24))
    wk = weeks[weeks["week"] == this_week]
    if wk.empty:
        cards.append(("This week's load", "—", "No classes or deadlines", False))
    else:
        w = wk.iloc[0]
        cards.append(("This week's load", num(w["score"]),
                      f"{int(w['class_hours'] + w['extra_hours'])} class hours + {int(w['tasks_due'])} tasks", bool(w["heavy"])))
    if core.empty:
        cards.append(("Lowest attendance", "—", "No classes yet", False))
    elif core["pct_without"].min() >= 100:
        cards.append(("Lowest attendance", "100%", "All subjects at 100%", False))
    else:
        # Your own attendance (claims not counted); the claims-counted figure is in the note.
        low = core.sort_values(["pct_without", "subject"]).iloc[0]
        cards.append(("Lowest attendance", f"{low['pct_without']:.1f}%",
                      f"{low['subject'].title()} · {int(low['attended'])} of {int(low['conducted'])}"
                      f" · {low['pct_with']:.1f}% with claims", not low["ok_without"]))
    marks = core["marks_without"].dropna()
    if marks.empty:
        cards.append(("Attendance marks", "—", "None yet", False))
    else:
        worst = core.loc[marks.idxmin()]
        note = ("Every subject at 95% or above" if marks.min() >= 5
                else f"Lowest: {worst['subject'].title()} · {num(worst['marks_with'])} with claims")
        cards.append(("Attendance marks", f"{marks.min():g} / 5", note, marks.min() < 3))
    st.html('<div class="cr-kpis">' + "".join(
        f'<div class="cr-card{" alert" if alert else ""}"><h4>{_e(h)}</h4><div class="v">{_e(v)}</div>'
        f'<div class="s" title="{_e(s)}">{_e(s)}</div></div>' for h, v, s, alert in cards) + "</div>")

    # ---- weekly chart beside what is coming up ------------------------------------
    left, right = st.columns([1.35, 1])
    with left:
        review = calc.weekly_review(ctx.tri, ctx.att, tasks, ctx.subjects, shown_day)
        chart(charts.due_vs_done, review, this_week)
    with right:
        rows = []
        for _, r in upcoming.head(4).iterrows():
            level = r["intensity"] or "Normal"
            dot = colour.get(r["subject_id"], t["muted"])
            rows.append(f'<div class="cr-task"><i class="cr-dot" style="background:{dot}"></i>'
                        f'<div><b title="{_e(r["title"])}">{_e(r["title"])}</b><small>{_e(short.get(r["subject_id"], ""))}'
                        f' · due {r["due_at"]:%a %d %b, %H:%M} · {_e(_hours(r["hours_given"]))} given</small></div>'
                        f'<span class="cr-pill {level}">{level.upper()}</span></div>')
        clash = calc.deadline_clashes(tasks)
        clash = clash[clash["date"] >= ctx.today]
        clash_html = ""
        if not clash.empty:
            c = clash.iloc[0]
            clash_html = f'<div class="cr-clash">Clash: {c["date"]:%a %d %b} has {int(c["count"])} deadlines.</div>'
        body = "".join(rows) or f'<p style="color:{t["muted"]};margin:0">Nothing due. Add tasks in Record → Tasks.</p>'
        st.html(f'<div class="cr-card"><h4>Coming up</h4>{body}{clash_html}</div>')

    # ---- attendance by subject --------------------------------------------------------
    if not core.empty:
        remaining = calc.remaining_hours(ctx.timetable, ctx.tri, ctx.holidays, ctx.settings, ctx.today)
        projection = calc.hours_projection(ctx.att, ctx.subjects, ctx.kp, ctx.timetable, ctx.tri, ctx.holidays,
                                           ctx.settings, ctx.today)
        budget = calc.add_budget(core, ctx.subjects, remaining, projection).set_index("subject_id")
        pos = lambda v: max(0.0, min(100.0, (v - 70) / 30 * 100))           # 70-100% scale: 85% in the middle
        rows = []
        for _, r in core.iterrows():
            b = budget.loc[r["subject_id"]]
            miss, left = int(b["budget"]), int(b["classes_left"])
            col = colour[r["subject_id"]]
            mine, claimed = r["pct_without"], r["pct_with"]
            extra = (f'<small>{claimed:.1f}% with claims</small>' if round(claimed, 1) != round(mine, 1)
                     else '<small>no claims</small>')
            rows.append(f'<div class="cr-row"><div class="nm"><i class="cr-dot" style="background:{col}"></i>'
                        f'<span title="{_e(r["subject"].title())}">{_e(r["subject"].title())}</span></div>'
                        f'<div class="cr-track"><div class="fill" style="width:{pos(mine):.1f}%;background:{col}"></div>'
                        f'<div class="l85" title="85%"></div></div><div class="pc">{mine:.1f}%{extra}</div>'
                        f'<div class="miss{" tight" if miss <= 2 else ""}" title="Classes you can still skip and stay at '
                        f'85% by the last teaching day (claims not counted)">can miss {miss} of {left} left</div></div>')
        st.html(f'<div class="cr-card"><h4>Attendance by subject · your own % (claims not counted) · 85% line marked'
                f'</h4>{"".join(rows)}</div>')

    # ---- what if I miss the next class day? -------------------------------------------
    if ctx.ended:
        return
    day = ctx.today
    for _ in range(14):
        if calc.day_off_reason(day, ctx.tri, ctx.holidays, ctx.settings) is None:
            break
        day += dt.timedelta(days=1)
    sched = calc.scheduled_classes(ctx.timetable, day, day, ctx.tri, ctx.holidays, ctx.settings)
    if sched.empty:
        return
    effect = calc.what_if_missed(table, ctx.subjects, ctx.bands, sched)
    if effect.empty:
        return
    bits = []
    for _, e in effect.iterrows():
        text = f"{e['subject'].title()} {e['missed_with']:.1f}%"
        if pd.notna(e["marks_now_with"]) and e["marks_missed_with"] < e["marks_now_with"]:
            text += f" (marks {e['marks_now_with']:g}→{e['marks_missed_with']:g})"
        if not e["ok_without"]:
            text += " — below the limit"
        bits.append(text)
    label = "today" if day == ctx.today else f"{day:%A}"
    with st.container():
        st.html(f'<div class="cr-card cr-whatif"><p><b>What if I miss {label}?</b> ' + _e("; ".join(bits)) + ".</p></div>")
        b1, b2, _ = st.columns([1, 1, 3])
        b1.button("Mark today", type="primary", on_click=_go, args=("Record", "Today"), width="stretch")
        b2.button("Open attendance", on_click=_go, args=("Dashboard", "Attendance"), width="stretch")
