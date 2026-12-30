"""Adherence over time: counting rules and the get_adherence action (spec §15)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigSubentry, ConfigSubentryData
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
import pytest

from custom_components.medtrack.adherence import (
    AdherenceData,
    Outcome,
    Period,
    adherence,
    insights,
    outcomes_from_history,
    period_bounds,
    streaks,
    summary_text,
    totals,
)
from custom_components.medtrack.const import (
    CONF_ACTIVE,
    CONF_CRITICAL_MODE,
    CONF_HISTORY_RETENTION,
    CONF_TIMES,
    DOMAIN,
    SUBENTRY_MEDICATION,
    DoseState,
)
from custom_components.medtrack.schedule import local_to_utc, make_dose_id

from .conftest import (
    MEDICATION_DATA,
    edit_medication,
    history,
    local,
    move_to,
    press,
    start_hub,
    tap,
)
from .ha_common import MockConfigEntry

AMS = ZoneInfo("Europe/Amsterdam")
CODES = {
    "o": DoseState.TAKEN,
    "l": DoseState.TAKEN_LATE,
    "s": DoseState.SKIPPED,
    "m": DoseState.MISSED,
    "u": DoseState.SCHEDULED,
}
MONDAY = date(2026, 12, 21)


def dose(
    code: str, day: date, hhmm: str = "08:00", sid: str = "a", minutes: int = 5
) -> Outcome:
    """One dose; code: o(n time), l(ate), s(kipped), m(issed), u(pcoming)."""
    scheduled = local_to_utc(day, hhmm, AMS)
    return Outcome(
        dose_id=make_dose_id(sid, day, hhmm),
        medication_id=sid,
        day=day,
        time=hhmm,
        scheduled_at=scheduled.isoformat(),
        state=CODES[code],
        at=(scheduled + timedelta(minutes=minutes)).isoformat(),
    )


def row(
    codes: str, hhmm: str = "08:00", sid: str = "a", start: date = MONDAY
) -> list[Outcome]:
    """Doses on consecutive days; '.' = no dose that day."""
    return [
        dose(code, start + timedelta(days=i), hhmm, sid)
        for i, code in enumerate(codes)
        if code != "."
    ]


# The week of the design mockup.
WEEK = [
    *row("ooolooo", "08:00", "vitd"),
    *row("oooooso", "08:00", "omega"),
    *row("ooolooo", "13:00", "mag"),
    *row("oolomlo", "21:00", "vitd"),
    *row("oolomoo", "21:00", "zinc"),
]
NAMES = {"vitd": "Vitamin D", "omega": "Omega-3", "mag": "Magnesium", "zinc": "Zinc"}


# --- Counting -----------------------------------------------------------------------


def test_totals_of_the_mockup_week() -> None:
    """Skipped does not count against you: 32 of 34, 94% and 79%."""
    counts = totals(WEEK)
    assert (counts["on_time"], counts["late"]) == (27, 5)
    assert (counts["skipped"], counts["missed"]) == (1, 2)
    assert (counts["taken"], counts["counted"], counts["due"]) == (32, 34, 35)
    assert (counts["taken_percent"], counts["on_time_percent"]) == (94, 79)


def test_percent_edge_cases() -> None:
    """100% only when it is everything; no percentage without counted doses."""
    assert totals(row("o" * 299 + "m"))["taken_percent"] == 99
    assert totals(row("ooo"))["taken_percent"] == 100
    only_skipped = totals(row("ss"))
    assert only_skipped["taken_percent"] is None
    assert only_skipped["on_time_percent"] is None
    assert totals([])["due"] == 0


def test_typical_delay_includes_late_and_early() -> None:
    """The median of all taken doses; early ones are negative."""
    minutes = [4, 12, 2, 18, 9, 35, 22, 6, 10, 72, 3, 95, 15]
    doses = [
        dose("l" if m > 50 else "o", MONDAY + timedelta(days=i), minutes=m)
        for i, m in enumerate(minutes)
    ]
    assert totals([*doses, dose("m", MONDAY)])["typical_delay"] == 12
    assert dose("o", MONDAY, minutes=-30).minutes == -30
    assert dose("m", MONDAY).minutes is None


@pytest.mark.parametrize(
    ("day", "hhmm", "taken", "minutes"),
    [
        # Clocks go forward at 02:00 -> 03:00: a 02:30 dose fires at 03:00.
        (date(2026, 3, 29), "02:30", datetime(2026, 3, 29, 1, 10, tzinfo=UTC), 10),
        # 01:50 -> 03:05 summer time is 15 real minutes.
        (date(2026, 3, 29), "01:50", datetime(2026, 3, 29, 1, 5, tzinfo=UTC), 15),
        # Clocks go back: the first 02:30, taken at the second 02:30.
        (date(2026, 10, 25), "02:30", datetime(2026, 10, 25, 1, 30, tzinfo=UTC), 60),
    ],
)
def test_minutes_across_dst(
    day: date, hhmm: str, taken: datetime, minutes: int
) -> None:
    """Delays are real minutes, whatever the clock does."""
    [outcome] = outcomes_from_history(
        [
            {
                "type": "dose",
                "dose_id": make_dose_id("a", day, hhmm),
                "scheduled_at": local_to_utc(day, hhmm, AMS).isoformat(),
                "state": "taken",
                "at": taken.isoformat(),
            }
        ]
    ).values()
    assert (outcome.day, outcome.time, outcome.minutes) == (day, hhmm, minutes)


# --- Replaying the history -------------------------------------------------------------


def _records(*states: tuple[str, str | None]) -> list[dict[str, Any]]:
    """(type, state) history records of one dose, a minute apart."""
    return [
        {
            "type": kind,
            "dose_id": "a_20261221_2330",
            "at": f"2026-12-21T22:{30 + i}:00+00:00",
        }
        | ({"scheduled_at": "2026-12-21T22:30:00+00:00"} if kind == "dose" else {})
        | ({"state": state} if state else {})
        for i, (kind, state) in enumerate(states)
    ]


@pytest.mark.parametrize(
    ("states", "expected"),
    [
        ([("dose", "pending"), ("dose", "taken")], "taken"),
        (
            [("dose", "pending"), ("dose", "missed"), ("dose", "taken_late")],
            "taken_late",
        ),
        ([("dose", "taken"), ("undo", "scheduled")], "scheduled"),
        ([("dose", "taken"), ("undo", "pending"), ("dose", "missed")], "missed"),
        ([("dose", "taken_late"), ("undo", "missed")], "missed"),
        ([("dose", "skipped"), ("undo", None)], "missed"),
    ],
)
def test_last_state_counts(states: list[tuple[str, str | None]], expected: str) -> None:
    """The final outcome counts; an undone action does not."""
    [outcome] = outcomes_from_history(_records(*states)).values()
    assert outcome.state == expected


def test_history_ignores_other_records() -> None:
    """Refills, stock corrections and undone refills are not doses."""
    assert not outcomes_from_history(
        [
            {"type": "refill", "at": "2026-12-21T22:30:00+00:00", "amount": 30},
            {"type": "undo", "at": "2026-12-21T22:31:00+00:00", "undone_id": "x"},
            # The dose itself was already removed by the retention setting.
            {
                "type": "undo",
                "at": "2026-12-21T22:31:00+00:00",
                "dose_id": "a_20261220_0800",
            },
        ]
    )


# --- Periods -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("period", "offset", "start", "end"),
    [
        (Period.WEEK, 0, date(2026, 12, 28), date(2027, 1, 3)),
        (Period.WEEK, 1, date(2026, 12, 21), date(2026, 12, 27)),
        (Period.MONTH, 0, date(2026, 12, 1), date(2026, 12, 31)),
        (Period.MONTH, 10, date(2026, 2, 1), date(2026, 2, 28)),
        (Period.MONTH, 12, date(2025, 12, 1), date(2025, 12, 31)),
        (Period.TWO_WEEKS, 0, date(2026, 12, 17), date(2026, 12, 30)),
        (Period.TWO_WEEKS, 1, date(2026, 12, 3), date(2026, 12, 16)),
    ],
)
def test_period_bounds(period: Period, offset: int, start: date, end: date) -> None:
    """Weeks start on Monday, also across a new year."""
    assert period_bounds(period, offset, date(2026, 12, 30)) == (start, end)


# --- Streaks -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("codes", "today", "current", "best"),
    [
        ("ooooo", 4, 5, 5),
        ("oomoo", 4, 2, 2),
        ("ooomo", 4, 1, 3),
        ("olslo", 4, 5, 5),  # late and skipped do not break it
        ("oo...oo", 6, 4, 4),  # days without doses: neither add nor break
        ("ooou", 3, 3, 3),  # today is not finished yet
        ("ooom", 3, 0, 3),  # missed today
        ("", 0, 0, 0),
    ],
)
def test_streaks(codes: str, today: int, current: int, best: int) -> None:
    """Consecutive days on which no dose was missed."""
    assert streaks(row(codes), MONDAY + timedelta(days=today)) == {
        "current": current,
        "best": best,
    }


def test_streak_needs_every_dose_of_the_day() -> None:
    """One missed dose among several breaks the day."""
    doses = [*row("ooo", "08:00"), *row("omo", "21:00", "b")]
    assert streaks(doses, MONDAY + timedelta(days=2)) == {"current": 1, "best": 1}


# --- Insights -------------------------------------------------------------------------


def _texts(doses: list[Outcome], period: Period = Period.WEEK) -> list[str]:
    return [i.text for i in insights(doses, period, names=NAMES)]


def test_insights_of_the_mockup_week() -> None:
    """Facts, in the mockup's words."""
    assert _texts(WEEK) == [
        "3 of the 5 late doses were at 21:00.",
        "Both missed doses were on Friday evening.",
    ]
    assert _texts(WEEK, Period.MONTH)[1] == (
        "Both missed doses were on Friday evening 25 December."
    )


