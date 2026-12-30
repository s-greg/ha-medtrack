"""Tests for correcting past doses and the day detail (spec §16)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigSubentry
from homeassistant.core import Context, HomeAssistant, ServiceCall
from homeassistant.exceptions import ServiceValidationError
import pytest

from custom_components.medtrack.const import (
    CONF_CURRENT_STOCK,
    CONF_HISTORY_RETENTION,
    CONF_LOW_STOCK_THRESHOLD,
    CONF_TIMES,
    DOMAIN,
    SUBENTRY_MEDICATION,
)
from custom_components.medtrack.models import DoseState

from .conftest import (
    MEDICATION_DATA,
    TARGETS,
    clears,
    history,
    local,
    medication_device_id,
    medtrack,
    move_to,
    press,
    reminders,
    reset,
    start_hub,
    tap,
)
from .test_adherence import get_adherence, states

Calls = dict[str, list[ServiceCall]]
MORNING = {CONF_TIMES: ["08:00"]}


def _stock(hass: HomeAssistant) -> float:
    return float(hass.states.get("sensor.metformin_stock").state)


def _last_action(hass: HomeAssistant) -> str:
    return hass.states.get("sensor.metformin_last_action").state


async def _miss(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, day: int, hour: int = 8
) -> None:
    """Let a dose of November run through its four reminders: missed at :40."""
    for minute in (0, 10, 20, 30, 40):
        await move_to(hass, freezer, local(2026, 11, day, hour, minute))


async def _correct(
    hass: HomeAssistant, dose_id: str, state: str, user: str | None = None, **data: Any
) -> None:
    await hass.services.async_call(
        DOMAIN,
        "correct_dose",
        {"dose_id": dose_id, "state": state, **data},
        blocking=True,
        context=Context(user_id=user),
    )


async def _detail(hass: HomeAssistant, day: str) -> dict[str, Any]:
    return await medtrack(hass, "get_day_detail", {"date": day})


async def test_adherence_before_and_after(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, notify_calls: Calls
) -> None:
    """A missed dose of days ago, taken on time after all: every figure
    follows, the original record stays and Undo brings everything back."""
    entry, sid = await start_hub(hass, freezer, MORNING)
    await _miss(hass, freezer, 5)
    await move_to(hass, freezer, local(2026, 11, 6, 8, 0))
    await press(hass, "button.metformin_take")
    await _miss(hass, freezer, 7)
    await move_to(hass, freezer, local(2026, 11, 8, 8, 0))
    await press(hass, "button.metformin_take")
    await move_to(hass, freezer, local(2026, 11, 8, 12, 0))
    before = await get_adherence(hass)
    assert (before["totals"]["taken_percent"], before["totals"]["missed"]) == (50, 2)
    assert before["streak"] == {"current": 1, "best": 1}
    original = [dict(r) for r in history(entry)]

    dose_id = f"{sid}_20261105_0800"
    await _correct(hass, dose_id, "taken", user="user-1")
    after = await get_adherence(hass)
    assert after["totals"]["taken_percent"] == 75
    assert after["totals"]["on_time_percent"] == 75
    assert after["streak"] == {"current": 1, "best": 2}
    assert after["by_medication"][0]["missed"] == 1
    assert after["slots"][0]["on_time"] == 3
    dose = after["days"][3]["doses"][0]
    assert (dose["state"], dose["minutes"], dose["corrected"]) == ("taken", 0, True)
    assert dose["taken_at"] == "2026-11-05T08:00:00+01:00"
    assert not after["days"][4]["doses"][0]["corrected"]
    assert after["days"][3]["status"] == "taken"

    assert history(entry)[:-1] == original
    record = history(entry)[-1]
    assert record == {
        "id": record["id"],
        "type": "correction",
        "medication_id": sid,
        "at": "2026-11-08T11:00:00+00:00",
        "user_id": "user-1",
        "source": "manual_correction",
        "dose_id": dose_id,
        "scheduled_at": "2026-11-05T07:00:00+00:00",
        "old_state": "missed",
        "state": "taken",
        "taken_at": "2026-11-05T07:00:00+00:00",
        "amount": -2.0,
    }

    assert _last_action(hass) == "Corrected 5 Nov 08:00"
    reset(notify_calls)
    await press(hass, "button.metformin_undo_last")
    undone = await get_adherence(hass)
    for key in ("totals", "streak", "days", "slots"):
        assert undone[key] == before[key]
    assert reminders(notify_calls) == []  # nothing starts again


@pytest.mark.parametrize(
    ("taken_at", "state", "minutes"),
    [
        (None, "taken", 0),
        ("2026-11-05T07:30:00", "taken", -30),
        ("2026-11-05T08:40:00", "taken", 40),  # the moment it was marked missed
        ("2026-11-05T08:41:00", "taken_late", 41),
        ("2026-11-05T19:00:00+00:00", "taken_late", 720),
    ],
)
async def test_on_time_or_late(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    notify_calls: Calls,
    taken_at: str | None,
    state: str,
    minutes: int,
) -> None:
    """Up to the moment it was marked missed is on time, later is late."""
    _, sid = await start_hub(hass, freezer, MORNING)
    await _miss(hass, freezer, 5)
    await move_to(hass, freezer, local(2026, 11, 7, 7, 0))
    data = {"taken_at": taken_at} if taken_at else {}
    await _correct(hass, f"{sid}_20261105_0800", "taken", **data)
    dose = (await get_adherence(hass))["days"][3]["doses"][0]
    assert (dose["state"], dose["minutes"]) == (state, minutes)


async def test_snoozed_dose_was_marked_missed_later(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, notify_calls: Calls
) -> None:
    """The recorded moment counts, not the reminder settings."""
    _, sid = await start_hub(hass, freezer, MORNING)
    dose_id = f"{sid}_20261105_0800"
    await move_to(hass, freezer, local(2026, 11, 5, 8, 0))
    await medtrack(
        hass,
        "snooze_dose",
        {"device_id": medication_device_id(hass, sid), "minutes": 60},
    )
    for minute in (0, 10, 20, 30, 40):
        await move_to(hass, freezer, local(2026, 11, 5, 9, minute))
    [dose] = (await _detail(hass, "2026-11-05"))["doses"]
    assert dose["state"] == "missed"
    assert dose["replied"]
    until = dose["on_time_until"]
    assert until > "2026-11-05T09:20"
    await _correct(hass, dose_id, "taken", taken_at="2026-11-05T09:20:00")
    assert states(await get_adherence(hass))["2026-11-05 08:00"] == "taken"


async def test_missed_while_home_assistant_was_off(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, notify_calls: Calls
) -> None:
    """Found out after a restart: the reminder settings decide what is late,
    not the moment Home Assistant came back."""
    entry, sid = await start_hub(hass, freezer, MORNING)
    await move_to(hass, freezer, local(2026, 11, 5, 8, 0))
    assert await hass.config_entries.async_unload(entry.entry_id)
    freezer.move_to(local(2026, 11, 5, 18, 0))
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert history(entry)[-1]["reason"] == "downtime"
    [dose] = (await _detail(hass, "2026-11-05"))["doses"]
    assert dose["on_time_until"] == "2026-11-05T08:40:00+01:00"
    await _correct(
        hass, f"{sid}_20261105_0800", "taken", taken_at="2026-11-05T12:00:00"
    )
    assert states(await get_adherence(hass))["2026-11-05 08:00"] == "taken_late"


async def test_stock(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, notify_calls: Calls
) -> None:
    """Taken lowers the stock once; no longer taken adds it back."""
    entry, sid = await start_hub(hass, freezer, MORNING)
    dose_id = f"{sid}_20261105_0800"
    await _miss(hass, freezer, 5)
    await move_to(hass, freezer, local(2026, 11, 6, 7, 0))
    assert _stock(hass) == 30.0

    await _correct(hass, dose_id, "skipped")
    assert _stock(hass) == 30.0
    await _correct(hass, dose_id, "taken")
    assert _stock(hass) == 28.0
    # Only another time: the stock is already right.
    await _correct(hass, dose_id, "taken", taken_at="2026-11-05T10:00:00")
    assert _stock(hass) == 28.0
    await _correct(hass, dose_id, "missed")
    assert _stock(hass) == 30.0
    await press(hass, "button.metformin_undo_last")
    assert _stock(hass) == 28.0

    # Without adjust_stock nothing changes, and a later correction still knows
    # that this dose is off the stock.
    await _correct(hass, dose_id, "missed", adjust_stock=False)
    assert _stock(hass) == 28.0
    assert "amount" not in history(entry)[-1]
    await _correct(hass, dose_id, "taken")
    assert _stock(hass) == 28.0
    await _correct(hass, dose_id, "skipped")
    assert _stock(hass) == 30.0


async def test_stock_of_a_dose_taken_normally(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, notify_calls: Calls
) -> None:
    """Taken with the button, corrected to skipped: its stock comes back."""
    _, sid = await start_hub(hass, freezer, MORNING)
    await move_to(hass, freezer, local(2026, 11, 5, 8, 0))
    await press(hass, "button.metformin_take")
    await move_to(hass, freezer, local(2026, 11, 7, 7, 0))
    assert _stock(hass) == 28.0
    [dose] = (await _detail(hass, "2026-11-05"))["doses"]
    assert dose["stock"]["changes"] == {"taken": 0.0, "not_taken": 2.0}
    await _correct(hass, f"{sid}_20261105_0800", "skipped")
    assert _stock(hass) == 30.0
    assert states(await get_adherence(hass))["2026-11-05 08:00"] == "skipped"


async def test_stock_never_below_zero_and_low_stock_alert(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, notify_calls: Calls
) -> None:
    """Only what was there is used, and exactly that comes back."""
    _, sid = await start_hub(
        hass,
        freezer,
        MORNING | {CONF_CURRENT_STOCK: 1.0, CONF_LOW_STOCK_THRESHOLD: 0.0},
    )
    await _miss(hass, freezer, 5)
    await move_to(hass, freezer, local(2026, 11, 6, 7, 0))
    reset(notify_calls)
    await _correct(hass, f"{sid}_20261105_0800", "taken")
    assert _stock(hass) == 0.0
    assert [r["title"] for r in reminders(notify_calls)] == ["Low stock: Metformin"]
    await press(hass, "button.metformin_undo_last")
    assert _stock(hass) == 1.0


async def test_stock_counted_after_the_dose(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, notify_calls: Calls
) -> None:
    """The sheet can tell that the stock was set after the dose, and undo
    leaves a stock alone that was set after the correction."""
    _, sid = await start_hub(hass, freezer, MORNING)
    await _miss(hass, freezer, 5)
    await move_to(hass, freezer, local(2026, 11, 6, 7, 0))
    [dose] = (await _detail(hass, "2026-11-05"))["doses"]
    assert dose["stock"] == {
        "stock": 30.0,
        "stock_text": "30",
        "changes": {"taken": -2.0, "not_taken": 0.0},
        "change_texts": {"taken": "2 tablets", "not_taken": "0 tablet"},
        "set_at": None,
    }
    entity = {"entity_id": "sensor.metformin_stock"}
    await medtrack(hass, "set_stock", entity | {"amount": 20})
    [dose] = (await _detail(hass, "2026-11-05"))["doses"]
    assert dose["stock"]["set_at"] == "2026-11-06T07:00:00+01:00"
    await _correct(hass, f"{sid}_20261105_0800", "taken")
    assert _stock(hass) == 18.0
    await medtrack(hass, "set_stock", entity | {"amount": 15})
    await press(hass, "button.metformin_undo_last")
    assert _stock(hass) == 15.0


async def test_thirty_day_limit(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, notify_calls: Calls
) -> None:
    """Up to and including 30 days after its time, not a minute later."""
    _, sid = await start_hub(hass, freezer, MORNING)
    await _miss(hass, freezer, 5)
    freezer.move_to(local(2026, 12, 5, 8, 0))
    [dose] = (await _detail(hass, "2026-11-05"))["doses"]
    assert dose["can_correct"]
    freezer.move_to(local(2026, 12, 5, 8, 1))
    [dose] = (await _detail(hass, "2026-11-05"))["doses"]
    assert (dose["can_correct"], dose["stock"], dose["on_time_until"]) == (
        False,
        None,
        None,
    )
    with pytest.raises(ServiceValidationError) as err:
        await _correct(hass, f"{sid}_20261105_0800", "taken")
    assert err.value.translation_key == "correction_too_old"
    freezer.move_to(local(2026, 12, 5, 8, 0))
    await _correct(hass, f"{sid}_20261105_0800", "taken")


async def test_undo_only_for_24_hours(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, notify_calls: Calls
) -> None:
    """24 hours after the correction, not after the dose."""
    _, sid = await start_hub(hass, freezer, {CONF_TIMES: ["08:00"], "days": ["thu"]})
    await _miss(hass, freezer, 5)
    await move_to(hass, freezer, local(2026, 11, 9, 12, 0))
    await _correct(hass, f"{sid}_20261105_0800", "taken")
    await move_to(hass, freezer, local(2026, 11, 10, 12, 0))
    assert _last_action(hass) == "Corrected 5 Nov 08:00"
    assert (await _detail(hass, "2026-11-05"))["doses"][0]["can_undo"]
    await move_to(hass, freezer, local(2026, 11, 10, 12, 1))
    assert not (await _detail(hass, "2026-11-05"))["doses"][0]["can_undo"]
    with pytest.raises(ServiceValidationError) as err:
        await press(hass, "button.metformin_undo_last")
    assert err.value.translation_key == "nothing_to_undo"


async def test_undo_of_two_corrections(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, notify_calls: Calls
) -> None:
    """Undo goes back one correction at a time, to the original at last."""
    _, sid = await start_hub(hass, freezer, MORNING)
    await _miss(hass, freezer, 5)
    await move_to(hass, freezer, local(2026, 11, 6, 7, 0))
    dose_id = f"{sid}_20261105_0800"
    await _correct(hass, dose_id, "taken", taken_at="2026-11-05T08:10:00")
    await _correct(hass, dose_id, "taken", taken_at="2026-11-05T11:00:00")
    await press(hass, "button.metformin_undo_last")
    [dose] = (await _detail(hass, "2026-11-05"))["doses"]
    assert (dose["state"], dose["minutes"]) == ("taken", 10)
    assert dose["corrected"] and dose["can_undo"]
    await press(hass, "button.metformin_undo_last")
    [dose] = (await _detail(hass, "2026-11-05"))["doses"]
    assert (dose["state"], dose["corrected"]) == ("missed", None)
    assert _last_action(hass) == "None"


async def test_dose_of_the_last_24_hours(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, notify_calls: Calls
) -> None:
    """The Today card and the entities follow; the "Missed" notification with
    its "Taken late" button goes away."""
    _, sid = await start_hub(hass, freezer, MORNING)
    await _miss(hass, freezer, 5)
    await move_to(hass, freezer, local(2026, 11, 5, 12, 0))
    reset(notify_calls)
    dose_id = f"{sid}_20261105_0800"
    await _correct(hass, dose_id, "taken", taken_at="2026-11-05T08:05:00")
    assert clears(notify_calls) == [f"medtrack_{dose_id}"]
    assert hass.states.get("sensor.metformin_status").state == "taken"
    day = await medtrack(hass, "get_day")
    assert day["taken"] == 1
    assert day["doses"][0]["taken_at"] == "2026-11-05T08:05:00+01:00"
    assert day["doses"][0]["can_undo"] and not day["doses"][0]["can_take"]
    assert day["medications"][0]["undo"]["label"] == "Corrected 5 Nov 08:00"
    assert day["medications"][0]["undo"]["stock_change"] == 2.0

    # A late tap on another phone does nothing.
    await tap(hass, f"MEDTRACK_TAKEN_{dose_id}", dose_id=dose_id)
    assert _stock(hass) == 28.0
    await press(hass, "button.metformin_undo_last")
    day = await medtrack(hass, "get_day")
    assert (day["taken"], day["doses"][0]["state"]) == (0, "missed")
    assert day["doses"][0]["can_take"]  # "Taken late" again
    assert _stock(hass) == 30.0

    # Taken late the normal way, corrected to missed, both undone.
    await medtrack(hass, "take_dose", {"dose_id": dose_id})
    await _correct(hass, dose_id, "missed")
    await press(hass, "button.metformin_undo_last")
    assert hass.states.get("sensor.metformin_status").state == "taken_late"
    assert _stock(hass) == 28.0
    await press(hass, "button.metformin_undo_last")
    assert hass.states.get("sensor.metformin_status").state == "missed"
    assert _stock(hass) == 30.0


async def test_refused(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, notify_calls: Calls
) -> None:
    """Clear errors, and nothing recorded."""
    entry, sid = await start_hub(hass, freezer)
    dose_id = f"{sid}_20261105_0800"

    async def refused(key: str, dose: str, state: str = "taken", **data: Any) -> None:
        count = len(history(entry))
        with pytest.raises(ServiceValidationError) as err:
            await _correct(hass, dose, state, **data)
        assert err.value.translation_key == key
        assert len(history(entry)) == count

    await refused("dose_not_in_history", dose_id)
    await refused("dose_not_in_history", "nonsense")
    await move_to(hass, freezer, local(2026, 11, 5, 8, 0))
    await refused("dose_not_finished", dose_id)  # reminders are running
    await _miss(hass, freezer, 5)
    await move_to(hass, freezer, local(2026, 11, 5, 19, 30))
    await press(hass, "button.metformin_take")  # 20:00, early
    await refused("dose_not_finished", f"{sid}_20261105_2000", "missed")
    await refused("correction_unchanged", dose_id, "missed")
    await refused("invalid_taken_at", dose_id, taken_at="2026-11-05T19:31:00")
    await refused("invalid_taken_at", dose_id, taken_at="2026-11-05T04:59:00")
    await move_to(hass, freezer, local(2026, 11, 6, 12, 0))
    await refused("invalid_taken_at", dose_id, taken_at="2026-11-06T08:01:00")
    await _correct(hass, dose_id, "taken")
    await refused("correction_unchanged", dose_id)


async def test_several_doses_at_the_same_time(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, notify_calls: Calls
) -> None:
    """Two medications at 08:00: only the corrected one changes."""
    entry, _ = await start_hub(hass, freezer, MORNING)
    second = ConfigSubentry(
        data=MEDICATION_DATA | MORNING | {CONF_CURRENT_STOCK: 12.0},
        subentry_type=SUBENTRY_MEDICATION,
        title="Aspirin",
        unique_id=None,
    )
    hass.config_entries.async_add_subentry(entry, second)
    await hass.async_block_till_done()
    await _miss(hass, freezer, 5)
    await move_to(hass, freezer, local(2026, 11, 7, 7, 0))

    detail = await _detail(hass, "2026-11-05")
    assert [(d["time"], d["medication"], d["state"]) for d in detail["doses"]] == [
        ("08:00", "Aspirin", "missed"),
        ("08:00", "Metformin", "missed"),
    ]
    assert (detail["totals"]["taken"], detail["totals"]["missed"]) == (0, 2)

    await _correct(hass, f"{second.subentry_id}_20261105_0800", "taken")
    detail = await _detail(hass, "2026-11-05")
    aspirin, metformin = detail["doses"]
    assert (aspirin["state"], metformin["state"]) == ("taken", "missed")
    assert aspirin["corrected"] and not metformin["corrected"]
    assert aspirin["can_undo"] and not metformin["can_undo"]
    assert hass.states.get("sensor.aspirin_stock").state == "10.0"
    assert _stock(hass) == 30.0
    view = await get_adherence(hass)
    assert view["days"][3]["status"] == "missed"
    assert (view["totals"]["taken"], view["totals"]["missed"]) == (1, 1)
    assert _last_action(hass) == "None"


async def test_day_detail(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    notify_calls: Calls,
) -> None:
    """How each dose was confirmed, by whom, and after how many reminders."""
    user = await hass.auth.async_create_user("Sam")
    _, sid = await start_hub(
        hass, freezer, {CONF_TIMES: ["08:00", "12:00", "16:00", "20:00"]}
    )
    device_id = medication_device_id(hass, sid)
    await move_to(hass, freezer, local(2026, 11, 5, 8, 0))
    await move_to(hass, freezer, local(2026, 11, 5, 8, 10))
    action_data = reminders(notify_calls, TARGETS[1])[-1]["data"]["action_data"]
    await tap(hass, f"MEDTRACK_TAKEN_{sid}_20261105_0800", user_id=None, **action_data)
    await move_to(hass, freezer, local(2026, 11, 5, 11, 30))
    await hass.services.async_call(
        DOMAIN,
        "take_dose",
        {"device_id": device_id},
        blocking=True,
        context=Context(user_id=user.id),
    )
    await move_to(hass, freezer, local(2026, 11, 5, 16, 0))

    detail = await _detail(hass, "2026-11-05")
    assert detail["date"] == "2026-11-05"
    assert detail["correction_days"] == 30
    totals = detail["totals"]
    assert (totals["taken"], totals["counted"], totals["open"]) == (2, 2, 2)
    phone, early, running, coming = detail["doses"]
    assert phone == {
        "dose_id": f"{sid}_20261105_0800",
        "medication_id": sid,
        "medication": "Metformin",
        "removed": False,
        "device_id": device_id,
        "time": "08:00",
        "scheduled_at": "2026-11-05T08:00:00+01:00",
        "state": "taken",
        "resolved_at": "2026-11-05T08:10:00+01:00",
        "minutes": 10,
        "source": "notification",
        "reason": None,
        "user": None,
        "device": "mobile_app_phone_b",
        "reminders_sent": 2,
        "replied": False,
        "corrected": None,
        "can_correct": True,
        "on_time_until": "2026-11-05T08:40:00+01:00",
        "stock": {
            "stock": 26.0,
            "stock_text": "26",
            "changes": {"taken": 0.0, "not_taken": 2.0},
            "change_texts": {"taken": "0 tablet", "not_taken": "2 tablets"},
            "set_at": None,
        },
        "can_undo": False,
    }
    assert (early["source"], early["user"], early["reminders_sent"]) == (
        "service",
        "Sam",
        0,
    )
    assert (running["state"], running["reminders_sent"]) == ("pending", 1)
    assert running["resolved_at"] is None and not running["can_correct"]
    assert (coming["state"], coming["can_correct"]) == ("scheduled", False)

    # An unknown phone in a button's answer is not stored.
    dose_id = f"{sid}_20261105_1600"
    await tap(hass, f"MEDTRACK_TAKEN_{dose_id}", dose_id=dose_id, target="other")
    assert (await _detail(hass, "2026-11-05"))["doses"][2]["device"] is None

    await _correct(hass, f"{sid}_20261105_0800", "skipped", user=user.id)
    corrected = (await _detail(hass, "2026-11-05"))["doses"][0]
    assert corrected["corrected"] == {
        "at": "2026-11-05T16:00:00+01:00",
        "user": "Sam",
        "from": "taken",
    }
    assert corrected["device"] == "mobile_app_phone_b"  # the original answer
    assert (await _detail(hass, "2026-11-01"))["doses"] == []


async def test_history_from_before_this_version(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, notify_calls: Calls
) -> None:
    """Old records have no reminder count or phone; they can be corrected."""
    entry, _ = await start_hub(hass, freezer, MORNING)
    await _miss(hass, freezer, 5)
    for record in history(entry):
        record.pop("reminders", None)
    await move_to(hass, freezer, local(2026, 11, 7, 7, 0))
    [dose] = (await _detail(hass, "2026-11-05"))["doses"]
    assert (dose["reminders_sent"], dose["device"]) == (None, None)
    await _correct(hass, dose["dose_id"], "taken")
    assert states(await get_adherence(hass))["2026-11-05 08:00"] == "taken"


async def test_deleted_medication(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, notify_calls: Calls
) -> None:
    """Its past doses keep counting, so they can be corrected; no stock."""
    entry, sid = await start_hub(hass, freezer, MORNING)
    await _miss(hass, freezer, 5)
    hass.config_entries.async_remove_subentry(entry, sid)
    await hass.async_block_till_done()
    [dose] = (await _detail(hass, "2026-11-05"))["doses"]
    assert (dose["removed"], dose["can_correct"], dose["stock"]) == (True, True, None)
    await _correct(hass, dose["dose_id"], "taken")
    assert states(await get_adherence(hass))["2026-11-05 08:00"] == "taken"
    assert not (await _detail(hass, "2026-11-05"))["doses"][0]["can_undo"]


async def test_correction_survives_restart_and_retention(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, notify_calls: Calls
) -> None:
    """Saved, and still valid when retention removed the original record."""
    entry, sid = await start_hub(
        hass, freezer, MORNING, options={CONF_HISTORY_RETENTION: 10}
    )
    await _miss(hass, freezer, 5)
    await move_to(hass, freezer, local(2026, 11, 14, 7, 0))
    await _correct(hass, f"{sid}_20261105_0800", "taken")
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert (await _detail(hass, "2026-11-05"))["doses"][0]["state"] == "taken"

    await move_to(hass, freezer, local(2026, 11, 16, 7, 0))
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    kept = [r for r in history(entry) if r.get("dose_id") == f"{sid}_20261105_0800"]
    assert [r["type"] for r in kept] == ["correction"]
    [dose] = (await _detail(hass, "2026-11-05"))["doses"]
    assert (dose["state"], dose["minutes"]) == (DoseState.TAKEN, 0)


async def test_get_history_shows_corrections(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, notify_calls: Calls
) -> None:
    """The original and the correction are both returned."""
    _, sid = await start_hub(hass, freezer, MORNING)
    await _miss(hass, freezer, 5)
    await _correct(hass, f"{sid}_20261105_0800", "skipped")
    records = (await medtrack(hass, "get_history"))["records"]
    assert [(r["type"], r["state"]) for r in records] == [
        ("dose", "pending"),
        ("dose", "missed"),
        ("correction", "skipped"),
    ]
    assert datetime.fromisoformat(records[-1]["at"])
