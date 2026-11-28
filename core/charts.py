"""Every chart in the app, drawn with Matplotlib.

Charts follow the app theme ("Classic Blue & Adobe") and redraw in the viewer's light
or dark mode (set_mode). Navy for the main series, orange/red only for what needs attention.
"""
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from matplotlib import font_manager  # noqa: E402

# "Classic Blue & Adobe" (Theme Studio, 21 Nov 2026). Navy is the calm series colour; Adobe orange and red
# are kept for what needs attention. The names are the three series slots; CRITICAL is for alerts only.
THEMES = {
    "light": {"SURFACE": "#FBF8F3", "INK": "#0F2340", "INK_2": "#5A6478", "MUTED": "#5A6478", "GRID": "#E6DED1",
              "AXIS": "#D9D0C2", "INDIGO": "#0F4C81", "ROSE": "#3E7B6E", "GOLD": "#6B5A8E", "CRITICAL": "#A8231F",
              "HIGH": "#B34B1A",
              "EXTRA": ["#4E86B8", "#8A6A3A", "#C8561F", "#2F6E5A", "#A8231F"]},
    "dark": {"SURFACE": "#12243F", "INK": "#EDE5D8", "INK_2": "#A3AEC2", "MUTED": "#A3AEC2", "GRID": "#213656",
             "AXIS": "#233A5C", "INDIGO": "#7FB0E0", "ROSE": "#7CC4B2", "GOLD": "#B9A8E6", "CRITICAL": "#F2877F",
             "HIGH": "#F08A4B",
             "EXTRA": ["#9CC7EE", "#D9B47F", "#F08A4B", "#7CC4A8", "#F2877F"]},
}
MODE = "light"


def set_mode(mode: str):
    """Switch every colour below to the light or dark set."""
    global MODE, SURFACE, INK, INK_2, MUTED, GRID, AXIS, INDIGO, ROSE, GOLD, CRITICAL, HIGH, SERIES
    MODE = mode if mode in THEMES else "light"
    t = THEMES[MODE]
    SURFACE, INK, INK_2, MUTED, GRID, AXIS = t["SURFACE"], t["INK"], t["INK_2"], t["MUTED"], t["GRID"], t["AXIS"]
    INDIGO, ROSE, GOLD, CRITICAL = t["INDIGO"], t["ROSE"], t["GOLD"], t["CRITICAL"]
    HIGH = t["HIGH"]
    # One colour per subject in the multi-subject charts (up to eight).
    SERIES = [INDIGO, ROSE, GOLD, *t["EXTRA"]]


set_mode("light")

# Use the theme's fonts when they are installed on the machine; otherwise close substitutes.
_installed = {f.name for f in font_manager.fontManager.ttflist}
plt.rcParams["font.family"] = next((f for f in ("Inter", "Inter Tight", "Helvetica Neue", "Arial")
                                    if f in _installed), "DejaVu Sans")
TITLE_FONT = None              # titles use the same font, in bold


