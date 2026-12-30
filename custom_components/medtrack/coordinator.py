"""The MedTrack manager: one per hub config entry, stored on entry.runtime_data.

It owns the dose schedule and state machine (spec §5), sending and clearing
notifications (§6), stock (§7), persistence and restart recovery (§10).

Timing uses a single wake-up timer set to the earliest moment any dose needs
attention; each wake-up processes every due dose and sets the timer again.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Collection
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, tzinfo
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import (
    CALLBACK_TYPE,
    Event,
    EventStateChangedData,
    HomeAssistant,
    callback,
)
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import (
    device_registry as dr,
    entity_registry as er,
    issue_registry as ir,
)
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.event import (
    async_track_point_in_utc_time,
    async_track_state_change_event,
    async_track_time_change,
)
from homeassistant.util import dt as dt_util, ulid as ulid_util

from .adherence import (
    AdherenceData,
    Outcome,
    Period,
    adherence,
    outcomes_from_history,
    period_bounds,
    split_dose_id,
    summary_text,
    totals,
)
from .const import (
    CORRECT_TAKEN_AFTER,
    CORRECT_TAKEN_BEFORE,
    CORRECTION_WINDOW,
    DEVICE_PAGE_PATH,
    DOMAIN,
    DOSE_RETENTION,
    EVENT_DOSE_PREFIX,
    EVENT_MOBILE_APP_ACTION,
    MAX_RECOVERY,
    PERSON_HOME,
    RATE_BUDGET_WARNING,
    SAVE_DELAY,
    SCHEDULE_HORIZON,
    STATUS_IDLE,
    STOCK_ENTITY_KEYS,
    SUBENTRY_MEDICATION,
    SUMMARY_GRACE,
    SUMMARY_WEEK_PARAM,
    TAKEN_STATES,
    UNDO_WINDOW,
    UNTIL_HOME,
    ActionVerb,
    CriticalMode,
    DoseState,
    Source,
)
from .models import Dose, HubSettings, Medication, display_precision
from .notifications import (
    Notifier,
    dose_tag,
    format_amount,
    format_quantity,
    low_stock_payload,
    low_stock_tag,
    missed_payload,
    missing_target_issue_id,
    parse_action,
    plural_unit,
    reminder_payload,
    summary_payload,
)
from .schedule import (
    daily_push_budget,
    doses_between,
    local_day_bounds,
    local_to_utc,
    subentry_id_from_dose_id,
    weekly_moments,
)
from .store import StoreData, create_store
from .targets import notify_target_labels

_LOGGER = logging.getLogger(__name__)

type MedTrackConfigEntry = ConfigEntry[MedTrackManager]


def _medication_config(entry: ConfigEntry) -> dict[str, tuple[str, dict[str, Any]]]:
    """(title, data) of every medication subentry, to detect changes."""
    return {
        sid: (subentry.title, dict(subentry.data))
        for sid, subentry in entry.subentries.items()
        if subentry.subentry_type == SUBENTRY_MEDICATION
    }


def signal_update(entry_id: str) -> str:
    """Dispatcher signal fired when any MedTrack state of this entry changes."""
    return f"{DOMAIN}_{entry_id}_update"


# The "Last action" sensor: what the Undo button would revert.
LAST_ACTION_NONE = "None"
LAST_ACTION_LABELS = {
    DoseState.TAKEN: "Taken",
    DoseState.TAKEN_LATE: "Taken late",
    DoseState.SKIPPED: "Skipped",
}

# Dose results undo_last can revert.
UNDOABLE_STATES = frozenset({*TAKEN_STATES, DoseState.SKIPPED})


def _local_iso(value: datetime | None) -> str | None:
    """ISO 8601 in Home Assistant's time zone, to the second."""
    if value is None:
        return None
    return dt_util.as_local(value).replace(microsecond=0).isoformat()


def _iso_to_local(value: str | None) -> str | None:
    """A stored UTC time as _local_iso."""
    return _local_iso(datetime.fromisoformat(value)) if value else None


def _round(value: float) -> float:
    """Avoid float noise in stock values (0.1 + 0.2 = 0.30000000000000004)."""
    return round(value, 6)


@dataclass(kw_only=True)
class StockState:
    """Persisted stock bookkeeping of one medication."""

    stock: float | None
    # The form value last applied, to detect edits made in the medication form.
    config_stock: float | None
    low_stock_alerted: bool = False
    # ID of the low-stock notification whose "Refilled" button has not been
    # used yet (a second tap, on another phone, is then ignored).
    low_stock_alert_id: str | None = None