def test_tip_only_suggests_a_reminder_setting() -> None:
    """Critical alerts, and only for medications that do not use them yet."""
    [late, _] = insights(WEEK, Period.WEEK, names=NAMES, tip_medications={"zinc"})
    assert late.tip == "Turning on critical alerts for the last reminder may help."
    [late, _] = insights(WEEK, Period.WEEK, names=NAMES, tip_medications={"mag"})
    assert late.tip is None


@pytest.mark.parametrize(
    "doses",
    [
        row("llooooo"),  # two late doses are no pattern
        [*row("oolo"), *row("lloo", "21:00")],  # only two at the same time
        row("lllllll"),  # one time of day: nothing to compare with
        [*row("lloo"), *row("lloo", "21:00")],  # spread evenly
        [*row("ooom"), *row("mooo", "21:00")],  # two unrelated misses
        row("ooo"),  # too few doses for a compliment
        [],
    ],
)
def test_no_insight_without_support(doses: list[Outcome]) -> None:
    """No pattern is claimed that the data does not show."""
    assert set(_texts(doses)) <= {"No doses missed."}


def test_other_insights() -> None:
    """Good weeks, and misses at one time or of one medication."""
    assert _texts(row("ooooooo")) == ["Every dose was taken on time."]
    assert _texts(row("ooloooo")) == ["No doses missed."]
    assert _texts([*row("ooooooo"), *row("momomoo", "21:00", "zinc")]) == [
        "All 3 missed doses were at 21:00."
    ]
    assert _texts([*row("ooooooo", sid="mag"), *row("momomoo", sid="zinc")]) == [
        "All 3 missed doses were Zinc."
    ]


