# Changelog

## 1.4.0 (unreleased)

- History card: tap a day in **Month**, or a day column in **Week**, for the
  new **Day detail**: every dose of that day with its time, what happened,
  when and how it was confirmed (which phone, or who on the dashboard) and
  how many reminders were sent. This replaces "tap a day to open its week".
- **Correct past doses**, up to 30 days back: did you take a dose but forget
  to tap Taken? Open the day, tap **Correct**, choose Taken, Skipped or
  Missed, and the time you took it. The stock can be adjusted with it. All
  figures use the corrected result, corrected doses get a small dot, and the
  original record is kept.
- **Undo** also reverts a correction, for 24 hours after you made it. "Last
  action" then shows for example "Corrected 25 Dec 21:00".
- New `medtrack.correct_dose` and `medtrack.get_day_detail` actions.
- The history now records the number of reminders and the phone a button was
  tapped on. Doses from before this version show without them.

## 1.3.0 (2026-12-30)

- New **MedTrack History** dashboard card with three views: **Week** (every
  dose as a symbol), **Month** (calendar, streak and a line per medication)
  and **When you took it** (minutes after the scheduled time, last 14 days).
  Arrows go to earlier periods. It works with the history you already have.
- New `medtrack.get_adherence` action with the same numbers, for automations
  and other cards.
- New optional **weekly summary** notification (off by default): day, time
  and the page it opens are hub settings under **Configure**.
- The Today card uses the same symbols as the History card: filled check (on
  time), amber check (late), red ring with × (missed), grey ring with a dash
  (skipped).
- MedTrack now remembers the names of deleted medications for the history.
  Those deleted earlier are shown as "Removed medication".

## 1.2.1 (2026-12-30)

- Changing a MedTrack entity ID (Settings → Entities) is now done in place on
  Home Assistant 2026.11 and newer, as Home Assistant asks of integrations
  before 2027.11. Nothing changes for you; the entity keeps working.
- Diagnostics on Home Assistant 2027.1 and newer hide the phone name in the
  "notify target missing" repair.
- README: Home Assistant Cloud is now called Home Assistant Link.
- Tested on Home Assistant 2026.10, 2026.11 and 2026.12. The minimum stays
  2026.10.

## 1.2.0 (2026-11-15)

- New **Remind me at home** (requested in issue #1): link the hub to a
  person under Configure. While that person is away, reminders get a
  "Remind me at home" button; tapping it clears the reminder on all phones
  and holds the dose (no repeats, not marked missed) until the person is
  home, then the reminder comes back with the normal buttons. A safety net,
  "Remind anyway after" (default 4 hours), reminds you even if you are not
  home yet. Needs the Companion App's location permission set to Always.
- `medtrack_dose_snoozed` and its history record now include `until` (the
  time the reminder comes back, or `home`).
- Card: while the person is away a running dose also has a "Remind at home"
  button; a dose waiting until you're home shows that, with Taken and Skip.
  A dose from yesterday that is still running stays on the card after
  midnight.
- New `medtrack.remind_at_home` action (used by the card, also usable in
  automations).
- Fixed: the card could show "Custom element doesn't exist:
  medtrack-today-card", mostly in the Companion App. When the card file came
  from the browser cache it registered itself before the dashboard was
  ready; it now waits for the dashboard.

## 1.1.0 (2026-11-08)

- New **MedTrack Today** dashboard card: today's doses as a timeline with a
  progress ring, Taken / Snooze / Skip, Take early, Taken late, Undo (with
  confirmation), a Refill dialog and a low-stock banner. It ships with the
  integration and loads automatically; no dashboard resource is needed.
  Doses taken late are marked with an amber check.
- New `medtrack.get_day` action that returns today's doses, refills and
  stock (used by the card, also usable in automations and scripts).
- Ready for Home Assistant 2026.11: tested on 2026.10 and 2026.11. The hub
  device is now registered in the form that 2026.11 recommends.
- From Home Assistant 2026.11, MedTrack is installed and updated through
  **Settings → Marketplace** (custom repository; updates need the
  Marketplace's GitHub connection). Existing HACS installs move over
  automatically.

## 1.0.0 (2026-11-06)

First release.

- Medication reminders on iPhone and iPad (iOS / iPadOS) through the Home
  Assistant Companion App, with Taken, Snooze and Skip buttons, sent to all
  selected devices and cleared everywhere once answered.
- Repeating reminders, then "missed" with a "Taken late" option; optional
  critical alerts; early take and early skip before the dose time.
- Stock tracking with days remaining, a once-per-crossing low-stock alert
  with a "Refilled" button, and Refill amount / Refill on the device page.
- Undo of the last take, skip or refill (button, sensor and action).
- Permanent dose history with retention setting, `get_history` action and
  diagnostics (phone names and user IDs redacted).
- Restart recovery without bursts of old reminders.
- Configuration entirely in the UI; changes apply without reloading.