def _figure(width=8.0, height=3.4):
    fig, ax = plt.subplots(figsize=(width, height), dpi=150)
    fig.patch.set_facecolor(SURFACE)
    ax.set_facecolor(SURFACE)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(AXIS)
    ax.tick_params(colors=MUTED, labelsize=8, length=0)
    ax.yaxis.grid(True, color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    return fig, ax


def _finish(fig, ax, title, ylabel=None, legend=False):
    ax.set_title(title, loc="left", fontsize=11.5, color=INK, pad=10, fontfamily=TITLE_FONT,
                 fontweight="bold" if TITLE_FONT is None else "medium")
    if ylabel:
        ax.set_ylabel(ylabel, fontsize=8, color=INK_2)
    if legend:
        ax.legend(frameon=False, fontsize=8, labelcolor=INK_2, loc="upper left", bbox_to_anchor=(0, -0.14),
                  ncol=4, handlelength=1.2, columnspacing=1.4)
    fig.tight_layout()
    return fig


def _week_labels(weeks):
    return [f"{w:%d %b}" for w in weeks]


def empty(message="Nothing to show yet"):
    fig, ax = _figure(8, 2)
    ax.axis("off")
    ax.text(0.5, 0.5, message, ha="center", va="center", color=MUTED, fontsize=10, transform=ax.transAxes)
    return fig


def workload(weeks: pd.DataFrame, current_week, task_weight=1.0):
    """Stacked bars: class hours + extra-class hours + tasks due = the week's load score."""
    if weeks.empty:
        return empty()
    fig, ax = _figure(8.4, 3.6)
    x = np.arange(len(weeks))
    parts = [("Class hours", weeks["class_hours"].to_numpy(float), INDIGO),
             ("Extra-class hours", weeks["extra_hours"].to_numpy(float), ROSE),
             ("Tasks due", weeks["tasks_due"].to_numpy(float) * task_weight, GOLD)]
    bottom = np.zeros(len(weeks))
    for label, values, colour in parts:
        ax.bar(x, values, 0.62, bottom=bottom, label=label, color=colour, edgecolor=SURFACE, linewidth=1.2)
        bottom += values
    for i, (score, heavy) in enumerate(zip(weeks["score"], weeks["heavy"])):
        if heavy:
            ax.text(i, score + 0.5, "heavy", ha="center", va="bottom", fontsize=7.5, color=CRITICAL, fontweight="bold")
    ax.set_xticks(x, _week_labels(weeks["week"]), rotation=0)
    for tick, week in zip(ax.get_xticklabels(), weeks["week"]):
        if week == current_week:
            tick.set_color(INK)
            tick.set_fontweight("bold")
    ax.set_ylim(0, max(bottom.max() * 1.15, 5))
    return _finish(fig, ax, "Load per week (week starting; this week in bold)", "Load points", legend=True)



def attendance_bars(table: pd.DataFrame, threshold_pct=85.0):
    """Two bars per subject: claims not counted and claims counted, against the threshold line."""
    t = table[table["conducted"] > 0]
    if t.empty:
        return empty()
    fig, ax = _figure(8.4, 0.62 * len(t) + 1.5)
    ax.yaxis.grid(False)
    ax.xaxis.grid(True, color=GRID, linewidth=0.8)
    y = np.arange(len(t))
    low = 70.0                                         # 70-100% scale, so the 85% line sits in the middle
    ax.barh(y - 0.19, t["pct_without"].clip(lower=low) - low, 0.34, left=low, color=INDIGO,
            label="Claims not counted", edgecolor=SURFACE, linewidth=1)
    ax.barh(y + 0.19, t["pct_with"].clip(lower=low) - low, 0.34, left=low, color=ROSE,
            label="Claims counted as present", edgecolor=SURFACE, linewidth=1)
    ax.axvline(threshold_pct, color=INK_2, linewidth=1, linestyle=(0, (4, 3)))
    ax.text(threshold_pct, -0.75, f"{threshold_pct:g}% needed", ha="center", va="bottom", fontsize=7.5, color=INK_2)
    for yi, (a, b) in enumerate(zip(t["pct_without"], t["pct_with"])):
        if abs(a - b) < 0.005:
            ax.text(max(a, b, low) + 0.5, yi, f"{a:.1f}%", va="center", fontsize=7.5, color=INK_2)
        else:
            ax.text(max(a, low) + 0.5, yi - 0.19, f"{a:.1f}%", va="center", fontsize=7.5, color=INK_2)
            ax.text(max(b, low) + 0.5, yi + 0.19, f"{b:.1f}%", va="center", fontsize=7.5, color=INK_2)
    labels = [s.title() if len(s) < 34 else s.title()[:32] + "…" for s in t["subject"]]
    ax.set_yticks(y, labels)
    ax.tick_params(axis="y", labelsize=8, colors=INK_2)
    ax.invert_yaxis()
    ax.set_xlim(low, 106)
    ax.set_xticks([70, 75, 80, 85, 90, 95, 100], ["70%", "75%", "80%", "85%", "90%", "95%", "100%"])
    ax.spines["bottom"].set_visible(False)
    return _finish(fig, ax, "Attendance by subject", legend=True)


def attendance_trend(weekly: pd.DataFrame, threshold_pct=85.0):
    """Line chart: the running trimester percentage, week by week, for both totals."""
    if weekly.empty:
        return empty()
    fig, ax = _figure(8.4, 3.3)
    x = np.arange(len(weekly))
    ax.plot(x, weekly["running_with"], color=ROSE, linewidth=2, marker="o", markersize=5,
            markeredgecolor=SURFACE, markeredgewidth=1.2, label="Claims counted as present")
    ax.plot(x, weekly["running_without"], color=INDIGO, linewidth=2, marker="o", markersize=5,
            markeredgecolor=SURFACE, markeredgewidth=1.2, label="Claims not counted")
    ax.axhline(threshold_pct, color=INK_2, linewidth=1, linestyle=(0, (4, 3)))
    ax.text(len(weekly) - 0.5, threshold_pct + 0.4, f"{threshold_pct:g}% needed", ha="right", fontsize=7.5, color=INK_2)
    low = min(weekly["running_without"].min(), threshold_pct)
    ax.set_ylim(max(0, np.floor(low / 5) * 5 - 5), 101.5)
    ax.yaxis.set_major_formatter(lambda v, _: f"{v:.0f}%")
    ax.set_xticks(x, _week_labels(weekly["week"]))
    return _finish(fig, ax, "Attendance so far, after each week (week starting)", legend=True)


def marks_progress(rows: pd.DataFrame):
    """Bars: internal marks earned so far out of the marks already decided, per subject."""
    if rows.empty:
        return empty("No marks entered yet")
    fig, ax = _figure(8.4, 0.5 * len(rows) + 1.3)
    ax.yaxis.grid(False)
    ax.xaxis.grid(True, color=GRID, linewidth=0.8)
    y = np.arange(len(rows))
    pct = rows["earned"] / rows["known_weight"] * 100
    ax.barh(y, pct, 0.5, color=INDIGO)
    for yi, (p, e, k) in enumerate(zip(pct, rows["earned"], rows["known_weight"])):
        ax.text(p + 1, yi, f"{e:.1f} / {k:g}", va="center", fontsize=7.5, color=INK_2)
    ax.set_yticks(y, [s.title() for s in rows["subject"]])
    ax.tick_params(axis="y", labelsize=8, colors=INK_2)
    ax.invert_yaxis()
    ax.set_xlim(0, 115)
    ax.set_xticks([0, 25, 50, 75, 100], ["0%", "25%", "50%", "75%", "100%"])
    ax.spines["bottom"].set_visible(False)
    return _finish(fig, ax, "Internal marks earned so far (of the marks already decided)")


def lab_histogram(lab_marks: pd.Series):
    """Histogram of lab marks out of 10."""
    lab_marks = lab_marks.dropna()
    if lab_marks.empty:
        return empty("No lab marks entered yet")
    fig, ax = _figure(4.6, 3.3)
    ax.hist(lab_marks, bins=np.arange(4.75, 10.75, 0.5), color=INDIGO, edgecolor=SURFACE, linewidth=1.5)
    ax.set_xticks(np.arange(5, 10.5, 1))
    ax.yaxis.get_major_locator().set_params(integer=True)
    ax.set_xlabel("Marks out of 10", fontsize=8, color=INK_2)
    return _finish(fig, ax, f"Lab marks ({len(lab_marks)} labs)", "Number of labs")


def due_vs_done(review: pd.DataFrame, current_week=None):
    """Grouped solid bars per week: tasks due (grey) beside tasks done (blue); this week's 'done' in orange."""
    r = review[review["tasks_due"] > 0]
    if r.empty:
        return empty("No tasks with a due date yet")
    fig, ax = _figure(8.4, 3.2)
    x = np.arange(len(r))
    ax.bar(x - 0.18, r["tasks_due"], 0.32, color=INK_2, label="Due", edgecolor=SURFACE, linewidth=1)
    done_colours = [HIGH if w == current_week else INDIGO for w in r["week"]]
    ax.bar(x + 0.18, r["tasks_done"], 0.32, color=done_colours, label="Done", edgecolor=SURFACE, linewidth=1)
    if current_week in set(r["week"]):
        ax.bar([np.nan], [np.nan], color=HIGH, label="This week so far")
    ax.set_xticks(x, _week_labels(r["week"]))
    ax.set_xlim(-0.6, max(len(r) - 0.4, 5.6))          # a single week should not fill the whole chart
    ax.yaxis.get_major_locator().set_params(integer=True)
    return _finish(fig, ax, "Work due and done per week (week starting)", "Tasks", legend=True)


def college_hours(days: pd.DataFrame):
    """Stem plot: hours at college for each recent day."""
    if days.empty:
        return empty("No days recorded yet")
    fig, ax = _figure(8.4, 3.1)
    x = np.arange(len(days))
    hours = days["minutes"] / 60
    markers, stems, base = ax.stem(x, hours, basefmt=" ")
    plt.setp(stems, color=INDIGO, linewidth=2)
    plt.setp(markers, color=INDIGO, markersize=6, markeredgecolor=SURFACE, markeredgewidth=1.2)
    ax.set_xticks(x, [f"{d:%a}\n{d:%d %b}" for d in days["date"]])
    ax.set_ylim(0, max(hours.max() * 1.2, 1))
    return _finish(fig, ax, "Hours at college per day", "Hours")


def _short(name: str, limit=26) -> str:
    name = str(name).title()
    return name if len(name) <= limit else name[:limit - 1] + "…"


def time_scatter(pairs: pd.DataFrame, limits=(3, 12, 24)):
    """Scatter: hours given against hours taken, one colour per subject.

    Points above the diagonal were finished after the deadline.
    """
    if pairs.empty:
        return empty("No task has both an assigned time and a submitted time yet")
    fig, ax = _figure(8.4, 4.2)
    ax.xaxis.grid(True, color=GRID, linewidth=0.8)
    subjects = list(dict.fromkeys(pairs["subject"]))
    if len(subjects) > 8:                              # never invent a ninth colour
        keep = pairs["subject"].value_counts().index[:7]
        pairs = pairs.assign(subject=pairs["subject"].where(pairs["subject"].isin(keep), "Other"))
        subjects = list(dict.fromkeys(pairs["subject"]))
    for colour, subject in zip(SERIES, subjects):
        mine = pairs[pairs["subject"] == subject]
        ax.scatter(mine["hours_given"], mine["hours_taken"], s=46, color=colour, edgecolor=SURFACE, linewidth=1.2,
                   label=_short(subject), zorder=3)
    top = float(max(pairs["hours_given"].max(), pairs["hours_taken"].max()) * 1.08)
    ax.plot([0, top], [0, top], color=INK_2, linewidth=1, linestyle=(0, (4, 3)), zorder=2)
    ax.text(top * 0.98, top * 0.93, "deadline line", ha="right", fontsize=7.5, color=INK_2)
    extreme, high, _ = limits
    for x, label in ((extreme, f" under {extreme:g} h: extreme"), (high, f" under {high:g} h: high")):
        if x < top:
            ax.axvline(x, color=CRITICAL, linewidth=1, alpha=0.6, zorder=1, linestyle="-" if x == extreme else (0, (2, 2)))
            ax.text(x, top * (0.98 if x == extreme else 0.9), label, fontsize=7.5, color=CRITICAL, va="top")
    ax.set_xlim(0, top)
    ax.set_ylim(0, top)
    ax.set_xlabel("Hours given (assigned to due)", fontsize=8, color=INK_2)
    ax.spines["left"].set_visible(True)
    ax.spines["left"].set_color(AXIS)
    return _finish(fig, ax, "Time given against time taken", "Hours taken (assigned to submitted)", legend=True)


def lab_violin(labs: pd.DataFrame):
    """Violin plot: how lab marks (out of 10) are spread in each subject."""
    groups = [(s, g["mark10"].to_numpy()) for s, g in labs.groupby("subject") if len(g) >= 2]
    if not groups:
        return empty("Each subject needs at least two marked labs")
    fig, ax = _figure(8.4, 3.4)
    parts = ax.violinplot([g for _, g in groups], showmedians=True, showextrema=False, widths=0.7)
    for body, colour in zip(parts["bodies"], SERIES):
        body.set_facecolor(colour)
        body.set_edgecolor(colour)
        body.set_alpha(0.55)
    parts["cmedians"].set_color(INK)
    parts["cmedians"].set_linewidth(1.5)
    for i, (_, values) in enumerate(groups, start=1):
        ax.scatter(np.full(len(values), i) + np.linspace(-0.08, 0.08, len(values)), values, s=10, color=INK_2, zorder=3)
    ax.set_xticks(range(1, len(groups) + 1), [f"{_short(s, 22)}\n({len(g)} labs)" for s, g in groups])
    pad = max(0, (4 - len(groups)) / 2)          # keep one or two violins from stretching across the chart
    ax.set_xlim(0.5 - pad, len(groups) + 0.5 + pad)
    ax.set_ylim(0, 10.5)
    return _finish(fig, ax, "Lab marks by subject (line = median)", "Marks out of 10")


def subject_radar(row: pd.Series):
    """Bar chart of one subject's key rates on a 0-100 scale."""
    items = [("Attendance (not counted)", row.get("pct_without")), ("Attendance (counted)", row.get("pct_with")),
             ("Tasks done", row["done"] / row["tasks"] * 100 if row.get("tasks") else np.nan),
             ("Submitted on time", row.get("on_time")), ("Lab average", row.get("lab_avg"))]
    items = [(k, v) for k, v in items if v is not None and not pd.isna(v)]
    if not items:
        return empty("No figures for this subject yet")
    fig, ax = _figure(8.4, 0.5 * len(items) + 1.2)
    ax.yaxis.grid(False)
    ax.xaxis.grid(True, color=GRID, linewidth=0.8)
    y = np.arange(len(items))
    ax.barh(y, [v for _, v in items], 0.5, color=[INDIGO, ROSE, GOLD, INDIGO, ROSE][:len(items)])
    for yi, (_, v) in enumerate(items):
        ax.text(v + 1, yi, f"{v:.0f}%", va="center", fontsize=8, color=INK_2)
    ax.set_yticks(y, [k for k, _ in items])
    ax.tick_params(axis="y", labelsize=8, colors=INK_2)
    ax.invert_yaxis()
    ax.set_xlim(0, 112)
    ax.set_xticks([0, 25, 50, 75, 100], ["0%", "25%", "50%", "75%", "100%"])
    ax.spines["bottom"].set_visible(False)
    return _finish(fig, ax, f"{_short(row['subject'], 40)} at a glance")