# --- Summary text -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("doses", "text"),
    [
        (
            WEEK,
            "32 of 34 doses taken (94%). 5 late, 1 skipped, 2 missed, "
            "both on Friday evening.",
        ),
        (row("ooooooo"), "All 7 doses taken, all on time."),
        (row("olooooo"), "All 7 doses taken. 1 late."),
        (row("osooooo"), "All 6 doses taken, all on time. 1 skipped."),
        (row("ooooomo"), "6 of 7 doses taken (86%). 1 missed, on Saturday morning."),
        (row("momoooo"), "5 of 7 doses taken (71%). 2 missed."),
        (row("o"), "The only dose was taken, on time."),
        (row("ss"), "2 doses skipped, no others were due."),
        ([], None),
        (row("u"), None),
    ],
)
def test_summary_text(doses: list[Outcome], text: str | None) -> None:
    """Short, plain, and nothing at all for a week without doses."""
    assert summary_text(doses) == text


# --- The view ----------------------------------------------------------------------------


def _view(
    doses: list[Outcome], today: date, period: Period = Period.WEEK, offset: int = 0
) -> dict[str, Any]:
    return adherence(
        AdherenceData(
            outcomes=doses, names=NAMES, current={"vitd", "omega", "mag"}, today=today
        ),
        period,
        offset,
    )


