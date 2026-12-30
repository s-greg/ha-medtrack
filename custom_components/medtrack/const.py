"""Constants for MedTrack."""

from __future__ import annotations

from datetime import timedelta
from enum import StrEnum
from typing import Final

DOMAIN: Final = "medtrack"
DEFAULT_NAME: Final = "MedTrack"

SUBENTRY_MEDICATION: Final = "medication"

# Prefix of the legacy notify services created by the Companion App.
MOBILE_APP_NOTIFY_PREFIX: Final = "mobile_app_"

# --- Hub settings (stored in entry.options) -----------------------------------
CONF_NOTIFY_TARGETS: Final = "notify_targets"
CONF_REREMIND_INTERVAL: Final = "reremind_interval"
CONF_MAX_REMINDERS: Final = "max_reminders"
CONF_MAX_SNOOZES: Final = "max_snoozes"
CONF_SNOOZE_LENGTH: Final = "snooze_length"
CONF_EARLY_TAKE_WINDOW: Final = "early_take_window"
CONF_INTERRUPTION_LEVEL: Final = "interruption_level"
CONF_REQUIRE_UNLOCK: Final = "require_unlock"
CONF_CRITICAL_VOLUME: Final = "critical_volume"
CONF_HISTORY_RETENTION: Final = "history_retention"
# Page the Companion App opens when a reminder is tapped; empty = the
# medication's device page.
CONF_TAP_PATH: Final = "tap_path"
# "Remind me at home" (issue #1): the person whose home/away state decides
# whether the button is offered and when a held dose is reminded again.
CONF_PERSON: Final = "person"
CONF_HOME_REMINDER: Final = "home_reminder"
CONF_HOME_FALLBACK: Final = "home_fallback"  # hours
# Weekly summary notification (off by default).
CONF_WEEKLY_SUMMARY: Final = "weekly_summary"
CONF_SUMMARY_DAY: Final = "summary_day"
CONF_SUMMARY_TIME: Final = "summary_time"  # "HH:MM"
CONF_SUMMARY_PATH: Final = "summary_path"

DEFAULT_REREMIND_INTERVAL: Final = 10
DEFAULT_MAX_REMINDERS: Final = 4
DEFAULT_MAX_SNOOZES: Final = 3
DEFAULT_SNOOZE_LENGTH: Final = 15
DEFAULT_EARLY_TAKE_WINDOW: Final = 60
DEFAULT_REQUIRE_UNLOCK: Final = False
DEFAULT_CRITICAL_VOLUME: Final = 1.0
DEFAULT_HISTORY_RETENTION: Final = 0
DEFAULT_HOME_REMINDER: Final = True
DEFAULT_HOME_FALLBACK: Final = 4
DEFAULT_WEEKLY_SUMMARY: Final = False
DEFAULT_SUMMARY_DAY: Final = "mon"
DEFAULT_SUMMARY_TIME: Final = "09:00"

# (min, max) ranges, inclusive.
RANGE_REREMIND_INTERVAL: Final = (1, 120)
RANGE_MAX_REMINDERS: Final = (1, 20)
RANGE_MAX_SNOOZES: Final = (0, 10)
RANGE_SNOOZE_LENGTH: Final = (5, 120)
RANGE_EARLY_TAKE_WINDOW: Final = (0, 180)
RANGE_CRITICAL_VOLUME: Final = (0.1, 1.0)
RANGE_HISTORY_RETENTION: Final = (0, 3650)
RANGE_HOME_FALLBACK: Final = (1, 24)


class InterruptionLevel(StrEnum):
    """iOS interruption levels allowed for normal reminders."""

    ACTIVE = "active"
    TIME_SENSITIVE = "time-sensitive"


DEFAULT_INTERRUPTION_LEVEL: Final = InterruptionLevel.TIME_SENSITIVE

# --- Medication settings (stored in subentry.data) ------------------------------
CONF_DOSE_AMOUNT: Final = "dose_amount"
CONF_UNIT: Final = "unit"
CONF_TIMES: Final = "times"
CONF_DAYS: Final = "days"
CONF_INSTRUCTIONS: Final = "instructions"
CONF_CURRENT_STOCK: Final = "current_stock"
CONF_LOW_STOCK_THRESHOLD: Final = "low_stock_threshold"
CONF_REFILL_AMOUNT: Final = "refill_amount"
CONF_CRITICAL_MODE: Final = "critical_mode"
CONF_ACTIVE: Final = "active"
# Form section that groups the per-medication overrides. The values themselves
# are stored flat in subentry.data using CONF_REREMIND_INTERVAL / CONF_MAX_REMINDERS.
SECTION_OVERRIDES: Final = "overrides"
OVERRIDE_KEYS: Final = (CONF_REREMIND_INTERVAL, CONF_MAX_REMINDERS)

DEFAULT_UNIT: Final = "tablet"

# Weekday keys in Python's weekday() order (Monday == 0).
WEEKDAYS: Final = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


class CriticalMode(StrEnum):
    """When a medication's reminders use iOS critical alerts."""

    NEVER = "never"
    FINAL_REMINDER = "final_reminder"
    ALL_REMINDERS = "all_reminders"


class DoseState(StrEnum):
    """States of a single dose."""

    SCHEDULED = "scheduled"
    PENDING = "pending"
    SNOOZED = "snoozed"
    TAKEN = "taken"
    TAKEN_LATE = "taken_late"
    SKIPPED = "skipped"
    MISSED = "missed"


ACTIVE_STATES: Final = frozenset({DoseState.PENDING, DoseState.SNOOZED})
TAKEN_STATES: Final = frozenset({DoseState.TAKEN, DoseState.TAKEN_LATE})


