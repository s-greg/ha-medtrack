"""Notification payloads (spec §6) and sending them to every phone."""

from __future__ import annotations

import asyncio
from collections.abc import Iterable
import logging
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from .const import (
    ACTION_PREFIX,
    DOMAIN,
    LOW_STOCK_TAG_PREFIX,
    NOTIFY_GROUP,
    NOTIFY_TIMEOUT,
    SUMMARY_TAG_PREFIX,
    TAG_PREFIX,
    ActionVerb,
    CriticalMode,
    InterruptionLevel,
)
from .models import Dose, HubSettings, Medication
from .targets import target_label

_LOGGER = logging.getLogger(__name__)

CLEAR_MESSAGE = "clear_notification"


# --- Pure payload builders ------------------------------------------------------


def dose_tag(dose_id: str) -> str:
    """Notification tag of a dose (same tag = replace instead of stack)."""
    return f"{TAG_PREFIX}{dose_id}"


def action_id(verb: ActionVerb, dose_id: str) -> str:
    """Action identifier, unique per dose: MEDTRACK_<VERB>_<dose_id>."""
    return f"{ACTION_PREFIX}{verb}_{dose_id}"


def parse_action(action: str) -> tuple[ActionVerb, str] | None:
    """Split MEDTRACK_<VERB>_<id>; None for actions that are not ours."""
    if not action.startswith(ACTION_PREFIX):
        return None
    verb, _, ident = action.removeprefix(ACTION_PREFIX).partition("_")
    try:
        return ActionVerb(verb), ident
    except ValueError:
        return None


def format_amount(amount: float) -> str:
    """2.0 -> '2', 0.5 -> '0.5'."""
    return f"{amount:g}"


def plural_unit(unit: str, amount: float) -> str:
    """English plural of a unit word for amounts above 1: tablet -> tablets.

    Deliberately conservative: abbreviations and symbols (ml, mg, IU, µg) and
    anything with capitals, digits or under 4 letters are left as typed, as
    are words already ending in "s". Only the last word changes ("eye drop").
    """
    if amount <= 1:
        return unit
    head, _, word = unit.rpartition(" ")
    if len(word) < 4 or not word.isalpha() or not word.islower() or word[-1] == "s":
        return unit
    if word.endswith(("x", "z", "ch", "sh")):
        word += "es"
    elif word[-1] == "y" and word[-2] not in "aeiou":
        word = word[:-1] + "ies"
    else:
        word += "s"
    return f"{head} {word}" if head else word


def format_quantity(amount: float, unit: str) -> str:
    """'2 tablets', '1 tablet', '0.5 tablet', '5 ml'."""
    return f"{format_amount(amount)} {plural_unit(unit, amount)}"


def _body(medication: Medication, dose: Dose) -> str:
    """'<dose amount> <unit> · <HH:MM>< · instructions>'."""
    body = (
        f"{format_quantity(medication.dose_amount, medication.unit)}"
        f" · {dose.local_time}"
    )
    if medication.instructions:
        body += f" · {medication.instructions}"
    return body


def _push(level: str, settings: HubSettings, critical: bool) -> dict[str, Any]:
    """The `push` block; critical sends also get the critical sound."""
    if not critical:
        return {"interruption-level": level}
    return {
        "interruption-level": "critical",
        "sound": {"name": "default", "critical": 1, "volume": settings.critical_volume},
    }


def _taken_action(dose_id: str, title: str, settings: HubSettings) -> dict[str, Any]:
    action: dict[str, Any] = {
        "action": action_id(ActionVerb.TAKEN, dose_id),
        "title": title,
    }
    if settings.require_unlock:
        action["authenticationRequired"] = True
    return action


def reminder_payload(
    medication: Medication,
    dose: Dose,
    settings: HubSettings,
    *,
    number: int,
    max_reminders: int,
    url: str | None = None,
    offer_home: bool = False,
) -> dict[str, Any]:
    """Service data for reminder `number` of `max_reminders`.

    `url` is the page the Companion App opens when the notification itself
    (not a button) is tapped. `offer_home` adds "Remind me at home".
    """
    critical = medication.critical_mode == CriticalMode.ALL_REMINDERS or (
        medication.critical_mode == CriticalMode.FINAL_REMINDER
        and number >= max_reminders
    )
    actions = [_taken_action(dose.dose_id, "Taken", settings)]
    if dose.snoozes_used < settings.max_snoozes:
        actions.append(
            {
                "action": action_id(ActionVerb.SNOOZE, dose.dose_id),
                "title": f"Snooze {settings.snooze_length} min",
            }
        )
    if offer_home:
        actions.append(
            {
                "action": action_id(ActionVerb.HOME, dose.dose_id),
                "title": "Remind me at home",
            }
        )
    actions.append(
        {
            "action": action_id(ActionVerb.SKIP, dose.dose_id),
            "title": "Skip",
            "destructive": True,
        }
    )
    data: dict[str, Any] = {
        "tag": dose_tag(dose.dose_id),
        "group": NOTIFY_GROUP,
        "push": _push(settings.interruption_level, settings, critical),
        "action_data": {"dose_id": dose.dose_id},
        "actions": actions,
    }
    if url:
        data["url"] = url
    return {
        "title": f"Medication: {medication.name}",
        "message": f"{_body(medication, dose)} (reminder {number} of {max_reminders})",
        "data": data,
    }


