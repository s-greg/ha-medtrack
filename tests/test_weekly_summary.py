"""The weekly summary notification (spec §15)."""

from __future__ import annotations

from typing import Any

from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant, ServiceCall
import pytest

from custom_components.medtrack.const import (
    CONF_SUMMARY_DAY,
    CONF_SUMMARY_PATH,
    CONF_SUMMARY_TIME,
    CONF_TAP_PATH,
    CONF_TIMES,
    CONF_WEEKLY_SUMMARY,
)
from custom_components.medtrack.schedule import weekly_moments

from .conftest import (
    HUB_OPTIONS,
    TARGETS,
    local,
    move_to,
    press,
    reset,
    sent,
    start_hub,
)
from .ha_common import MockConfigEntry

ON = {CONF_WEEKLY_SUMMARY: True}
MORNING = {CONF_TIMES: ["08:00"]}


def summaries(calls: dict[str, list[ServiceCall]], target: str = TARGETS[0]) -> list:
    """Weekly summaries sent to a phone."""
    return [
        p
        for p in sent(calls, target)
        if p.get("data", {}).get("tag", "").startswith("medtrack_summary_")
    ]


async def take_until_monday(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """Take Thursday 5 to Sunday 8 November; Friday's dose is missed."""
    for day in (5, 6, 7, 8):
        await move_to(hass, freezer, local(2026, 11, day, 8, 0))
        if day == 6:
            for minute in (10, 20, 30, 40):
                await move_to(hass, freezer, local(2026, 11, day, 8, minute))
        else:
            await press(hass, "button.metformin_take")


async def change_options(
    hass: HomeAssistant, entry: MockConfigEntry, **changes: Any
) -> None:
    """Save the hub settings form."""
    hass.config_entries.async_update_entry(entry, options=entry.options | changes)
    await hass.async_block_till_done()


def test_weekly_moments_across_dst() -> None:
    """09:00 stays 09:00 on the clock when it changes."""
    tz = local(2026, 10, 1).tzinfo
    previous, upcoming = weekly_moments("mon", "09:00", local(2026, 10, 24, 12, 0), tz)
    assert previous == local(2026, 10, 19, 9, 0)
    assert upcoming == local(2026, 10, 26, 9, 0)
    assert (upcoming - previous).total_seconds() == (7 * 24 + 1) * 3600
    # Exactly on the moment: it is now the previous one.
    assert weekly_moments("mon", "09:00", upcoming, tz)[0] == upcoming


async def test_off_by_default(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    notify_calls: dict[str, list[ServiceCall]],
) -> None:
    """Nothing is sent unless it is turned on."""
    assert CONF_WEEKLY_SUMMARY not in HUB_OPTIONS
    await start_hub(hass, freezer, MORNING)
    await take_until_monday(hass, freezer)
    await move_to(hass, freezer, local(2026, 11, 9, 9, 0))
    assert not summaries(notify_calls)


async def test_monday_summary_payload(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    notify_calls: dict[str, list[ServiceCall]],
) -> None:
    """Monday 09:00 by default: last week, to every phone, exact payload.
    Monday's own dose is not in it."""
    entry, _ = await start_hub(
        hass, freezer, MORNING, ON | {CONF_SUMMARY_PATH: "/lovelace/pills"}
    )
    await take_until_monday(hass, freezer)
    await move_to(hass, freezer, local(2026, 11, 9, 8, 0))
    await press(hass, "button.metformin_take")
    assert not summaries(notify_calls)
    await move_to(hass, freezer, local(2026, 11, 9, 9, 0))
    url = "/lovelace/pills?medtrack_week=2026-11-02"
    for target in TARGETS:
        assert summaries(notify_calls, target) == [
            {
                "title": "MedTrack · your week",
                "message": "3 of 4 doses taken (75%). 1 missed, on Friday morning.",
                "data": {
                    "tag": f"medtrack_summary_{entry.entry_id}",
                    "group": "medtrack",
                    "push": {"interruption-level": "active"},
                    "url": url,
                    "actions": [
                        {"action": "URI", "title": "Open weekly report", "uri": url}
                    ],
                },
            }
        ]
    # Once a week, not again after a restart, and again a week later.
    reset(notify_calls)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await move_to(hass, freezer, local(2026, 11, 9, 9, 30))
    assert not summaries(notify_calls)
    await move_to(hass, freezer, local(2026, 11, 16, 9, 0))
    assert len(summaries(notify_calls)) == 1


async def test_sunday_summary_covers_this_week_so_far(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    notify_calls: dict[str, list[ServiceCall]],
) -> None:
    """Sunday evening: doses still to come are not counted."""
    await start_hub(
        hass,
        freezer,
        {CONF_TIMES: ["08:00", "21:00"]},
        ON | {CONF_SUMMARY_DAY: "sun", CONF_SUMMARY_TIME: "20:00"},
        start=local(2026, 11, 8, 7, 0),
    )
    await move_to(hass, freezer, local(2026, 11, 8, 8, 0))
    await press(hass, "button.metformin_take")
    await move_to(hass, freezer, local(2026, 11, 8, 20, 0))
    [summary] = summaries(notify_calls)
    assert summary["title"] == "MedTrack · your week so far"
    assert summary["message"] == "The only dose was taken, on time."
    assert "url" not in summary["data"]  # no page configured
    assert "actions" not in summary["data"]


@pytest.mark.parametrize(
    ("path", "url"),
    [
        ("/lovelace/0", "/lovelace/0?medtrack_week=2026-11-02"),
        ("/pills/home?kiosk", "/pills/home?kiosk&medtrack_week=2026-11-02"),
        ("/pills#history", "/pills?medtrack_week=2026-11-02#history"),
    ],
)
async def test_falls_back_to_the_reminder_page(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    notify_calls: dict[str, list[ServiceCall]],
    path: str,
    url: str,
) -> None:
    """Without its own page the summary uses the reminders' page."""
    await start_hub(hass, freezer, MORNING, ON | {CONF_TAP_PATH: path})
    await take_until_monday(hass, freezer)
    await move_to(hass, freezer, local(2026, 11, 9, 9, 0))
    assert summaries(notify_calls)[0]["data"]["url"] == url


async def test_nothing_without_doses(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    notify_calls: dict[str, list[ServiceCall]],
) -> None:
    """A week without doses (just installed, all paused) sends nothing."""
    await start_hub(hass, freezer, MORNING, ON, start=local(2026, 11, 9, 8, 30))
    await move_to(hass, freezer, local(2026, 11, 9, 9, 0))
    assert not summaries(notify_calls)


async def test_changing_the_time_does_not_send_an_old_summary(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    notify_calls: dict[str, list[ServiceCall]],
) -> None:
    """Turning it on, or picking a time already past, waits for the next one."""
    entry, _ = await start_hub(hass, freezer, MORNING)
    await take_until_monday(hass, freezer)
    await move_to(hass, freezer, local(2026, 11, 9, 10, 0))
    await change_options(hass, entry, **ON)
    await move_to(hass, freezer, local(2026, 11, 9, 10, 1))
    assert not summaries(notify_calls)
    await change_options(hass, entry, **{CONF_SUMMARY_TIME: "10:05"})
    await move_to(hass, freezer, local(2026, 11, 9, 10, 5))
    assert len(summaries(notify_calls)) == 1
    await change_options(hass, entry, **{CONF_WEEKLY_SUMMARY: False})
    await move_to(hass, freezer, local(2026, 11, 16, 10, 5))
    assert len(summaries(notify_calls)) == 1


@pytest.mark.parametrize(("hour", "expected"), [(12, 1), (23, 0)])
async def test_due_while_home_assistant_was_down(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    notify_calls: dict[str, list[ServiceCall]],
    hour: int,
    expected: int,
) -> None:
    """Sent on the next start, unless that is more than 12 hours later."""
    entry, _ = await start_hub(hass, freezer, MORNING, ON)
    await take_until_monday(hass, freezer)
    assert await hass.config_entries.async_unload(entry.entry_id)
    freezer.move_to(local(2026, 11, 9, hour, 0))
    assert await hass.config_entries.async_setup(entry.entry_id)
    await move_to(hass, freezer, local(2026, 11, 9, hour, 1))
    assert len(summaries(notify_calls)) == expected
