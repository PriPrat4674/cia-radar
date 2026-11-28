"""Database access through the Python DB-API (mysql-connector-python).

Everything the app stores goes through the `Database` class: one place for
connecting, running parameterised SQL, and turning rows into DataFrames.

The app always uses MySQL: the one on your computer, or (online) the server that
core/embedded.py starts. SQLite (also DB-API) is supported only so the app can be
tested without a server; `Database` adapts the two spots where they differ
(the %s placeholder and AUTO_INCREMENT).
"""
import datetime as dt
import sqlite3
import threading
from pathlib import Path

import numpy as np
import pandas as pd

from .timeutil import as_date, as_datetime, as_time

ROOT = Path(__file__).resolve().parent.parent
SCHEMA_FILE = ROOT / "schema.sql"

# Table -> columns the app may write. Identifiers cannot be passed as SQL
# parameters, so they are checked against this list instead.
TABLES = {
    "trimesters": ["name", "class_name", "start_date", "end_date", "exam_start"],
    "subjects": ["trimester_id", "name", "code", "abbreviation", "marks_type", "total_marks", "credits",
                 "threshold", "max_absent_hours", "counts_for_check", "w_cia1", "w_cia2", "w_cia3", "w_lab", "w_att",
                 "planned_hours"],
    "timetable": ["trimester_id", "day_name", "start_time", "end_time", "subject_id", "label", "session_type", "hours"],
    "holidays": ["day_date", "reason"],
    "attendance": ["trimester_id", "subject_id", "class_date", "start_time", "end_time", "status", "hours",
                   "is_extra", "source"],
    "tasks": ["trimester_id", "subject_id", "title", "task_type", "assigned_at", "due_at", "completed",
              "completed_at", "marks", "max_marks", "source"],
    "attendance_bands": ["min_pct", "marks"],
    "kp_totals": ["trimester_id", "subject_id", "as_of", "conducted", "present"],
    "day_flags": ["class_date", "no_extra", "working_day"],
}
TIME_COLUMNS = {"start_time", "end_time"}
DATE_COLUMNS = {"start_date", "end_date", "exam_start", "day_date", "class_date", "as_of"}
DATETIME_COLUMNS = {"assigned_at", "due_at", "completed_at"}

DEFAULT_SETTINGS = {
    "third_saturday_holiday": "1",
    "intensity_extreme": "3",
    "intensity_high": "12",
    "intensity_moderate": "24",
    "extra_start": "12:45",
    "extra_end": "13:45",
    "extra_daily_from": "",
    "extra_daily_until": "",
    "task_weight": "1",
}


class DatabaseError(Exception):
    """Any failure while talking to the database.

    str(error) is a plain-language message for the person using the app;
    `detail` keeps the technical text for whoever is fixing it.
    """

    def __init__(self, message: str, detail: str = ""):
        super().__init__(message)
        self.detail = detail


# MySQL error numbers -> what to tell the person using the app.
FRIENDLY = {
    2003: "Can't reach the database. On your Mac, start MySQL (in Terminal: brew services start mysql), then reload.",
    2005: "Can't find the database server. Check the host name in the app's secrets.",
    2013: "The connection to the database was lost. Reload the page to try again.",
    1045: "The database did not accept the user name or password in the app's secrets.",
    1062: "That entry already exists.",
    1406: "One of the values is too long. Shorten it and try again.",
    1451: "This record is still used elsewhere, so it can't be removed.",
    1452: "This refers to something that no longer exists. Reload the page and try again.",
}


def friendly(exc: Exception, doing: str) -> DatabaseError:
    """Turn a driver error into a DatabaseError with a message a student can act on."""
    code = getattr(exc, "errno", None)
    text = str(exc)
    if code in FRIENDLY:
        message = FRIENDLY[code]
    elif "UNIQUE constraint" in text:
        message = FRIENDLY[1062]
    elif "FOREIGN KEY constraint" in text:
        message = FRIENDLY[1451]
    else:
        message = f"Something went wrong while {doing}. Please try again; if it keeps happening, reload the page."
    return DatabaseError(message, detail=text)


def clean_value(value):
    """Convert pandas/NumPy values into plain Python ones the driver accepts."""
    if value is None:
        return None
    if isinstance(value, (pd.Timestamp,)):
        return None if pd.isna(value) else value.to_pydatetime()
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating, float)):
        return None if np.isnan(value) else float(value)
    if isinstance(value, (np.bool_, bool)):
        return int(value)
    if value is pd.NaT:
        return None
    if isinstance(value, str):
        return value.strip() or None
    return value