def test_view_change_and_days() -> None:
    """Change in points of the shown percentages; one status per day."""
    before = [
        *row("omooooo", "08:00", "vitd", MONDAY - timedelta(days=7)),
        *row("ooooomo", "21:00", "vitd", MONDAY - timedelta(days=7)),
    ]
    view = _view([*before, *WEEK], date(2026, 12, 30), offset=1)
    assert (view["start"], view["end"]) == ("2026-12-21", "2026-12-27")
    assert view["change"] == {"taken": 94 - 86, "on_time": 79 - 86}
    assert view["has_previous"]
    assert [d["status"] for d in view["days"]] == [
        *("taken",) * 4,
        "missed",
        "taken",
        "taken",
    ]
    assert [(s["time"], s["medication"], s["removed"]) for s in view["slots"]] == [
        ("08:00", "Omega-3", False),
        ("08:00", "Vitamin D", False),
        ("13:00", "Magnesium", False),
        ("21:00", "Vitamin D", False),
        ("21:00", "Zinc", True),  # deleted medications come last
    ]
    assert [t["on_time_percent"] for t in view["by_time"]] == [92, 86, 64]
    assert not _view([*before, *WEEK], date(2026, 12, 30), offset=2)["has_previous"]


def test_view_without_enough_data() -> None:
    """No comparison on a handful of doses, and an empty view is still a view."""
    assert (
        _view([*row("ooooooo"), dose("m", date(2026, 12, 28))], date(2026, 12, 28))[
            "change"
        ]
        is None
    )
    # The history starts halfway the previous week: not a fair comparison.
    started = row("ooooo", start=MONDAY - timedelta(days=5))
    view = _view([*started, *WEEK], date(2026, 12, 27))
    assert view["previous"]["counted"] == 5
    assert view["change"] is None
    empty = _view([], date(2026, 12, 30))
    assert empty["totals"]["due"] == 0
    assert empty["history_start"] is None
    assert not empty["has_previous"]
    assert [d["status"] for d in empty["days"]] == ["none"] * 7


def test_skipped_only_day_is_not_shown_as_taken() -> None:
    """A day on which everything was skipped has its own status."""
    assert _view(row("s"), MONDAY)["days"][0]["status"] == "skipped"


# --- Through Home Assistant ----------------------------------------------------------------


async def get_adherence(hass: HomeAssistant, **data: Any) -> dict[str, Any]:
    """Call the action."""
    return await hass.services.async_call(
        DOMAIN, "get_adherence", data, blocking=True, return_response=True
    )


def states(view: dict[str, Any]) -> dict[str, str]:
    """'<date> <time>' -> state of every dose in the view."""
    return {
        f"{day['date']} {d['time']}": d["state"]
        for day in view["days"]
        for d in day["doses"]
    }