class Source(StrEnum):
    """Where a dose transition or stock change came from (history `source`)."""

    NOTIFICATION = "notification"
    BUTTON = "button"
    SERVICE = "service"
    SYSTEM = "system"
    CONFIG = "config"
    MANUAL_CORRECTION = "manual_correction"


# --- Scheduling -----------------------------------------------------------------
# How far ahead dose timers are built (spec §11: 24-48 h).
SCHEDULE_HORIZON: Final = timedelta(hours=48)
# "Taken late" is accepted until this long after the scheduled time; resolved
# doses are also kept in memory this long (for idempotent duplicate taps).
DOSE_RETENTION: Final = timedelta(hours=24)
# correct_dose accepts doses scheduled at most this long ago, taken at most
# CORRECT_TAKEN_BEFORE before and CORRECT_TAKEN_AFTER after their time.
CORRECTION_WINDOW: Final = timedelta(days=30)
CORRECT_TAKEN_BEFORE: Final = timedelta(minutes=RANGE_EARLY_TAKE_WINDOW[1])
CORRECT_TAKEN_AFTER: Final = timedelta(hours=24)
# After a restart, at most this much downtime is reconstructed.
MAX_RECOVERY: Final = timedelta(hours=48)
# Warn when the worst-case pushes per phone per day exceed this (limit is 500).
RATE_BUDGET_WARNING: Final = 400
NOTIFY_TIMEOUT: Final = 30  # seconds per notify call

# --- Notifications ------------------------------------------------------------
# Default page opened by tapping a reminder: the medication's device page,
# where its Take / Skip / Snooze buttons are.
DEVICE_PAGE_PATH: Final = "/config/devices/device/{device_id}"
NOTIFY_GROUP: Final = "medtrack"
TAG_PREFIX: Final = "medtrack_"
ACTION_PREFIX: Final = "MEDTRACK_"
EVENT_MOBILE_APP_ACTION: Final = "mobile_app_notification_action"


class ActionVerb(StrEnum):
    """Verb part of a MEDTRACK_<VERB>_<id> action identifier."""

    TAKEN = "TAKEN"
    SNOOZE = "SNOOZE"
    SKIP = "SKIP"
    # "Remind me at home": hold the dose until the hub's person is home.
    HOME = "HOME"
    # Low-stock notification: MEDTRACK_REFILL_<subentry_id>
    REFILL = "REFILL"


# Bus events: medtrack_dose_<state>
EVENT_DOSE_PREFIX: Final = f"{DOMAIN}_dose_"
# `until` of a dose held by "Remind me at home" (event, history, status).
UNTIL_HOME: Final = "home"
# State of a person entity at home.
PERSON_HOME: Final = "home"

# --- Storage -------------------------------------------------------------------
STORAGE_VERSION: Final = 1
STORAGE_MINOR_VERSION: Final = 1
SAVE_DELAY: Final = 10  # seconds, for routine (non-transition) saves

# Entities that only exist while stock tracking is on: (platform, key).
STOCK_ENTITY_KEYS: Final = (
    ("sensor", "stock"),
    ("sensor", "days_remaining"),
    ("binary_sensor", "low_stock"),
    ("number", "refill_amount"),
    ("button", "refill"),
)

# Low-stock notification tag: medtrack_lowstock_<subentry_id>
LOW_STOCK_TAG_PREFIX: Final = f"{TAG_PREFIX}lowstock_"
# Weekly summary notification tag: medtrack_summary_<entry_id>
SUMMARY_TAG_PREFIX: Final = f"{TAG_PREFIX}summary_"
# A summary that came due while Home Assistant was down is still sent this
# long after its time.
SUMMARY_GRACE: Final = timedelta(hours=12)
# Query parameter that makes the MedTrack History card open on that week.
SUMMARY_WEEK_PARAM: Final = "medtrack_week"
# undo_last only reverts records younger than this.
UNDO_WINDOW: Final = timedelta(hours=24)
# Records returned by diagnostics.
DIAGNOSTICS_HISTORY: Final = 50

# --- Services (actions) -------------------------------------------------------
SERVICE_TAKE_DOSE: Final = "take_dose"
SERVICE_SKIP_DOSE: Final = "skip_dose"
SERVICE_SNOOZE_DOSE: Final = "snooze_dose"
SERVICE_REFILL: Final = "refill"
SERVICE_SET_STOCK: Final = "set_stock"
SERVICE_UNDO_LAST: Final = "undo_last"
SERVICE_GET_HISTORY: Final = "get_history"
SERVICE_GET_DAY: Final = "get_day"
SERVICE_CORRECT_DOSE: Final = "correct_dose"
SERVICE_GET_DAY_DETAIL: Final = "get_day_detail"
SERVICE_GET_ADHERENCE: Final = "get_adherence"
SERVICE_REMIND_AT_HOME: Final = "remind_at_home"
ATTR_DOSE_ID: Final = "dose_id"
ATTR_MINUTES: Final = "minutes"
ATTR_AMOUNT: Final = "amount"
ATTR_START: Final = "start"
ATTR_END: Final = "end"
ATTR_CONFIG_ENTRY_ID: Final = "config_entry_id"
ATTR_ADJUST_STOCK: Final = "adjust_stock"
ATTR_DATE: Final = "date"
ATTR_STATE: Final = "state"
ATTR_TAKEN_AT: Final = "taken_at"
ATTR_PERIOD: Final = "period"
ATTR_OFFSET: Final = "offset"

# Values of the per-medication status sensor (state of the most recent dose).
STATUS_IDLE: Final = "idle"
STATUS_OPTIONS: Final = [
    STATUS_IDLE,
    DoseState.PENDING,
    DoseState.SNOOZED,
    DoseState.TAKEN,
    DoseState.TAKEN_LATE,
    DoseState.SKIPPED,
    DoseState.MISSED,
]