class Database:
    def __init__(self, connect):
        """`connect` is a function returning a new DB-API connection."""
        self._connect = connect
        self._conn = None
        self._sqlite = None
        self._lock = threading.Lock()      # Streamlit serves each browser tab from its own thread
        self.on_change = None              # called after every successful write (online: save the workbook)
        self.sync = None                   # the GitHub workbook saver, when the app has one

    def _changed(self):
        if self.on_change is not None:
            self.on_change()

    # ---- connection handling -------------------------------------------
    def connection(self):
        try:
            if self._conn is None:
                self._conn = self._connect()
            elif hasattr(self._conn, "ping"):          # MySQL: reconnect if the server dropped us
                self._conn.ping(reconnect=True, attempts=2, delay=1)
        except Exception as exc:  # connection dropped and could not be restored
            self._conn = None
            try:
                self._conn = self._connect()
            except Exception as exc2:
                raise friendly(exc2, "connecting to the database") from exc
        if self._sqlite is None:
            self._sqlite = isinstance(self._conn, sqlite3.Connection)
        return self._conn

    def _sql(self, sql: str) -> str:
        """SQL is written for MySQL (%s placeholders); SQLite (tests only) uses ?."""
        return sql.replace("%s", "?") if self._sqlite else sql

    def close(self):
        if self._conn is not None:
            try:
                self._conn.close()
            finally:
                self._conn = None

    # ---- low-level SQL --------------------------------------------------
    def execute(self, sql: str, params=()):
        with self._lock:
            result = self._execute(sql, params)
        self._changed()
        return result

    def _execute(self, sql: str, params=()):
        conn = self.connection()
        cur = conn.cursor()
        try:
            cur.execute(self._sql(sql), tuple(clean_value(p) for p in params))
            conn.commit()
            return cur.lastrowid
        except Exception as exc:
            conn.rollback()
            raise friendly(exc, "saving your changes") from exc
        finally:
            cur.close()

    def query(self, sql: str, params=()) -> pd.DataFrame:
        with self._lock:
            return self._query(sql, params)

    def _query(self, sql: str, params=()) -> pd.DataFrame:
        conn = self.connection()
        cur = conn.cursor()
        try:
            cur.execute(self._sql(sql), tuple(clean_value(p) for p in params))
            columns = [d[0] for d in cur.description]
            rows = cur.fetchall()
            conn.commit()  # end the read transaction so later reads see fresh data
        except Exception as exc:
            raise friendly(exc, "reading your data") from exc
        finally:
            cur.close()
        frame = pd.DataFrame([list(r) for r in rows], columns=columns)
        return self._normalise(frame)

    @staticmethod
    def _normalise(frame: pd.DataFrame) -> pd.DataFrame:
        for col in frame.columns:
            if col in TIME_COLUMNS:
                frame[col] = frame[col].map(as_time).astype(object)
            elif col in DATE_COLUMNS:
                frame[col] = frame[col].map(as_date).astype(object)
            elif col in DATETIME_COLUMNS:
                frame[col] = pd.to_datetime(frame[col].map(as_datetime))
        return frame

    # ---- CRUD helpers ---------------------------------------------------
    @staticmethod
    def _check(table: str, columns):
        if table not in TABLES:
            raise DatabaseError("Something went wrong inside the app.", detail=f"Unknown table '{table}'.")
        bad = [c for c in columns if c not in TABLES[table]]
        if bad:
            raise DatabaseError("Something went wrong inside the app.",
                                detail=f"Unknown column(s) for {table}: {', '.join(bad)}")

    def insert(self, table: str, data: dict) -> int:
        self._check(table, data)
        cols = list(data)
        sql = f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))})"
        return self.execute(sql, [data[c] for c in cols])

    def insert_many(self, table: str, rows: list) -> int:
        """Insert a list of dicts (all with the same keys) in one round trip."""
        if not rows:
            return 0
        cols = list(rows[0])
        self._check(table, cols)
        sql = f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))})"
        with self._lock:
            count = self._insert_many(sql, cols, rows)
        self._changed()
        return count

    def _insert_many(self, sql, cols, rows) -> int:
        conn = self.connection()
        cur = conn.cursor()
        try:
            cur.executemany(self._sql(sql), [tuple(clean_value(r[c]) for c in cols) for r in rows])
            conn.commit()
        except Exception as exc:
            conn.rollback()
            raise friendly(exc, "saving your changes") from exc
        finally:
            cur.close()
        return len(rows)

    def update(self, table: str, row_id: int, data: dict) -> None:
        self._check(table, data)
        if not data:
            return
        sets = ", ".join(f"{c} = %s" for c in data)
        self.execute(f"UPDATE {table} SET {sets} WHERE id = %s", [*data.values(), int(row_id)])

    def delete(self, table: str, row_id: int) -> None:
        self._check(table, [])
        self.execute(f"DELETE FROM {table} WHERE id = %s", [int(row_id)])

    def table(self, table: str, trimester_id=None, order_by: str = "id") -> pd.DataFrame:
        self._check(table, [])
        if trimester_id is not None and "trimester_id" in TABLES[table]:
            return self.query(f"SELECT * FROM {table} WHERE trimester_id = %s ORDER BY {order_by}", [trimester_id])
        return self.query(f"SELECT * FROM {table} ORDER BY {order_by}")

    # ---- day flags ------------------------------------------------------
    def set_day_flag(self, day, **values) -> None:
        """Set day-level answers (no_extra, working_day) without losing the other flag for that day."""
        found = self.query("SELECT id FROM day_flags WHERE class_date = %s", [day])
        if found.empty:
            self.insert("day_flags", {"class_date": day, **values})
        else:
            self.update("day_flags", int(found.iloc[0]["id"]), values)

    # ---- settings -------------------------------------------------------
    def settings(self) -> dict:
        values = dict(DEFAULT_SETTINGS)
        frame = self.query("SELECT name, value FROM settings")
        values.update({r["name"]: (r["value"] or "") for _, r in frame.iterrows()})
        # Third Saturdays that had classes after all (Record → Today, or "Working day" in the workbook).
        days = self.query("SELECT class_date FROM day_flags WHERE working_day = 1")["class_date"]
        values["working_days"] = ",".join(str(d)[:10] for d in days)
        return values

    def set_setting(self, name: str, value) -> None:
        self.execute("DELETE FROM settings WHERE name = %s", [name])
        self.execute("INSERT INTO settings (name, value) VALUES (%s, %s)", [name, str(value)])

    # ---- schema ---------------------------------------------------------
    def init_schema(self) -> None:
        script = SCHEMA_FILE.read_text()
        script = "\n".join(line for line in script.splitlines() if not line.strip().startswith("--"))
        self.connection()
        if self._sqlite:
            script = script.replace("INT AUTO_INCREMENT PRIMARY KEY", "INTEGER PRIMARY KEY AUTOINCREMENT")
        for statement in script.split(";"):
            if statement.strip():
                self.execute(statement)
        self._add_missing_columns()

    # Columns added after the first release. A database created earlier gets them on start-up,
    # so nobody has to delete and re-create their data.
    NEW_COLUMNS = [("subjects", "planned_hours", "INT NULL"),
                   ("day_flags", "working_day", "TINYINT NOT NULL DEFAULT 0")]

    def _add_missing_columns(self) -> None:
        for table, column, kind in self.NEW_COLUMNS:
            existing = set(self.query(f"SELECT * FROM {table} LIMIT 0").columns)
            if column not in existing:
                self.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")



