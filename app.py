"""CIA Radar: Workload and Attendance Tracker.

Run with:  streamlit run app.py
"""
import datetime as dt
import hmac
from pathlib import Path

import streamlit as st

from core import db as dbmod
from core import embedded
from core.github_sync import WorkbookSync
from core.db import DatabaseError
from core.timeutil import as_date, now_ist
from views import attendance, marks, review, setup, subjects, tasks, today, workload
from views.common import load_context, show_error, show_flash

st.set_page_config(page_title="CIA Radar", layout="wide")

# The dashboard is what the app is for; the record screens only feed it data.
SECTIONS = {
    "Dashboard": {
        "Overview": workload.render,
        "Attendance": attendance.render,
        "Subject analytics": subjects.render,
        "Internal marks": marks.render,
        "Weekly review": review.render,
    },
    "Record": {
        "Today": today.render,
        "Tasks": tasks.render,
        "Setup": setup.render,
    },
}


def secret(name, default=None):
    try:
        return st.secrets[name]
    except Exception:            # no secrets file, or the key is missing
        return default


@st.cache_resource(show_spinner="Starting the database (the first visit after a restart can take a minute or two)...")
def get_database():
    config = dict(secret("mysql", {}))
    db = dbmod.open_database(config)
    github = dict(secret("github", {}) or {})
    sync = None
    if github.get("token") and github.get("repo"):
        sync = WorkbookSync(db, github["token"], github["repo"], github.get("branch", "main"),
                            github.get("path", "data/CIA_Radar_Dataset.xlsx"))
    if config.get("embedded"):
        # Online: the database starts empty after every restart, so load the newest saved workbook.
        latest = None
        if sync is not None:
            try:
                latest = sync.latest()
            except Exception:            # GitHub unreachable: fall back to the copy in the app's files
                latest = None
        embedded.seed_if_empty(db, Path(__file__).resolve().parent / "data", latest)
    if sync is not None:
        db.sync = sync
        db.on_change = sync.changed      # from now on every change is saved into the workbook on GitHub
    return db


def connect():
    if not secret("mysql") and dbmod.CONNECT_OVERRIDE is None:
        st.title("CIA Radar")
        st.error("The MySQL settings are missing.")
        st.markdown("Copy `.streamlit/secrets.example.toml` to `.streamlit/secrets.toml`, fill in your MySQL "
                    "user name and password, then reload this page.")
        st.stop()
    try:
        return get_database()
    except (DatabaseError, Exception) as exc:
        st.title("CIA Radar")
        show_error(exc if isinstance(exc, DatabaseError) else DatabaseError(
            "Could not open the database. Check that MySQL is running and that the details in "
            ".streamlit/secrets.toml are correct.",
            detail=f"{type(exc).__name__}: {exc}\n{getattr(exc, 'detail', '')}".strip()))
        if st.button("Try again"):
            get_database.clear()
            st.rerun()
        st.stop()


def fill_end_dates(trimesters):
    """A trimester with no last teaching day ends the day before the next one starts."""
    t = trimesters.sort_values("start_date").copy()
    starts = [as_date(d) for d in t["start_date"]]
    ends = []
    for i, end in enumerate(t["end_date"]):
        end = as_date(end)
        if end is None and i + 1 < len(starts):
            end = starts[i + 1] - dt.timedelta(days=1)
        ends.append(end)
    t["end_date"] = ends
    return t.sort_values("start_date", ascending=False)


def edit_access() -> bool:
    expected = secret("edit_passcode", "")
    if not expected:
        st.sidebar.caption("No edit passcode is set, so anyone who opens this app can change the data.")
        return True
    entered = st.sidebar.text_input("Edit passcode", type="password", help="Needed only to change data.")
    allowed = hmac.compare_digest(entered.encode(), str(expected).encode())
    if entered and not allowed:
        st.sidebar.error("That passcode is not right.")
    st.sidebar.caption("Editing is on." if allowed else "View only.")
    return allowed


def sync_status(db):
    """One line in the sidebar saying whether the latest change reached the workbook on GitHub."""
    if db.sync is None:
        return
    s = db.sync.status
    if s["state"] == "pending":
        st.sidebar.caption("Saving changes to the workbook on GitHub...")
    elif s["state"] == "saved":
        st.sidebar.caption(f"Changes saved to the workbook on GitHub at {s['at']:%H:%M}.")
    elif s["state"] == "failed":
        st.sidebar.error("The last change was not saved to GitHub. " + s["error"])


def main():
    db = connect()
    st.sidebar.title("CIA Radar")
    now = now_ist()
    try:
        trimesters = db.table("trimesters", order_by="start_date DESC")
        can_edit = edit_access()
        sync_status(db)
        if trimesters.empty:
            st.title("Welcome to CIA Radar")
            st.info("There is no trimester yet. Create one or import your dataset workbook below.")
            show_flash()
            setup.render_first_run(db, can_edit)
            return
        trimesters = fill_end_dates(trimesters)
        names = list(trimesters["name"])
        chosen = st.sidebar.selectbox("Trimester", names, index=0)
        section = st.sidebar.radio("Section", list(SECTIONS), horizontal=True, label_visibility="collapsed",
                                   key="nav_section")
        if st.session_state.get("nav_page") not in SECTIONS[section]:
            st.session_state["nav_page"] = next(iter(SECTIONS[section]))
        page = st.sidebar.radio("Go to", list(SECTIONS[section]), key="nav_page")
        st.sidebar.caption(f"{now:%a %d %b %Y, %H:%M} · India time")
        tri = trimesters[trimesters["name"] == chosen].iloc[0]
        ended = bool(tri["end_date"]) and as_date(tri["end_date"]) < now.date()
        if ended:
            st.sidebar.info(f"{chosen} ended on {as_date(tri['end_date']):%d %B %Y}. It is view-only.")
        ctx = load_context(db, tri, can_edit, now.date(), now, ended=ended)
        show_flash()
        SECTIONS[section][page](ctx)
    except DatabaseError as exc:
        show_error(exc)


main()