class MedTrackManager:
    """Owns everything MedTrack does for one hub."""

    def __init__(self, hass: HomeAssistant, entry: MedTrackConfigEntry) -> None:
        """Initialise from the config entry and its medication subentries."""
        self.hass = hass
        self.entry = entry
        self.settings = HubSettings.from_options(entry.options)
        self.medications: dict[str, Medication] = {
            subentry_id: Medication.from_subentry(
                subentry_id, subentry.title, subentry.data
            )
            for subentry_id, subentry in entry.subentries.items()
            if subentry.subentry_type == SUBENTRY_MEDICATION
        }
        self.doses: dict[str, Dose] = {}
        self.stock_state: dict[str, StockState] = {}
        self.history: list[dict[str, Any]] = []
        # Medication names by subentry ID, kept after a medication is deleted
        # so its history still has a name.
        self._names: dict[str, str] = {}
        self._last_seen: datetime | None = None
        # When the weekly summary was last dealt with (None = it is off).
        self._last_summary: datetime | None = None
        self._store = create_store(hass, entry.entry_id)
        self._notifier = Notifier(hass, entry.entry_id, self.settings.notify_targets)
        self._lock = asyncio.Lock()
        self._unsub_timer: CALLBACK_TYPE | None = None
        self._unsub_person: CALLBACK_TYPE | None = None
        self._unsub_summary: CALLBACK_TYPE | None = None
        self._unsubs: list[Callable[[], None]] = []
        # Set on shutdown: nothing may run, send or save after that (an
        # unloaded copy must never keep a timer and overwrite newer data).
        self._stopped = False
        # Last applied configuration, to see what an update changed.
        self._title = entry.title
        self._options = dict(entry.options)
        self._subentry_config = _medication_config(entry)
        # Entity platforms register a callback that adds one medication's
        # entities; live entities register themselves per medication.
        self._entity_adders: list[Callable[[str], None]] = []
        self._entities: dict[str, set[Entity]] = {}
        # Value of each medication's "Refill amount" number entity (not
        # persisted; starts at, and is reset to, the default refill amount).
        self.refill_input: dict[str, float | None] = {
            sid: med.refill_amount for sid, med in self.medications.items()
        }

    @property
    def tz(self) -> tzinfo:
        """Home Assistant's configured time zone."""
        return dt_util.get_default_time_zone()

    # --- Lifecycle -----------------------------------------------------------------

    async def async_setup(self) -> None:
        """Load state, recover from downtime, build the schedule, start timers."""
        self._load(await self._store.async_load() or {})
        now = dt_util.utcnow()
        for sid in self.medications:
            self._apply_config_stock(sid, now)
        await self._async_drop_unscheduled_doses(now)
        self._recover(now)
        if not self._can_hold() or self._person_home():
            # Home already (or the feature was turned off): remind now.
            self._release_holds(now)
        self._extend_horizon(now)
        self._apply_retention(now)
        self._check_rate_budget()
        for med in self.medications.values():
            await self._async_check_low_stock(med)
        self._remember_names()
        await self._async_save()
        self._track_person()

        self._unsubs.append(
            self.hass.bus.async_listen(
                EVENT_MOBILE_APP_ACTION, self._handle_action_event
            )
        )
        self._unsubs.append(
            async_track_time_change(
                self.hass, self._async_midnight, hour=0, minute=0, second=0
            )
        )
        self._schedule_wakeup(now)
        self._schedule_summary(now)

    async def async_shutdown(self) -> None:
        """Stop timers and listeners and write the final state.

        A run that is still sending notifications finishes first (we wait for
        the lock); because `_stopped` is set, it cannot set a new timer.
        """
        self._stopped = True
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        self._untrack_person()
        self._cancel_summary()
        self._cancel_timer()
        async with self._lock:
            self._cancel_timer()
            await self._async_save()

    # --- Configuration changes (no reload) ------------------------------------------

    async def async_config_changed(self) -> None:
        """Apply changed hub settings or medications in place.

        Called by the entry's update listener instead of reloading, so saving
        a form does not make every entity unavailable. Only the entities of a
        medication whose unit, display precision or stock tracking changed are
        re-created.
        """
        entry = self.entry
        async with self._lock:
            if self._stopped:
                return
            now = dt_util.utcnow()
            if entry.title != self._title:
                self._title = entry.title
                self._rename_device(entry.entry_id, entry.title)
            if dict(entry.options) != self._options:
                summary = self._summary_settings()
                self._apply_options()
                if self._summary_settings() != summary:
                    self._last_summary = None  # start counting from now
                    self._schedule_summary(now)
                if not self._can_hold() or self._person_home():
                    self._release_holds(now)
            current = _medication_config(entry)
            previous = self._subentry_config
            removed = [sid for sid in previous if sid not in current]
            added = [sid for sid in current if sid not in previous]
            rebuild = [
                sid
                for sid in current
                if sid in previous
                and current[sid] != previous[sid]
                and await self._async_update_medication(sid, *current[sid], now)
            ]
            for sid in removed:
                await self._async_remove_medication(sid)
            for sid in added:
                self.medications[sid] = Medication.from_subentry(sid, *current[sid])
                self.refill_input[sid] = self.medications[sid].refill_amount
                self._apply_config_stock(sid, now)
            self._subentry_config = current
            self._remember_names()
            for med in self.medications.values():
                await self._async_check_low_stock(med)
            self._extend_horizon(now)
            self._check_rate_budget()
            await self._async_save()
            self._schedule_wakeup(now)

        for sid in (*removed, *rebuild):
            await self._async_remove_entities(sid)
        for sid in (*rebuild, *added):
            self.async_add_medication_entities(sid)
        self.async_notify_entities()

    def _apply_options(self) -> None:
        """Use new hub settings from now on (running doses keep their timers)."""
        old_targets = set(self.settings.notify_targets)
        self._options = dict(self.entry.options)
        self.settings = HubSettings.from_options(self.entry.options)
        self._notifier = Notifier(
            self.hass, self.entry.entry_id, self.settings.notify_targets
        )
        for target in old_targets - set(self.settings.notify_targets):
            ir.async_delete_issue(
                self.hass, DOMAIN, missing_target_issue_id(self.entry.entry_id, target)
            )
        self._track_person()

    # --- "Remind me at home" (issue #1) ----------------------------------------------

    def _person_state(self) -> str | None:
        """State of the hub's person, or None without one (or no entity)."""
        if self.settings.person is None:
            return None
        state = self.hass.states.get(self.settings.person)
        return None if state is None else state.state

    def _person_home(self) -> bool:
        return self._person_state() == PERSON_HOME

    def _person_away(self) -> bool:
        """Known to be away: not home, and not unknown or unavailable."""
        state = self._person_state()
        return state is not None and state not in (
            PERSON_HOME,
            STATE_UNKNOWN,
            STATE_UNAVAILABLE,
        )

    def _can_hold(self) -> bool:
        return self.settings.home_hold_enabled

    def _offer_home(self, dose: Dose) -> bool:
        """Whether a reminder sent now gets "Remind me at home"."""
        return self._can_hold() and not dose.home_hold_used and self._person_away()

    def _release_holds(self, now: datetime) -> bool:
        """Make every dose waiting for home due now (reminded on next run)."""
        released = False
        for dose in self.doses.values():
            if dose.is_held:
                dose.next_action_at = now
                released = True
        return released

    @callback
    def _track_person(self) -> None:
        """Follow the hub's person (only while the feature is on)."""
        self._untrack_person()
        if self._stopped or not self._can_hold():
            return
        self._unsub_person = async_track_state_change_event(
            self.hass, [self.settings.person], self._handle_person_change
        )

    @callback
    def _untrack_person(self) -> None:
        if self._unsub_person:
            self._unsub_person()
            self._unsub_person = None

    @callback
    def _handle_person_change(self, event: Event[EventStateChangedData]) -> None:
        """Arriving home re-sends the reminders of doses waiting for it."""
        new = event.data["new_state"]
        old = event.data["old_state"]
        if new is None or new.state != PERSON_HOME:
            return
        if old is not None and old.state == PERSON_HOME:
            return
        self.entry.async_create_task(
            self.hass, self._async_arrived_home(), "medtrack person arrived home"
        )

    async def _async_arrived_home(self) -> None:
        async with self._lock:
            if self._stopped:
                return
            now = dt_util.utcnow()
            if self._release_holds(now):
                self._schedule_wakeup(now)

    async def _async_update_medication(
        self, sid: str, title: str, data: dict[str, Any], now: datetime
    ) -> bool:
        """Apply an edited medication. Returns True if its entities must be
        re-created (unit, display precision or stock tracking changed)."""
        old = self.medications[sid]
        new = Medication.from_subentry(sid, title, data)
        self.medications[sid] = new
        self._apply_config_stock(sid, now)
        if new.refill_amount != old.refill_amount:
            self.refill_input[sid] = new.refill_amount
        if new.name != old.name:
            self._rename_device(sid, new.name)
        if old.active and not new.active:
            await self._async_end_doses_for_pause(new, now)
        if (new.times, new.days, new.active) != (old.times, old.days, old.active):
            # Rebuild the not-yet-started doses; running, taken, skipped and
            # missed doses stay as they are.
            for dose in list(self.doses.values()):
                if dose.subentry_id == sid and dose.state == DoseState.SCHEDULED:
                    del self.doses[dose.dose_id]
        return (
            new.unit != old.unit
            or new.tracks_stock != old.tracks_stock
            or display_precision(new.dose_amount) != display_precision(old.dose_amount)
        )

    async def _async_remove_medication(self, sid: str) -> None:
        """Forget a deleted medication: its doses, alerts and stock."""
        for dose in list(self.doses.values()):
            if dose.subentry_id != sid:
                continue
            if dose.is_active or dose.state == DoseState.MISSED:
                await self._notifier.async_clear(dose_tag(dose.dose_id))
            del self.doses[dose.dose_id]
        state = self.stock_state.pop(sid, None)
        if state is not None and state.low_stock_alerted:
            await self._notifier.async_clear(low_stock_tag(sid))
        self.medications.pop(sid, None)
        self.refill_input.pop(sid, None)

    @callback
    def _rename_device(self, identifier: str, name: str) -> None:
        dev_reg = dr.async_get(self.hass)
        if device := dev_reg.async_get_device_by_identifier(
            (DOMAIN, identifier), self.entry.entry_id
        ):
            dev_reg.async_update_device(device.id, name=name)

    # --- Entity bookkeeping ----------------------------------------------------------

    @callback
    def async_register_entity_adder(self, add: Callable[[str], None]) -> None:
        """A platform's callback that adds the entities of one medication."""
        self._entity_adders.append(add)

    @callback
    def async_add_medication_entities(self, sid: str) -> None:
        """Create the entities of one medication on every platform."""
        if sid not in self.medications:
            return
        self.async_remove_stock_entities(sid)
        for add in self._entity_adders:
            add(sid)

    @callback
    def async_register_entity(self, sid: str, entity: Entity) -> CALLBACK_TYPE:
        """Track a live medication entity; returns the unregister callback."""
        self._entities.setdefault(sid, set()).add(entity)
        return lambda: self._entities.get(sid, set()).discard(entity)

    async def _async_remove_entities(self, sid: str) -> None:
        """Remove the live entity objects of one medication (registry kept)."""
        for entity in list(self._entities.pop(sid, ())):
            await entity.async_remove(force_remove=True)

    @callback
    def async_remove_stock_entities(self, sid: str) -> None:
        """Delete stock entities from the registry when stock is not tracked."""
        med = self.medications.get(sid)
        if med is None or med.tracks_stock:
            return
        ent_reg = er.async_get(self.hass)
        for platform, key in STOCK_ENTITY_KEYS:
            if entity_id := ent_reg.async_get_entity_id(
                platform, DOMAIN, f"{sid}_{key}"
            ):
                ent_reg.async_remove(entity_id)

    # --- Persistence -----------------------------------------------------------------

    def _load(self, data: StoreData) -> None:
        self._last_seen = (
            datetime.fromisoformat(data["last_seen"]) if data.get("last_seen") else None
        )
        self.doses = {
            raw["dose_id"]: Dose.from_dict(raw) for raw in data.get("doses", [])
        }
        self.stock_state = {
            sid: StockState(**raw) for sid, raw in data.get("medications", {}).items()
        }
        self.history = list(data.get("history", []))
        self._names = dict(data.get("names", {}))
        self._last_summary = (
            datetime.fromisoformat(data["last_summary"])
            if data.get("last_summary")
            else None
        )

    @callback
    def _data(self) -> StoreData:
        """Snapshot for the Store; last_seen is the moment of writing."""
        return {
            "last_seen": dt_util.utcnow().isoformat(),
            "doses": [
                dose.as_dict()
                for dose in self.doses.values()
                if dose.state != DoseState.SCHEDULED
            ],
            "medications": {
                sid: asdict(state)
                for sid, state in self.stock_state.items()
                if sid in self.medications
            },
            "history": self.history,
            "names": self._names,
            "last_summary": self._last_summary.isoformat()
            if self._last_summary
            else None,
        }

    async def _async_save(self) -> None:
        """Write now (used after every state transition)."""
        await self._store.async_save(self._data())

    @callback
    def _schedule_save(self) -> None:
        """Write soon (routine changes)."""
        self._store.async_delay_save(self._data, SAVE_DELAY)

    # --- Setup helpers -----------------------------------------------------------------

    def _apply_config_stock(self, sid: str, now: datetime) -> None:
        """Create stock state, and apply a stock edit made in the medication form.

        An edited form value is a logged stock correction (like set_stock), not
        a reset; an empty value turns stock tracking off.
        """
        med = self.medications[sid]
        state = self.stock_state.get(sid)
        if state is None:
            self.stock_state[sid] = StockState(
                stock=med.initial_stock, config_stock=med.initial_stock
            )
            return
        if med.initial_stock == state.config_stock:
            return
        if med.initial_stock is not None and med.initial_stock != state.stock:
            self._add_history(
                "stock_set", sid, now, source=Source.CONFIG, amount=med.initial_stock
            )
            _LOGGER.info("Stock of %s corrected to %s", med.name, med.initial_stock)
        state.stock = med.initial_stock
        state.config_stock = med.initial_stock

    async def _async_drop_unscheduled_doses(self, now: datetime) -> None:
        """Forget doses of removed medications; end running doses of paused ones."""
        for med in self.medications.values():
            if not med.active:
                await self._async_end_doses_for_pause(med, now)
        for dose in list(self.doses.values()):
            if dose.subentry_id in self.medications:
                continue
            if dose.is_active or dose.state == DoseState.MISSED:
                await self._notifier.async_clear(dose_tag(dose.dose_id))
            del self.doses[dose.dose_id]

    async def _async_end_doses_for_pause(self, med: Medication, now: datetime) -> None:
        """Pausing: a running dose is recorded as skipped (source system), its
        notification cleared; doses not started yet are dropped. Missed doses
        keep their "Taken late" option."""
        for dose in list(self.doses.values()):
            if dose.subentry_id != med.subentry_id:
                continue
            if dose.is_active:
                self._transition(
                    med,
                    dose,
                    DoseState.SKIPPED,
                    now,
                    source=Source.SYSTEM,
                    reason="paused",
                )
                dose.next_action_at = dose.scheduled_at + DOSE_RETENTION
                await self._notifier.async_clear(dose_tag(dose.dose_id))
            elif dose.state == DoseState.SCHEDULED:
                del self.doses[dose.dose_id]

    def _recover(self, now: datetime) -> None:
        """Handle doses that came due while HA was not running (spec §10).

        Per medication, only the most recent dose still inside its reminder
        window is resumed (its next reminder goes out right away). Every older
        dose, and the newest one if its window has passed, is marked missed
        silently: no notifications, so a restart never causes a burst.
        """
        known_ids = {record.get("dose_id") for record in self.history}
        start = None
        if self._last_seen is not None:
            start = max(self._last_seen, now - MAX_RECOVERY)

        for sid, med in self.medications.items():
            if not med.active:
                continue
            candidates = [
                dose
                for dose in self.doses.values()
                if dose.subentry_id == sid and dose.is_active
            ]
            if start is not None and start < now:
                for scheduled in doses_between(med, start, now, self.tz):
                    if (
                        scheduled.dose_id in self.doses
                        or scheduled.dose_id in known_ids
                    ):
                        continue
                    dose = Dose(
                        dose_id=scheduled.dose_id,
                        subentry_id=sid,
                        local_time=scheduled.local_time,
                        scheduled_at=scheduled.scheduled_at,
                        next_action_at=scheduled.scheduled_at,
                    )
                    self.doses[dose.dose_id] = dose
                    candidates.append(dose)
            if not candidates:
                continue
            candidates.sort(key=lambda dose: dose.scheduled_at)
            newest = candidates.pop()
            if not self._in_window(med, newest, now):
                candidates.append(newest)
            for dose in candidates:
                self._mark_missed_silently(med, dose, now, reason="downtime")

    def _in_window(self, med: Medication, dose: Dose, now: datetime) -> bool:
        """Whether a dose would not yet have become missed by `now`."""
        if dose.next_action_at is None:
            return False
        interval = self._interval(med)
        remaining = self._max_reminders(med) - dose.reminders_sent
        if dose.state == DoseState.SNOOZED:
            remaining += 1  # the re-send after a snooze does not count
        return now < dose.next_action_at + interval * remaining

    def _mark_missed_silently(
        self, med: Medication, dose: Dose, now: datetime, reason: str | None = None
    ) -> None:
        self._transition(
            med, dose, DoseState.MISSED, now, source=Source.SYSTEM, reason=reason
        )
        expires = dose.scheduled_at + DOSE_RETENTION
        if expires <= now:
            del self.doses[dose.dose_id]
        else:
            dose.next_action_at = expires

    def _extend_horizon(self, now: datetime) -> None:
        """Create timers for every dose in the next 48 hours."""
        for med in self.medications.values():
            for scheduled in doses_between(med, now, now + SCHEDULE_HORIZON, self.tz):
                if scheduled.dose_id in self.doses:
                    continue
                self.doses[scheduled.dose_id] = Dose(
                    dose_id=scheduled.dose_id,
                    subentry_id=med.subentry_id,
                    local_time=scheduled.local_time,
                    scheduled_at=scheduled.scheduled_at,
                    next_action_at=scheduled.scheduled_at,
                )

    def _check_rate_budget(self) -> None:
        """Warn (log + Repairs) if the worst case could hit Apple's push limit."""
        budget = daily_push_budget(
            list(self.medications.values()),
            self.settings.max_reminders,
            self.settings.max_snoozes,
            home_hold=self._can_hold(),
        )
        issue_id = f"rate_budget_{self.entry.entry_id}"
        if budget <= RATE_BUDGET_WARNING:
            ir.async_delete_issue(self.hass, DOMAIN, issue_id)
            return
        _LOGGER.warning(
            "Worst case %d notifications per phone per day exceeds %d "
            "(the limit is 500); reduce reminders or snoozes",
            budget,
            RATE_BUDGET_WARNING,
        )
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            issue_id,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key="rate_budget",
            translation_placeholders={"budget": str(budget)},
        )

    # --- Timer ----------------------------------------------------------------

    @callback
    def _schedule_wakeup(self, now: datetime) -> None:
        """Set the single timer to the earliest pending action."""
        self._cancel_timer()
        if self._stopped:
            return
        times = [d.next_action_at for d in self.doses.values() if d.next_action_at]
        if not times:
            return
        earliest = min(times)
        if earliest <= now:
            self.entry.async_create_task(
                self.hass, self._async_process(), "medtrack process due doses"
            )
        else:
            self._unsub_timer = async_track_point_in_utc_time(
                self.hass, self._async_on_timer, earliest
            )

    @callback
    def _cancel_timer(self) -> None:
        if self._unsub_timer:
            self._unsub_timer()
            self._unsub_timer = None

    async def _async_on_timer(self, _now: datetime) -> None:
        self._unsub_timer = None
        await self._async_process()

    async def _async_process(self) -> None:
        """Advance every dose whose next action is due."""
        async with self._lock:
            if self._stopped:
                return
            now = dt_util.utcnow()
            due = sorted(
                (
                    dose
                    for dose in self.doses.values()
                    if dose.next_action_at is not None and dose.next_action_at <= now
                ),
                key=lambda dose: dose.scheduled_at,
            )
            for dose in due:
                if dose.dose_id in self.doses:  # may be gone (superseded)
                    await self._async_advance(dose, now)
            if due:
                await self._async_save()
            self._schedule_wakeup(now)
        self.async_notify_entities()

    async def _async_midnight(self, _now: datetime) -> None:
        """Roll the schedule forward and reset daily counters."""
        async with self._lock:
            if self._stopped:
                return
            now = dt_util.utcnow()
            self._extend_horizon(now)
            self._apply_retention(now)
            self._remember_names()
            self._schedule_save()
            self._schedule_wakeup(now)
        self.async_notify_entities()

    # --- State machine -------------------------------------------------------------

    def _interval(self, med: Medication) -> timedelta:
        return timedelta(
            minutes=med.reremind_interval or self.settings.reremind_interval
        )

    def _max_reminders(self, med: Medication) -> int:
        return med.max_reminders or self.settings.max_reminders

    async def _async_advance(self, dose: Dose, now: datetime) -> None:
        """Do whatever is due for one dose."""
        med = self.medications.get(dose.subentry_id)
        if med is None:
            del self.doses[dose.dose_id]
            return
        max_reminders = self._max_reminders(med)

        if dose.state == DoseState.SCHEDULED:
            await self._async_supersede(med, dose, now)
            self._transition(med, dose, DoseState.PENDING, now, source=Source.SYSTEM)
            dose.reminders_sent = 1
            dose.next_action_at = now + self._interval(med)
            await self._async_send_reminder(med, dose)
        elif dose.state == DoseState.PENDING:
            if dose.reminders_sent < max_reminders:
                dose.reminders_sent += 1
                dose.next_action_at = now + self._interval(med)
                await self._async_send_reminder(med, dose)
            else:
                await self._async_mark_missed(med, dose, now)
        elif dose.state == DoseState.SNOOZED:
            # The reminder after a snooze repeats the current number. This is
            # also where a dose waiting for home comes back: on arrival, or
            # when "Remind anyway after" has passed.
            self._transition(med, dose, DoseState.PENDING, now, source=Source.SYSTEM)
            dose.next_action_at = now + self._interval(med)
            await self._async_send_reminder(med, dose)
        else:
            # Resolved or missed and past the 24 h window: forget it.
            del self.doses[dose.dose_id]
            if dose.state == DoseState.MISSED:
                await self._notifier.async_clear(dose_tag(dose.dose_id))

    async def _async_send_reminder(self, med: Medication, dose: Dose) -> None:
        await self._notifier.async_send(
            reminder_payload(
                med,
                dose,
                self.settings,
                number=max(dose.reminders_sent, 1),
                max_reminders=self._max_reminders(med),
                url=self.tap_url(med.subentry_id),
                offer_home=self._offer_home(dose),
            )
        )

    def tap_url(self, sid: str) -> str | None:
        """Page opened by tapping a notification: the hub option, else the
        medication's device page (where its buttons are)."""
        if self.settings.tap_path:
            return self.settings.tap_path
        device = dr.async_get(self.hass).async_get_device_by_identifier(
            (DOMAIN, sid), self.entry.entry_id
        )
        return None if device is None else DEVICE_PAGE_PATH.format(device_id=device.id)

    async def _async_supersede(self, med: Medication, new: Dose, now: datetime) -> None:
        """An older dose still running when the next one starts becomes missed."""
        for dose in list(self.doses.values()):
            if (
                dose.subentry_id == med.subentry_id
                and dose.is_active
                and dose.scheduled_at < new.scheduled_at
            ):
                await self._async_mark_missed(med, dose, now)

    async def _async_mark_missed(
        self, med: Medication, dose: Dose, now: datetime
    ) -> None:
        """Mark missed and send the 'Missed' notification with 'Taken late'."""
        self._mark_missed_silently(med, dose, now)
        await self._notifier.async_send(
            missed_payload(med, dose, self.settings, url=self.tap_url(med.subentry_id))
        )

    def _transition(
        self,
        med: Medication,
        dose: Dose,
        state: DoseState,
        at: datetime,
        *,
        source: Source,
        user_id: str | None = None,
        reason: str | None = None,
        amount: float | None = None,
        until: str | None = None,
        device: str | None = None,
    ) -> None:
        """Change state, fire medtrack_dose_<state> and append a history record.

        `amount` is the stock actually used by a taken dose (undo adds it back).
        `until` (snoozed only) is when the reminder comes back: an ISO time,
        or "home" for "Remind me at home"; it is in the event and the record.
        `device` is the notify target of the phone the button was tapped on.
        """
        extra: dict[str, Any] = {}
        if reason is not None:
            extra["reason"] = reason
        if amount is not None:
            extra["amount"] = amount
        event_extra: dict[str, Any] = {}
        if until is not None:
            extra["until"] = event_extra["until"] = until
        dose.state = state
        dose.until_home = state == DoseState.SNOOZED and until == UNTIL_HOME
        if state not in (DoseState.PENDING, DoseState.SNOOZED, DoseState.SCHEDULED):
            dose.resolved_at = at
            extra["reminders"] = dose.reminders_sent
        if device is not None:
            extra["device"] = device
        self.hass.bus.async_fire(
            f"{EVENT_DOSE_PREFIX}{state}",
            {
                "medication": med.name,
                "dose_id": dose.dose_id,
                "scheduled_at": dose.scheduled_at.isoformat(),
                "at": at.isoformat(),
                "user_id": user_id,
                **event_extra,
            },
        )
        self._add_history(
            "dose",
            med.subentry_id,
            at,
            source=source,
            user_id=user_id,
            dose_id=dose.dose_id,
            scheduled_at=dose.scheduled_at.isoformat(),
            state=state.value,
            **extra,
        )

    def _add_history(
        self,
        record_type: str,
        subentry_id: str,
        at: datetime,
        *,
        source: Source,
        user_id: str | None = None,
        **fields: Any,
    ) -> None:
        """Append a history record (spec §10)."""
        record: dict[str, Any] = {
            "id": ulid_util.ulid_now(),
            "type": record_type,
            "medication_id": subentry_id,
            "at": at.isoformat(),
            "user_id": user_id,
            "source": source.value,
        }
        record.update(fields)
        self.history.append(record)

    # --- Actions -------------------------------------------------------------------

    @callback
    def _handle_action_event(self, event: Event) -> None:
        """React to a tapped MedTrack notification button."""
        parsed = parse_action(str(event.data.get("action", "")))
        if parsed is None or self._stopped:
            return
        verb, ident = parsed
        action_data = event.data.get("action_data")
        if verb == ActionVerb.REFILL:
            self._handle_refill_event(event, ident, action_data)
            return
        dose_id = (
            action_data.get("dose_id") if isinstance(action_data, dict) else None
        ) or ident
        if subentry_id_from_dose_id(dose_id) not in self.medications:
            return  # another hub's dose, or a removed medication
        target = action_data.get("target") if isinstance(action_data, dict) else None
        self.entry.async_create_task(
            self.hass,
            self.async_handle_action(
                verb,
                dose_id,
                user_id=event.context.user_id,
                source=Source.NOTIFICATION,
                device=target if target in self.settings.notify_targets else None,
            ),
            "medtrack notification action",
        )

    @callback
    def _handle_refill_event(self, event: Event, ident: str, action_data: Any) -> None:
        """The "Refilled" button of a low-stock notification."""
        data = action_data if isinstance(action_data, dict) else {}
        sid = data.get("medication_id") or ident
        if sid not in self.medications:
            return  # another hub's medication, or a removed one
        self.entry.async_create_task(
            self.hass,
            self.async_refill_from_alert(
                sid, data.get("alert_id"), user_id=event.context.user_id
            ),
            "medtrack refill action",
        )

    async def async_handle_action(
        self,
        verb: ActionVerb,
        dose_id: str,
        *,
        user_id: str | None,
        source: Source,
        snooze_minutes: int | None = None,
        device: str | None = None,
    ) -> bool:
        """Apply Taken / Snooze / Skip to a specific dose.

        Returns True if the dose changed. An action for a dose that is already
        resolved (for example tapped on a second phone) only clears the
        notification on all phones.
        """
        async with self._lock:
            if self._stopped:
                return False
            now = dt_util.utcnow()
            changed = await self._async_apply(
                verb,
                dose_id,
                now,
                user_id=user_id,
                source=source,
                snooze_minutes=snooze_minutes,
                device=device,
            )
            if changed:
                await self._async_save()
                self._schedule_wakeup(now)
            elif self._is_finished(dose_id):
                # Duplicate or stale tap: just make sure every phone is clean.
                await self._notifier.async_clear(dose_tag(dose_id))
        if changed:
            self.async_notify_entities()
        return changed

    async def _async_apply(
        self,
        verb: ActionVerb,
        dose_id: str,
        now: datetime,
        *,
        user_id: str | None,
        source: Source,
        snooze_minutes: int | None,
        device: str | None,
    ) -> bool:
        dose = self.doses.get(dose_id)
        med = self.medications.get(subentry_id_from_dose_id(dose_id))
        if dose is None or med is None:
            return False

        if verb == ActionVerb.TAKEN:
            if not self._can_take(dose, now):
                return False
            new_state = (
                DoseState.TAKEN_LATE
                if dose.state == DoseState.MISSED
                else DoseState.TAKEN
            )
            used = self._decrement_stock(med)
            self._transition(
                med,
                dose,
                new_state,
                now,
                source=source,
                user_id=user_id,
                amount=used,
                device=device,
            )
            dose.next_action_at = dose.scheduled_at + DOSE_RETENTION
            await self._notifier.async_clear(dose_tag(dose.dose_id))
            await self._async_check_low_stock(med)
            return True

        if verb == ActionVerb.SKIP and self._can_skip(dose, now):
            self._transition(
                med,
                dose,
                DoseState.SKIPPED,
                now,
                source=source,
                user_id=user_id,
                device=device,
            )
            dose.next_action_at = dose.scheduled_at + DOSE_RETENTION
            await self._notifier.async_clear(dose_tag(dose.dose_id))
            return True

        if verb == ActionVerb.HOME:
            return await self._async_hold_until_home(
                med, dose, now, source=source, user_id=user_id
            )

        # A dose waiting until the person is home is not snoozed (a stale
        # Snooze on another phone or a watch must not cut the wait short).
        if verb != ActionVerb.SNOOZE or not dose.is_active or dose.is_held:
            return False
        if dose.snoozes_used >= self.settings.max_snoozes:
            _LOGGER.info("No snoozes left for dose %s", dose.dose_id)
            return False
        dose.snoozes_used += 1
        until = now + timedelta(minutes=snooze_minutes or self.settings.snooze_length)
        self._transition(
            med,
            dose,
            DoseState.SNOOZED,
            now,
            source=source,
            user_id=user_id,
            until=until.isoformat(),
        )
        dose.next_action_at = until
        return True

    async def _async_hold_until_home(
        self,
        med: Medication,
        dose: Dose,
        now: datetime,
        *,
        source: Source,
        user_id: str | None,
    ) -> bool:
        """ "Remind me at home": hold the dose until the person is home.

        Clears the reminder everywhere; no re-reminders and no "missed" until
        the person arrives home or "Remind anyway after" has passed. Tapped
        while already home (or the feature is off by now): remind right away.
        """
        if not dose.is_active or dose.is_held:
            return False  # resolved, or a second tap of the same hold
        if not self._can_hold() or dose.home_hold_used or not self._person_away():
            await self._async_send_reminder(med, dose)
            return False
        dose.home_hold_used = True
        self._transition(
            med,
            dose,
            DoseState.SNOOZED,
            now,
            source=source,
            user_id=user_id,
            until=UNTIL_HOME,
        )
        dose.next_action_at = now + timedelta(hours=self.settings.home_fallback)
        await self._notifier.async_clear(dose_tag(dose.dose_id))
        return True

    def _is_finished(self, dose_id: str) -> bool:
        """Dose already taken/skipped, or no longer known at all."""
        dose = self.doses.get(dose_id)
        return dose is None or dose.state in (*TAKEN_STATES, DoseState.SKIPPED)

    def _in_early_window(self, dose: Dose, now: datetime) -> bool:
        window = timedelta(minutes=self.settings.early_take_window)
        return now < dose.scheduled_at <= now + window

    def _can_take(self, dose: Dose, now: datetime) -> bool:
        """Taken is accepted: running, missed (taken late, within 24 h), or
        upcoming inside the early-take window."""
        if dose.is_active:
            return True
        if dose.state == DoseState.MISSED:
            return now < dose.scheduled_at + DOSE_RETENTION
        return dose.state == DoseState.SCHEDULED and self._in_early_window(dose, now)

    def _can_skip(self, dose: Dose, now: datetime) -> bool:
        """Skip is accepted: running, or upcoming inside the early-take window."""
        return dose.is_active or (
            dose.state == DoseState.SCHEDULED and self._in_early_window(dose, now)
        )

    def _snoozes_left(self, dose: Dose) -> int:
        return max(self.settings.max_snoozes - dose.snoozes_used, 0)

    def find_dose(self, subentry_id: str, *, early: bool) -> Dose | None:
        """The dose a button acts on: the running one, else (if `early`) the
        next one inside the early-take window."""
        now = dt_util.utcnow()
        doses = sorted(
            (d for d in self.doses.values() if d.subentry_id == subentry_id),
            key=lambda dose: dose.scheduled_at,
        )
        for dose in doses:
            if dose.is_active:
                return dose
        if early:
            for dose in doses:
                if dose.state == DoseState.SCHEDULED and self._in_early_window(
                    dose, now
                ):
                    return dose
        return None

    async def async_take(
        self, subentry_id: str, *, user_id: str | None, source: Source = Source.BUTTON
    ) -> bool:
        """Take button: the running dose, or an upcoming one in the early window."""
        dose = self.find_dose(subentry_id, early=True)
        if dose is None:
            raise self._nothing_to_do("nothing_to_take", subentry_id)
        return await self.async_handle_action(
            ActionVerb.TAKEN, dose.dose_id, user_id=user_id, source=source
        )

    async def async_skip(
        self, subentry_id: str, *, user_id: str | None, source: Source = Source.BUTTON
    ) -> bool:
        """Skip button: the running dose, or an upcoming one in the early window."""
        dose = self.find_dose(subentry_id, early=True)
        if dose is None:
            raise self._nothing_to_do("nothing_to_skip", subentry_id)
        return await self.async_handle_action(
            ActionVerb.SKIP, dose.dose_id, user_id=user_id, source=source
        )

    async def async_snooze(
        self,
        subentry_id: str,
        *,
        user_id: str | None,
        source: Source = Source.BUTTON,
        minutes: int | None = None,
    ) -> bool:
        """Snooze button / snooze_dose: the running dose (`minutes` overrides
        the hub's snooze length)."""
        dose = self.find_dose(subentry_id, early=False)
        if dose is None:
            raise self._nothing_to_do("nothing_to_snooze", subentry_id)
        if dose.is_held:
            raise self._nothing_to_do("already_waiting_for_home", subentry_id)
        if dose.snoozes_used >= self.settings.max_snoozes:
            raise self._nothing_to_do("no_snoozes_left", subentry_id)
        return await self.async_handle_action(
            ActionVerb.SNOOZE,
            dose.dose_id,
            user_id=user_id,
            source=source,
            snooze_minutes=minutes,
        )

    async def async_remind_at_home(
        self,
        subentry_id: str,
        *,
        dose_id: str | None = None,
        user_id: str | None,
        source: Source = Source.SERVICE,
    ) -> bool:
        """remind_at_home action (and the card's button): like the
        notification's "Remind me at home", for the running dose or `dose_id`.

        Explains why when it cannot be done; when the person is already home
        the reminder is sent again right away (same as the notification).
        """
        dose = self.doses.get(dose_id) if dose_id else None
        if dose_id is None:
            dose = self.find_dose(subentry_id, early=False)
        if dose is None or not dose.is_active:
            raise self._nothing_to_do("nothing_to_hold", subentry_id)
        if not self._can_hold():
            raise self._nothing_to_do("home_hold_off", subentry_id)
        if dose.is_held:
            raise self._nothing_to_do("already_waiting_for_home", subentry_id)
        if dose.home_hold_used:
            raise self._nothing_to_do("home_hold_used", subentry_id)
        return await self.async_handle_action(
            ActionVerb.HOME, dose.dose_id, user_id=user_id, source=source
        )

    def _nothing_to_do(
        self, key: str, subentry_id: str, **placeholders: str
    ) -> ServiceValidationError:
        """User-visible error for a press or action that cannot do anything."""
        return ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key=key,
            translation_placeholders={
                "medication": self.medications[subentry_id].name,
                **placeholders,
            },
        )

    # --- Stock --------------------------------------------------------------------

    def _decrement_stock(self, med: Medication) -> float | None:
        """Subtract one dose. Returns the stock actually used (None when stock
        is not tracked); stock never goes below 0."""
        state = self.stock_state.get(med.subentry_id)
        if state is None or state.stock is None:
            return None
        used = med.dose_amount
        if used > state.stock:
            _LOGGER.warning(
                "Stock of %s would go below 0; set to 0. Check the stock value",
                med.name,
            )
            used = state.stock
        state.stock = _round(state.stock - used)
        return used

    def _tracked_stock(self, sid: str) -> StockState:
        """Stock state of a medication that tracks stock, else a visible error."""
        state = self.stock_state.get(sid)
        if state is None or state.stock is None:
            raise self._nothing_to_do("stock_not_tracked", sid)
        return state

    async def _async_check_low_stock(self, med: Medication) -> None:
        """Send the low-stock alert once per threshold crossing (spec §6).

        It re-arms (and the alert is cleared from the phones) once stock is
        above the threshold again, or when there is no threshold any more.
        """
        sid = med.subentry_id
        state = self.stock_state.get(sid)
        if state is None:
            return
        low = self.low_stock(sid)
        if low and not state.low_stock_alerted and state.stock is not None:
            state.low_stock_alerted = True
            state.low_stock_alert_id = ulid_util.ulid_now()
            _LOGGER.info("Stock of %s is low", med.name)
            await self._notifier.async_send(
                low_stock_payload(
                    med,
                    state.stock,
                    self.days_remaining(sid),
                    self.settings,
                    alert_id=state.low_stock_alert_id,
                    url=self.tap_url(sid),
                )
            )
        elif not low and state.low_stock_alerted:
            state.low_stock_alerted = False
            state.low_stock_alert_id = None
            await self._notifier.async_clear(low_stock_tag(sid))

    def _add_stock(
        self,
        med: Medication,
        state: StockState,
        amount: float,
        now: datetime,
        *,
        user_id: str | None,
        source: Source,
    ) -> None:
        assert state.stock is not None
        state.stock = _round(state.stock + amount)
        self._add_history(
            "refill",
            med.subentry_id,
            now,
            source=source,
            user_id=user_id,
            amount=amount,
        )
        _LOGGER.info("Refilled %s", med.name)

    async def async_refill(
        self,
        sid: str,
        amount: float | None = None,
        *,
        user_id: str | None,
        source: Source,
        reset_input: bool = False,
    ) -> None:
        """Add stock and log a refill record.

        An empty or 0 amount means the default refill amount; without one
        that is a user-visible error. `reset_input` puts the "Refill amount"
        entity back to the default afterwards (the Refill button).
        """
        async with self._lock:
            if self._stopped:
                return
            med = self.medications[sid]
            state = self._tracked_stock(sid)
            amount = amount or med.refill_amount
            if not amount or amount <= 0:
                raise self._nothing_to_do("no_refill_amount", sid)
            self._add_stock(
                med, state, amount, dt_util.utcnow(), user_id=user_id, source=source
            )
            if reset_input:
                self.refill_input[sid] = med.refill_amount
            await self._async_check_low_stock(med)
            await self._async_save()
        self.async_notify_entities()

    async def async_refill_from_alert(
        self, sid: str, alert_id: str | None, *, user_id: str | None
    ) -> None:
        """ "Refilled" on the low-stock notification: add the default amount once.

        A second tap (on another phone, or an old notification) does nothing
        except removing the alert from every phone.
        """
        async with self._lock:
            if self._stopped:
                return
            med = self.medications.get(sid)
            state = self.stock_state.get(sid)
            if med is None or state is None or state.stock is None:
                return
            current = state.low_stock_alert_id
            if alert_id is not None and current is not None and alert_id != current:
                return  # an outdated alert; the current one stays on the phones
            if current is None or not med.refill_amount:
                await self._notifier.async_clear(low_stock_tag(sid))
                return
            state.low_stock_alert_id = None
            self._add_stock(
                med,
                state,
                med.refill_amount,
                dt_util.utcnow(),
                user_id=user_id,
                source=Source.NOTIFICATION,
            )
            await self._notifier.async_clear(low_stock_tag(sid))
            await self._async_check_low_stock(med)
            await self._async_save()
        self.async_notify_entities()

    async def async_set_stock(
        self, sid: str, amount: float, *, user_id: str | None, source: Source
    ) -> None:
        """Stock correction, logged as a stock_set record."""
        async with self._lock:
            if self._stopped:
                return
            med = self.medications[sid]
            state = self._tracked_stock(sid)
            state.stock = _round(amount)
            self._add_history(
                "stock_set",
                sid,
                dt_util.utcnow(),
                source=source,
                user_id=user_id,
                amount=state.stock,
            )
            _LOGGER.info("Stock of %s set to %s", med.name, state.stock)
            await self._async_check_low_stock(med)
            await self._async_save()
        self.async_notify_entities()

    @callback
    def async_set_refill_input(self, sid: str, value: float) -> None:
        """New value typed into the "Refill amount" entity."""
        self.refill_input[sid] = value
        self.async_notify_entities()

    # --- Undo ---------------------------------------------------------------------

    def _undo_candidate(self, sid: str, now: datetime) -> int | None:
        """Index of the newest record undo_last may revert: a taken, taken late
        or skipped dose (not by the system), a refill or a manual correction,
        at most 24 h old and not undone yet."""
        undone = {r.get("undone_id") for r in self.history if r["type"] == "undo"}
        cutoff = now - UNDO_WINDOW
        for index in range(len(self.history) - 1, -1, -1):
            record = self.history[index]
            if datetime.fromisoformat(record["at"]) < cutoff:
                break  # records are in time order
            if record["medication_id"] != sid or record["id"] in undone:
                continue
            if record["type"] in ("refill", "correction") or (
                record["type"] == "dose"
                and record.get("state") in UNDOABLE_STATES
                and record["source"] != Source.SYSTEM
            ):
                return index
        return None

    def _undo_stock_change(self, sid: str, index: int) -> float | None:
        """How much undoing history record `index` changes the stock: + for a
        dose, - for a refill, the opposite of a correction (never below 0). None when stock is untouched:
        not tracked, nothing used, or corrected (set_stock) after it."""
        record = self.history[index]
        state = self.stock_state.get(sid)
        delta = record.get("amount") or 0.0
        if not delta or state is None or state.stock is None:
            return None
        if any(
            later["medication_id"] == sid and later["type"] == "stock_set"
            for later in self.history[index + 1 :]
        ):
            return None
        if record["type"] in ("refill", "correction"):
            delta = -delta
        return _round(max(state.stock + delta, 0.0) - state.stock) or None

    async def async_undo_last(
        self, sid: str, *, user_id: str | None, source: Source
    ) -> None:
        """Revert the medication's last taken / skipped dose or refill.

        Stock is restored, unless a stock correction was made after it (the
        corrected value is then kept). A reverted dose runs again: before its
        time it waits as scheduled; inside its reminder window reminders
        resume; otherwise (or if it was taken late) it is missed again with
        its "Taken late" notification. Undoing a correction brings back what
        was recorded before it.
        """
        async with self._lock:
            if self._stopped:
                return
            med = self.medications[sid]
            now = dt_util.utcnow()
            index = self._undo_candidate(sid, now)
            if index is None:
                raise self._nothing_to_do("nothing_to_undo", sid)
            record = self.history[index]
            fields: dict[str, Any] = {"undone_id": record["id"]}

            change = self._undo_stock_change(sid, index)
            state = self.stock_state.get(sid)
            if change and state and state.stock is not None:
                fields["amount"] = change
                state.stock = _round(state.stock + change)

            if record["type"] == "dose":
                fields["dose_id"] = record["dose_id"]
                dose = self.doses.get(record["dose_id"])
                if dose is not None and dose.state == record["state"]:
                    state_after = await self._async_reopen(
                        med, dose, DoseState(record["state"]), now
                    )
                    fields["state"] = state_after.value

            if record["type"] == "correction":
                fields["dose_id"] = record["dose_id"]
                fields["state"] = record["old_state"]
                before = outcomes_from_history(self.history[:index]).get(
                    record["dose_id"]
                )
                self._set_outcome(
                    record["dose_id"],
                    DoseState(record["old_state"]),
                    before.at if before else None,
                )

            self._add_history(
                "undo", sid, now, source=source, user_id=user_id, **fields
            )
            _LOGGER.info("Undid the last %s of %s", record["type"], med.name)
            await self._async_check_low_stock(med)
            await self._async_save()
            self._schedule_wakeup(now)
        self.async_notify_entities()

    async def _async_reopen(
        self, med: Medication, dose: Dose, undone: DoseState, now: datetime
    ) -> DoseState:
        """Put a reverted dose back on its timeline; returns its new state."""
        dose.resolved_at = None
        if now < dose.scheduled_at:
            dose.state = DoseState.SCHEDULED
            dose.reminders_sent = 0
            dose.next_action_at = dose.scheduled_at
            return dose.state
        deadline = (
            dose.scheduled_at
            + self._interval(med) * self._max_reminders(med)
            + timedelta(minutes=self.settings.snooze_length) * dose.snoozes_used
        )
        newer_started = any(
            other.subentry_id == med.subentry_id
            and other.scheduled_at > dose.scheduled_at
            and other.state != DoseState.SCHEDULED
            for other in self.doses.values()
        )
        if undone != DoseState.TAKEN_LATE and now < deadline and not newer_started:
            dose.state = DoseState.PENDING
            dose.reminders_sent = max(dose.reminders_sent, 1)
            dose.next_action_at = now + self._interval(med)
            await self._async_send_reminder(med, dose)
        else:
            dose.state = DoseState.MISSED
            dose.resolved_at = now
            dose.next_action_at = dose.scheduled_at + DOSE_RETENTION
            await self._notifier.async_send(
                missed_payload(
                    med, dose, self.settings, url=self.tap_url(med.subentry_id)
                )
            )
        return dose.state

    # --- Manual corrections (spec §16) ------------------------------------------------

    def knows_dose(self, dose_id: str) -> bool:
        """Whether the history has records of this dose."""
        return any(record.get("dose_id") == dose_id for record in self.history)

    def _set_outcome(self, dose_id: str, state: DoseState, at: str | None) -> None:
        """Bring a dose that is still in memory (24 h) in line with its
        corrected outcome, for the Today card and the entities."""
        if (dose := self.doses.get(dose_id)) is None:
            return
        dose.state = state
        dose.next_action_at = dose.scheduled_at + DOSE_RETENTION
        if at is not None:
            dose.resolved_at = datetime.fromisoformat(at)

    def _can_correct(self, outcome: Outcome, now: datetime) -> bool:
        """Finished, its time has passed, and at most 30 days ago."""
        scheduled = datetime.fromisoformat(outcome.scheduled_at)
        return outcome.is_final and scheduled <= now <= scheduled + CORRECTION_WINDOW

    def _on_time_until(self, outcome: Outcome) -> datetime:
        """The moment a dose was (or would have been) marked missed: taken up
        to then is on time. Without a recorded moment (never missed, or Home
        Assistant was off) it follows from the reminder settings."""
        if outcome.missed_at is not None:
            return datetime.fromisoformat(outcome.missed_at)
        med = self.medications.get(outcome.medication_id)
        interval = (med and med.reremind_interval) or self.settings.reremind_interval
        number = (med and med.max_reminders) or self.settings.max_reminders
        until = datetime.fromisoformat(outcome.scheduled_at) + timedelta(
            minutes=interval * number
        )
        if (
            outcome.state == DoseState.TAKEN
            and outcome.at is not None
            and outcome.corrected_at is None
        ):  # snoozed or held until home: it was still running then
            until = max(until, datetime.fromisoformat(outcome.at))
        return until

    def _correction_stock_change(self, outcome: Outcome, *, taken: bool) -> float:
        """What a correction does to the stock: minus one dose when it becomes
        taken, plus what the dose used when it no longer is. 0 = nothing."""
        sid = outcome.medication_id
        state = self.stock_state.get(sid)
        if sid not in self.medications or state is None or state.stock is None:
            return 0.0
        if taken == (outcome.state in TAKEN_STATES):
            return 0.0
        used = 0.0  # what this dose has taken off the stock so far
        before: dict[str, float] = {}
        for record in self.history:
            if record.get("dose_id") != outcome.dose_id:
                continue
            if record["type"] == "undo":
                used = before.get(record.get("undone_id", ""), 0.0)
                continue
            before[record["id"]] = used
            amount = record.get("amount") or 0.0
            used += -amount if record["type"] == "correction" else amount
        used = max(_round(used), 0.0)
        if not taken:
            return used
        if used:
            return 0.0  # its stock is already off
        return -min(self.medications[sid].dose_amount, state.stock)

    async def async_correct_dose(
        self,
        dose_id: str,
        state: DoseState,
        *,
        taken_at: datetime | None,
        adjust_stock: bool,
        user_id: str | None,
    ) -> None:
        """Change the outcome of a finished dose of the last 30 days.

        The original record stays; a correction record is added to it. `state`
        is taken, skipped or missed; whether taken is on time or late follows
        from `taken_at` (default: the scheduled time).
        """
        async with self._lock:
            if self._stopped:
                return
            now = dt_util.utcnow()
            outcome = outcomes_from_history(self.history).get(dose_id)
            if outcome is None:
                raise ServiceValidationError(
                    translation_domain=DOMAIN,
                    translation_key="dose_not_in_history",
                    translation_placeholders={"dose_id": dose_id},
                )
            sid = outcome.medication_id
            scheduled = datetime.fromisoformat(outcome.scheduled_at)
            if not self._can_correct(outcome, now):
                raise self._correction_error(
                    "correction_too_old"
                    if now > scheduled + CORRECTION_WINDOW
                    else "dose_not_finished",
                    sid,
                )
            at: str | None = None
            if state in TAKEN_STATES:
                when = dt_util.as_utc(taken_at) if taken_at else scheduled
                if (
                    not scheduled - CORRECT_TAKEN_BEFORE
                    <= when
                    <= min(now, scheduled + CORRECT_TAKEN_AFTER)
                ):
                    raise self._correction_error("invalid_taken_at", sid)
                state = (
                    DoseState.TAKEN
                    if when <= self._on_time_until(outcome)
                    else DoseState.TAKEN_LATE
                )
                at = when.isoformat()
            if state == outcome.state and (at is None or at == outcome.at):
                raise self._correction_error("correction_unchanged", sid)

            fields: dict[str, Any] = {}
            if at is not None:
                fields["taken_at"] = at
            change = 0.0
            if adjust_stock:
                change = self._correction_stock_change(
                    outcome, taken=state in TAKEN_STATES
                )
            if change and (stock := self.stock_state[sid]).stock is not None:
                stock.stock = _round(stock.stock + change)
                fields["amount"] = change
            self._add_history(
                "correction",
                sid,
                now,
                source=Source.MANUAL_CORRECTION,
                user_id=user_id,
                dose_id=dose_id,
                scheduled_at=outcome.scheduled_at,
                old_state=outcome.state.value,
                state=state.value,
                **fields,
            )
            self._set_outcome(dose_id, state, at)
            _LOGGER.info("Corrected dose %s to %s", dose_id, state.value)
            if dose_id in self.doses:
                # Its "Missed" notification may still offer "Taken late".
                await self._notifier.async_clear(dose_tag(dose_id))
            if (med := self.medications.get(sid)) is not None:
                await self._async_check_low_stock(med)
            await self._async_save()
            self._schedule_wakeup(now)
        self.async_notify_entities()

    def _correction_error(self, key: str, sid: str) -> ServiceValidationError:
        return ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key=key,
            translation_placeholders={
                "medication": self._names.get(sid, "Removed medication"),
                "days": str(CORRECTION_WINDOW.days),
            },
        )

    async def async_day_detail(self, day: date) -> dict[str, Any]:
        """Every dose of one day with how it was confirmed, for the "Day
        detail" sheet of the MedTrack History card."""
        now = dt_util.utcnow()
        until = local_to_utc(day + timedelta(days=1), "00:00", self.tz)
        outcomes = sorted(
            (o for o in self._outcomes(None, now, max(now, until)) if o.day == day),
            key=lambda o: (
                o.time,
                self._names.get(o.medication_id, "\uffff").casefold(),
            ),
        )
        labels = notify_target_labels(self.hass)
        users: dict[str, str | None] = {}
        for user_id in {i for o in outcomes for i in (o.user_id, o.corrected_by) if i}:
            user = await self.hass.auth.async_get_user(user_id)
            users[user_id] = user.name if user else None
        dev_reg = dr.async_get(self.hass)

        doses = []
        for outcome in outcomes:
            sid = outcome.medication_id
            med = self.medications.get(sid)
            own = self.doses.get(outcome.dose_id)
            device = dev_reg.async_get_device_by_identifier(
                (DOMAIN, sid), self.entry.entry_id
            )
            index = self._undo_candidate(sid, now) if med else None
            undo = None if index is None else self.history[index]
            reminders = outcome.reminders
            if reminders is None and own is not None:
                reminders = own.reminders_sent
            can_correct = self._can_correct(outcome, now)
            doses.append(
                {
                    "dose_id": outcome.dose_id,
                    "medication_id": sid,
                    "medication": self._names.get(sid),
                    "removed": med is None,
                    "device_id": device.id if device else None,
                    "time": outcome.time,
                    "scheduled_at": _iso_to_local(outcome.scheduled_at),
                    "state": outcome.state.value,
                    "resolved_at": _iso_to_local(outcome.at)
                    if outcome.is_final
                    else None,
                    "minutes": outcome.minutes,
                    "source": outcome.source,
                    "reason": outcome.reason,
                    "user": users.get(outcome.user_id or ""),
                    "device": labels.get(outcome.device, outcome.device)
                    if outcome.device
                    else None,
                    "reminders_sent": reminders,
                    "replied": outcome.replied,
                    "corrected": {
                        "at": _iso_to_local(outcome.corrected_at),
                        "user": users.get(outcome.corrected_by or ""),
                        "from": outcome.corrected_from,
                    }
                    if outcome.corrected_at
                    else None,
                    "can_correct": can_correct,
                    "on_time_until": _local_iso(self._on_time_until(outcome))
                    if can_correct
                    else None,
                    "stock": self._correction_stock(outcome) if can_correct else None,
                    # undo_last on this medication would undo this correction.
                    "can_undo": undo is not None
                    and undo["type"] == "correction"
                    and undo["dose_id"] == outcome.dose_id,
                }
            )
        return {
            "entry_id": self.entry.entry_id,
            "date": day.isoformat(),
            "now": _local_iso(now),
            "early_take_window": self.settings.early_take_window,
            "correction_days": CORRECTION_WINDOW.days,
            "totals": totals(outcomes)
            | {"open": sum(not outcome.is_final for outcome in outcomes)},
            "doses": doses,
        }

    def _correction_stock(self, outcome: Outcome) -> dict[str, Any] | None:
        """What the stock checkbox of a correction offers (None: no stock)."""
        sid = outcome.medication_id
        stock = self.stock(sid) if sid in self.medications else None
        if stock is None:
            return None
        unit = self.medications[sid].unit
        changes = {
            key: self._correction_stock_change(outcome, taken=key == "taken")
            for key in ("taken", "not_taken")
        }
        set_since = [
            record["at"]
            for record in self.history
            if record["type"] == "stock_set"
            and record["medication_id"] == sid
            and record["at"] > outcome.scheduled_at
        ]
        return {
            "stock": stock,
            "stock_text": format_amount(stock),
            "changes": changes,
            "change_texts": {
                key: format_quantity(abs(change), unit)
                for key, change in changes.items()
            },
            # The stock was counted after this dose, so may already be right.
            "set_at": _iso_to_local(set_since[-1]) if set_since else None,
        }

    # --- History --------------------------------------------------------------------

    def _apply_retention(self, now: datetime) -> None:
        """Drop history older than the retention setting (0 = keep forever)."""
        days = self.settings.history_retention
        if days <= 0:
            return
        cutoff = now - timedelta(days=days)
        kept = [r for r in self.history if datetime.fromisoformat(r["at"]) >= cutoff]
        if len(kept) != len(self.history):
            _LOGGER.debug(
                "Removed %d old history records", len(self.history) - len(kept)
            )
            self.history = kept

    def last_action(self, subentry_id: str) -> str:
        """What undo_last would revert, e.g. "Taken 10:28", "Refilled +30", "None".

        The time is when the action happened, in local time.
        """
        record = self._last_action_record(subentry_id)
        if record is None:
            return LAST_ACTION_NONE
        if record["type"] == "refill":
            return f"Refilled +{format_amount(record['amount'])}"
        if record["type"] == "correction":
            _, day, hhmm = split_dose_id(record["dose_id"])
            return f"Corrected {day.day} {day:%b} {hhmm}"
        at = dt_util.as_local(datetime.fromisoformat(record["at"]))
        return f"{LAST_ACTION_LABELS[record['state']]} {at:%H:%M}"

    def last_action_attributes(self, subentry_id: str) -> dict[str, Any]:
        """Details of the record the Undo button would revert."""
        record = self._last_action_record(subentry_id)
        if record is None:
            return {"record_id": None}
        return {
            "record_id": record["id"],
            "type": record["type"],
            "at": record["at"],
            "dose_id": record.get("dose_id"),
            "amount": record.get("amount"),
        }

    def _last_action_record(self, subentry_id: str) -> dict[str, Any] | None:
        index = self._undo_candidate(subentry_id, dt_util.utcnow())
        return None if index is None else self.history[index]

    def history_records(
        self,
        subentry_ids: set[str] | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> list[dict[str, Any]]:
        """History records (oldest first), optionally filtered by medication
        and time; each copy gets the medication's current name."""
        records = []
        for record in self.history:
            if subentry_ids is not None and record["medication_id"] not in subentry_ids:
                continue
            at = datetime.fromisoformat(record["at"])
            if (start is not None and at < start) or (end is not None and at > end):
                continue
            med = self.medications.get(record["medication_id"])
            records.append({**record, "medication": med.name if med else None})
        return records

    # --- Adherence (the MedTrack History card, spec §15) -----------------------------

    def _remember_names(self) -> None:
        """Keep every medication's name for its history. Names of deleted
        medications go once retention has removed their last record."""
        in_history = {record["medication_id"] for record in self.history}
        self._names = {
            sid: name for sid, name in self._names.items() if sid in in_history
        } | {sid: med.name for sid, med in self.medications.items()}

    def _outcomes(
        self, subentry_ids: Collection[str] | None, now: datetime, until: datetime
    ) -> list[Outcome]:
        """Every dose in the history with its outcome, plus the running doses
        and those still to come before `until`."""
        outcomes = outcomes_from_history(self.history)
        for med in self.medications.values():
            for dose in doses_between(med, now, until, self.tz):
                if (own := self.doses.get(dose.dose_id)) and own.is_active:
                    continue  # due right now: already in the history
                known = outcomes.get(dose.dose_id)
                if known is None or not known.is_final:  # else: taken early
                    outcomes[dose.dose_id] = Outcome(
                        dose_id=dose.dose_id,
                        medication_id=dose.subentry_id,
                        day=dose.local_date,
                        time=dose.local_time,
                        scheduled_at=dose.scheduled_at.isoformat(),
                        state=DoseState.SCHEDULED,
                    )
        # A dose without an end in the history is only open while it is still
        # running or to come; otherwise its medication was deleted, or its
        # schedule changed, before it was finished: it does not count.
        return [
            outcome
            for outcome in outcomes.values()
            if (subentry_ids is None or outcome.medication_id in subentry_ids)
            and (
                outcome.is_final
                or (
                    (dose := self.doses.get(outcome.dose_id)) is not None
                    and dose.is_active
                )
                or (
                    outcome.state == DoseState.SCHEDULED
                    and outcome.medication_id in self.medications
                    and datetime.fromisoformat(outcome.scheduled_at) >= now
                )
            )
        ]

    def adherence_view(
        self,
        period: Period,
        offset: int = 0,
        subentry_ids: Collection[str] | None = None,
    ) -> dict[str, Any]:
        """Everything the "MedTrack History" card shows about one period,
        optionally of some medications only. Times are in Home Assistant's
        time zone. `refresh_at`: see day_view."""
        now = dt_util.utcnow()
        today = now.astimezone(self.tz).date()
        last_day = max(today, period_bounds(period, offset, today)[1])
        until = local_to_utc(last_day + timedelta(days=1), "00:00", self.tz)
        outcomes = self._outcomes(subentry_ids, now, until)
        view = adherence(
            AdherenceData(
                outcomes=outcomes,
                names=self._names,
                current=self.medications,
                today=today,
                missed_after={
                    sid: int(self._interval(med).total_seconds() // 60)
                    * self._max_reminders(med)
                    for sid, med in self.medications.items()
                },
                tip_medications={
                    sid
                    for sid, med in self.medications.items()
                    if med.active and med.critical_mode == CriticalMode.NEVER
                },
            ),
            period,
            offset,
        )
        for day in view["days"]:
            for dose in day["doses"]:
                for key in ("scheduled_at", "taken_at"):
                    if dose[key]:
                        dose[key] = _local_iso(datetime.fromisoformat(dose[key]))
        dev_reg = dr.async_get(self.hass)
        return {
            "entry_id": self.entry.entry_id,
            "hub": self.entry.title,
            "now": _local_iso(now),
            "refresh_at": _local_iso(local_day_bounds(now, self.tz)[1]),
            **view,
            # For the card's medication filter.
            "medications": [
                {
                    "medication_id": sid,
                    "name": med.name,
                    "device_id": device.id
                    if (
                        device := dev_reg.async_get_device_by_identifier(
                            (DOMAIN, sid), self.entry.entry_id
                        )
                    )
                    else None,
                    "active": med.active,
                }
                for sid, med in sorted(
                    self.medications.items(), key=lambda item: item[1].name.casefold()
                )
            ],
        }

    # --- Weekly summary (spec §15) ----------------------------------------------------

    def _summary_settings(self) -> tuple[bool, str, str]:
        settings = self.settings
        return settings.weekly_summary, settings.summary_day, settings.summary_time

    @callback
    def _cancel_summary(self) -> None:
        if self._unsub_summary:
            self._unsub_summary()
            self._unsub_summary = None

    @callback
    def _schedule_summary(self, now: datetime) -> None:
        """Set the timer for the next summary. One that came due while Home
        Assistant was down is sent now, unless that is long ago."""
        self._cancel_summary()
        if self._stopped:
            return
        if not self.settings.weekly_summary:
            self._last_summary = None
            return
        previous, upcoming = weekly_moments(
            self.settings.summary_day, self.settings.summary_time, now, self.tz
        )
        if self._last_summary is None:  # just turned on
            self._last_summary = now
        elif self._last_summary < previous and now - previous <= SUMMARY_GRACE:
            upcoming = now
        self._unsub_summary = async_track_point_in_utc_time(
            self.hass, self._async_send_summary, upcoming
        )

    async def _async_send_summary(self, _now: datetime) -> None:
        """Send the weekly summary: the last full Monday-Sunday week, or (when
        sent on a Sunday) this week so far. Nothing without any doses."""
        async with self._lock:
            if self._stopped or not self.settings.weekly_summary:
                return
            now = dt_util.utcnow()
            self._last_summary = now
            today = now.astimezone(self.tz).date()
            so_far = today.weekday() == 6
            start, end = period_bounds(Period.WEEK, 0 if so_far else 1, today)
            message = summary_text(
                outcome
                for outcome in outcomes_from_history(self.history).values()
                if start <= outcome.day <= end
            )
            if message is not None:
                await self._notifier.async_send(
                    summary_payload(
                        self.entry.entry_id,
                        message,
                        so_far=so_far,
                        url=self._summary_url(start.isoformat()),
                    )
                )
            await self._async_save()
            self._schedule_summary(now)

    def _summary_url(self, week: str) -> str | None:
        """The page with the History card, opened on the summary's week."""
        path = self.settings.summary_path or self.settings.tap_path
        if path is None:
            return None
        path, hash_sign, fragment = path.partition("#")
        separator = "&" if "?" in path else "?"
        return f"{path}{separator}{SUMMARY_WEEK_PARAM}={week}{hash_sign}{fragment}"

    # --- Day view (the dashboard card) ------------------------------------------------

    def day_view(self) -> dict[str, Any]:
        """Everything the "MedTrack Today" card shows, computed here so the
        card only renders it. Times are ISO 8601 in Home Assistant's time
        zone; the card shows their HH:MM part as is.

        `refresh_at` is the next moment the result changes without any entity
        changing (an early-take window opening, "Taken late" or Undo expiring,
        midnight); the card fetches again then.
        """
        now = dt_util.utcnow()
        start, end = local_day_bounds(now, self.tz)
        dev_reg = dr.async_get(self.hass)
        undo_ids: dict[str, dict[str, Any]] = {}
        refresh = [end]

        medications = []
        for sid, med in sorted(
            self.medications.items(), key=lambda item: item[1].name.casefold()
        ):
            device = dev_reg.async_get_device_by_identifier(
                (DOMAIN, sid), self.entry.entry_id
            )
            undo = None
            if (index := self._undo_candidate(sid, now)) is not None:
                record = self.history[index]
                change = self._undo_stock_change(sid, index)
                undo = {
                    "record_id": record["id"],
                    "type": record["type"],
                    "label": self.last_action(sid),
                    "at": _local_iso(datetime.fromisoformat(record["at"])),
                    "dose_id": record.get("dose_id"),
                    "stock_change": change,
                    "stock_change_text": None
                    if change is None
                    else format_quantity(abs(change), med.unit),
                }
                undo_ids[record["id"]] = undo
                refresh.append(datetime.fromisoformat(record["at"]) + UNDO_WINDOW)
            medications.append(
                {
                    "medication_id": sid,
                    "name": med.name,
                    "device_id": device.id if device else None,
                    "active": med.active,
                    "dose_amount": med.dose_amount,
                    "unit": med.unit,
                    "unit_plural": plural_unit(med.unit, 2),
                    "precision": display_precision(med.dose_amount),
                    "instructions": med.instructions,
                    "tracks_stock": med.tracks_stock,
                    "stock": self.stock(sid),
                    "stock_text": None
                    if (stock := self.stock(sid)) is None
                    else format_quantity(stock, med.unit),
                    "low_stock_threshold": med.low_stock_threshold,
                    "low_stock": self.low_stock(sid),
                    "days_remaining": self.days_remaining(sid),
                    "refill_amount": med.refill_amount,
                    "undo": undo,
                }
            )

        undo_dose_ids = {
            undo["dose_id"]
            for undo in undo_ids.values()
            if undo["type"] in ("dose", "correction")
        }
        window = timedelta(minutes=self.settings.early_take_window)
        doses = []
        for dose in sorted(
            (
                d
                for d in self.doses.values()
                if d.subentry_id in self.medications
                and (
                    start <= d.scheduled_at < end
                    # A dose from yesterday that is still running (for
                    # example waiting until you are home) stays visible.
                    or (d.scheduled_at < start and d.is_active)
                )
            ),
            key=lambda d: (d.scheduled_at, self.medications[d.subentry_id].name),
        ):
            med = self.medications[dose.subentry_id]
            if dose.state == DoseState.SCHEDULED:
                refresh.extend((dose.scheduled_at - window, dose.scheduled_at))
            elif dose.state == DoseState.MISSED:
                refresh.append(dose.scheduled_at + DOSE_RETENTION)
            elif dose.is_active and dose.next_action_at is not None:
                refresh.append(dose.next_action_at)
            doses.append(
                {
                    "dose_id": dose.dose_id,
                    "medication_id": dose.subentry_id,
                    "medication": med.name,
                    "time": dose.local_time,
                    "scheduled_at": _local_iso(dose.scheduled_at),
                    "dose_amount": med.dose_amount,
                    "unit": med.unit,
                    "quantity": format_quantity(med.dose_amount, med.unit),
                    "instructions": med.instructions,
                    "state": dose.state.value,
                    "taken_at": _local_iso(dose.resolved_at)
                    if dose.state in TAKEN_STATES
                    else None,
                    "resolved_at": _local_iso(dose.resolved_at),
                    "reminders_sent": dose.reminders_sent,
                    "max_reminders": self._max_reminders(med),
                    "snoozes_used": dose.snoozes_used,
                    "snoozes_left": self._snoozes_left(dose),
                    "next_reminder_at": _local_iso(dose.next_action_at)
                    if dose.is_active
                    else None,
                    "early_from": _local_iso(dose.scheduled_at - window)
                    if dose.state == DoseState.SCHEDULED
                    else None,
                    "can_take": self._can_take(dose, now),
                    "can_skip": self._can_skip(dose, now),
                    "can_snooze": dose.is_active
                    and not dose.is_held
                    and self._snoozes_left(dose) > 0,
                    # Includes a dose corrected to missed.
                    "can_undo": dose.dose_id in undo_dose_ids
                    and dose.state in {*UNDOABLE_STATES, DoseState.MISSED},
                    "waiting_for_home": dose.is_held,
                    "can_wait_for_home": dose.is_active
                    and not dose.is_held
                    and self._offer_home(dose),
                    "earlier_day": dose.scheduled_at < start,
                }
            )

        undone = {r.get("undone_id") for r in self.history if r["type"] == "undo"}
        refills = [
            {
                "record_id": record["id"],
                "medication_id": record["medication_id"],
                "medication": self.medications[record["medication_id"]].name,
                "at": _local_iso(at),
                "amount": record["amount"],
                "quantity": format_quantity(
                    record["amount"],
                    self.medications[record["medication_id"]].unit,
                ),
                "can_undo": record["id"] in undo_ids,
            }
            for record in self.history
            if record["type"] == "refill"
            and record["id"] not in undone
            and record["medication_id"] in self.medications
            and start <= (at := datetime.fromisoformat(record["at"])) < end
        ]

        return {
            "entry_id": self.entry.entry_id,
            "hub": self.entry.title,
            "date": start.astimezone(self.tz).date().isoformat(),
            "now": _local_iso(now),
            "refresh_at": _local_iso(min(t for t in refresh if t > now)),
            # The card also refetches when this person's state changes
            # ("Remind at home" appears when they leave).
            "person": self.settings.person if self._can_hold() else None,
            "taken": sum(
                1 for d in doses if d["state"] in TAKEN_STATES and not d["earlier_day"]
            ),
            "total": sum(1 for d in doses if not d["earlier_day"]),
            "snooze_length": self.settings.snooze_length,
            "medications": medications,
            "doses": doses,
            "refills": refills,
        }

    # --- Values read by entities -----------------------------------------------------

    @callback
    def async_notify_entities(self) -> None:
        """Tell entities to refresh their state."""
        async_dispatcher_send(self.hass, signal_update(self.entry.entry_id))

    def stock(self, subentry_id: str) -> float | None:
        """Current stock in the medication's unit; None when not tracked."""
        state = self.stock_state.get(subentry_id)
        return None if state is None else state.stock

    def days_remaining(self, subentry_id: str) -> float | None:
        """Stock divided by average daily use (spec §7).

        Unknown when stock is not tracked, the medication is paused, or it has
        no scheduled use.
        """
        med = self.medications[subentry_id]
        stock = self.stock(subentry_id)
        if stock is None or not med.active:
            return None
        daily_use = med.dose_amount * len(med.times) * len(med.days) / 7
        if daily_use <= 0:
            return None
        return stock / daily_use

    def next_dose(self, subentry_id: str) -> datetime | None:
        """Time of the next dose that has not started yet."""
        upcoming = [
            dose.scheduled_at
            for dose in self.doses.values()
            if dose.subentry_id == subentry_id and dose.state == DoseState.SCHEDULED
        ]
        return min(upcoming, default=None)

    def _current_dose(self, subentry_id: str) -> Dose | None:
        """The running dose, else the dose resolved most recently today."""
        doses = [d for d in self.doses.values() if d.subentry_id == subentry_id]
        active = [d for d in doses if d.is_active]
        if active:
            return min(active, key=lambda dose: dose.scheduled_at)
        start, end = local_day_bounds(dt_util.utcnow(), self.tz)
        resolved_today = [
            d
            for d in doses
            if d.resolved_at is not None and start <= d.resolved_at < end
        ]
        return max(resolved_today, key=lambda dose: dose.resolved_at, default=None)

    def status(self, subentry_id: str) -> str:
        """State of the most recent dose, or idle."""
        dose = self._current_dose(subentry_id)
        return STATUS_IDLE if dose is None else dose.state.value

    def status_attributes(self, subentry_id: str) -> dict[str, Any]:
        """Details of the current dose."""
        dose = self._current_dose(subentry_id)
        if dose is None:
            return {"dose_id": None, "reminders_sent": 0, "snoozes_used": 0}
        attributes: dict[str, Any] = {
            "dose_id": dose.dose_id,
            "reminders_sent": dose.reminders_sent,
            "snoozes_used": dose.snoozes_used,
        }
        if dose.is_held:
            attributes["until"] = UNTIL_HOME
        return attributes

    def taken_today(self, subentry_id: str) -> int:
        """Doses of this medication scheduled today and taken."""
        start, end = local_day_bounds(dt_util.utcnow(), self.tz)
        return sum(
            1
            for dose in self.doses.values()
            if dose.subentry_id == subentry_id
            and dose.state in TAKEN_STATES
            and start <= dose.scheduled_at < end
        )

    def due_today(self, subentry_id: str) -> int:
        """Doses of this medication scheduled today."""
        start, end = local_day_bounds(dt_util.utcnow(), self.tz)
        return len(doses_between(self.medications[subentry_id], start, end, self.tz))

    def low_stock(self, subentry_id: str) -> bool:
        """Whether stock is at or below the threshold."""
        threshold = self.medications[subentry_id].low_stock_threshold
        stock = self.stock(subentry_id)
        return stock is not None and threshold is not None and stock <= threshold

    def hub_doses_due_today(self) -> int:
        """Doses of all medications scheduled today."""
        return sum(self.due_today(sid) for sid in self.medications)

    def hub_doses_taken_today(self) -> int:
        """Doses of all medications taken today."""
        return sum(self.taken_today(sid) for sid in self.medications)