def mysql_connector(config: dict):
    """Return a function that opens a MySQL connection from a settings dict (creating the database if needed)."""
    import mysql.connector

    def connect():
        settings = {
            "host": config.get("host", "localhost"),
            "port": int(config.get("port", 3306)),
            "user": config["user"],
            "password": config.get("password", ""),
            "connection_timeout": int(config.get("connection_timeout", 15)),
        }
        database = config.get("database", "cia_radar")
        try:
            return mysql.connector.connect(database=database, **settings)
        except mysql.connector.Error as exc:
            if getattr(exc, "errno", None) != 1049:  # 1049 = unknown database
                raise
            # First run on a fresh server: create the database, then connect to it.
            conn = mysql.connector.connect(**settings)
            cur = conn.cursor()
            cur.execute(f"CREATE DATABASE IF NOT EXISTS `{database.replace('`', '')}`")
            cur.close()
            conn.close()
            return mysql.connector.connect(database=database, **settings)

    return connect


def _register_adapters():
    """SQLite (tests only): store dates and times as ISO text."""
    sqlite3.register_adapter(dt.datetime, lambda v: v.strftime("%Y-%m-%d %H:%M:%S"))
    sqlite3.register_adapter(dt.date, lambda v: v.isoformat())
    sqlite3.register_adapter(dt.time, lambda v: v.strftime("%H:%M:%S"))


def sqlite_connector(path=":memory:"):
    """Tests and the offline preview only: an SQLite connection, so they run without a MySQL server.

    ':memory:' gives a throwaway database; the same connection is reused so it is not lost.
    """
    _register_adapters()
    shared = []

    def connect():
        if shared:
            return shared[0]
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(path), check_same_thread=False)
        conn.execute("PRAGMA foreign_keys = ON")       # needed for ON DELETE CASCADE
        if path == ":memory:":
            shared.append(conn)
        return conn

    return connect


# Tests replace this with their own connector (an in-memory SQLite database).
CONNECT_OVERRIDE = None


def open_database(mysql_config) -> Database:
    """Create the Database used by the app (MySQL) and make sure its tables exist.

    With `embedded = true` (the online app) the MySQL server is started on the same machine first.
    """
    config = dict(mysql_config)
    if CONNECT_OVERRIDE is None and config.get("embedded"):
        from .embedded import start
        config = start(config)
    db = Database(CONNECT_OVERRIDE or mysql_connector(config))
    db.init_schema()
    return db
