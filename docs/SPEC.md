# MedTrack — Home Assistant medication reminder & inventory integration

Specification v1.0 · Target: Home Assistant custom integration, installable via HACS (custom repository)

Items marked **VERIFY** depend on Home Assistant APIs that change between releases. Check them against the current developer docs (https://developers.home-assistant.io) and the HA core source of the installed version before implementing. Do not guess.

---

## 1. Goal

A self-hosted, Medisafe-like medication tracker that runs entirely inside Home Assistant:

- Sends reminders to one or more iPhones through the official Home Assistant Companion App, with action buttons (Taken / Snooze / Skip).
- Repeats the reminder until the dose is confirmed, or until a configurable maximum is reached, after which the dose is marked **missed**.
- Tracks stock per medication and alerts when stock falls to or below a threshold.
- Keeps a permanent dose history that survives HA's recorder purge (default 10 days).
- Exposes entities and actions (services) so dashboards and automations can use the data.

Non-goals for v1: Android-specific features, drug-interaction data, multiple patients/profiles per entry, cloud sync, a custom dashboard card (that is Phase 6).

## 2. Platform facts this design relies on

These were checked against the Companion App docs (companion.home-assistant.io) in November 2026.

- Notifications are sent with `notify.mobile_app_<device>` actions. Inline `actions` (array of `{action, title}`) are supported on iOS; categories are deprecated. iOS shows up to ~10 actions; use 3.
- When a button is tapped, HA fires the event `mobile_app_notification_action` with `data.action` = the action identifier. On iOS, `data.action_data` echoes back whatever was sent as `action_data` in the notification. `context.user_id` identifies the HA user of the app.
- Action identifiers are shared across all notifications, so every identifier must be unique per dose.
- `tag` replaces an existing notification with the same tag. Sending `message: clear_notification` with `data.tag` removes it from the device.
- `data.group` threads notifications together on iOS.
- iOS interruption levels via `data.push.interruption-level`: `passive`, `active`, `time-sensitive`, `critical`. Critical alerts play sound even when the phone is muted or in Do Not Disturb. The HA app already has Apple's critical-alert entitlement.
- iOS Action option `authenticationRequired: true` forces the phone to be unlocked before the action runs; `destructive: true` colors it red.
- The iOS app automatically adds its own *local* snooze actions to every notification. These are invisible to HA. The integration's own "Snooze" button is the one that matters; document this for the user.
- Rate limit: 500 push notifications per device per day (resets midnight UTC). Critical alerts and notification commands (like `clear_notification`) do not count.
- Tapping an action requires the phone to reach HA (Home Assistant Link, formerly Home Assistant Cloud by Nabu Casa; reverse proxy; or VPN). If it cannot, the tap is lost and re-reminders continue. This is expected behavior.
- Native Windows cannot run HA core or `pytest-homeassistant-custom-component` (POSIX-only modules). Development and tests run in WSL2 or a devcontainer.

## 3. Architecture

- **Domain:** `medtrack` · **Name:** MedTrack · `integration_type: hub` · `iot_class: calculated` · `config_flow: true`
- **One config entry** (the "hub") holds global settings.
- **One config subentry of type `medication`** per medication (config subentries, available since HA 2025). Each medication gets its own HA **device**, and its entities are attached to the subentry. **VERIFY:** current subentry flow API (`ConfigSubentryFlow`, `async_get_supported_subentry_types`, reconfigure step naming) and how entities are associated with a subentry (`async_add_entities(..., config_subentry_id=...)`).
- **Coordinator / manager object** per config entry (stored on `entry.runtime_data`) owns: the schedule, dose state machine, notification sending, action-event listener, inventory, and history store.
- **Persistence:** `homeassistant.helpers.storage.Store`, key `medtrack.<entry_id>`, with a schema version and migration function. Use delayed saves for routine writes and immediate saves for state transitions.
- **No polling.** Use `async_track_point_in_time` (or `async_track_point_in_utc_time`) for each scheduled event; reschedule on startup, on subentry change, and at local midnight for the next day.
- When a subentry is added, changed or removed, or the options change: the update listener applies the change **in place, without reloading the entry** (owner request after Phase 2 testing: a reload floods the logbook with "unavailable"). Only the entities of a medication whose unit, display precision or stock tracking changed are re-created; renames update the device name. Not-yet-started doses are rebuilt when times, days or the active flag change. After unload the manager is stopped and may not set timers, send or save.

## 4. Configuration

### 4.1 Hub (config flow `user` step + options flow)

| Field | Type | Default | Notes |
|---|---|---|---|
| Name | text | "MedTrack" | Entry title |
| Notify targets | multi-select | — (required, ≥1) | Built from the available `notify.mobile_app_*` services at flow time |
| Re-remind interval | minutes (1–120) | 10 | Default for all medications |
| Max reminders | int (1–20) | 4 | Total sends including the first |
| Max snoozes | int (0–10) | 3 | Per dose |
| Snooze length | minutes (5–120) | 15 | |
| Early-take window | minutes (0–180) | 60 | How early a dose may be confirmed before its time |
| Interruption level | select | time-sensitive | `active` / `time-sensitive` for normal reminders |
| Require unlock for "Taken" | bool | false | Sets `authenticationRequired` on the Taken action |
| Critical alert volume | float (0.1–1.0) | 1.0 | Volume in the critical `sound` block (§6) |
| History retention | days (0 = forever) | 0 | |
| Page to open when tapping a reminder | text (optional) | empty | Path (`/...`) or full URL; empty = the medication's device page (§6) |
| Person | `person` entity (optional) | empty | For "Remind me at home" (§5.1); empty = feature off. Redacted in diagnostics |
| Offer "Remind me at home" | bool | true | |
| Remind anyway after | hours (1–24) | 4 | Longest a dose waits for the person to get home |
| Weekly summary notification | bool | false | §15 |
| Summary day / time | weekday / time | Monday / 09:00 | |
| Page to open from the summary | text (optional) | empty | Path or full URL; empty = the page for reminders |

### 4.2 Medication (subentry flow + reconfigure)

| Field | Type | Notes |
|---|---|---|
| Name | text, required, unique within entry | Used for device and entity names |
| Dose amount | float > 0 | e.g. 2 |
| Unit | text | e.g. tablet, capsule, ml. Used for stock too |
| Times | list of HH:MM, ≥1 | Local time (HA's configured time zone) |
| Days | multi-select Mon–Sun | Default all |
| Instructions | text, optional | e.g. "with food"; shown in the notification body |
| Current stock | float ≥ 0, optional | Empty = stock tracking off for this medication (no decrement, no low-stock alerts, no Stock / Days remaining / Low stock entities). Filling it in later turns tracking on. In reconfigure the field shows the live stock; changing it is a logged stock correction (same as `set_stock`), not a reset |
| Low-stock threshold | float ≥ 0, optional | Alert when stock ≤ threshold. Empty = track stock but never alert |
| Default refill amount | float, optional; empty or 0 = no default (a cleared number box submits 0) | Pre-fills the Refill amount entity, and is the default of `medtrack.refill` and the low-stock "Refilled" action |
| Critical mode | select | `never` / `final_reminder` / `all_reminders` |
| Overrides | optional | Re-remind interval, max reminders (fall back to hub values) |
| Active | bool | Paused medications send nothing. Pausing while a dose runs records it as `skipped` (`source: system`, `reason: paused`) and clears its notification |

Validation: times are unique and valid; at least one day; numeric ranges as above. All UI strings in `strings.json` / `translations/en.json`.

## 5. Dose state machine

Each scheduled dose has an ID: `<subentry_id>_<YYYYMMDD>_<HHMM>` (local date/time).

States: `scheduled → pending → (snoozed ⇄ pending) → taken | taken_late | skipped | missed`

- **At dose time:** state `pending`, reminder #1 sent.
- **Every re-remind interval while pending:** send reminder #n with the **same tag** (replaces the old one instead of stacking). Stop after `max_reminders`.
- **Missed:** one interval after the last reminder with no response → `missed`. Send a final "Missed: <name>" notification that still offers a **"Taken late"** action. Fire event `medtrack_dose_missed`.
- **Snooze:** next reminder at now + snooze length; does not consume a reminder; allowed `max_snoozes` times, after which the Snooze button is omitted.
- **Taken:** `taken` (or `taken_late` if after `missed`). Decrement stock. Clear the notification on **all** targets (`clear_notification` + tag). Cancel pending timers.
- **Skipped:** `skipped`, no stock change, clear on all targets.
- **Early take:** a Taken action (button entity or service) within the early-take window before the dose time resolves that upcoming dose; no reminder is sent.
- **Early skip:** the same applies to Skip (button entity or `skip_dose`): an upcoming dose within the early-take window is recorded as `skipped` and gets no reminder.
- **Idempotency:** an action for an already-resolved dose (for example, tapped on a second phone after the first) is ignored and just triggers a clear on all targets.
- **Pause / inactive medication:** no doses generated.

Each transition fires a bus event `medtrack_dose_<state>` with `{medication, dose_id, scheduled_at, at, user_id}` for automations and the logbook, and appends a history record. Snoozed also carries `until` (ISO time, or `"home"`), in the event and the record.

### 5.1 "Remind me at home" (v1.2.0, GitHub issue #1)

- **Offered** on a reminder (action `MEDTRACK_HOME_<dose_id>`, title "Remind me at home", between Snooze and Skip) only when: a Person is set, "Offer 'Remind me at home'" is on, the dose has not used a hold yet, and the person's state at send time is not `home`, `unknown` or `unavailable`. Checked per reminder.
- **Tapped while away:** the dose becomes `snoozed` with `until: "home"` (event, history record, status attribute); it does not use a snooze. The notification is cleared on all targets. No re-reminders and no missed escalation; the next action is the "remind anyway" time (now + Remind anyway after).
- **Tapped while not away** (home, unknown, unavailable, or the feature turned off since): the reminder is re-sent immediately; nothing is held or recorded.
- **Person's state changes to `home`** (from anything else): every held dose is reminded now, with the normal buttons (no "home" button: once per dose). The reminder repeats its current number, as after a snooze; normal re-reminders and missed follow.
- **Remind anyway after passed:** same as arriving home.
- **Taken / skipped elsewhere** (card, device page, action, other phone): the normal transition ends the hold.
- **Snooze while held:** not possible. A stale Snooze tap (another phone, a watch) is ignored; the Snooze button and `snooze_dose` raise `already_waiting_for_home`. The card shows no Snooze for a held dose.
- **Next dose of the same medication starts:** the held dose becomes `missed` with the "Missed" notification (§5 supersede rule; owner decision).
- **Midnight:** no effect; a hold ends only by the events above.
- **Restart:** the hold is persisted with the dose (`until_home`, `home_hold_used`). On start, held doses are released at once if the person is home or the feature is off; otherwise they stay held. If the remind-anyway time passed while HA was down, normal recovery (§10) applies: reminded now if still inside the reminder window, else missed silently. `person` is an after-dependency so its restored state is known.
- Removing the person or turning the option off releases holds immediately.
- **Action `medtrack.remind_at_home`** (`dose_id` optional, else the targeted medication's running dose; source `service`): the same hold, used by the card's "Remind at home" button. Errors: `nothing_to_hold` (no running dose), `home_hold_off` (no person or option off), `already_waiting_for_home`, `home_hold_used`. Person not away: the reminder is re-sent at once (as for the notification). `get_day` gives `can_wait_for_home` with the same rules as the notification button.
- Rate budget (§6): +1 push per dose while the feature is on.
- The person's state and location are never logged.

## 6. Notifications

Per dose (one notification per medication dose; doses at the same minute are separate notifications in the same `group`):

```yaml
action: notify.mobile_app_<device>
data:
  title: "Medication: <name>"
  message: "<dose amount> <unit, plural above 1> · <HH:MM><instructions suffix> (reminder n of max)"
  data:
    tag: "medtrack_<dose_id>"
    group: "medtrack"
    push:
      interruption-level: "<time-sensitive | critical>"
    url: "<tap page: hub option, else /config/devices/device/<device_id>>"
    action_data:
      dose_id: "<dose_id>"
    actions:
      - action: "MEDTRACK_TAKEN_<dose_id>"
        title: "Taken"
      - action: "MEDTRACK_SNOOZE_<dose_id>"
        title: "Snooze <n> min"
      - action: "MEDTRACK_SKIP_<dose_id>"
        title: "Skip"
        destructive: true
```

- Use `interruption-level: critical` when the medication's critical mode says so (final reminder, or all reminders). Otherwise use the hub's interruption level.
- Critical sends only also include `push.sound: {name: default, critical: 1, volume: <critical alert volume>}`.
- The phone list in the hub flows shows each phone's name (from its mobile_app entry); the stored value is the notify service name.
- Units are pluralised for amounts above 1 with simple English rules (tablet → tablets, patch → patches); abbreviations and words with capitals, digits or fewer than 4 letters (ml, mg, IU) stay as typed.
- Every reminder and the "Missed" notification carry `url`, so tapping the notification body opens the configured page (default: the medication's device page with its Take / Skip / Snooze buttons).
- Pressing a Take / Skip / Snooze button when there is nothing to act on raises a user-visible error instead of silently doing nothing.
- Optional `icon: "sfsymbols:..."` on actions (iOS 15+); keep it optional.
- Parse actions by prefix `MEDTRACK_`, then verb, then dose ID. Prefer `action_data.dose_id` when present, fall back to parsing the identifier. `action_data.target` (v1.4.0) is the notify target the notification was sent to: the event itself does not say which phone it came from. It is only stored when it is one of the hub's targets.
- Send to all targets concurrently. If one target fails, log a warning and continue with the others; never let a notify error break the scheduler.
- Clearing: `message: clear_notification`, `data: {tag: "medtrack_<dose_id>"}` to every target.
- **Low stock:** one notification per threshold crossing (not on every dose), tag `medtrack_lowstock_<subentry_id>`, title "Low stock: <name>", message "<stock> <unit> left · about <n> days", hub interruption level, `url` as for reminders. It has a "Refilled" action (`MEDTRACK_REFILL_<subentry_id>`, `action_data: {medication_id, alert_id}`) only when a default refill amount is set; it adds that amount once (a second tap on another phone is ignored) and clears the alert on all phones. Re-arms after stock rises above the threshold (or the threshold is removed); the alert is then cleared from the phones. The "already alerted" flag is persisted, so a restart does not re-alert.
- **Rate budget:** worst case per device per day = Σ over meds of (doses/day × (max_reminders + max_snoozes + 1)). Log a warning at setup if this exceeds 400.

## 7. Inventory

- Applies only to medications with stock tracking on (current stock filled in, §4.2). Low-stock alerts additionally need a threshold.
- Stock is a float in the medication's unit. Taken / taken late subtracts the dose amount; never goes below 0 (clamp and log a warning).
- Days remaining = stock ÷ average daily use, where average daily use = dose × len(times) × (active days ÷ 7). Unknown (None) if usage is 0 or the medication is paused.
- Undo restores stock (see actions).
- Refill from the device page: the number entity "Refill amount" holds the amount; the "Refill" button adds it (same as `medtrack.refill`) and resets the entity to the default refill amount. An empty or 0 amount falls back to the default; without a default the button shows an error explaining what to do.

## 8. Entities (per medication device)

`has_entity_name = True`; unique IDs based on `subentry_id`. **VERIFY:** entity naming via translation keys.

| Platform | Key | Details |
|---|---|---|
| sensor | `stock` | Numeric, `state_class: measurement`, unit = medication unit (gives long-term statistics). Displayed as a whole number unless the dose amount has decimals. Only with stock tracking |
| sensor | `days_remaining` | Numeric, unit days. Only with stock tracking |
| sensor | `next_dose` | `device_class: timestamp` |
| sensor | `status` | `device_class: enum`: `idle`, `pending`, `snoozed`, `taken`, `taken_late`, `skipped`, `missed` (state of the most recent dose). Attributes: current dose ID, reminders sent, snoozes used |
| sensor | `taken_today` | Numeric count of doses taken today; attribute `due_today` |
| binary_sensor | `low_stock` | `device_class: problem`. Only with stock tracking; always off without a threshold |
| button | `take` | Confirms the pending dose, or an upcoming one within the early-take window; otherwise shows an error |
| button | `skip` | Skips the pending dose, or an upcoming one within the early-take window; otherwise shows an error |
| button | `snooze` | Snoozes the pending dose; shows an error when there is none or no snoozes are left |
| sensor | `last_action` | What Undo would revert: "Taken HH:MM", "Taken late HH:MM", "Skipped HH:MM" (local time of the action), "Refilled +N", "Corrected D Mon HH:MM" (the dose's own date and time), or "None". Attributes: record ID, type, at, dose ID, amount |
| button | `undo_last` | Same as `medtrack.undo_last`; error when there is nothing to undo |
| number | `refill_amount` | Box mode, unit = medication unit, whole numbers unless the dose has decimals (like Stock); starts at (and after each refill returns to) the default refill amount, empty without one. Not persisted. Only with stock tracking |
| button | `refill` | Adds the Refill amount to stock and logs a refill record (§7). Only with stock tracking |

Hub device (optional): sensor `doses_due_today`, sensor `doses_taken_today`.

## 9. Actions (services) — `services.yaml` with descriptions

All target exactly one medication via `device_id` or `entity_id` of one of its entities (`take_dose` / `skip_dose` may give only a `dose_id`; `get_history` accepts several medications, the hub device for all of its medications, or no target for all). Anything that cannot be done raises a user-visible error.

| Action | Fields | Effect |
|---|---|---|
| `medtrack.take_dose` | `dose_id` optional | Same rules as the Taken button; with `dose_id` that dose (pending, snoozed, missed = taken late, or upcoming in the early window) |
| `medtrack.skip_dose` | `dose_id` optional | Same rules as the Skip button |
| `medtrack.snooze_dose` | `minutes` optional (5–120) | Default: hub snooze length |
| `medtrack.remind_at_home` | `dose_id` optional | Hold the running dose until the hub's person is home (§5.1) |
| `medtrack.refill` | `amount` optional (default refill amount) | Adds stock, logs a refill record |
| `medtrack.set_stock` | `amount` required | Stock correction, logged |
| `medtrack.undo_last` | — | Reverts the medication's last taken/skipped/refill (within 24 h, not by the system) or manual correction (§16), restores stock (unless a stock correction came after it). A reverted dose before its time is scheduled again; inside its reminder window it goes back to `pending` and the reminder is re-sent; otherwise (or if it was taken late, or a newer dose has started) it is `missed` again with its "Taken late" notification. Repeating undo goes further back. `set_stock` is not undoable. Logged as an `undo` record with `undone_id` |
| `medtrack.correct_dose` | `dose_id`, `state` (`taken` / `skipped` / `missed`), `taken_at` optional, `adjust_stock` default true; no target | Corrects a finished dose of the last 30 days, see §16 |
| `medtrack.get_day_detail` | `date`, `config_entry_id` optional (required with several hubs) | **Returns a response** (`SupportsResponse.ONLY`), see §16 |
| `medtrack.get_history` | `start`, `end` optional, optional medication | **Returns a response** (`SupportsResponse.ONLY`): `{records: [...]}`, oldest first, each record plus `medication` (current name, None if deleted); used by automations and dashboards |
| `medtrack.get_day` | `config_entry_id` optional (required with several hubs) | **Returns a response** (`SupportsResponse.ONLY`): today's doses of one hub with per-dose `can_take` / `can_skip` / `can_snooze` / `can_undo`, per-medication stock and undo details, refills today, `taken` / `total` and `refresh_at`; used by the dashboard card (§14) |
| `medtrack.get_adherence` | `period` (`week` / `month` / `14_days`, default week), `offset` (0 = current), `config_entry_id` optional; optional medications as target (the hub device = everything) | **Returns a response** (`SupportsResponse.ONLY`), see §15 |

## 10. History (Store)

Record: `{id, type: dose|refill|stock_set|undo|correction, medication_id, dose_id?, scheduled_at?, state?, at, user_id?, amount?, source: notification|button|service|system|config|manual_correction, reminders?, device?, reason?}`. Since v1.4.0 a finished dose has `reminders` (number sent) and, when confirmed from a notification, `device` (the notify target of the phone); `reason: downtime` marks a dose found missed after HA was off. Correction records: see §16. `config` marks a stock correction made in the medication form. On a taken dose `amount` is the stock actually used; on an undo it is the stock change and `undone_id` is the reverted record.

- Persist the in-flight state of all pending doses so a restart resumes them.
- **Startup recovery (never a burst):** per medication, only the most recent dose that is still inside its reminder window is resumed. If a reminder became due while HA was down, the next reminder is sent immediately, otherwise it follows its normal timeline (so a quick reload does not cause an extra reminder). All older doses, and the newest one if its window has passed, are marked `missed` silently (`source: system`, no notifications). At most the last 48 h of downtime are reconstructed.
- Apply the retention setting at startup and daily at local midnight.
- Schema version 1 plus a migration hook.
- Diagnostics (`diagnostics.py`) returning config, stock, running doses and the last 50 history records, with nothing redacted except user IDs and notify target names (owner decision, Phase 0).


## 11. Time handling

- All scheduling in HA's configured time zone using `homeassistant.util.dt`. Store timestamps in UTC ISO 8601.
- DST: a local time that does not exist (spring forward) fires at the next valid minute; a repeated local time (fall back) fires once.
- Build the next 24–48 h of dose timers at a time and roll forward at local midnight.

## 12. Quality requirements

- Fully async; no blocking I/O in the event loop. Type hints, `from __future__ import annotations`, ruff-clean.
- Tests with `pytest-homeassistant-custom-component` (run in WSL2/devcontainer), using time travel (`async_fire_time_changed` / freezer). Required test cases:
  1. Config flow and subentry add / reconfigure / remove
  2. Reminder fires at the scheduled local time; DST spring-forward and fall-back cases
  3. Re-reminders stop at max, then `missed`; "Taken late" after missed
  4. Snooze shifts the next reminder; snooze limit hides the Snooze action
  5. Taken from notification decrements stock and clears all targets; duplicate action is idempotent
  6. Early take via button cancels the upcoming reminder
  7. Low-stock alert fires once per crossing and re-arms after refill
  8. Restart mid-dose resumes reminders; restart after window marks missed
  9. Notify failure on one target does not stop the others
  10. `undo_last` restores stock
- Mock the notify services in tests; assert on the exact payloads from section 6.

## 13. Packaging (HACS custom repository)

Repository root:

```
custom_components/medtrack/   (__init__.py, manifest.json, config_flow.py, const.py, coordinator.py,
                               sensor.py, binary_sensor.py, button.py, services.yaml, strings.json,
                               translations/en.json, diagnostics.py, icons.json)
tests/
hacs.json
README.md
LICENSE
.github/workflows/validate.yaml  (hassfest + HACS action)
```

- `manifest.json` must include `domain`, `name`, `version` (SemVer), `codeowners`, `documentation`, `issue_tracker`, plus `config_flow`, `integration_type`, `iot_class`, `dependencies: ["mobile_app"]` (**VERIFY** whether `after_dependencies` is more appropriate).
- `hacs.json`: `name`, minimum `homeassistant` version (set to the version you developed against).
- Brand icon: **VERIFY** current HACS/HA brand-asset requirements for custom integrations.
- README: installation via HACS custom repository, setup, the remote-access requirement for action buttons, the iOS built-in snooze caveat, the rate limit, and a "do not rely on this as your only reminder for critical medication" note.

## 14. Phase 6: dashboard card "MedTrack Today"

Decided with the owner (design A, `docs/design/A-today-timeline.html`; read for layout, hierarchy and colors, not as runnable code):

- One card shows today's doses of all medications of one hub: header with date and an "X of Y taken today" ring; a low-stock banner per medication at or below its threshold (tap: refill dialog pre-filled with the default refill amount, editable, confirm calls `medtrack.refill`); a timeline sorted by time (taken / taken late with the time, skipped, missed with "Taken late" while allowed, the running dose expanded with "reminder n of max", Taken / Snooze (only with snoozes left) / Skip; upcoming doses offer Take early / Skip inside the early-take window). Undo is offered only on the item `undo_last` would revert, always after a confirmation ("Undo 'Taken 10:28' for Vitamin D? Stock +1"). Errors show as a toast; an empty state when there are no doses today.
- The card is shipped inside the integration (no separate HACS repo): MedTrack serves the JS file and loads it in the frontend automatically, cache-busted with the version number. Known limit (found in 6c): HA renders the list of extra modules into the page when the page is loaded, and serves pages before custom integrations are set up; a page opened while HA is still starting therefore never loads the card until it is reloaded. Fixed in v1.2.0 (found in live QA): the frontend replaces `window.customElements` with a scoped-registry polyfill while it boots; a card file served from the browser cache could run before that and define the card in the replaced registry, so dashboards could not find it ("Custom element doesn't exist", seen mostly in the Companion App). The card now defines itself only once the frontend has registered `<home-assistant>` (15 s fallback). Doses taken late show an amber check; the refill dialog uses the plural unit (`unit_plural` in `get_day`). v1.2.0: a dose waiting for home (`waiting_for_home`) shows "Waiting until you're home", the remind-anyway time, and Taken / Skip (`can_snooze` false); a dose from an earlier day that is still running is listed first (`earlier_day`, not counted in taken / total).
- Plain JavaScript web component, no build step; visual editor (choose the hub), card picker entry, grid sizing; HA theme variables (light and dark); tap targets at least 44 px; works at iPhone width.
- The card stays thin: `medtrack.get_day` (§9) computes everything; the card fetches it on load, whenever a MedTrack entity changes, when the state of the hub's person changes (`person` in `get_day`, set while "Remind me at home" is on, so the button appears when the person leaves), and at the returned `refresh_at`.

## 15. Adherence history (v1.3.0)

Computed from the history store by pure functions in `adherence.py`; nothing extra is stored except medication names (`names`, kept while the history has records of that medication) and the time of the last summary (`last_summary`).

**Counting rules (owner decisions):**

- The final outcome of a dose counts; undone actions do not. On time = `taken` (before it was marked missed), late = `taken_late`.
- Taken % = (on time + late) / (due − skipped); on-time % has the same base. 100% is only shown when it is everything.
- A dose belongs to its nominal local date (from the dose ID). Weeks start on Monday. Minutes from schedule to taken are real minutes (DST safe), negative when taken early. Typical delay = median of all taken doses, late ones included.
- Running and upcoming doses are "open" and do not count. Doses that were never finished (medication deleted) do not count.
- Streak = consecutive days without a missed dose. Days without doses neither add nor break; today counts once all its doses are finished, a missed dose ends the streak at once. Computed over the whole history, not the period.
- Paused, not-yet-added and unknown (downtime over 48 h) doses do not exist: those days are empty.
- Deleted medications keep counting; without a stored name `medication` is null ("Removed medication").
- Change vs the previous period: difference in points of the percentages as shown; null with fewer than 5 counted doses in either period, or when the history does not cover the whole previous period.
- Insights (at most 2) state facts, only for clear patterns: at least 3 late doses at one time of day, over half of all late ones and more than twice the rate elsewhere; missed doses that all share one part of one day, or at least 3 (two thirds) at one time, weekday or medication; otherwise "Every dose was taken on time" / "No doses missed" from 5 doses. The only tip is a reminder setting (critical alerts for the last reminder, when a medication involved never uses them). Never suggest moving a dose time.

**Response:** `start`, `end`, `totals`, `previous`, `change`, `streak` (`current`, `best`), `days` (each with `status` and `doses`: state, `scheduled_at`, `taken_at`, `minutes`), `slots` (medication + time), `by_medication`, `by_time`, `insights`, `medications`, `has_previous`, `history_start`, `refresh_at`.

**Card "MedTrack History"** (`medtrack-history-card.js`, own file with its own hash in the URL): views Week, Month and Timing ("When you took it", 14 days) with previous / next; Month has a medication filter. A tapped day opens the day detail (§16). The Timing chart draws the reminder period and the "marked missed" line from the settings (interval × max reminders). Symbols, also on the Today card: filled check in the primary colour = on time, amber check = late, error-coloured ring with × = missed, grey ring with dash = skipped. Theme variables only.

**Weekly summary:** hub options, off by default. Text only, sent to all phones with interruption level `active`, tag `medtrack_summary_<entry_id>`. Covers the last full Monday–Sunday week; on Sunday "your week so far". Nothing is sent for a week without finished doses. A summary that came due while HA was off is sent up to 12 hours later. Tapping opens the summary page with `?medtrack_week=<Monday>`, which makes the card show that week (the card removes the parameter from the address again).

## 16. Day detail and correcting past doses (v1.4.0)

**`medtrack.get_day_detail`** returns every dose of one nominal local day (all medications, deleted ones too), sorted by time and name: state, `resolved_at`, `minutes`, `source`, `device` (phone name), `user` (name), `reason`, `reminders_sent` (null when not recorded), `replied` (snoozed), `corrected` (`at`, `user`, `from`), `can_correct`, `on_time_until`, `stock` (current stock and what a correction would change; null when not tracked), `can_undo`; plus `totals` with `open`. How a dose was confirmed stays the original way after a correction.

**`medtrack.correct_dose`:**

- Only finished doses whose time has passed, up to 30 days after their scheduled time. Running and upcoming doses are refused. Doses of deleted medications can be corrected (they keep counting), without stock and without undo.
- `taken_at` defaults to the scheduled time; from 3 hours before (the largest early-take window) to 24 hours after it, never in the future.
- Taken at or before the moment the dose was marked missed = `taken`, later = `taken_late`. Without such a moment (it was never missed, or HA was off) it is the scheduled time + interval × max reminders.
- `adjust_stock`: becoming taken subtracts one dose (never below 0), no longer being taken adds back what the dose had used. The history decides whether a dose is already off the stock, so it is never subtracted twice.
- The original records stay. A record is added: `{type: correction, source: manual_correction, dose_id, scheduled_at, old_state, state, taken_at?, amount? (stock change), user_id, at}`. All adherence figures, the summary and the cards use the corrected outcome.
- No reminders and no `medtrack_dose_*` event: the dose did not happen now. For a dose of the last 24 hours the entities and the Today card follow, and its "Missed" notification is cleared.
- `undo_last` reverts a correction within 24 hours after it was made: back to exactly what was recorded before, stock included (unless the stock was set after it). Nothing starts reminding again.
- Errors: `dose_not_in_history`, `dose_not_finished`, `correction_too_old`, `invalid_taken_at`, `correction_unchanged`.

**Card:** a bottom sheet (centred on wide screens), one row per dose. "Correct" opens the form in the row; Save is off while nothing would change. The stock checkbox is on by default and hidden when the stock would not change; when the stock was set after the dose, a line says so. Corrected doses have a small dot in the sheet, the Week grid and the Timing chart.
