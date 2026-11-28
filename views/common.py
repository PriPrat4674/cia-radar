"""Pieces shared by every screen: the loaded data, save helpers and formatting."""
import datetime as dt
from dataclasses import dataclass

import pandas as pd
import streamlit as st

from core.db import Database, DatabaseError, clean_value
from core.timeutil import as_date, as_datetime, as_time
from core.validators import ValidationError


@dataclass
class Ctx:
    """Everything a screen needs for the selected trimester, loaded once per run."""
    db: Database
    tri: pd.Series
    subjects: pd.DataFrame
    timetable: pd.DataFrame
    holidays: pd.DataFrame
    settings: dict
    bands: pd.DataFrame
    att: pd.DataFrame
    tasks: pd.DataFrame
    kp: pd.DataFrame
    no_extra_days: set
    can_edit: bool
    today: dt.date
    now: dt.datetime
    ended: bool = False          # the trimester is over: its own records are view-only
    passcode_ok: bool = False    # the edit passcode is right (for things that are not tied to one trimester)

    @property
    def tid(self) -> int:
        return int(self.tri["id"])

    @property
    def subject_names(self) -> dict:
        return {int(r["id"]): r["name"] for _, r in self.subjects.iterrows()}

    @property
    def subject_ids(self) -> dict:
        return {r["name"]: int(r["id"]) for _, r in self.subjects.iterrows()}

    def subject_id(self, name) -> int:
        if name is None or pd.isna(name) or name not in self.subject_ids:
            raise ValidationError("Choose a subject for every row.")
        return self.subject_ids[name]


def load_context(db: Database, tri: pd.Series, can_edit: bool, today, now, ended: bool = False) -> Ctx:
    tid = int(tri["id"])
    settings = db.settings()
    return Ctx(db=db, tri=tri, subjects=db.table("subjects", tid, "name"),
               timetable=db.table("timetable", tid), holidays=db.table("holidays", order_by="day_date"),
               settings=settings, bands=db.table("attendance_bands", order_by="min_pct DESC"),
               att=db.table("attendance", tid, "class_date, start_time"), tasks=db.table("tasks", tid),
               kp=db.table("kp_totals", tid),
               no_extra_days={as_date(d) for d in db.query("SELECT class_date FROM day_flags WHERE no_extra = 1")["class_date"]},
               can_edit=can_edit and not ended, today=today, now=now, ended=ended,
               passcode_ok=can_edit)


# ---- messages that survive a rerun ------------------------------------------
def shortfall_warnings(ctx, projection: pd.DataFrame):
    """One warning listing the subjects that will not reach their planned hours on the current timetable."""
    if projection is None or projection.empty:
        return
    short = projection[projection["shortfall"] > 0]
    if short.empty:
        return
    lines = [f"- **{r['subject'].title()}**: about {r['projected']} of {r['planned']} hours, {r['shortfall']} short"
             for _, r in short.iterrows()]
    st.warning("**Planned hours at risk** (on the current timetable, before any extra classes):\n" + "\n".join(lines))


def show_error(exc: Exception):
    """A plain-language message, with any technical text folded away for whoever fixes the app."""
    st.error(str(exc))
    detail = getattr(exc, "detail", "") or (str(exc.__cause__) if exc.__cause__ else "")
    if detail:
        with st.expander("Technical details"):
            st.code(detail, language=None)


def flash(message: str, kind: str = "success"):
    st.session_state.setdefault("_flash", []).append((kind, message))


def show_flash():
    for kind, message in st.session_state.pop("_flash", []):
        getattr(st, kind)(message)


def saved(message: str):
    """Report a successful save, reset the editors and redraw with fresh data."""
    flash(message)
    st.session_state["_rev"] = st.session_state.get("_rev", 0) + 1
    st.rerun()


def rev_key(name: str) -> str:
    return f"{name}_{st.session_state.get('_rev', 0)}"


def read_only_note(ctx: Ctx):
    if ctx.ended:
        st.caption(f"{ctx.tri['name']} has ended, so it is view-only.")
    elif not ctx.can_edit:
        st.caption("View only. Enter the edit passcode in the sidebar to make changes.")


# ---- saving edits from a table ----------------------------------------------
def _same(a, b) -> bool:
    a, b = clean_value(a), clean_value(b)
    if a is None or b is None:
        return a is None and b is None
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(float(a) - float(b)) < 1e-9
    if isinstance(a, dt.datetime) or isinstance(b, dt.datetime):
        return as_datetime(a) == as_datetime(b)
    if isinstance(a, dt.time) or isinstance(b, dt.time):
        return as_time(a) == as_time(b)
    if isinstance(a, dt.date) or isinstance(b, dt.date):
        return as_date(a) == as_date(b)
    return a == b