async def test_action_follows_real_doses(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    notify_calls: dict[str, list[ServiceCall]],
) -> None:
    """Taken, undone, missed, taken late and upcoming doses of a real hub."""
    _, sid = await start_hub(hass, freezer)  # Thu 5 Nov 07:00; 08:00 and 20:00
    await move_to(hass, freezer, local(2026, 11, 5, 8, 0))
    await move_to(hass, freezer, local(2026, 11, 5, 8, 4))
    await press(hass, "button.metformin_take")

    view = await get_adherence(hass)
    assert view["period"] == "week"
    assert view["current"]
    assert view["days"][3]["status"] == "open"  # 20:00 is still to come
    assert view["days"][3]["doses"][0] == {
        "dose_id": f"{sid}_20261105_0800",
        "medication_id": sid,
        "medication": "Metformin",
        "removed": False,
        "time": "08:00",
        "scheduled_at": "2026-11-05T08:00:00+01:00",
        "state": "taken",
        "taken_at": "2026-11-05T08:04:00+01:00",
        "minutes": 4,
        "corrected": False,
    }
    assert states(view) == {
        "2026-11-05 08:00": "taken",
        "2026-11-05 20:00": "scheduled",
        **{
            f"2026-11-0{day} {time}": "scheduled"
            for day in (6, 7, 8)
            for time in ("08:00", "20:00")
        },
    }
    assert (view["totals"]["counted"], view["totals"]["open"]) == (1, 7)

    await press(hass, "button.metformin_undo_last")
    view = await get_adherence(hass)
    assert states(view)["2026-11-05 08:00"] == "pending"
    assert view["totals"]["counted"] == 0

    for minute in (14, 24, 34, 44, 54):
        await move_to(hass, freezer, local(2026, 11, 5, 8, minute))
    view = await get_adherence(hass)
    assert states(view)["2026-11-05 08:00"] == "missed"
    assert view["streak"] == {"current": 0, "best": 0}

    await tap(
        hass, f"MEDTRACK_TAKEN_{sid}_20261105_0800", dose_id=f"{sid}_20261105_0800"
    )
    view = await get_adherence(hass)
    assert states(view)["2026-11-05 08:00"] == "taken_late"
    assert view["totals"]["taken_percent"] == 100
    assert view["totals"]["on_time_percent"] == 0
    assert view["slots"][0]["missed_after"] == 40


async def test_paused_medication_leaves_days_empty(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    notify_calls: dict[str, list[ServiceCall]],
) -> None:
    """Paused days have no doses; the streak goes on where it was."""
    entry, sid = await start_hub(hass, freezer, {CONF_TIMES: ["08:00"]})
    await move_to(hass, freezer, local(2026, 11, 5, 8, 0))
    await press(hass, "button.metformin_take")
    edit_medication(hass, entry, sid, **{CONF_ACTIVE: False})
    await hass.async_block_till_done()
    assert states(await get_adherence(hass)) == {"2026-11-05 08:00": "taken"}
    for day in (6, 7, 8, 9):
        await move_to(hass, freezer, local(2026, 11, day, 12, 0))
    edit_medication(hass, entry, sid, **{CONF_ACTIVE: True})
    await hass.async_block_till_done()
    await move_to(hass, freezer, local(2026, 11, 10, 8, 0))
    await press(hass, "button.metformin_take")

    view = await get_adherence(hass, period="month")
    assert [d["status"] for d in view["days"][4:10]] == [
        "taken",
        *["none"] * 4,
        "taken",
    ]
    assert view["streak"] == {"current": 2, "best": 2}


