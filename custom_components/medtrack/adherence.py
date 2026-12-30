"""Adherence over time, computed from the history store (spec §15).

Pure functions: no Home Assistant state, so everything can be tested directly.

How doses are counted (agreed with the owner):
- The final outcome of a dose counts: an undone action does not, and a
  manual correction replaces what was recorded before.
- on time = taken before the dose was marked missed (state `taken`);
  late = taken after that (state `taken_late`).
- taken % = (on time + late) / (due - skipped); on-time % has the same base.
- A dose belongs to the local day it was scheduled for (the date in its ID),
  even when it is taken after midnight.
- Only finished doses count; running and upcoming doses are "open".
- Streak: days in a row on which no dose was missed. Days without doses
  neither add to it nor break it.
Doses that were never recorded (paused, not added yet, Home Assistant off for
more than 48 hours) do not exist here, so those days are simply empty.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from enum import StrEnum
from statistics import median
from typing import Any

from .const import WEEKDAYS, DoseState


class Period(StrEnum):
    """Periods get_adherence can return."""

    WEEK = "week"
    MONTH = "month"
    TWO_WEEKS = "14_days"


# Below this many counted doses a comparison with the previous period, or a
# compliment, says more about chance than about the person.
MIN_COUNTED = 5
# Late doses at one time of day before that is called a pattern.
MIN_LATE_PATTERN = 3
MAX_INSIGHTS = 2

FINAL_STATES = frozenset(
    {DoseState.TAKEN, DoseState.TAKEN_LATE, DoseState.SKIPPED, DoseState.MISSED}
)
_COUNT_KEYS = {
    DoseState.TAKEN: "on_time",
    DoseState.TAKEN_LATE: "late",
    DoseState.SKIPPED: "skipped",
    DoseState.MISSED: "missed",
}
WEEKDAY_NAMES = (
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
)


@dataclass(frozen=True, slots=True, kw_only=True)
class Outcome:
    """One dose and how it ended (or, for an open dose, its state now)."""

    dose_id: str
    medication_id: str
    day: date  # nominal local date
    time: str  # nominal "HH:MM"
    scheduled_at: str  # ISO 8601, UTC
    state: DoseState
    at: str | None = None  # when it got this state (corrected: when taken)
    # How it was confirmed; for a corrected dose still the original way.
    source: str | None = None
    user_id: str | None = None
    device: str | None = None  # notify target of the phone
    reason: str | None = None
    reminders: int | None = None  # sent; None = not recorded (before 1.4.0)
    replied: bool = False  # snoozed at least once
    # When it was first marked missed after its reminders.
    missed_at: str | None = None
    # The newest manual correction still in force: when, by whom, from what.
    corrected_at: str | None = None
    corrected_by: str | None = None
    corrected_from: DoseState | None = None

    @property
    def is_final(self) -> bool:
        """Finished: taken, skipped or missed."""
        return self.state in FINAL_STATES

    @property
    def minutes(self) -> int | None:
        """Minutes from the scheduled time to taking it (negative = early)."""
        if self.at is None or self.state not in (
            DoseState.TAKEN,
            DoseState.TAKEN_LATE,
        ):
            return None
        delay = datetime.fromisoformat(self.at) - datetime.fromisoformat(
            self.scheduled_at
        )
        return round(delay.total_seconds() / 60)


def split_dose_id(dose_id: str) -> tuple[str, date, str]:
    """(subentry ID, local date, "HH:MM") of a dose ID."""
    sid, day, hhmm = dose_id.rsplit("_", 2)
    return sid, date.fromisoformat(day), f"{hhmm[:2]}:{hhmm[2:]}"


def outcomes_from_history(history: Iterable[Mapping[str, Any]]) -> dict[str, Outcome]:
    """Replay the history: the last known state of every dose in it.

    An undo puts its dose in the state it recorded. An undo without a state
    is of a dose MedTrack had already forgotten (over 24 hours old), so its
    time has passed and, no longer taken, it counts as missed.
    """
    outcomes: dict[str, Outcome] = {}
    # What each correction replaced, to restore when it is undone.
    replaced: dict[str, Outcome | None] = {}
    started: set[str] = set()  # doses whose reminders ran
    for record in history:
        dose_id = record.get("dose_id")
        if not dose_id:
            continue
        known = outcomes.get(dose_id)
        if record["type"] == "undo":
            if (undone := record.get("undone_id")) in replaced:
                if (before := replaced[undone]) is not None:
                    outcomes[dose_id] = before
                else:  # the original record is gone (retention)
                    outcomes.pop(dose_id, None)
            elif known is not None:
                outcomes[dose_id] = replace(
                    known,
                    state=DoseState(record.get("state") or DoseState.MISSED),
                    at=record["at"],
                    source=record.get("source"),
                    user_id=record.get("user_id"),
                    device=None,
                    reason=None,
                )
            continue
        if record["type"] not in ("dose", "correction"):
            continue
        state = DoseState(record["state"])
        if known is None:
            sid, day, hhmm = split_dose_id(dose_id)
            known = Outcome(
                dose_id=dose_id,
                medication_id=sid,
                day=day,
                time=hhmm,
                scheduled_at=record["scheduled_at"],
                state=state,
            )
        if record["type"] == "correction":
            replaced[record["id"]] = outcomes.get(dose_id)
            outcomes[dose_id] = replace(
                known,
                state=state,
                at=record.get("taken_at") or record["at"],
                corrected_at=record["at"],
                corrected_by=record.get("user_id"),
                corrected_from=DoseState(record["old_state"]),
            )
            continue
        if state == DoseState.PENDING:
            started.add(dose_id)
        missed_at = known.missed_at
        if (
            state == DoseState.MISSED
            and missed_at is None
            and dose_id in started
            and record.get("reason") is None  # not found out after downtime
        ):
            missed_at = record["at"]
        outcomes[dose_id] = replace(
            known,
            state=state,
            at=record["at"],
            source=record.get("source"),
            user_id=record.get("user_id"),
            device=record.get("device"),
            reason=record.get("reason"),
            reminders=record.get("reminders", known.reminders),
            replied=known.replied or state == DoseState.SNOOZED,
            missed_at=missed_at,
            corrected_at=None,
            corrected_by=None,
            corrected_from=None,
        )
    return outcomes


def period_bounds(period: Period, offset: int, today: date) -> tuple[date, date]:
    """First and last day of the period `offset` periods back (0 = current).

    Weeks run Monday to Sunday; 14_days ends today.
    """
    if period == Period.WEEK:
        start = today - timedelta(days=today.weekday() + 7 * offset)
        return start, start + timedelta(days=6)
    if period == Period.MONTH:
        months = today.year * 12 + today.month - 1 - offset
        start = date(months // 12, months % 12 + 1, 1)
        months += 1
        return start, date(months // 12, months % 12 + 1, 1) - timedelta(days=1)
    end = today - timedelta(days=14 * offset)
    return end - timedelta(days=13), end


def _percent(part: int, whole: int) -> int | None:
    """Whole percent; only shows 100 when it really is everything."""
    if not whole:
        return None
    value = int(100 * part / whole + 0.5)
    return 99 if value == 100 and part < whole else value


def totals(outcomes: Iterable[Outcome]) -> dict[str, Any]:
    """Counts and percentages of finished doses."""
    counts = dict.fromkeys(("on_time", "late", "skipped", "missed"), 0)
    delays: list[int] = []
    for outcome in outcomes:
        if key := _COUNT_KEYS.get(outcome.state):
            counts[key] += 1
        if (minutes := outcome.minutes) is not None:
            delays.append(minutes)
    due = sum(counts.values())
    taken = counts["on_time"] + counts["late"]
    counted = due - counts["skipped"]
    return {
        "due": due,
        "counted": counted,
        "taken": taken,
        **counts,
        "taken_percent": _percent(taken, counted),
        "on_time_percent": _percent(counts["on_time"], counted),
        "typical_delay": round(median(delays)) if delays else None,
    }


def streaks(outcomes: Iterable[Outcome], today: date) -> dict[str, int]:
    """Current and best number of days in a row without a missed dose.

    A day counts once all of its doses are finished; a missed dose ends the
    streak at once. Future days never count (an early-taken dose may have one).
    """
    missed: set[date] = set()
    unfinished: set[date] = set()
    days: set[date] = set()
    for outcome in outcomes:
        if outcome.day > today:
            continue
        days.add(outcome.day)
        if outcome.state == DoseState.MISSED:
            missed.add(outcome.day)
        elif not outcome.is_final:
            unfinished.add(outcome.day)
    current = best = 0
    for day in sorted(days):
        if day in missed:
            current = 0
        elif day not in unfinished:
            current += 1
            best = max(best, current)
    return {"current": current, "best": best}


# --- Insights ---------------------------------------------------------------------


@dataclass(frozen=True, slots=True, kw_only=True)
class Insight:
    """A plain-language observation, with an optional reminder-setting tip."""

    kind: str
    text: str
    tip: str | None = None

    def as_dict(self) -> dict[str, Any]:
        """For the action response."""
        return {"kind": self.kind, "text": self.text, "tip": self.tip}


def _share(part: int, whole: int) -> str:
    """'Both', 'All 4', '3 of the 5'."""
    if part == whole:
        return "Both" if whole == 2 else f"All {whole}"
    return f"{part} of the {whole}"


def _day_part(outcome: Outcome) -> str:
    """'Friday evening' of a dose."""
    name = WEEKDAY_NAMES[outcome.day.weekday()]
    hour = int(outcome.time[:2])
    if hour < 5:
        return f"{name} night"
    if hour < 12:
        return f"{name} morning"
    if hour < 17:
        return f"{name} afternoon"
    return f"{name} evening"


def format_day(day: date) -> str:
    """'25 December'."""
    return f"{day.day} {day:%B}"


def _missed_when(missed: list[Outcome], period: Period) -> str | None:
    """When all missed doses happened, if that is one part of one day."""
    if len({(m.day, _day_part(m)) for m in missed}) != 1:
        return None
    when = f"on {_day_part(missed[0])}"
    if period != Period.WEEK:  # which Friday?
        when += f" {format_day(missed[0].day)}"
    return when


def _late_insight(
    final: list[Outcome], tip_medications: Collection[str]
) -> Insight | None:
    """Late doses that gather at one time of day.

    Needs a real difference: other times exist, and doses at this time are
    late more often than the rest.
    """
    late = [o for o in final if o.state == DoseState.TAKEN_LATE]
    if len(late) < MIN_LATE_PATTERN:
        return None
    [(slot, number)] = Counter(o.time for o in late).most_common(1)
    due_at_slot = sum(o.time == slot for o in final)
    due_elsewhere = len(final) - due_at_slot
    if (
        number < MIN_LATE_PATTERN
        or not due_elsewhere
        or 2 * number <= len(late)
        or number * due_elsewhere <= 2 * (len(late) - number) * due_at_slot
    ):
        return None
    tip = None
    if any(o.time == slot and o.medication_id in tip_medications for o in late):
        tip = "Turning on critical alerts for the last reminder may help."
    return Insight(
        kind="late_time",
        text=f"{_share(number, len(late))} late doses were at {slot}.",
        tip=tip,
    )


def _missed_insight(
    final: list[Outcome], period: Period, names: Mapping[str, str]
) -> Insight | None:
    """Missed doses that share a moment, a time, a weekday or a medication."""
    missed = [o for o in final if o.state == DoseState.MISSED]
    if len(missed) < 2:
        return None
    if when := _missed_when(missed, period):
        return Insight(
            kind="missed_moment",
            text=f"{_share(len(missed), len(missed))} missed doses were {when}.",
        )
    if len(missed) < 3:
        return None
    candidates: list[tuple[str, dict[Any, int], dict[Any, int], Any]] = [
        (
            "missed_time",
            Counter(o.time for o in missed),
            Counter(o.time for o in final),
            lambda key: f"at {key}",
        ),
        (
            "missed_weekday",
            Counter(o.day.weekday() for o in missed),
            Counter(o.day.weekday() for o in final),
            lambda key: (
                f"on {'a ' if period == Period.WEEK else ''}"
                f"{WEEKDAY_NAMES[key]}{'' if period == Period.WEEK else 's'}"
            ),
        ),
        (
            "missed_medication",
            Counter(o.medication_id for o in missed),
            Counter(o.medication_id for o in final),
            lambda key: names.get(key),
        ),
    ]
    for kind, among_missed, among_all, describe in candidates:
        key, number = max(among_missed.items(), key=lambda item: item[1])
        rest = len(final) - among_all[key]
        if (
            number >= 3
            and 3 * number >= 2 * len(missed)
            and rest
            and number * rest > 2 * (len(missed) - number) * among_all[key]
            and (where := describe(key))
        ):
            return Insight(
                kind=kind,
                text=f"{_share(number, len(missed))} missed doses were {where}.",
            )
    return None


def insights(
    outcomes: Iterable[Outcome],
    period: Period,
    *,
    names: Mapping[str, str],
    tip_medications: Collection[str] = (),
) -> list[Insight]:
    """One or two observations, only when the doses really show them.

    `tip_medications` are those whose reminders never use critical alerts.
    The timing of a medicine is never put up for discussion here.
    """
    final = [o for o in outcomes if o.is_final]
    found = [
        insight
        for insight in (
            _late_insight(final, tip_medications),
            _missed_insight(final, period, names),
        )
        if insight
    ]
    if not found:
        counts = totals(final)
        if counts["counted"] >= MIN_COUNTED and not counts["missed"]:
            found.append(
                Insight(kind="all_taken", text="No doses missed.")
                if counts["late"]
                else Insight(kind="all_on_time", text="Every dose was taken on time.")
            )
    return found[:MAX_INSIGHTS]


# --- The whole view -----------------------------------------------------------------


@dataclass(kw_only=True)
class AdherenceData:
    """What the view is computed from (gathered by the manager)."""

    outcomes: list[Outcome]  # everything in the history, plus open doses
    names: Mapping[str, str]  # by medication ID; missing = unknown
    current: Collection[str]  # medications that still exist
    today: date
    # Minutes after which an unanswered dose is marked missed, per medication.
    missed_after: Mapping[str, int] = field(default_factory=dict)
    tip_medications: Collection[str] = ()


def _between(outcomes: Iterable[Outcome], start: date, end: date) -> list[Outcome]:
    return [o for o in outcomes if start <= o.day <= end]


def _change(now: dict[str, Any], before: dict[str, Any]) -> dict[str, int] | None:
    """Difference in percentage points of the percentages as shown."""
    if min(now["counted"], before["counted"]) < MIN_COUNTED:
        return None
    return {
        "taken": now["taken_percent"] - before["taken_percent"],
        "on_time": now["on_time_percent"] - before["on_time_percent"],
    }


def _day_status(counts: dict[str, Any], open_doses: int) -> str:
    """What a calendar shows for a day."""
    if counts["missed"]:
        return "missed"
    if open_doses:
        return "open"
    if not counts["due"]:
        return "none"
    if not counts["taken"]:
        return "skipped"
    return "taken"


def adherence(data: AdherenceData, period: Period, offset: int) -> dict[str, Any]:
    """Everything about one period (without the dose times' time zone)."""
    start, end = period_bounds(period, offset, data.today)
    in_period = _between(data.outcomes, start, end)
    final = [o for o in in_period if o.is_final]
    period_totals = totals(final)

    before_start, before_end = period_bounds(period, offset + 1, data.today)
    before = totals(_between(data.outcomes, before_start, before_end))
    first = min((o.day for o in data.outcomes if o.is_final), default=None)

    def medication(sid: str) -> dict[str, Any]:
        return {
            "medication_id": sid,
            "medication": data.names.get(sid),
            "removed": sid not in data.current,
        }

    def by_name(sid: str) -> tuple[bool, str, str]:
        # Current ones first; those without a known name last.
        return sid not in data.current, data.names.get(sid, "\uffff").casefold(), sid

    by_day: dict[date, list[Outcome]] = defaultdict(list)
    by_slot: dict[tuple[str, str], list[Outcome]] = defaultdict(list)
    by_medication: dict[str, list[Outcome]] = defaultdict(list)
    by_time: dict[str, list[Outcome]] = defaultdict(list)
    for outcome in in_period:
        by_day[outcome.day].append(outcome)
        by_slot[(outcome.time, outcome.medication_id)].append(outcome)
        by_medication[outcome.medication_id].append(outcome)
        by_time[outcome.time].append(outcome)

    days = []
    for number in range((end - start).days + 1):
        day = start + timedelta(days=number)
        doses = by_day.get(day, [])
        counts = totals(doses)
        open_doses = sum(not o.is_final for o in doses)
        days.append(
            {
                "date": day.isoformat(),
                "weekday": WEEKDAYS[day.weekday()],
                "status": _day_status(counts, open_doses),
                **{k: counts[k] for k in ("on_time", "late", "skipped", "missed")},
                "open": open_doses,
                "doses": [
                    {
                        "dose_id": o.dose_id,
                        **medication(o.medication_id),
                        "time": o.time,
                        "scheduled_at": o.scheduled_at,
                        "state": o.state.value,
                        "taken_at": o.at if o.minutes is not None else None,
                        "minutes": o.minutes,
                        "corrected": o.corrected_at is not None,
                    }
                    for o in sorted(
                        doses, key=lambda o: (o.time, *by_name(o.medication_id))
                    )
                ],
            }
        )

    return {
        "period": period.value,
        "offset": offset,
        "start": start.isoformat(),
        "end": end.isoformat(),
        "today": data.today.isoformat(),
        "current": start <= data.today <= end,
        "history_start": first.isoformat() if first else None,
        "has_previous": first is not None and first < start,
        "totals": period_totals | {"open": len(in_period) - len(final)},
        "previous": {
            "start": before_start.isoformat(),
            "end": before_end.isoformat(),
            **before,
        }
        if before["due"]
        else None,
        # Only when the history covers the whole previous period.
        "change": _change(period_totals, before)
        if first is not None and first <= before_start
        else None,
        "streak": streaks(data.outcomes, data.today),
        "days": days,
        # One row of the week grid: a medication at one time of day.
        "slots": [
            {
                **medication(sid),
                "time": hhmm,
                "missed_after": data.missed_after.get(sid),
                **totals(doses),
            }
            for (hhmm, sid), doses in sorted(
                by_slot.items(), key=lambda item: (item[0][0], *by_name(item[0][1]))
            )
        ],
        "by_medication": [
            {**medication(sid), **totals(by_medication[sid])}
            for sid in sorted(by_medication, key=by_name)
        ],
        "by_time": [
            {"time": hhmm, **totals(by_time[hhmm])} for hhmm in sorted(by_time)
        ],
        "insights": [
            insight.as_dict()
            for insight in insights(
                final, period, names=data.names, tip_medications=data.tip_medications
            )
        ],
    }


# --- Weekly summary -------------------------------------------------------------------


def summary_text(outcomes: Iterable[Outcome]) -> str | None:
    """The weekly summary's text; None when the week had no finished doses."""
    final = [o for o in outcomes if o.is_final]
    counts = totals(final)
    if not counts["due"]:
        return None
    skipped = counts["skipped"]
    if not counts["counted"]:
        return (
            f"{skipped} dose{'' if skipped == 1 else 's'} skipped, no others were due."
        )
    if counts["taken"] == counts["counted"]:
        text = (
            "The only dose was taken"
            if counts["taken"] == 1
            else f"All {counts['taken']} doses taken"
        )
    else:
        text = (
            f"{counts['taken']} of {counts['counted']} doses taken"
            f" ({counts['taken_percent']}%)"
        )
    details = [
        f"{counts[key]} {key}" for key in ("late", "skipped", "missed") if counts[key]
    ]
    if not counts["late"] and not counts["missed"]:
        text += ", on time" if counts["taken"] == 1 else ", all on time"
    if not details:
        return f"{text}."
    line = ", ".join(details)
    missed = [o for o in final if o.state == DoseState.MISSED]
    if missed and (when := _missed_when(missed, Period.WEEK)):
        number = len(missed)
        both = "" if number == 1 else "both " if number == 2 else "all "
        line += f", {both}{when}"
    return f"{text}. {line}."
