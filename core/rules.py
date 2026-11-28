"""Object-oriented rules: attendance rules and internal-mark components.

Each family has an abstract base class and concrete subclasses, so a subject
can mix rules (85% AND a fixed number of absent hours) and the app treats
them all the same way (polymorphism).
"""
import math
from abc import ABC, abstractmethod
from dataclasses import dataclass

import pandas as pd

from .timeutil import round_half_up, round_up

CLAIM_STATUSES = ["Co-curricular", "Medical", "Placement"]
NOT_COUNTED = ["Cancelled", "Pending"]
STATUSES = ["Present", "Absent", *CLAIM_STATUSES, *NOT_COUNTED]


# --------------------------------------------------------------------------
# Attendance rules
# --------------------------------------------------------------------------
@dataclass
class RuleResult:
    ok: bool
    can_miss: int      # classes that can still be missed right now
    must_attend: int   # classes to attend in a row to be safe again
    label: str


class AttendanceRule(ABC):
    """A condition a subject's attendance has to satisfy."""

    @abstractmethod
    def evaluate(self, conducted: float, present: float) -> RuleResult:
        ...

    @abstractmethod
    def describe(self) -> str:
        ...


class PercentageRule(AttendanceRule):
    def __init__(self, threshold: float = 0.85):
        self.threshold = threshold

    def describe(self) -> str:
        return f"at least {self.threshold:.0%}"

    def evaluate(self, conducted, present) -> RuleResult:
        if conducted <= 0:
            return RuleResult(True, 0, 0, "no classes yet")
        t = self.threshold
        ok = present / conducted >= t - 1e-9
        can_miss = max(0, math.floor(present / t - conducted + 1e-9)) if ok else 0
        must = 0 if ok else math.ceil((t * conducted - present) / (1 - t) - 1e-9)
        return RuleResult(ok, can_miss, must, self.describe())


class FixedAbsenceRule(AttendanceRule):
    """A subject where only a fixed number of hours may ever be missed."""

    def __init__(self, max_absent_hours: int):
        self.max_absent_hours = int(max_absent_hours)

    def describe(self) -> str:
        return f"at most {self.max_absent_hours} absent hours"

    def evaluate(self, conducted, present) -> RuleResult:
        absent = conducted - present
        left = self.max_absent_hours - absent
        return RuleResult(left >= 0, int(max(0, left)), 0, self.describe())


class PlannedHoursRule(AttendanceRule):
    """Theory + practical subjects: attend at least 85% of the planned hours (e.g. 64 of 75).

    With all planned classes held, that allows (planned - needed) absent hours in total.
    """

    def __init__(self, planned: int, threshold: float = 0.85):
        self.planned = int(planned)
        self.need = math.ceil(threshold * self.planned - 1e-9)

    def describe(self) -> str:
        return f"at least {self.need} of {self.planned} planned hours"

    def evaluate(self, conducted, present) -> RuleResult:
        allowed = self.planned - self.need
        absent = conducted - present
        return RuleResult(absent <= allowed, int(max(0, allowed - absent)), 0, self.describe())


THEORY_AND_PRACTICAL = "theory and practical"


def is_theory_and_practical(subject) -> bool:
    return str(subject.get("marks_type") or "").strip().lower() == THEORY_AND_PRACTICAL


class SubjectPolicy:
    """All the rules of one subject; the strictest one decides."""

    def __init__(self, rules):
        self.rules = list(rules)

    @classmethod
    def for_subject(cls, subject) -> "SubjectPolicy":
        rules = []
        if pd.notna(subject.get("threshold")):
            rules.append(PercentageRule(float(subject["threshold"])))
        if pd.notna(subject.get("max_absent_hours")):
            rules.append(FixedAbsenceRule(int(subject["max_absent_hours"])))
        if is_theory_and_practical(subject) and pd.notna(subject.get("planned_hours")):
            threshold = float(subject["threshold"]) if pd.notna(subject.get("threshold")) else 0.85
            rules.append(PlannedHoursRule(int(subject["planned_hours"]), threshold))
        return cls(rules)

    def describe(self) -> str:
        return " and ".join(r.describe() for r in self.rules) or "no rule"

    def evaluate(self, conducted, present) -> RuleResult:
        results = [r.evaluate(conducted, present) for r in self.rules]
        if not results:
            return RuleResult(True, 0, 0, "no rule")
        return RuleResult(
            ok=all(r.ok for r in results),
            can_miss=min(r.can_miss for r in results),
            must_attend=max(r.must_attend for r in results),
            label=self.describe(),
        )


def band_marks(pct: float, bands: pd.DataFrame) -> float:
    """Attendance marks for a percentage, after rounding the percentage half up."""
    if pct is None or pd.isna(pct) or bands.empty:
        return float("nan")
    rounded = round_half_up(pct)
    eligible = bands[bands["min_pct"] <= rounded]
    return float(eligible["marks"].max()) if not eligible.empty else 0.0


# --------------------------------------------------------------------------
# Internal-mark components
# --------------------------------------------------------------------------
@dataclass
class ComponentResult:
    name: str
    weight: float
    earned: float | None   # None = marks not available yet
    detail: str
    estimated: bool = False