async def test_medication_added_mid_period_then_deleted(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    notify_calls: dict[str, list[ServiceCall]],
) -> None:
    """An added medication starts on its first day; a deleted one keeps
    counting under its own name, but its unfinished doses do not."""
    entry, metformin = await start_hub(hass, freezer, {CONF_TIMES: ["08:00"]})
    await move_to(hass, freezer, local(2026, 11, 6, 12, 0))
    zinc = ConfigSubentry(
        data=MEDICATION_DATA | {CONF_TIMES: ["09:00", "21:00"]},
        subentry_type=SUBENTRY_MEDICATION,
        title="Zinc",
        unique_id=None,
    )
    hass.config_entries.async_add_subentry(entry, zinc)
    await hass.async_block_till_done()
    view = await get_adherence(hass)
    assert "2026-11-06 09:00" not in states(view)  # before it was added
    assert states(view)["2026-11-06 21:00"] == "scheduled"

    await move_to(hass, freezer, local(2026, 11, 6, 21, 0))
    await press(hass, "button.zinc_take")
    await move_to(hass, freezer, local(2026, 11, 7, 9, 0))  # running when deleted
    hass.config_entries.async_remove_subentry(entry, zinc.subentry_id)
    await hass.async_block_till_done()

    for _ in range(2):  # also after a restart
        view = await get_adherence(hass)
        rows = {(m["medication"], m["removed"]): m for m in view["by_medication"]}
        assert rows["Zinc", True]["taken"] == 1
        assert rows["Zinc", True]["due"] == 1
        assert [m["name"] for m in view["medications"]] == ["Metformin"]
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()

    # Selecting one medication, or the hub (= everything).
    dev_reg = dr.async_get(hass)
    for identifier, slots in ((metformin, 1), (entry.entry_id, 2)):
        device = dev_reg.async_get_device_by_identifier(
            (DOMAIN, identifier), entry.entry_id
        )
        view = await get_adherence(hass, device_id=device.id)
        assert len(view["by_medication"]) == slots


async def test_deleted_before_names_were_kept(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    notify_calls: dict[str, list[ServiceCall]],
) -> None:
    """History of a medication deleted before 1.3.0 counts without a name."""
    entry, _ = await start_hub(hass, freezer)
    entry.runtime_data.history.insert(
        0,
        {
            "id": "1",
            "type": "dose",
            "medication_id": "OLD",
            "dose_id": "OLD_20261104_0800",
            "scheduled_at": "2026-11-04T07:00:00+00:00",
            "state": "taken",
            "at": "2026-11-04T07:03:00+00:00",
            "source": "button",
        },
    )
    view = await get_adherence(hass)
    [old] = [m for m in view["by_medication"] if m["removed"]]
    assert (old["medication"], old["taken"]) == (None, 1)


async def test_home_assistant_off_leaves_a_gap(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    notify_calls: dict[str, list[ServiceCall]],
) -> None:
    """Doses from more than 48 hours of downtime are unknown, not missed."""
    entry, _ = await start_hub(hass, freezer, {CONF_TIMES: ["08:00"]})
    await move_to(hass, freezer, local(2026, 11, 5, 8, 0))
    await press(hass, "button.metformin_take")
    assert await hass.config_entries.async_unload(entry.entry_id)
    freezer.move_to(local(2026, 11, 10, 12, 0))
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    view = await get_adherence(hass, period="14_days")
    assert states(view) == {
        "2026-11-05 08:00": "taken",
        "2026-11-09 08:00": "missed",
        "2026-11-10 08:00": "missed",
    }


async def test_dst_week_through_home_assistant(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    notify_calls: dict[str, list[ServiceCall]],
) -> None:
    """The night the clocks go forward: 02:30 fires at 03:00, still 02:30's
    dose, on Sunday."""
    await start_hub(
        hass, freezer, {CONF_TIMES: ["02:30"]}, start=local(2026, 3, 28, 12, 0)
    )
    await move_to(hass, freezer, local(2026, 3, 29, 3, 0))
    await move_to(hass, freezer, local(2026, 3, 29, 3, 7))
    await press(hass, "button.metformin_take")
    view = await get_adherence(hass)
    [taken] = view["days"][6]["doses"]
    assert (taken["time"], taken["minutes"]) == ("02:30", 7)
    assert taken["scheduled_at"] == "2026-03-29T03:00:00+02:00"
    assert len(view["days"]) == 7