def missed_payload(
    medication: Medication,
    dose: Dose,
    settings: HubSettings,
    url: str | None = None,
) -> dict[str, Any]:
    """Service data for the final 'Missed' notification (only 'Taken late')."""
    data: dict[str, Any] = {
        "tag": dose_tag(dose.dose_id),
        "group": NOTIFY_GROUP,
        "push": _push(settings.interruption_level, settings, critical=False),
        "action_data": {"dose_id": dose.dose_id},
        "actions": [_taken_action(dose.dose_id, "Taken late", settings)],
    }
    if url:
        data["url"] = url
    return {
        "title": f"Missed: {medication.name}",
        "message": _body(medication, dose),
        "data": data,
    }


def low_stock_tag(subentry_id: str) -> str:
    """Tag of a medication's low-stock notification."""
    return f"{LOW_STOCK_TAG_PREFIX}{subentry_id}"


def low_stock_payload(
    medication: Medication,
    stock: float,
    days_remaining: float | None,
    settings: HubSettings,
    *,
    alert_id: str,
    url: str | None = None,
) -> dict[str, Any]:
    """Service data for the low-stock alert (spec §6).

    The "Refilled" action is only offered when the medication has a default
    refill amount. `alert_id` makes a second tap (other phone) a no-op.
    """
    message = f"{format_quantity(stock, medication.unit)} left"
    if days_remaining is not None:
        days = int(days_remaining)
        message += f" · about {days} day{'' if days == 1 else 's'}"
    if medication.refill_amount:
        message += f". Refilled adds {format_quantity(medication.refill_amount, medication.unit)}"
    data: dict[str, Any] = {
        "tag": low_stock_tag(medication.subentry_id),
        "group": NOTIFY_GROUP,
        "push": {"interruption-level": settings.interruption_level},
        "action_data": {
            "medication_id": medication.subentry_id,
            "alert_id": alert_id,
        },
    }
    if medication.refill_amount:
        data["actions"] = [
            {
                "action": action_id(ActionVerb.REFILL, medication.subentry_id),
                "title": "Refilled",
            }
        ]
    if url:
        data["url"] = url
    return {
        "title": f"Low stock: {medication.name}",
        "message": message,
        "data": data,
    }


def summary_payload(
    entry_id: str, message: str, *, so_far: bool, url: str | None = None
) -> dict[str, Any]:
    """Service data for the weekly summary (spec §15): quiet, text only."""
    data: dict[str, Any] = {
        "tag": f"{SUMMARY_TAG_PREFIX}{entry_id}",
        "group": NOTIFY_GROUP,
        "push": {"interruption-level": InterruptionLevel.ACTIVE.value},
    }
    if url:
        data["url"] = url
        data["actions"] = [{"action": "URI", "title": "Open weekly report", "uri": url}]
    return {
        "title": f"MedTrack · your week{' so far' if so_far else ''}",
        "message": message,
        "data": data,
    }


def clear_payload(tag: str) -> dict[str, Any]:
    """Service data that removes a notification from the phone."""
    return {"message": CLEAR_MESSAGE, "data": {"tag": tag}}


# --- Sending ----------------------------------------------------------------------


def missing_target_issue_id(entry_id: str, target: str) -> str:
    return f"missing_target_{entry_id}_{target}"


def _for_target(payload: dict[str, Any], target: str) -> dict[str, Any]:
    data = payload.get("data") or {}
    if "action_data" not in data:
        return payload
    action_data = {**data["action_data"], "target": target}
    return {**payload, "data": {**data, "action_data": action_data}}


class Notifier:
    """Sends payloads to all configured phones concurrently.

    A failing phone is logged and skipped; it never raises into the scheduler.
    Phones are referred to by position in logs (their names are personal);
    a missing phone also raises a Repairs issue with its friendly name.
    """

    def __init__(
        self, hass: HomeAssistant, entry_id: str, targets: Iterable[str]
    ) -> None:
        """Store the targets (notify service names)."""
        self._hass = hass
        self._entry_id = entry_id
        self._targets = tuple(targets)

    async def async_send(self, payload: dict[str, Any]) -> None:
        """Send one payload to every target.

        `action_data` gets the target added: iOS sends it back with a tapped
        button, which is how the history knows on which phone that was.
        """
        await asyncio.gather(
            *(
                self._async_send_one(index, target, _for_target(payload, target))
                for index, target in enumerate(self._targets, start=1)
            )
        )

    async def async_clear(self, tag: str) -> None:
        """Remove a notification from every target."""
        await self.async_send(clear_payload(tag))

    async def _async_send_one(
        self, index: int, target: str, payload: dict[str, Any]
    ) -> None:
        if not self._hass.services.has_service("notify", target):
            _LOGGER.warning(
                "Notify target %d of %d is not available (phone renamed or "
                "removed?); see Settings > Repairs",
                index,
                len(self._targets),
            )
            ir.async_create_issue(
                self._hass,
                DOMAIN,
                missing_target_issue_id(self._entry_id, target),
                is_fixable=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key="missing_target",
                translation_placeholders={"target": target_label(self._hass, target)},
            )
            return
        try:
            async with asyncio.timeout(NOTIFY_TIMEOUT):
                await self._hass.services.async_call(
                    "notify", target, payload, blocking=True
                )
        except Exception as err:
            _LOGGER.warning(
                "Sending to notify target %d of %d failed: %s",
                index,
                len(self._targets),
                type(err).__name__,
            )
            return
        ir.async_delete_issue(
            self._hass, DOMAIN, missing_target_issue_id(self._entry_id, target)
        )
