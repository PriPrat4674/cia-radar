# CIA Radar: Workload and Attendance Tracker

A personal college tracker for CHRIST (Deemed to be University) students, built with Streamlit, Pandas, NumPy,
Matplotlib and MySQL for the Python Programming course (MCA411-2, CIA 3).

It answers four questions a student has every week:

- **How heavy is this week, and do any deadlines clash?** Class hours from the timetable, extra classes and tasks due are combined into a weekly load.
- **Am I safe on attendance?** Per subject, against the 85% rule (or a fixed absent-hours limit), with two totals: claims counted and not counted.
- **What are my internal marks so far?** CIA parts are scaled, labs averaged and attendance marks read from the bands; marks with decimals are always rounded up.
- **How did my week go?** Tasks due against done, attendance and time at college.

## Screens

| Screen | What it does |
|---|---|
| **Dashboard** | |
| Overview | One-glance week: what needs attention, next deadline, week's load, lowest attendance, due-vs-done chart, coming up with intensity, attendance per subject ("can miss X of Y left"), what if I miss the next day |
| Attendance | Both totals per subject, classes you can still miss, planned hours, trend, register with unfilled periods in red, daily record, claims, Knowledge Pro check |
| Subject analytics | Subjects side by side, one subject in detail, time given against time taken, lab marks by subject |
| Internal marks | Scaled marks per part, totals rounded up to the next whole mark, marks still needed for a target, lab histogram |
| Weekly review | Per-week performance figures and charts |
| **Record** | |
| Today | "Attended all classes" in one tap, mark or swap each class (e.g. Library → Operating System), daily extra-class question, whole-day holiday/cancel/event, "what if I miss today?" |
| Tasks | Quick add from one line of text, full form, high-intensity flag, mark done, edit and delete |
| Setup | Trimesters, subjects, timetable, holidays, daily extra class, attendance-mark bands, workbook import and download |

## Run it on your computer

1. Start MySQL and install the packages:

   ```bash
   pip install -r requirements.txt
   ```

2. Copy `.streamlit/secrets.example.toml` to `.streamlit/secrets.toml` and fill in your MySQL user name, password and an edit passcode.
3. Start the app:

   ```bash
   streamlit run app.py
   ```

4. On first run, upload `CIA_Radar_Dataset.xlsx` on the welcome screen. The `cia_radar` database and its
   tables are created automatically.

Anyone can view the app; changes need the edit passcode.

## How the code is organised

| File | Role | Syllabus unit |
|---|---|---|
| `core/db.py` | `Database` class over the Python DB-API (`mysql-connector-python`): connection, parameterised SQL, CRUD | Unit 5 |
| `schema.sql` | Table definitions | Unit 5 |
| `core/rules.py` | Abstract classes `AttendanceRule` and `Component` with subclasses; `SubjectPolicy`, `InternalMarks` | Unit 2 (OOP) |
| `core/validators.py` | Regular expressions for subject codes, dates and the quick-add task line; custom exception | Unit 2 (re, exceptions) |
| `core/calc.py` | Attendance, workload and review figures with Pandas and NumPy (grouping, masks, hierarchical index) | Unit 3 |
| `core/charts.py` | Bar, stacked bar, horizontal bar, line, histogram, stem, scatter and violin plots; light and dark colours | Unit 4 (Matplotlib) |
| `views/*.py`, `app.py` | Streamlit screens: tabs, columns, forms, editable tables | Unit 4 (Streamlit) |
| `core/importer.py`, `core/timeutil.py` | Custom modules: workbook import and date helpers | Unit 1 |
| `core/exporter.py`, `core/embedded.py`, `core/github_sync.py` | Custom modules: save all data as a workbook, the online app's own MySQL server, saving online changes to GitHub | Units 1 and 5 |

Every record belongs to a trimester, and subjects, thresholds, mark weights and attendance bands are stored in tables,
so another trimester is added through Setup or the workbook without changing code.

## Put it online (Streamlit Community Cloud)

Streamlit Community Cloud runs the app on a Linux machine whose disk is wiped on every restart. So the online app
runs its **own MySQL 8.4 server on that machine** (`core/embedded.py`), and the **workbook in this repository is
the permanent record**:

1. On start, the app downloads the official MySQL 8.4 server for Linux, starts it (reachable only by the app),
   and loads `data/CIA_Radar_Dataset.xlsx` (plus `data/Assignments_Dataset.xlsx` the very first time).
2. Every change made online (with the edit passcode) is written back into `data/CIA_Radar_Dataset.xlsx` on
   GitHub a few seconds later (`core/exporter.py`, `core/github_sync.py`), so the next start loads it.
3. `packages.txt` installs the two Linux libraries MySQL needs.

Steps:

1. Push this folder to a GitHub repository (`app.py` at the top). `.streamlit/secrets.toml` is never uploaded.
2. On GitHub, create a fine-grained personal access token for this repository only, with **Contents: Read and
   write**.
3. On share.streamlit.io, deploy the repository with main file `app.py`; under **Advanced settings** pick
   Python 3.13 and paste the secrets in the format of Option B in `.streamlit/secrets.example.toml`.

The first visit after a restart takes a minute or two while MySQL is downloaded and started.
To make the online data match your computer, use Setup → Import → *Save all data as a workbook* locally and
replace `data/CIA_Radar_Dataset.xlsx` in the repository with the downloaded file.

## Testing

The app was tested at three levels (unit, module and combined) on a throwaway in-memory SQLite database, so the
tests never touched real data: single functions, the workbook import against real documents (Knowledge Pro totals
and the Trimester 1 marks card), saving a workbook and loading it back exactly, the online save-and-restart cycle
against a stand-in GitHub server, and every screen of the app. The test files are kept outside this repository.