def apply_edits(db: Database, table: str, original: pd.DataFrame, edited: pd.DataFrame, prepare, fixed=None,
                confirm_delete: bool = False) -> str:
    """Compare an edited table with the original and run the matching INSERT / UPDATE / DELETE.

    `prepare(row)` turns one displayed row into database columns and may raise ValidationError.
    Nothing is written unless every row is valid.
    """
    fixed = fixed or {}
    before = {int(r["id"]): prepare(r) for _, r in original.iterrows()}
    inserts, updates, kept = [], [], set()
    for _, row in edited.iterrows():
        if all(pd.isna(v) for k, v in row.items() if k != "id"):
            continue                                   # an empty row left in the editor
        data = prepare(row)
        if pd.isna(row.get("id")):
            inserts.append({**fixed, **data})
        else:
            rid = int(row["id"])
            kept.add(rid)
            changed = {k: v for k, v in data.items() if not _same(v, before[rid].get(k))}
            if changed:
                updates.append((rid, changed))
    deletes = [rid for rid in before if rid not in kept]
    if deletes and not confirm_delete:
        raise ValidationError(f"You removed {len(deletes)} row(s). Tick the confirmation box to delete them.")
    for data in inserts:
        db.insert(table, data)
    for rid, changed in updates:
        db.update(table, rid, changed)
    for rid in deletes:
        db.delete(table, rid)
    if not (inserts or updates or deletes):
        return "No changes to save."
    return f"Saved: {len(inserts)} added, {len(updates)} changed, {len(deletes)} deleted."


def editor_form(ctx: Ctx, key: str, table: str, frame: pd.DataFrame, column_config: dict, prepare, fixed=None,
                allow_rows: bool = True, height=None, can_edit=None):
    """A table the user can edit, with one Save button and a delete confirmation.

    `can_edit` overrides the trimester's own setting, for things shared by every trimester (holidays, bands).
    """
    allowed = ctx.can_edit if can_edit is None else can_edit
    config = {"id": None, **column_config}
    with st.form(rev_key(key)):
        edited = st.data_editor(frame, column_config=config, hide_index=True, width="stretch",
                                num_rows="dynamic" if (allow_rows and allowed) else "fixed",
                                disabled=not allowed, key=rev_key(key + "_editor"), height=height or "auto")
        confirm = st.checkbox("I confirm deleting the rows I removed", key=rev_key(key + "_confirm")) if allow_rows else False
        submitted = st.form_submit_button("Save changes", type="primary", disabled=not allowed)
    if submitted:
        try:
            saved(apply_edits(ctx.db, table, frame, edited, prepare, fixed, confirm))
        except (ValidationError, DatabaseError) as exc:
            show_error(exc)


# ---- formatting -------------------------------------------------------------
def pct(value, digits: int = 1) -> str:
    return "—" if value is None or pd.isna(value) else f"{value:.{digits}f}%"


def num(value, digits: int = 0) -> str:
    return "—" if value is None or pd.isna(value) else f"{value:.{digits}f}"


def download(frame: pd.DataFrame, name: str, label: str = "Download as CSV"):
    st.download_button(label, frame.to_csv(index=False).encode("utf-8"), file_name=f"{name}.csv", mime="text/csv",
                       key=f"dl_{name}")


def theme_mode() -> str:
    """'light' or 'dark', whichever the viewer has chosen (or their computer's setting)."""
    try:
        return "dark" if st.context.theme.type == "dark" else "light"
    except Exception:            # older Streamlit, or no browser yet (tests)
        return "light"


def chart(fig_or_builder, *args, **kwargs):
    """Draw a chart in the viewer's light or dark colours.

    Pass the chart function and its arguments, e.g. chart(charts.workload, weeks, this_week).
    """
    import matplotlib.pyplot as plt
    from core import charts
    if callable(fig_or_builder):
        charts.set_mode(theme_mode())
        fig = fig_or_builder(*args, **kwargs)
    else:
        fig = fig_or_builder
    st.pyplot(fig, width="stretch")
    plt.close(fig)


def highlight(colour: str):
    return f"background-color: {colour}; color: #1C1F3A"


# Cell highlights: soft tints with dark text, readable on both the light and the dark theme.
BAD, WARN, GOOD, CLAIM = "#F1C9C5", "#F3E2BC", "#D6E4CF", "#F6D7DD"


def attendance_metric(column, label: str, with_claims, without_claims, help_text=None):
    """One metric for both totals: the large figure counts claims, the note gives the stricter figure when it differs."""
    differs = pd.notna(with_claims) and pd.notna(without_claims) and abs(with_claims - without_claims) > 0.005
    column.metric(label, pct(with_claims), f"{pct(without_claims)} without claims" if differs else None,
                  delta_color="off", delta_arrow="off", help=help_text)