async def test_taken_after_midnight_and_early(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    notify_calls: dict[str, list[ServiceCall]],
) -> None:
    """A dose belongs to its scheduled day, also when taken the day before
    or after."""
    await start_hub(
        hass,
        freezer,
        {CONF_TIMES: ["00:20", "23:50"]},
        start=local(2026, 11, 5, 23, 40),
    )
    await move_to(hass, freezer, local(2026, 11, 5, 23, 50))
    await move_to(hass, freezer, local(2026, 11, 6, 0, 5))
    await press(hass, "button.metformin_take")  # the running 23:50 dose
    await press(hass, "button.metformin_take")  # 00:20, 15 minutes early
    view = await get_adherence(hass)
    doses = {
        (day["date"], d["time"]): d["minutes"]
        for day in view["days"]
        for d in day["doses"]
        if d["state"] == "taken"
    }
    assert doses == {("2026-11-05", "23:50"): 15, ("2026-11-06", "00:20"): -15}


async def test_tip_follows_the_medication_setting(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    notify_calls: dict[str, list[ServiceCall]],
) -> None:
    """The tip disappears once critical alerts are on."""
    entry, sid = await start_hub(hass, freezer)
    for day in range(1, 5):
        for hhmm, state in (("08:00", "taken"), ("20:00", "taken_late")):
            when = local(2026, 11, day, int(hhmm[:2]), 0).astimezone(UTC).isoformat()
            entry.runtime_data.history.append(
                {
                    "id": f"{day}{hhmm}",
                    "type": "dose",
                    "medication_id": sid,
                    "dose_id": make_dose_id(sid, date(2026, 11, day), hhmm),
                    "scheduled_at": when,
                    "state": state,
                    "at": when,
                    "source": "button",
                }
            )
    [insight] = (await get_adherence(hass, period="month"))["insights"]
    assert insight["text"] == "All 4 late doses were at 20:00."
    assert insight["tip"]
    edit_medication(hass, entry, sid, **{CONF_CRITICAL_MODE: "final_reminder"})
    await hass.async_block_till_done()
    [insight] = (await get_adherence(hass, period="month"))["insights"]
    assert insight["tip"] is None


async def test_retention_forgets_names_too(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    notify_calls: dict[str, list[ServiceCall]],
) -> None:
    """A deleted medication's name goes with its last history record."""
    entry, sid = await start_hub(hass, freezer, options={CONF_HISTORY_RETENTION: 3})
    await move_to(hass, freezer, local(2026, 11, 5, 8, 0))
    await press(hass, "button.metformin_take")
    hass.config_entries.async_remove_subentry(entry, sid)
    await hass.async_block_till_done()
    await move_to(hass, freezer, local(2026, 11, 6, 0, 0))
    assert entry.runtime_data._names == {sid: "Metformin"}
    await move_to(hass, freezer, local(2026, 11, 9, 0, 0))
    assert not history(entry)
    assert entry.runtime_data._names == {}


async def test_action_errors(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    notify_calls: dict[str, list[ServiceCall]],
) -> None:
    """Unknown hub, unclear hub, and a device that is not MedTrack's."""
    with pytest.raises(ServiceValidationError, match="several MedTrack hubs"):
        await start_hub(hass, freezer)
        second = MockConfigEntry(
            domain=DOMAIN,
            title="Second",
            data={},
            options={"notify_targets": ["mobile_app_phone_a"]},
            subentries_data=[
                ConfigSubentryData(
                    data=MEDICATION_DATA,
                    subentry_type=SUBENTRY_MEDICATION,
                    title="Iron",
                    unique_id=None,
                )
            ],
        )
        second.add_to_hass(hass)
        assert await hass.config_entries.async_setup(second.entry_id)
        await hass.async_block_till_done()
        await get_adherence(hass)
    view = await get_adherence(hass, config_entry_id=second.entry_id)
    assert view["hub"] == "Second"
    with pytest.raises(ServiceValidationError):
        await get_adherence(hass, config_entry_id="nope")
    with pytest.raises(ServiceValidationError):
        await get_adherence(hass, device_id="nope")
