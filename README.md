# CIA Radar

**A Streamlit dashboard that tells a CHRIST University student, at a glance, whether this week is under control: deadlines, attendance per subject and internal marks.**

![Python 3.13](https://img.shields.io/badge/Python-3.13-3776AB?logo=python&logoColor=white)
![Streamlit](https://img.shields.io/badge/Streamlit-1.67-FF4B4B?logo=streamlit&logoColor=white)
![MySQL 8.4](https://img.shields.io/badge/MySQL-8.4-4479A1?logo=mysql&logoColor=white)
![Matplotlib](https://img.shields.io/badge/Charts-Matplotlib-11557C)

**Live app:** [cia-radar.streamlit.app](https://cia-radar.streamlit.app) · Python Programming (MCA411-2), CIA 3

![CIA Radar overview](docs/overview.png)

## Why

Attendance lives in Knowledge Pro, deadlines in Google Classroom, marks on paper and the timetable in an image.
None of them answers what a student actually asks: *Can I miss Monday? Which subject is close to 85%? What do I
need in CIA 3?* CIA Radar puts everything in one place and answers those questions.

## Features

- **Overview**: the week at a glance, next deadline, deadline clashes, "can miss X of Y classes left" per subject,
  and "what if I miss the next day?"
- **Attendance**: two totals per subject (claims counted and not counted) against the 85% rule or a fixed limit,
  planned-hours check, a register with unmarked periods in red, and one form to fill them.
- **Internal marks**: CIA 1 / 2 / 3 scaled by the handbook rule, labs averaged, attendance marks from the bands, and
  the marks still needed for a target. Marks with decimals are always rounded up.
- **Workload and weekly review**: load from classes, extra classes and tasks; task intensity from the time given;
  due-vs-done and weekly performance charts.
- **Today**: "Attended all classes" in one tap, swap a period's subject (Library → Operating System), extra class,
  holiday or event.
- **Setup**: trimesters, subjects, timetable and holidays; import the dataset workbook, or download all data as one.
- **View-only by default**: anyone can look; changes need the edit passcode.

## Tech stack

| Tool | Used for |
|---|---|
| Streamlit | screens, forms, editable tables |
| Pandas, NumPy | attendance, workload and marks calculations |
| Matplotlib | every chart, in light and dark versions |
| MySQL 8.4 (`mysql-connector-python`) | storage, through parameterised SQL |
| openpyxl | reading and writing the dataset workbooks |

## How it works

```mermaid
flowchart LR
    W["data/CIA_Radar_Dataset.xlsx"] -->|loaded on start| M[(MySQL)]
    M <--> A[Streamlit app]
    A -. online: every change saved back .-> W
```

- **On a computer**, the app uses the local MySQL server.
- **Online** (Streamlit Community Cloud), the machine is wiped on every restart. The app therefore starts its own
  MySQL 8.4, loads the workbook from this repository, and saves every change back into that workbook on GitHub.
  The workbook is the permanent record.

## Project structure

| Path | What it holds | Syllabus unit |
|---|---|---|
| `app.py`, `views/` | Streamlit screens: navigation, tabs, forms, editable tables | 4 |
| `core/db.py`, `schema.sql` | `Database` class over the DB-API: connection, parameterised SQL, CRUD; table definitions | 5 |
| `core/rules.py` | abstract classes for attendance rules and internal-mark components | 2 (OOP) |
| `core/validators.py` | regular expressions, input checks, custom exception | 2 |
| `core/calc.py` | attendance, workload, review and planned-hours figures (grouping, masks, hierarchical index) | 3 |
| `core/charts.py` | bar, stacked bar, line, histogram, stem, scatter and violin plots | 4 |
| `core/importer.py`, `core/exporter.py`, `core/assignments.py` | workbook in and out of the database | 1 |
| `core/embedded.py`, `core/github_sync.py` | the online app's own MySQL server; saving online changes to GitHub | 1, 5 |
| `core/timeutil.py` | date, time and rounding helpers | 1 |
| `data/` | the two dataset workbooks | |

Every record belongs to a trimester, and subjects, thresholds, mark weights and attendance bands are stored in
tables, so a new trimester is added through Setup or the workbook without changing code.

## Run it locally

Needs Python 3.13 and a running MySQL server.

```bash
git clone https://github.com/PriPrat4674/cia-radar.git
cd cia-radar
pip install -r requirements.txt
cp .streamlit/secrets.example.toml .streamlit/secrets.toml   # fill in your MySQL password and a passcode
streamlit run app.py
```

On first run, upload `data/CIA_Radar_Dataset.xlsx` on the welcome screen. The database and its tables are created
automatically.

## Deploy on Streamlit Community Cloud

1. Create a fine-grained GitHub token for this repository only, with **Contents: Read and write**.
2. On [share.streamlit.io](https://share.streamlit.io), deploy this repository with main file `app.py` and Python 3.13.
3. Under **Advanced settings → Secrets**, paste:

   ```toml
   edit_passcode = "your-passcode"

   [mysql]
   embedded = true

   [github]
   token = "github_pat_..."
   repo = "PriPrat4674/cia-radar"
   ```

The first visit after a restart takes a minute or two while MySQL starts.

## Testing

Tested at three levels on a throwaway database: single functions; modules against real documents (the Knowledge Pro
report, and the Trimester 1 marks card, which the marks calculation reproduces exactly); saving and reloading the
workbook; the online save-and-restart cycle; and every screen of the app. The test files are kept outside this
repository.

## Security

- `.streamlit/secrets.toml` is git-ignored: passwords and the token live only in secrets.
- The GitHub token can reach this one repository only.
- The online MySQL server listens only inside the app's own machine (127.0.0.1).

## Roadmap

- Google Classroom sync for new tasks
- Reminders before deadlines

## Author

Priya Pratheesh· 2 MCA A, CHRIST (Deemed to be University), Bangalore Central Campus