class Component(ABC):
    """One part of a subject's internal marks, worth `weight` marks."""

    def __init__(self, name: str, weight: float):
        self.name = name
        self.weight = float(weight)

    @abstractmethod
    def evaluate(self, tasks: pd.DataFrame, attendance_marks: float) -> ComponentResult:
        ...


class ScaledComponent(Component):
    """CIA 1, 2 or 3: add the parts up and scale to the weight (24/30 -> 16/20)."""

    def __init__(self, name, weight, task_type):
        super().__init__(name, weight)
        self.task_type = task_type

    def evaluate(self, tasks, attendance_marks) -> ComponentResult:
        rows = tasks[(tasks["task_type"] == self.task_type) & tasks["marks"].notna() & (tasks["max_marks"] > 0)]
        if rows.empty:
            return ComponentResult(self.name, self.weight, None, "not revealed yet")
        got, out_of = rows["marks"].sum(), rows["max_marks"].sum()
        return ComponentResult(self.name, self.weight, got / out_of * self.weight, f"{got:g} / {out_of:g}")


class LabComponent(Component):
    """Average of the evaluated labs, however many there are (10, 11, ...)."""

    def evaluate(self, tasks, attendance_marks) -> ComponentResult:
        rows = tasks[(tasks["task_type"] == "Lab") & tasks["marks"].notna() & (tasks["max_marks"] > 0)]
        if rows.empty:
            return ComponentResult(self.name, self.weight, None, "no labs evaluated yet")
        fraction = (rows["marks"] / rows["max_marks"]).mean()
        return ComponentResult(self.name, self.weight, fraction * self.weight,
                               f"{len(rows)} labs, average {fraction * 10:.2f} / 10")


class AttendanceComponent(Component):
    """Marks for attendance, read from the percentage bands (out of 5)."""

    def evaluate(self, tasks, attendance_marks) -> ComponentResult:
        if attendance_marks is None or pd.isna(attendance_marks):
            return ComponentResult(self.name, self.weight, None, "no attendance yet")
        return ComponentResult(self.name, self.weight, attendance_marks / 5 * self.weight,
                               f"band gives {attendance_marks:g} / 5")


class LabStandIn(Component):
    """CIA 1 or CIA 3 of a theory + practical subject before its mark is revealed: estimated from the labs.

    In MCA, labs are assessed inside CIA 1 and CIA 3 (handbook 2026-27, p. 35: CIA I 20 + CIA II 50 + CIA III 20
    = 90 -> 45, plus 5 for attendance). Using the lab average for unrevealed parts reproduces the Trimester 1
    marks card exactly (FSD 41/50, ADT 40/50).
    """

    def __init__(self, name, weight, task_type):
        super().__init__(name, weight)
        self.scaled = ScaledComponent(name, weight, task_type)
        self.labs = LabComponent(name, weight)

    def evaluate(self, tasks, attendance_marks) -> ComponentResult:
        own = self.scaled.evaluate(tasks, attendance_marks)
        if own.earned is not None:
            return own
        est = self.labs.evaluate(tasks, attendance_marks)
        if est.earned is None:
            return own
        return ComponentResult(self.name, self.weight, est.earned, f"estimated from labs ({est.detail})", True)


class InternalMarks:
    """Builds the components of a subject from its weights and adds them up."""

    FIELDS = [("w_cia1", "CIA 1"), ("w_cia2", "CIA 2"), ("w_cia3", "CIA 3"), ("w_lab", "Labs"), ("w_att", "Attendance")]

    def __init__(self, subject):
        self.subject = subject
        self.components: list[Component] = []
        for field, name in self.FIELDS:
            weight = subject.get(field)
            if pd.isna(weight) or float(weight) <= 0:
                continue
            if field == "w_lab":
                self.components.append(LabComponent(name, weight))
            elif field in ("w_cia1", "w_cia3") and is_theory_and_practical(subject):
                self.components.append(LabStandIn(name, weight, name))
            elif field == "w_att":
                self.components.append(AttendanceComponent(name, weight))
            else:
                self.components.append(ScaledComponent(name, weight, name))

    @property
    def configured(self) -> bool:
        return bool(self.components)

    def evaluate(self, tasks: pd.DataFrame, attendance_marks: float) -> dict:
        results = [c.evaluate(tasks, attendance_marks) for c in self.components]
        known = [r for r in results if r.earned is not None]
        earned = sum(r.earned for r in known)
        return {
            "results": results,
            "earned": earned,
            "earned_rounded": round_up(earned),          # marks with decimals always go up
            "known_weight": sum(r.weight for r in known),
            "total_weight": sum(r.weight for r in results),
            "pending_weight": sum(r.weight for r in results if r.earned is None),
            "estimated_weight": sum(r.weight for r in results if r.estimated),
        }


def miss_budget(policy: SubjectPolicy, conducted: float, present: float, remaining: float) -> int:
    """How many of the `remaining` classes can be missed and still satisfy every rule at the end."""
    budgets = []
    for rule in policy.rules:
        if isinstance(rule, PercentageRule):
            budgets.append(math.floor(present + remaining - rule.threshold * (conducted + remaining) + 1e-9))
        elif isinstance(rule, FixedAbsenceRule):
            budgets.append(rule.max_absent_hours - (conducted - present))
        elif isinstance(rule, PlannedHoursRule):
            budgets.append(present + remaining - rule.need)
    if not budgets:
        return int(remaining)
    return int(max(0, min(min(budgets), remaining)))
