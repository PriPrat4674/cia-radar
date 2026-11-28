-- CIA Radar database schema (MySQL). Every record hangs off a trimester,
-- so adding another trimester never needs a code change.

CREATE TABLE IF NOT EXISTS trimesters (
    id INT AUTO_INCREMENT PRIMARY KEY,
    name VARCHAR(60) NOT NULL UNIQUE,
    class_name VARCHAR(30),
    start_date DATE NOT NULL,
    end_date DATE NULL,
    exam_start DATE NULL
);

CREATE TABLE IF NOT EXISTS subjects (
    id INT AUTO_INCREMENT PRIMARY KEY,
    trimester_id INT NOT NULL,
    name VARCHAR(120) NOT NULL,
    code VARCHAR(20),
    abbreviation VARCHAR(40),
    marks_type VARCHAR(40),
    total_marks INT NULL,
    credits INT NULL,
    threshold DOUBLE NULL,
    max_absent_hours INT NULL,
    counts_for_check TINYINT NOT NULL DEFAULT 1,
    w_cia1 DOUBLE NULL,
    w_cia2 DOUBLE NULL,
    w_cia3 DOUBLE NULL,
    w_lab DOUBLE NULL,
    w_att DOUBLE NULL,
    planned_hours INT NULL,
    FOREIGN KEY (trimester_id) REFERENCES trimesters(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS timetable (
    id INT AUTO_INCREMENT PRIMARY KEY,
    trimester_id INT NOT NULL,
    day_name VARCHAR(10) NOT NULL,
    start_time TIME NOT NULL,
    end_time TIME NOT NULL,
    subject_id INT NULL,
    label VARCHAR(60),
    session_type VARCHAR(20),
    hours INT NOT NULL DEFAULT 1,
    FOREIGN KEY (trimester_id) REFERENCES trimesters(id) ON DELETE CASCADE,
    FOREIGN KEY (subject_id) REFERENCES subjects(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS holidays (
    id INT AUTO_INCREMENT PRIMARY KEY,
    day_date DATE NOT NULL,
    reason VARCHAR(120)
);

CREATE TABLE IF NOT EXISTS attendance (
    id INT AUTO_INCREMENT PRIMARY KEY,
    trimester_id INT NOT NULL,
    subject_id INT NOT NULL,
    class_date DATE NOT NULL,
    start_time TIME NOT NULL,
    end_time TIME NOT NULL,
    status VARCHAR(20) NOT NULL,
    hours INT NOT NULL DEFAULT 1,
    is_extra TINYINT NOT NULL DEFAULT 0,
    source VARCHAR(80),
    FOREIGN KEY (trimester_id) REFERENCES trimesters(id) ON DELETE CASCADE,
    FOREIGN KEY (subject_id) REFERENCES subjects(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS tasks (
    id INT AUTO_INCREMENT PRIMARY KEY,
    trimester_id INT NOT NULL,
    subject_id INT NOT NULL,
    title VARCHAR(200) NOT NULL,
    task_type VARCHAR(20) NOT NULL,
    assigned_at DATETIME NULL,
    due_at DATETIME NULL,
    completed TINYINT NOT NULL DEFAULT 0,
    completed_at DATETIME NULL,
    marks DOUBLE NULL,
    max_marks DOUBLE NULL,
    source VARCHAR(80),
    FOREIGN KEY (trimester_id) REFERENCES trimesters(id) ON DELETE CASCADE,
    FOREIGN KEY (subject_id) REFERENCES subjects(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS attendance_bands (
    id INT AUTO_INCREMENT PRIMARY KEY,
    min_pct DOUBLE NOT NULL,
    marks DOUBLE NOT NULL
);

CREATE TABLE IF NOT EXISTS kp_totals (
    id INT AUTO_INCREMENT PRIMARY KEY,
    trimester_id INT NOT NULL,
    subject_id INT NOT NULL,
    as_of DATE NOT NULL,
    conducted INT NOT NULL,
    present INT NOT NULL,
    FOREIGN KEY (trimester_id) REFERENCES trimesters(id) ON DELETE CASCADE,
    FOREIGN KEY (subject_id) REFERENCES subjects(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS settings (
    name VARCHAR(60) PRIMARY KEY,
    value VARCHAR(120)
);

-- Day-level answers, e.g. "there was no extra class today" (so the app stops asking) or
-- "this third Saturday was a working day".
CREATE TABLE IF NOT EXISTS day_flags (
    id INT AUTO_INCREMENT PRIMARY KEY,
    class_date DATE NOT NULL UNIQUE,
    no_extra TINYINT NOT NULL DEFAULT 0,
    working_day TINYINT NOT NULL DEFAULT 0     -- a third Saturday that had classes after all
);
