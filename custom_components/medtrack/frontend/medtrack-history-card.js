/**
 * MedTrack History: how the doses of one MedTrack hub went, per week, per
 * month, and "When you took it" (the last 14 days). Tapping a day opens the
 * "Day detail" sheet, where past doses can be corrected.
 *
 * Served and loaded by the MedTrack integration itself (no build step, no
 * dependencies). All counting is done in Python: the card renders the
 * responses of the `medtrack.get_adherence` and `get_day_detail` actions.
 * It fetches again on load, on navigation, whenever a MedTrack entity
 * changes, when the app comes back to the foreground, and at the response's
 * `refresh_at`.
 *
 * Small helpers are the same as in medtrack-today-card.js on purpose: a
 * shared file would be cached under its own URL and could be a different
 * version than the cards.
 */

const DOMAIN = "medtrack";
const CARD_TYPE = "medtrack-history-card";
const VERSION = new URL(import.meta.url).searchParams.get("v") || "dev";

// Views and the period of get_adherence each one shows.
const PERIODS = { week: "week", month: "month", timing: "14_days" };

// English texts of the card (the integration's own texts are in strings.json).
const T = {
  loading: "Loading\u2026",
  retry: "Try again",
  failed: "Something went wrong",
  week: "Week",
  month: "Month",
  timing: "Timing",
  views: "View",
  previous: { week: "Previous week", month: "Previous month", timing: "Previous 14 days" },
  next: { week: "Next week", month: "Next month", timing: "Next 14 days" },
  thisWeek: "This week",
  lastWeek: "Last week",
  weeksAgo: (n) => `${n} weeks ago`,
  whenTaken: "When you took it",
  last14: "Last 14 days",
  allMedications: "All medications",
  filter: "Medication",
  removed: "Removed medication",
  removedSuffix: (name) => `${name} (removed)`,
  taken: "taken",
  takenOf: (taken, counted) => `taken \u00b7 ${taken} of ${counted}`,
  onTime: "on time",
  points: (n) => (n === 0 ? "no change" : `${n > 0 ? "+" : "\u2212"}${Math.abs(n)} ${Math.abs(n) === 1 ? "pt" : "pts"}`),
  versus: { week: "vs week before", month: "vs month before" },
  statOnTime: "On time",
  statLate: "Late",
  statSkipped: "Skipped",
  statMissed: "Missed",
  state: {
    taken: "on time",
    taken_late: "late",
    skipped: "skipped",
    missed: "missed",
    pending: "due now",
    snoozed: "due now",
    scheduled: "upcoming",
  },
  streak: "current streak",
  best: (n) => `best ${n}`,
  days: (n) => (n === 1 ? "1 day" : `${n} days`),
  missedDoses: (n) => (n === 1 ? "missed dose" : "missed doses"),
  dayTaken: "All taken",
  dayLate: "A dose late",
  daySkipped: "A dose skipped",
  dayMissed: "A dose missed",
  dayOpen: "not finished yet",
  dayNone: "no doses",
  perMedication: "Per medication",
  medicationLine: (percent, due, missed) =>
    `${percent == null ? "\u2013" : `${percent}%`} \u00b7 ${due} ${due === 1 ? "dose" : "doses"}${missed ? `, ${missed} missed` : ""}`,
  all: "All",
  atTime: "On time",
  plusHours: (n) => `+${n} h`,
  minusHours: (n) => `\u2212${n} h`,
  missedBand: "Missed",
  markedMissed: "marked missed",
  reminders: "reminders",
  typicalDelay: "typical delay",
  minutes: (n) => (Math.abs(n) < 90 ? `${n} min` : `${(n / 60).toFixed(1)} h`).replace("-", "\u2212"),
  late: "late",
  missed: "missed",
  onDays: (n) => `on ${n} days`,
  chart: "When each dose was taken",
  afterSchedule: (n) =>
    n === 0 ? "at its time" : n > 0 ? `${T.minutes(n)} after its time` : `${T.minutes(-n)} before its time`,
  byTime: "On time by time of day",
  noDoses: "No finished doses in this period",
  empty: "No history yet",
  emptyHint: "Your doses appear here once they are taken, skipped or missed.",
  noMedications: "No medications yet",
  noMedicationsHint:
    "Add one under Settings \u2192 Devices & services \u2192 MedTrack \u2192 Add medication.",
  dayDetail: "Day detail",
  close: "Close",
  showDoses: (date) => `${date}: show doses`,
  detail: {
    counts: (taken, counted) => `${taken} of ${counted} taken`,
    skipped: (n) => `${n} skipped`,
    missed: (n) => `${n} missed`,
    open: (n) => `${n} to come`,
    none: "No doses on this day",
    took: (time) => `Taken ${time}`,
    tookLate: (time) => `Taken late, ${time}`,
    skippedAt: (time) => `Skipped ${time}`,
    paused: "Skipped, medication was paused",
    off: "Missed, Home Assistant was off",
    onPhone: (name) => `on ${name}`,
    byNotification: "in the notification",
    onDashboard: "on the dashboard",
    onDevicePage: "with the button",
    byUser: (name) => `by ${name}`,
    automation: "by an automation",
    beforeReminder: "before the reminder",
    nthReminder: (n) => `${n}${["th", "st", "nd", "rd"][n % 100 > 10 && n % 100 < 14 ? 0 : n % 10] || "th"}\u00a0reminder`,
    reminders: (n) => (n === 1 ? "1\u00a0reminder" : `${n}\u00a0reminders`),
    noReply: "no reply",
    snoozed: "snoozed",
    corrected: (day) => `Corrected ${day}`,
    was: { taken: "was on time", taken_late: "was late", skipped: "was skipped", missed: "was missed" },
    tooOld: (days) => `Doses can be corrected for ${days} days.`,
  },
  correct: "Correct",
  correctTitle: "Correct this dose",
  undo: "Undo",
  choice: { taken: "Taken", skipped: "Skipped", missed: "Missed" },
  takenAt: "Taken at",
  takenAtDay: (day) => `Taken at (${day})`,
  lowerStock: (quantity, now) => `Lower stock by ${quantity} (now ${now})`,
  raiseStock: (quantity, now) => `Add ${quantity} back to stock (now ${now})`,
  stockSet: (day) => `You set the stock on ${day}, after this dose. Untick this if it was already right.`,
  counts: {
    taken: "Counts as on time",
    taken_late: "Counts as late",
    skipped: "Counts as skipped",
    missed: "Counts as missed",
  },
  marked: (counts, day) => `${counts}, marked \u201ccorrected ${day}\u201d in the history.`,
  same: "This is how the dose is recorded now.",
  invalidTime: "Enter the time you took it.",
  futureTime: "This time is still to come.",
  save: "Save",
  cancel: "Cancel",
  changed: "This changed in the meantime.",
  legendCorrected: "Corrected",
  editorHub: "MedTrack hub",
  editorHubHelper: "Optional when you have only one MedTrack hub.",
  editorVersion: (v) => `Card version ${v}`,
};

const ICONS = {
  left: '<path d="m15 5-7 7 7 7"/>',
  right: '<path d="m9 5 7 7-7 7"/>',
  close: '<path d="M6 6l12 12M18 6 6 18"/>',
  bulb: '<path d="M9 18h6"/><path d="M10 21h4"/><path d="M12 3a6 6 0 0 0-3.6 10.8c.6.5 1 1.2 1 2V16h5.2v-.2c0-.8.4-1.5 1-2A6 6 0 0 0 12 3z"/>',
};

const svg = (name, size = 20) =>
  `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICONS[name]}</svg>`;

// The symbols of the four outcomes (the Today card uses the same ones).
const SYMBOLS = {
  taken: '<circle class="f-ontime" cx="13" cy="13" r="13"/><path class="s-on" d="m8 13.4 3.4 3.4L18.2 10"/>',
  taken_late: '<circle class="f-late" cx="13" cy="13" r="13"/><path class="s-onlate" d="m8 13.4 3.4 3.4L18.2 10"/>',
  skipped: '<circle class="s-skipped" cx="13" cy="13" r="12"/><path class="s-skipped" d="M9 13h8"/>',
  missed: '<circle class="s-missed" cx="13" cy="13" r="12"/><path class="s-missed" d="m9.6 9.6 6.8 6.8m0-6.8-6.8 6.8"/>',
  pending: '<circle class="s-late" cx="13" cy="13" r="12"/><path class="s-late" d="M13 8.5V13l3 2"/>',
  scheduled: '<circle class="s-open" cx="13" cy="13" r="12" stroke-dasharray="3.4 3.4"/>',
};
SYMBOLS.snoozed = SYMBOLS.pending;

// On top of the symbol of a dose that was corrected by hand.
const CORRECTED = '<circle class="corrected" cx="21.5" cy="4.5" r="4"/>';

const symbol = (state, size = 26, label = "", corrected = false) =>
  `<svg class="symbol" width="${size}" height="${size}" viewBox="0 0 26 26" ${
    label ? `role="img" aria-label="${esc(label)}"` : 'aria-hidden="true"'
  }>${label ? `<title>${esc(label)}</title>` : ""}${SYMBOLS[state] || ""}${corrected ? CORRECTED : ""}</svg>`;

const esc = (value) =>
  String(value ?? "").replace(
    /[&<>"']/g,
    (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c],
  );

const errorText = (err) =>
  String(err?.message || err || T.failed).replace(/^Validation error: /, "");

const percent = (value) => (value == null ? "\u2013" : `${value}%`);
const medName = (m) =>
  !m.medication ? T.removed : m.removed ? T.removedSuffix(m.medication) : m.medication;

const DAY_MS = 86400000;
const parseDay = (iso) => new Date(`${iso}T12:00:00Z`);

/**
 * The week asked for in the page's address (?medtrack_week=YYYY-MM-DD, from
 * the weekly summary). It is taken out of the address, so reloading the page
 * later shows the current week again. Dashboards can create a card more than
 * once while loading, hence the few seconds of memory.
 */
const WEEK_PARAM = "medtrack_week";
let weekLink = { week: null, until: 0 };
function linkedWeek() {
  const url = new URL(window.location.href);
  const week = url.searchParams.get(WEEK_PARAM);
  if (week) {
    url.searchParams.delete(WEEK_PARAM);
    window.history.replaceState(window.history.state, "", url.pathname + url.search + url.hash);
    weekLink = { week: /^\d{4}-\d{2}-\d{2}$/.test(week) ? week : null, until: Date.now() + 5000 };
  }
  return Date.now() < weekLink.until ? weekLink.week : null;
}

const STYLE = `
  :host { display: block;
    --mt-ontime: var(--primary-color); --mt-late: var(--warning-color); --mt-missed: var(--error-color); --mt-skipped: var(--secondary-text-color);
    --mt-tile: color-mix(in srgb, var(--primary-text-color) 6%, transparent); --mt-line: color-mix(in srgb, var(--primary-text-color) 12%, transparent); }
  ha-card { padding: 16px; overflow: hidden; }
  button, select { font: inherit; color: inherit; }
  button { cursor: pointer; }
  #content { display: flex; flex-direction: column; gap: 18px; max-width: 560px; margin: 0 auto; font-variant-numeric: tabular-nums; }
  #content.busy > :not(.tabs, .nav) { opacity: 0.55; transition: opacity 0.2s 0.25s; }
  .tabs { display: flex; padding: 4px; border-radius: 14px; background: var(--mt-tile); }
  .tabs button { flex: 1; min-height: 36px; padding: 0 6px; border: none; border-radius: 10px; background: none; font-size: 14px; font-weight: 500; color: var(--secondary-text-color); position: relative; }
  .tabs button::after { content: ""; position: absolute; inset: -4px 0; }
  .tabs button[aria-pressed="true"] { background: var(--ha-card-background, var(--card-background-color, #fff)); color: var(--primary-text-color); font-weight: 600; box-shadow: 0 1px 3px rgba(0, 0, 0, 0.18); }
  .nav { display: flex; align-items: center; gap: 8px; }
  .nav > button { width: 44px; height: 44px; flex: none; padding: 0; border: none; border-radius: 22px; background: var(--mt-tile); display: flex; align-items: center; justify-content: center; }
  .nav > button:disabled { opacity: 0.3; cursor: default; }
  .nav .title { flex: 1; min-width: 0; text-align: center; display: flex; flex-direction: column; gap: 2px; align-items: center; }
  h1 { margin: 0; font-size: 24px; font-weight: 700; letter-spacing: -0.02em; line-height: 1.15; }
  .eyebrow { font-size: 12px; font-weight: 600; letter-spacing: 0.05em; text-transform: uppercase; color: var(--secondary-text-color); }
  .select { position: relative; display: inline-flex; align-items: center; max-width: 100%; color: var(--secondary-text-color); font-size: 14px; }
  .select select { appearance: none; -webkit-appearance: none; border: none; background: none; min-height: 32px; padding: 0 20px 0 6px; max-width: 100%; field-sizing: content; text-overflow: ellipsis; color: inherit; cursor: pointer; }
  .select option { color: var(--primary-text-color); background: var(--card-background-color, #fff); }
  .select::after { content: ""; position: absolute; right: 7px; top: 50%; width: 6px; height: 6px; margin-top: -5px; border: solid currentColor; border-width: 0 2px 2px 0; transform: rotate(45deg); pointer-events: none; }
  .head { display: flex; align-items: flex-end; gap: 18px; }
  .head .big { font-size: 48px; font-weight: 700; letter-spacing: -0.03em; line-height: 1; }
  .head .mid { font-size: 22px; font-weight: 700; line-height: 1.2; color: var(--mt-ontime); }
  .label { font-size: 13px; color: var(--secondary-text-color); margin-top: 4px; }
  .change { margin-left: auto; text-align: right; }
  .pill { display: inline-block; padding: 4px 10px; border-radius: 99px; font-size: 13px; font-weight: 600; background: var(--mt-tile); color: var(--primary-text-color); white-space: nowrap; }
  .pill.up { background: color-mix(in srgb, var(--success-color) 18%, transparent); color: color-mix(in srgb, var(--success-color) 70%, var(--primary-text-color)); }
  .bar { display: flex; gap: 2px; height: 12px; border-radius: 6px; overflow: hidden; background: var(--mt-tile); }
  .bar.thin { height: 8px; border-radius: 4px; }
  .bar i { display: block; min-width: 3px; }
  .bg-ontime { background: var(--mt-ontime); } .bg-late { background: var(--mt-late); } .bg-missed { background: var(--mt-missed); } .bg-skipped { background: color-mix(in srgb, var(--mt-skipped) 55%, transparent); }
  .counts { display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px; margin-top: 12px; }
  .counts b { display: block; font-size: 17px; font-weight: 700; }
  .counts span { font-size: 12px; color: var(--secondary-text-color); }
  .c-ontime { color: var(--mt-ontime); } .c-late { color: color-mix(in srgb, var(--mt-late) 80%, var(--primary-text-color)); } .c-missed { color: var(--mt-missed); } .c-skipped { color: var(--mt-skipped); }
  .rule { height: 1px; background: var(--mt-line); }
  .grid { display: grid; grid-template-columns: minmax(84px, 104px) repeat(7, 1fr); align-items: center; row-gap: 12px; }
  .grid .wd { text-align: center; font-size: 12px; font-weight: 600; color: var(--secondary-text-color); }
  .grid .wd.today { color: var(--mt-ontime); }
  .grid .med { min-width: 0; padding-right: 6px; }
  .grid .med b { display: block; font-size: 13px; font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .grid .med span { font-size: 12px; color: var(--secondary-text-color); }
  .grid .cell { display: flex; justify-content: center; min-height: 26px; }
  .grid button { align-self: stretch; margin: -6px 1px; padding: 0; border: none; border-radius: 10px; background: none; }
  .grid [data-action] { cursor: pointer; }
  @media (hover: hover) { .grid button:hover { background: var(--mt-tile); } }
  .grid button:active { background: var(--mt-tile); }
  .symbol { display: block; flex: none; overflow: visible; }
  .corrected { fill: var(--primary-text-color); stroke: var(--mt-surface, var(--ha-card-background, var(--card-background-color, #fff))); stroke-width: 2; }
  .f-ontime { fill: var(--mt-ontime); } .f-late { fill: var(--mt-late); }
  .s-on, .s-onlate, .s-skipped, .s-missed, .s-late, .s-open { fill: none; stroke-width: 2; stroke-linecap: round; stroke-linejoin: round; }
  .s-on { stroke: var(--text-primary-color, #fff); stroke-width: 2.4; } .s-onlate { stroke: rgba(0, 0, 0, 0.8); stroke-width: 2.4; }
  .s-skipped { stroke: color-mix(in srgb, var(--mt-skipped) 75%, transparent); } .s-missed { stroke: var(--mt-missed); } .s-late { stroke: var(--mt-late); }
  .s-open { stroke: color-mix(in srgb, var(--mt-skipped) 45%, transparent); }
  .legend { display: flex; flex-wrap: wrap; gap: 8px 16px; font-size: 12px; color: var(--secondary-text-color); }
  .legend span { display: inline-flex; align-items: center; gap: 6px; }
  .insight { display: flex; gap: 12px; padding: 14px; border-radius: 12px; background: var(--mt-tile); font-size: 13px; line-height: 1.45; }
  .insight svg { flex: none; color: var(--mt-ontime); }
  .insight em { display: block; font-style: normal; color: var(--secondary-text-color); margin-top: 4px; }
  .tiles { display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; }
  .tile { padding: 12px; border-radius: 12px; background: var(--mt-tile); min-width: 0; }
  .tile b { display: block; font-size: 22px; font-weight: 700; letter-spacing: -0.02em; white-space: nowrap; }
  .tile span { display: block; font-size: 12px; color: var(--secondary-text-color); line-height: 1.35; }
  .center { text-align: center; font-size: 13px; color: var(--secondary-text-color); }
  .center .pill { margin-right: 6px; }
  .cal { display: grid; grid-template-columns: repeat(7, 1fr); gap: 6px; }
  .cal .wd { text-align: center; font-size: 12px; font-weight: 600; color: var(--secondary-text-color); padding-bottom: 2px; }
  .day { height: 44px; padding: 0; border: 2px solid transparent; border-radius: 12px; background: none; position: relative; font-size: 14px; font-weight: 600; box-sizing: border-box; color: var(--primary-text-color); min-width: 0; }
  .day.none { color: var(--secondary-text-color); font-weight: 400; }
  .day.taken { background: var(--mt-ontime); color: var(--text-primary-color, #fff); }
  .day.missed { background: color-mix(in srgb, var(--mt-missed) 22%, transparent); border-color: var(--mt-missed); }
  .day.skipped { background: var(--mt-tile); }
  .day.open { border: 1.5px dashed color-mix(in srgb, var(--mt-skipped) 45%, transparent); font-weight: 400; color: var(--secondary-text-color); }
  .day.today { outline: 2px solid var(--primary-text-color); outline-offset: 1px; font-weight: 700; color: var(--primary-text-color); }
  .day.open.today { border-color: transparent; }
  .day.taken.today { color: var(--text-primary-color, #fff); }
  .day .dots { position: absolute; left: 0; right: 0; bottom: 4px; display: flex; justify-content: center; gap: 3px; }
  .dot { width: 7px; height: 7px; border-radius: 50%; display: block; box-sizing: border-box; }
  .day .dot { width: 6px; height: 6px; }
  .day.taken .dot { box-shadow: 0 0 0 1.5px var(--mt-ontime); }
  .dot.late { background: var(--mt-late); } .dot.skipped { background: #c9ced6; } .day.skipped .dot.skipped { background: var(--mt-skipped); }
  .swatch { width: 14px; height: 14px; border-radius: 4px; box-sizing: border-box; background: var(--mt-ontime); display: flex; align-items: flex-end; justify-content: center; padding-bottom: 1px; }
  .swatch.missed { background: color-mix(in srgb, var(--mt-missed) 22%, transparent); border: 2px solid var(--mt-missed); }
  .swatch .dot { width: 5px; height: 5px; }
  h2 { margin: 0 0 12px; font-size: 12px; font-weight: 600; letter-spacing: 0.05em; text-transform: uppercase; color: var(--secondary-text-color); }
  .meds { display: flex; flex-direction: column; gap: 14px; }
  .meds .line { display: flex; justify-content: space-between; gap: 12px; margin-bottom: 6px; font-size: 14px; }
  .meds .line b { font-weight: 600; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .meds .line span { color: var(--secondary-text-color); font-size: 13px; white-space: nowrap; }
  .chips { display: flex; flex-wrap: wrap; gap: 8px; }
  .chips button { min-height: 36px; padding: 0 14px; border: none; border-radius: 18px; background: var(--mt-tile); font-size: 13px; font-weight: 500; position: relative; max-width: 100%; overflow-wrap: anywhere; }
  .chips button::after { content: ""; position: absolute; inset: -4px 0; }
  .chips button[aria-pressed="true"] { background: var(--mt-ontime); color: var(--text-primary-color, #fff); font-weight: 600; }
  .chart { display: block; width: 100%; height: auto; overflow: visible; }
  .chart text { font-size: 11px; fill: var(--secondary-text-color); }
  .chart text.we { opacity: 0.6; } .chart text.miss { fill: var(--mt-missed); }
  .chart .gridline { stroke: var(--mt-line); } .chart .band { fill: color-mix(in srgb, var(--mt-ontime) 11%, transparent); }
  .chart .missband { fill: color-mix(in srgb, var(--mt-missed) 9%, transparent); }
  .chart .limit { stroke: var(--mt-missed); stroke-width: 1.5; stroke-dasharray: 5 4; }
  .chart .halo { stroke: var(--ha-card-background, var(--card-background-color, #fff)); stroke-width: 1.5; }
  .chart .corrected { stroke-width: 1; }
  .chart .ring { fill: none; stroke: var(--mt-missed); stroke-width: 2; }
  .times { display: grid; grid-template-columns: auto 1fr auto; gap: 10px 12px; align-items: center; font-size: 13px; }
  .times b { font-weight: 600; text-align: right; }
  .empty { text-align: center; padding: 20px 8px 12px; }
  .empty strong { display: block; font-size: 16px; margin: 12px 0 4px; }
  .empty span { font-size: 14px; color: var(--secondary-text-color); }
  .empty .btn { margin-top: 12px; min-height: 44px; padding: 0 16px; border: 1px solid var(--divider-color); border-radius: 12px; background: none; font-weight: 500; }
  .empty .symbols { display: flex; justify-content: center; gap: 10px; }
  dialog { --mt-surface: var(--ha-card-background, var(--card-background-color, #fff));
    box-sizing: border-box; width: 100%; max-width: 560px; max-height: calc(100dvh - 72px - env(safe-area-inset-top, 0px)); margin: auto auto 0; border: none; border-radius: 22px 22px 0 0;
    padding: 10px 16px calc(20px + env(safe-area-inset-bottom, 0px)); overflow-y: auto; overscroll-behavior: contain; background: var(--mt-surface); color: var(--primary-text-color); font-variant-numeric: tabular-nums; }
  dialog::backdrop { background: rgba(0, 0, 0, 0.55); }
  dialog[open] { animation: rise 0.22s ease-out; }
  @keyframes rise { from { transform: translateY(40px); opacity: 0; } }
  @media (prefers-reduced-motion: reduce) { dialog[open] { animation: none; } }
  .handle { width: 40px; height: 5px; margin: 0 auto 12px; border-radius: 3px; background: color-mix(in srgb, var(--primary-text-color) 28%, transparent); }
  @media (min-width: 700px) { dialog { margin: auto; max-width: 480px; border-radius: 22px; padding-top: 18px; } .handle { display: none; } }
  .sheethead { display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; margin-bottom: 14px; }
  .sheethead h1 { margin: 3px 0; outline: none; }
  .sheethead .label { margin: 0; }
  .x { width: 44px; height: 44px; flex: none; padding: 0; border: none; border-radius: 22px; background: var(--mt-tile); display: flex; align-items: center; justify-content: center; }
  .doses { display: flex; flex-direction: column; gap: 8px; }
  .dose { border-radius: 12px; border: 1px solid transparent; background: var(--mt-tile); padding: 10px 12px; --mt-surface: color-mix(in srgb, var(--primary-text-color) 6%, var(--ha-card-background, var(--card-background-color, #fff))); }
  .dose.editing { border-color: var(--mt-ontime); } .dose.editing.missed { border-color: var(--mt-missed); }
  .dose .row { display: flex; gap: 12px; align-items: center; }
  .dose .text { flex: 1; min-width: 0; }
  .dose b { display: block; font-size: 14px; font-weight: 600; line-height: 1.35; overflow-wrap: anywhere; }
  .dose .text span { display: block; font-size: 12px; line-height: 1.4; color: var(--secondary-text-color); overflow-wrap: anywhere; }
  .dose .text span.c-missed { color: color-mix(in srgb, var(--mt-missed) 75%, var(--primary-text-color)); }
  .dose .side { display: flex; flex-direction: column; gap: 8px; flex: none; }
  .small { min-height: 36px; padding: 0 12px; border: 1px solid var(--mt-line); border-radius: 18px; background: none; font-size: 13px; font-weight: 500; position: relative; }
  .small::after { content: ""; position: absolute; inset: -4px; }
  .form { display: flex; flex-direction: column; gap: 12px; margin-top: 12px; padding-top: 12px; border-top: 1px solid var(--mt-line); }
  .form strong { font-size: 13px; font-weight: 600; }
  .choice { display: grid; grid-template-columns: repeat(3, 1fr); gap: 4px; padding: 3px; border-radius: 12px; background: var(--mt-tile); }
  .choice button { min-height: 40px; padding: 0 4px; border: none; border-radius: 9px; background: none; font-size: 13px; font-weight: 500; }
  .choice button[aria-pressed="true"] { background: var(--mt-ontime); color: var(--text-primary-color, #fff); font-weight: 700; }
  .form .time { display: flex; align-items: center; gap: 10px; font-size: 13px; color: var(--secondary-text-color); }
  .form .time span { flex: 1; }
  .form input[type="time"] { font: inherit; font-size: 16px; width: 112px; height: 44px; box-sizing: border-box; margin: 0; padding: 0 8px; border: 1px solid var(--mt-line); border-radius: 10px; background: var(--mt-tile); color: var(--primary-text-color); text-align: center; -webkit-appearance: none; appearance: none; }
  .form input::-webkit-date-and-time-value { text-align: center; }
  .form input::-webkit-datetime-edit { width: 100%; text-align: center; }
  .form .stock { display: flex; gap: 10px; align-items: center; min-height: 32px; font-size: 13px; cursor: pointer; }
  .form .stock input { width: 20px; height: 20px; flex: none; margin: 0; accent-color: var(--mt-ontime); }
  .hint { font-size: 12px; line-height: 1.4; color: var(--secondary-text-color); }
  .form .hint { min-height: 17px; } .hint.error { color: color-mix(in srgb, var(--mt-missed) 75%, var(--primary-text-color)); }
  .buttons { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; }
  .buttons button { min-height: 44px; border: 1px solid var(--mt-line); border-radius: 10px; background: none; font-size: 15px; font-weight: 500; }
  .buttons .primary { border: none; background: var(--mt-ontime); color: var(--text-primary-color, #fff); font-weight: 700; }
  .buttons button:disabled { opacity: 0.45; cursor: default; }
  .foot { margin-top: 12px; text-align: center; }
`;

class MedTrackHistoryCard extends HTMLElement {
  constructor() {
    super();
    this._data = null;
    this._error = null;
    this._view = "week";
    this._offset = 0;
    this._device = ""; // Month: only this medication
    this._slot = ""; // Timing: only this medication and time
    this._week = null; // week to open, from the weekly summary
    this._seq = 0;
    this._seen = new Map();
    this._entityIds = [];
    this._entitiesRef = null;
    this._detail = null; // the day in the sheet
    this._form = null; // the correction being made
    this._sheetSeq = 0;
    this.attachShadow({ mode: "open" });
    this.shadowRoot.innerHTML = `<style>${STYLE}</style><ha-card><div id="content"></div></ha-card><dialog aria-labelledby="day"></dialog>`;
    this._content = this.shadowRoot.getElementById("content");
    this._sheet = this.shadowRoot.querySelector("dialog");
    this._sheet.addEventListener("click", (ev) => this._onSheetClick(ev));
    this._sheet.addEventListener("input", (ev) => this._onSheetInput(ev));
    this._sheet.addEventListener("close", () => this._sheetClosed());
    this._content.addEventListener("click", (ev) => this._onClick(ev));
    this._content.addEventListener("change", (ev) => {
      if (ev.target.dataset.action !== "filter") return;
      this._device = ev.target.value;
      this._load();
    });
    this._onVisible = () => {
      if (document.visibilityState === "visible") this._fetch();
    };
    // A tapped weekly summary while this page is already open.
    this._onLocation = () => {
      if (this._takeLinkedWeek()) this._load();
    };
  }

  // --- Home Assistant card API ------------------------------------------------

  static getConfigElement() {
    return document.createElement(`${CARD_TYPE}-editor`);
  }

  static async getStubConfig(hass) {
    try {
      const entries = await hass.callWS({ type: "config_entries/get", domain: DOMAIN });
      const entry = entries.find((e) => e.state === "loaded") || entries[0];
      return entry ? { entry_id: entry.entry_id } : {};
    } catch (_err) {
      return {};
    }
  }

  setConfig(config) {
    this._config = { ...config };
    this._data = null;
    if (this._sheet.open) this._sheet.close();
    this._device = "";
    this._slot = "";
    if (this._hass) this._load();
    else this._render();
  }

  set hass(hass) {
    const first = !this._hass;
    this._hass = hass;
    if (first) {
      this._entityChanges();
      this._fetch();
    } else if (this._entityChanges()) {
      clearTimeout(this._debounce);
      this._debounce = setTimeout(() => this._fetch(), 300);
    }
  }

  getCardSize() {
    return 9;
  }

  getGridOptions() {
    return { columns: 12, min_columns: 9 };
  }

  connectedCallback() {
    document.addEventListener("visibilitychange", this._onVisible);
    window.addEventListener("location-changed", this._onLocation);
    const linked = this._takeLinkedWeek();
    if (this._hass && (linked || this._data)) this._load();
  }

  disconnectedCallback() {
    document.removeEventListener("visibilitychange", this._onVisible);
    window.removeEventListener("location-changed", this._onLocation);
    clearTimeout(this._refreshTimer);
    clearTimeout(this._debounce);
  }

  // --- Data ---------------------------------------------------------------------

  /** Whether any MedTrack entity changed since the last call. */
  _entityChanges() {
    const hass = this._hass;
    if (hass.entities !== this._entitiesRef) {
      this._entitiesRef = hass.entities;
      this._entityIds = Object.values(hass.entities || {})
        .filter((e) => e.platform === DOMAIN)
        .map((e) => e.entity_id);
    }
    let changed = false;
    for (const id of this._entityIds) {
      const state = hass.states[id];
      if (this._seen.get(id) !== state) {
        this._seen.set(id, state);
        changed = true;
      }
    }
    return changed;
  }

  _takeLinkedWeek() {
    const week = linkedWeek();
    if (!week) return false;
    this._week = week;
    this._view = "week";
    this._offset = 0;
    return true;
  }

  /** Fetch after a choice of the user: show at once that it was seen. */
  _load() {
    this._render();
    return this._fetch();
  }

  async _fetch() {
    if (!this._hass || !this._config) return;
    if (this._sheet.open && !this._saving) this._dayFetched = this._fetchDay();
    const seq = ++this._seq;
    const request = { view: this._view, offset: this._offset };
    const data = { period: PERIODS[this._view], offset: this._offset };
    if (this._config.entry_id) data.config_entry_id = this._config.entry_id;
    if (this._view === "month" && this._device) data.device_id = this._device;
    try {
      const result = await this._hass.callWS({
        type: "call_service",
        domain: DOMAIN,
        service: "get_adherence",
        service_data: data,
        return_response: true,
      });
      if (seq !== this._seq) return;
      if (this._week) {
        // The first answer (this week) tells how many weeks back it was.
        const back = Math.round((parseDay(result.response.start) - parseDay(this._week)) / (7 * DAY_MS));
        this._week = null;
        if (back > 0) {
          this._offset = back;
          this._fetch();
          return;
        }
      }
      this._data = { ...result.response, ...request };
      this._error = null;
    } catch (err) {
      if (seq !== this._seq) return;
      if (this._device && this._view === "month") {
        // The chosen medication may just have been deleted.
        this._device = "";
        this._fetch();
        return;
      }
      this._error = errorText(err);
      this._data = null;
    }
    this._render();
    this._planRefresh();
  }

  /** Fetch again when the day changes (server clock, not the phone's). */
  _planRefresh() {
    clearTimeout(this._refreshTimer);
    if (!this._data?.refresh_at) return;
    const wait = Date.parse(this._data.refresh_at) - Date.parse(this._data.now) + 1000;
    this._refreshTimer = setTimeout(() => this._fetch(), Math.min(Math.max(wait, 1000), 6 * 3600 * 1000));
  }

  // --- Interaction ----------------------------------------------------------------

  _onClick(ev) {
    const el = ev.target.closest("[data-action]");
    if (!el || el.disabled) return;
    const { action, value } = el.dataset;
    switch (action) {
      case "view":
        if (value === this._view) return;
        this._view = value;
        this._offset = 0;
        this._load();
        break;
      case "move":
        this._offset = Math.max(0, this._offset + Number(value));
        this._load();
        break;
      case "day":
        this._openDay(value);
        break;
      case "slot":
        this._slot = value;
        this._render();
        break;
      case "retry":
        this._load();
        break;
    }
  }

  // --- Day detail ------------------------------------------------------------------

  _openDay(date) {
    this._day = date;
    this._detail = null;
    this._dayError = null;
    this._form = null;
    this._lastSheet = null;
    this._renderDay();
    this._sheet.showModal();
    this._sheet.scrollTop = 0;
    this._sheet.querySelector("h1").focus();
    this._fetchDay();
  }

  _sheetClosed() {
    this._day = null;
    this._form = null;
    this._sheetSeq += 1;
  }

  _action(service, data, response = false) {
    return this._hass.callWS({
      type: "call_service",
      domain: DOMAIN,
      service,
      service_data: data,
      return_response: response,
    });
  }

  async _fetchDay() {
    const seq = ++this._sheetSeq;
    const data = { date: this._day };
    if (this._config.entry_id) data.config_entry_id = this._config.entry_id;
    try {
      const result = await this._action("get_day_detail", data, true);
      if (seq !== this._sheetSeq) return;
      this._detail = result.response;
      this._dayError = null;
    } catch (err) {
      if (seq !== this._sheetSeq) return;
      this._dayError = errorText(err);
    }
    // Do not close the time picker of the phone.
    if (this.shadowRoot.activeElement?.type === "time") return;
    this._renderDay();
  }

  _dose(id) {
    return this._detail?.doses.find((d) => d.dose_id === id);
  }

  _onSheetClick(ev) {
    if (ev.target === this._sheet) {
      // The dark area around the sheet.
      const box = this._sheet.getBoundingClientRect();
      const inside = ev.clientY >= box.top && ev.clientY <= box.bottom && ev.clientX >= box.left && ev.clientX <= box.right;
      if (!inside) this._sheet.close();
      return;
    }
    const el = ev.target.closest("[data-action]");
    if (!el || el.disabled || this._saving) return;
    const { action, value } = el.dataset;
    switch (action) {
      case "close":
        this._sheet.close();
        break;
      case "retry-day":
        this._fetchDay();
        break;
      case "correct": {
        const dose = this._dose(value);
        this._form = {
          id: value,
          state: "taken",
          time: this._takenTime(dose) || dose.time,
          stock: true,
          error: null,
        };
        this._renderDay();
        this._sheet.querySelector(".form").scrollIntoView({ block: "nearest" });
        break;
      }
      case "choose":
        this._form.state = value;
        this._form.error = null;
        this._renderDay();
        break;
      case "cancel": {
        const { id } = this._form;
        this._form = null;
        this._renderDay();
        this._sheet.querySelector(`[data-action="correct"][data-value="${CSS.escape(id)}"]`)?.focus({ preventScroll: true });
        break;
      }
      case "save":
        this._save();
        break;
      case "undo-correction":
        this._undoCorrection(value);
        break;
    }
  }

  _onSheetInput(ev) {
    if (!this._form) return;
    if (ev.target.type === "checkbox") this._form.stock = ev.target.checked;
    if (ev.target.type !== "time") return;
    // Only these parts: drawing the form again would close the time picker.
    this._form.time = ev.target.value.slice(0, 5);
    this._form.error = null;
    const plan = this._plan(this._dose(this._form.id));
    const hint = this._sheet.querySelector("#hint");
    hint.textContent = plan.hint;
    hint.classList.toggle("error", Boolean(plan.invalid));
    this._sheet.querySelector("#takenlabel").textContent = plan.label;
    this._sheet.querySelector('[data-action="save"]').disabled = !plan.valid;
    this._lastSheet = null;
  }

  /** "HH:MM" a dose was taken, if it was. */
  _takenTime(dose) {
    return dose.minutes == null ? null : dose.resolved_at.slice(11, 16);
  }

  /**
   * What saving the form would do. Times are compared as text in Home
   * Assistant's time zone ("2026-12-25T21:00"), whatever zone the phone is in.
   */
  _plan(dose) {
    const { state, time } = this._form;
    const today = this._dayMonth(this._detail.now);
    if (state !== "taken") {
      const same = dose.state === state;
      return { valid: !same, hint: same ? T.same : T.marked(T.counts[state], today) };
    }
    if (!/^\d\d:\d\d$/.test(time)) return { valid: false, invalid: true, hint: T.invalidTime, label: T.takenAt };
    const scheduled = dose.scheduled_at;
    const date = scheduled.slice(0, 10);
    const shift = (days) => new Date(parseDay(date).getTime() + days * DAY_MS).toISOString().slice(0, 10);
    const toMinutes = (hhmm) => Number(hhmm.slice(0, 2)) * 60 + Number(hhmm.slice(3));
    // A dose of 23:00 "taken at 00:30" was the next day; up to 3 hours early
    // is still early (also across midnight).
    const late = toMinutes(time) - toMinutes(scheduled.slice(11, 16));
    const day = shift(late < -180 ? 1 : late > 1260 ? -1 : 0);
    const at = `${day}T${time}`;
    const label = day === date ? T.takenAt : T.takenAtDay(this._dayMonth(day));
    if (at > this._detail.now.slice(0, 16)) return { valid: false, invalid: true, hint: T.futureTime, label };
    if (dose.minutes != null && at === dose.resolved_at.slice(0, 16)) return { valid: false, hint: T.same, label, at };
    // The exact moment also counts when the picker only knows minutes.
    const result = at <= dose.on_time_until.slice(0, 16) ? "taken" : "taken_late";
    return { valid: true, hint: T.marked(T.counts[result], today), label, at };
  }

  _dayMonth(iso) {
    return this._date(iso.slice(0, 10), { day: "numeric", month: "short" });
  }

  async _save() {
    const form = this._form;
    const dose = this._dose(form.id);
    const plan = this._plan(dose);
    if (!plan.valid) return;
    const data = { dose_id: form.id, state: form.state, adjust_stock: form.stock };
    if (plan.at && form.state === "taken") data.taken_at = `${plan.at}:00`;
    await this._change(async () => {
      await this._action("correct_dose", data);
      this._form = null;
    });
  }

  async _undoCorrection(id) {
    await this._change(async () => {
      // Undo reverts the newest action: check that it is still this one.
      const data = { date: this._day };
      if (this._config.entry_id) data.config_entry_id = this._config.entry_id;
      const { response } = await this._action("get_day_detail", data, true);
      const dose = response.doses.find((d) => d.dose_id === id);
      if (!dose?.can_undo) throw new Error(T.changed);
      await this._action("undo_last", { device_id: dose.device_id });
    });
  }

  /** Run a change once, show an error in the sheet, then show the result. */
  async _change(run) {
    const day = this._day;
    this._saving = true;
    this._dayError = null;
    this._renderDay();
    let error = null;
    try {
      await run();
    } catch (err) {
      error = errorText(err);
    }
    this._saving = false;
    if (this._day !== day) {
      this._fetch(); // the sheet was closed meanwhile
      return;
    }
    if (this._form) this._form.error = error;
    this._fetch(); // also the sheet
    await this._dayFetched;
    if (error && !this._form) {
      this._dayError = error;
      this._renderDay();
    }
  }

  _renderDay() {
    const html = this._dayHtml();
    if (html === this._lastSheet) return;
    this._lastSheet = html;
    const focus = this.shadowRoot.activeElement?.dataset;
    const key = focus?.action && `[data-action="${focus.action}"]${focus.value ? `[data-value="${CSS.escape(focus.value)}"]` : ""}`;
    const top = this._sheet.scrollTop;
    this._sheet.innerHTML = html;
    this._sheet.scrollTop = top;
    if (this._sheet.open) (key && this._sheet.querySelector(key) || this._sheet.querySelector("h1")).focus({ preventScroll: true });
  }

  _dayHtml() {
    const D = T.detail;
    const detail = this._detail;
    let title = this._date(this._day, { weekday: "long", day: "numeric", month: "long" });
    title = title.charAt(0).toUpperCase() + title.slice(1);
    const t = detail?.totals;
    const summary = t
      ? [
          t.counted && D.counts(t.taken, t.counted),
          t.skipped && D.skipped(t.skipped),
          t.missed && D.missed(t.missed),
          t.open && D.open(t.open),
        ].filter(Boolean).join(" \u00b7 ")
      : "";
    const past = detail?.doses.filter((d) => ["taken", "taken_late", "skipped", "missed"].includes(d.state)) || [];
    const old = past.length && past.every((d) => !d.can_correct && d.scheduled_at < detail.now);
    const error = this._dayError ? `<p class="hint error" role="alert">${esc(this._dayError)}</p>` : "";
    const body = detail
      ? detail.doses.length
        ? `<div class="doses">${detail.doses.map((d) => this._doseHtml(d)).join("")}</div>${
            old ? `<p class="hint foot">${esc(D.tooOld(detail.correction_days))}</p>` : ""
          }`
        : `<div class="empty"><span>${esc(D.none)}</span></div>`
      : this._dayError
        ? `<div class="empty"><button class="btn" data-action="retry-day">${esc(T.retry)}</button></div>`
        : `<div class="empty"><span>${esc(T.loading)}</span></div>`;
    return `<div class="handle" aria-hidden="true"></div>
      <div class="sheethead"><div><span class="eyebrow">${esc(T.dayDetail)}</span><h1 id="day" tabindex="-1">${esc(title)}</h1><div class="label">${esc(summary)}</div></div>
        <button class="x" data-action="close" aria-label="${esc(T.close)}">${svg("close", 18)}</button></div>${error}${body}`;
  }

  /** Where or by whom a dose was confirmed. */
  _confirmedBy(d) {
    const D = T.detail;
    const by = d.user ? ` ${D.byUser(d.user)}` : "";
    if (d.source === "notification") return d.device ? D.onPhone(d.device) : D.byNotification + by;
    if (d.source === "button") return D.onDevicePage + by;
    if (d.source === "service") return d.user ? D.onDashboard + by : D.automation;
    return "";
  }

  /** How a dose went, before any correction: "Taken 08:06 on iPhone \u00b7 1st reminder". */
  _how(d) {
    const D = T.detail;
    const n = d.reminders_sent;
    const reminders = n ? D.reminders(n) : "";
    if (d.reason === "paused") return D.paused;
    if (d.state === "missed") {
      return [
        d.reason === "downtime" ? D.off : T.state.missed.charAt(0).toUpperCase() + T.state.missed.slice(1),
        n ? `${reminders}, ${d.replied ? D.snoozed : D.noReply}` : d.replied && D.snoozed,
      ].filter(Boolean).join(" \u00b7 ");
    }
    const time = d.resolved_at?.slice(11, 16);
    const what = { taken: D.took, taken_late: D.tookLate, skipped: D.skippedAt }[d.state](time);
    const after = n == null ? "" : !n ? D.beforeReminder : d.state === "taken_late" ? reminders : D.nthReminder(n);
    return [`${what} ${this._confirmedBy(d)}`.trim(), after].filter(Boolean).join(" \u00b7 ");
  }

  _doseHtml(d) {
    const D = T.detail;
    const lines = [];
    if (d.corrected) {
      const what = { taken: D.took, taken_late: D.tookLate }[d.state];
      const plain = T.state[d.state].charAt(0).toUpperCase() + T.state[d.state].slice(1);
      lines.push(what ? what(this._takenTime(d)) : plain);
      const by = d.corrected.user ? ` ${D.byUser(d.corrected.user)}` : "";
      const n = d.reminders_sent;
      lines.push(
        [D.corrected(this._dayMonth(d.corrected.at)) + by, D.was[d.corrected.from], n && D.reminders(n)]
          .filter(Boolean).join(" \u00b7 "),
      );
    } else if (["taken", "taken_late", "skipped", "missed"].includes(d.state)) {
      lines.push(this._how(d));
    } else {
      const text = T.state[d.state].charAt(0).toUpperCase() + T.state[d.state].slice(1);
      lines.push([text, d.reminders_sent && D.reminders(d.reminders_sent)].filter(Boolean).join(" \u00b7 "));
    }
    const editing = this._form?.id === d.dose_id && d.can_correct;
    const button = (action, label) =>
      `<button class="small" data-action="${action}" data-value="${esc(d.dose_id)}" aria-label="${esc(`${label}: ${d.time} ${medName(d)}`)}"${this._saving ? " disabled" : ""}>${esc(label)}</button>`;
    const side = editing
      ? ""
      : [d.can_undo && button("undo-correction", T.undo), d.can_correct && button("correct", T.correct)].filter(Boolean).join("");
    return `<div class="dose${editing ? ` editing ${d.state}` : ""}"><div class="row">${symbol(d.state, 28, "", Boolean(d.corrected))}
      <div class="text"><b>${esc(d.time)} \u00b7 ${esc(medName(d))}</b>${lines
        .map((line, i) => `<span${!i && d.state === "missed" ? ' class="c-missed"' : ""}>${esc(line)}</span>`)
        .join("")}</div>${side ? `<div class="side">${side}</div>` : ""}</div>${editing ? this._formHtml(d) : ""}</div>`;
  }

  _formHtml(d) {
    const form = this._form;
    const plan = this._plan(d);
    const busy = this._saving ? " disabled" : "";
    const choices = Object.entries(T.choice)
      .map(([value, label]) => `<button data-action="choose" data-value="${value}" aria-pressed="${value === form.state}"${busy}>${esc(label)}</button>`)
      .join("");
    const time =
      form.state === "taken"
        ? `<label class="time"><span id="takenlabel">${esc(plan.label)}</span><input type="time" value="${esc(form.time)}" required${busy}></label>`
        : "";
    const key = form.state === "taken" ? "taken" : "not_taken";
    const change = d.stock?.changes[key];
    const stock = change
      ? `<label class="stock"><input type="checkbox"${form.stock ? " checked" : ""}${busy}><span>${esc(
          (change < 0 ? T.lowerStock : T.raiseStock)(d.stock.change_texts[key], d.stock.stock_text),
        )}</span></label>${d.stock.set_at ? `<span class="hint">${esc(T.stockSet(this._dayMonth(d.stock.set_at)))}</span>` : ""}`
      : "";
    const error = form.error ? `<span class="hint error" role="alert">${esc(form.error)}</span>` : "";
    return `<div class="form" role="group" aria-label="${esc(T.correctTitle)}"><strong>${esc(T.correctTitle)}</strong>
      <div class="choice">${choices}</div>${time}${stock}
      <span class="hint${plan.invalid ? " error" : ""}" id="hint" aria-live="polite">${esc(plan.hint)}</span>${error}
      <div class="buttons"><button data-action="cancel"${busy}>${esc(T.cancel)}</button><button class="primary" data-action="save"${
        plan.valid && !this._saving ? "" : " disabled"
      }>${esc(T.save)}</button></div></div>`;
  }

  // --- Rendering ------------------------------------------------------------------

  _render() {
    const html = this._html();
    // The old period stays visible (dimmed) until the new one is there.
    const data = this._data;
    this._content.classList.toggle(
      "busy",
      Boolean(data) && (data.view !== this._view || data.offset !== this._offset),
    );
    if (html === this._lastHtml) return; // keeps an open picker open
    this._lastHtml = html;
    const focus = this.shadowRoot.activeElement?.dataset;
    const key = focus?.action && `[data-action="${focus.action}"]${focus.value ? `[data-value="${CSS.escape(focus.value)}"]` : ""}`;
    this._content.innerHTML = html;
    if (key) this._content.querySelector(key)?.focus({ preventScroll: true });
  }

  _html() {
    const data = this._data;
    if (!data) {
      return this._error
        ? `<div class="empty"><strong>${esc(this._error)}</strong><button class="btn" data-action="retry">${esc(T.retry)}</button></div>`
        : `<div class="empty"><span>${esc(T.loading)}</span></div>`;
    }
    if (!data.history_start && !this._device) {
      const [title, hint] = data.medications.length
        ? [T.empty, T.emptyHint]
        : [T.noMedications, T.noMedicationsHint];
      return `<div class="empty"><div class="symbols">${["taken", "taken_late", "skipped", "missed"].map((s) => symbol(s)).join("")}</div>
        <strong>${esc(title)}</strong><span>${esc(hint)}</span></div>`;
    }
    const body = { week: this._weekView, month: this._monthView, timing: this._timingView }[data.view];
    return this._tabs() + this._nav(data) + body.call(this, data);
  }

  _date(iso, options) {
    const lang = this._hass?.locale?.language || this._hass?.language || "en";
    try {
      return parseDay(iso).toLocaleDateString(lang, { ...options, timeZone: "UTC" });
    } catch (_err) {
      return iso;
    }
  }

  _range(data) {
    const lang = this._hass?.locale?.language || this._hass?.language || "en";
    // Around New Year formatRange would add both years: too long for a phone.
    if (data.start.slice(0, 4) !== data.end.slice(0, 4)) {
      const short = { day: "numeric", month: "short" };
      return `${this._date(data.start, short)} \u2013 ${this._date(data.end, short)}`;
    }
    try {
      return new Intl.DateTimeFormat(lang, { day: "numeric", month: "long", timeZone: "UTC" })
        .formatRange(parseDay(data.start), parseDay(data.end));
    } catch (_err) {
      return `${data.start} \u2013 ${data.end}`;
    }
  }

  _tabs() {
    return `<div class="tabs" role="group" aria-label="${esc(T.views)}">${Object.keys(PERIODS)
      .map(
        (view) =>
          `<button data-action="view" data-value="${view}" aria-pressed="${view === this._view}">${esc(T[view])}</button>`,
      )
      .join("")}</div>`;
  }

  _nav(data) {
    const { view, offset } = data;
    let title;
    let above = "";
    let below = "";
    if (view === "week") {
      title = offset === 0 ? T.thisWeek : offset === 1 ? T.lastWeek : T.weeksAgo(offset);
      above = `<span class="eyebrow">${esc(this._range(data))}</span>`;
    } else if (view === "month") {
      title = this._date(data.start, { month: "long", year: "numeric" });
      title = title.charAt(0).toUpperCase() + title.slice(1);
      below = `<label class="select"><select data-action="filter" aria-label="${esc(T.filter)}">
        <option value="">${esc(T.allMedications)}</option>
        ${data.medications
          .filter((m) => m.device_id)
          .map(
            (m) =>
              `<option value="${esc(m.device_id)}"${m.device_id === this._device ? " selected" : ""}>${esc(m.name)}</option>`,
          )
          .join("")}</select></label>`;
    } else {
      title = T.whenTaken;
      above = `<span class="eyebrow">${esc(offset === 0 ? T.last14 : this._range(data))}</span>`;
    }
    const button = (value, icon, label, enabled) =>
      `<button data-action="move" data-value="${value}" aria-label="${esc(label)}"${enabled ? "" : " disabled"}>${svg(icon)}</button>`;
    return `<div class="nav">${button(1, "left", T.previous[view], data.has_previous)}
      <div class="title">${above}<h1>${esc(title)}</h1>${below}</div>
      ${button(-1, "right", T.next[view], offset > 0)}</div>`;
  }

  _bar(t, thin = false) {
    const parts = [
      ["ontime", t.on_time],
      ["late", t.late],
      ...(thin ? [] : [["skipped", t.skipped]]),
      ...(thin ? [] : [["missed", t.missed]]),
    ];
    // The thin bar is a percentage: what is missing stays empty.
    const rest = thin && t.missed ? `<i style="flex:${t.missed} 0 0"></i>` : "";
    return `<div class="bar${thin ? " thin" : ""}" aria-hidden="true">${parts
      .filter(([, n]) => n)
      .map(([name, n]) => `<i class="bg-${name}" style="flex:${n} 0 0"></i>`)
      .join("")}${rest}</div>`;
  }

  _pill(change) {
    return `<span class="pill${change > 0 ? " up" : ""}">${esc(T.points(change))}</span>`;
  }

  _insights(data) {
    if (!data.insights.length) return "";
    const tip = data.insights.find((i) => i.tip)?.tip;
    return `<div class="insight">${svg("bulb")}<div>${esc(data.insights.map((i) => i.text).join(" "))}${
      tip ? `<em>${esc(tip)}</em>` : ""
    }</div></div>`;
  }

  _nothing() {
    return `<div class="empty"><span>${esc(T.noDoses)}</span></div>`;
  }

  _correctedLegend() {
    return `<span><svg width="10" height="10" viewBox="0 0 10 10" aria-hidden="true"><circle class="corrected" cx="5" cy="5" r="4" stroke-width="0"/></svg>${esc(T.legendCorrected)}</span>`;
  }

  _weekdays(data) {
    return data.days
      .slice(0, 7)
      .map((d, i) => {
        const today = d.date === data.today ? " today" : "";
        const tap = d.date > data.today ? "" : ` data-action="day" data-value="${d.date}"`;
        return `<span class="wd${today}" style="grid-area:1 / ${i + 2}" aria-hidden="true"${tap}>${esc(this._date(d.date, { weekday: "narrow" }))}</span>`;
      })
      .join("");
  }

  // --- Week -------------------------------------------------------------------------

  _weekView(data) {
    const t = data.totals;
    const change = data.change
      ? `<div class="change">${this._pill(data.change.taken)}<div class="label">${esc(T.versus.week)}</div></div>`
      : "";
    const stat = (cls, n, label) => `<div><b class="c-${n ? cls : "skipped"}">${n}</b><span>${esc(label)}</span></div>`;
    const summary = t.due
      ? `<div class="head">
          <div><div class="big">${percent(t.taken_percent)}</div><div class="label">${esc(T.takenOf(t.taken, t.counted))}</div></div>
          <div><div class="mid">${percent(t.on_time_percent)}</div><div class="label">${esc(T.onTime)}</div></div>${change}</div>
        <div>${this._bar(t)}<div class="counts">
          ${stat("ontime", t.on_time, T.statOnTime)}${stat("late", t.late, T.statLate)}
          ${stat("skipped", t.skipped, T.statSkipped)}${stat("missed", t.missed, T.statMissed)}</div></div>`
      : this._nothing();
    if (!data.slots.length) return summary;

    const byKey = new Map();
    data.days.forEach((day, i) => {
      for (const d of day.doses) byKey.set(`${d.medication_id} ${d.time} ${i}`, d);
    });
    // Every cell has its place, so that each day can have one button behind
    // its whole column.
    const place = (row, column) => `style="grid-area:${row} / ${column}"`;
    const longDate = (day) => this._date(day.date, { weekday: "long", day: "numeric", month: "long" });
    const columns = data.days
      .map((day, i) =>
        day.date > data.today
          ? ""
          : `<button data-action="day" data-value="${day.date}" aria-label="${esc(T.showDoses(longDate(day)))}" style="grid-area:1 / ${i + 2} / span ${data.slots.length + 1}"></button>`,
      )
      .join("");
    const rows = data.slots
      .map((slot, n) => {
        const name = medName(slot);
        const cells = data.days
          .map((day, i) => {
            const d = byKey.get(`${slot.medication_id} ${slot.time} ${i}`);
            if (!d) return "";
            const words = T.state[d.state] + (d.corrected ? `, ${T.legendCorrected.toLowerCase()}` : "");
            const tap = day.date > data.today ? "" : ` data-action="day" data-value="${day.date}"`;
            return `<div class="cell" ${place(n + 2, i + 2)}${tap}>${symbol(d.state, 26, `${name} ${d.time}, ${longDate(day)}: ${words}`, d.corrected)}</div>`;
          })
          .join("");
        return `<div class="med" ${place(n + 2, 1)}><b title="${esc(name)}">${esc(name)}</b><span>${esc(slot.time)}</span></div>${cells}`;
      })
      .join("");
    const legend = ["taken", "taken_late", "skipped", "missed"]
      .map((s, i) => `<span>${symbol(s, 16)}${esc([T.statOnTime, T.statLate, T.statSkipped, T.statMissed][i])}</span>`)
      .join("") + (data.days.some((day) => day.doses.some((d) => d.corrected)) ? this._correctedLegend() : "");
    return `${summary}<div class="rule"></div>
      <div class="grid">${columns}${this._weekdays(data)}${rows}</div>
      <div class="legend">${legend}</div>${this._insights(data)}`;
  }

  // --- Month ------------------------------------------------------------------------

  _monthView(data) {
    const t = data.totals;
    const third = data.current
      ? `<div class="tile"><b>${esc(T.days(data.streak.current))}</b><span>${esc(T.streak)}</span><span>${esc(T.best(data.streak.best))}</span></div>`
      : `<div class="tile"><b${t.missed ? ' class="c-missed"' : ""}>${t.missed}</b><span>${esc(T.missedDoses(t.missed))}</span></div>`;
    const tiles = t.due
      ? `<div class="tiles">
          <div class="tile"><b>${percent(t.taken_percent)}</b><span>${esc(T.taken)}</span></div>
          <div class="tile"><b class="c-ontime">${percent(t.on_time_percent)}</b><span>${esc(T.onTime)}</span></div>${third}</div>
        ${data.change ? `<div class="center">${this._pill(data.change.taken)}${esc(T.versus.month)}</div>` : ""}`
      : this._nothing();

    const lead = (parseDay(data.start).getUTCDay() + 6) % 7;
    const days = data.days
      .map((day, i) => {
        const future = day.date > data.today;
        const today = day.date === data.today;
        const dots =
          day.status === "taken" || day.status === "skipped"
            ? [day.late && "late", day.skipped && "skipped"].filter(Boolean)
            : [];
        const words = {
          taken: [T.dayTaken, day.late && T.dayLate, day.skipped && T.daySkipped]
            .filter((w, n, all) => w && (n || !all.slice(1).some(Boolean)))
            .join(", "),
          skipped: T.daySkipped,
          missed: T.dayMissed,
          open: future ? T.state.scheduled : T.dayOpen,
          none: T.dayNone,
        }[day.status];
        const label = `${this._date(day.date, { weekday: "long", day: "numeric", month: "long" })}: ${words}`;
        return `<button class="day ${day.status}${today ? " today" : ""}" data-action="day" data-value="${day.date}" aria-label="${esc(label)}"${
          i ? "" : ` style="grid-column-start:${lead + 1}"`
        }${future ? " disabled" : ""}>${Number(day.date.slice(8))}${
          dots.length ? `<span class="dots">${dots.map((d) => `<i class="dot ${d}"></i>`).join("")}</span>` : ""
        }</button>`;
      })
      .join("");
    // Weekday letters from any Monday to Sunday.
    const letters = [...Array(7).keys()]
      .map((i) => `<span class="wd" aria-hidden="true">${esc(this._date(`2026-06-0${i + 1}`, { weekday: "narrow" }))}</span>`)
      .join("");
    const legend = `<div class="legend">
      <span><i class="swatch"></i>${esc(T.dayTaken)}</span>
      <span><i class="swatch"><i class="dot late"></i></i>${esc(T.dayLate)}</span>
      <span><i class="swatch"><i class="dot skipped"></i></i>${esc(T.daySkipped)}</span>
      <span><i class="swatch missed"></i>${esc(T.dayMissed)}</span></div>`;
    const meds = data.by_medication.filter((m) => m.due);
    const perMedication = meds.length
      ? `<div class="rule"></div><div><h2>${esc(T.perMedication)}</h2><div class="meds">${meds
          .map(
            (m) => `<div><div class="line"><b>${esc(medName(m))}</b><span>${esc(T.medicationLine(m.taken_percent, m.due, m.missed))}</span></div>${this._bar(m, true)}</div>`,
          )
          .join("")}</div></div>`
      : "";
    return `${tiles}<div class="cal">${letters}${days}</div>${legend}${perMedication}${this._insights(data)}`;
  }

  // --- When you took it ----------------------------------------------------------------

  _timingView(data) {
    const slots = data.slots.filter((s) => s.due);
    if (!slots.length) return this._nothing();
    const keyOf = (s) => `${s.medication_id} ${s.time}`;
    const chosen = slots.find((s) => keyOf(s) === this._slot);
    const key = chosen ? keyOf(chosen) : "";
    const chip = (value, label) =>
      `<button data-action="slot" data-value="${esc(value)}" aria-pressed="${value === key}">${esc(label)}</button>`;
    const chips =
      slots.length > 1
        ? `<div class="chips">${chip("", T.all)}${slots.map((s) => chip(keyOf(s), `${medName(s)} \u00b7 ${s.time}`)).join("")}</div>`
        : "";
    const doses = data.days.flatMap((day, i) =>
      day.doses.filter((d) => !key || keyOf(d) === key).map((d) => ({ ...d, day: i, date: day.date })),
    );
    const t = chosen || data.totals;

    const missed = doses.filter((d) => d.state === "missed");
    const late = doses.filter((d) => d.state === "taken_late");
    const some = (list, options) => {
      const labels = [...new Set(list.map((d) => this._date(d.date, options)))];
      return labels.length > 3 ? T.onDays(new Set(list.map((d) => d.date)).size) : labels.join(", ");
    };
    const tile = (value, cls, label, detail) =>
      `<div class="tile"><b${cls ? ` class="${cls}"` : ""}>${esc(value)}</b><span>${esc(label)}</span>${detail ? `<span>${esc(detail)}</span>` : ""}</div>`;
    const tiles = `<div class="tiles">
      ${tile(t.typical_delay == null ? "\u2013" : T.minutes(t.typical_delay), "", T.typicalDelay)}
      ${tile(late.length, late.length ? "c-late" : "", T.late, some(late, { weekday: "short" }))}
      ${tile(missed.length, missed.length ? "c-missed" : "", T.missed, some(missed, { day: "numeric", month: "short" }))}</div>`;

    const times = data.by_time.filter((x) => x.on_time_percent != null);
    const lowest = Math.min(...times.map((x) => x.on_time_percent));
    const bars =
      times.length > 1
        ? `<div class="rule"></div><div><h2>${esc(T.byTime)}</h2><div class="times">${times
            .map((x) => {
              const weak = x.on_time_percent === lowest && lowest < 80;
              return `<span>${esc(x.time)}</span><div class="bar thin" aria-hidden="true"><i class="bg-${weak ? "late" : "ontime"}" style="width:${x.on_time_percent}%"></i></div><b>${percent(x.on_time_percent)}</b>`;
            })
            .join("")}</div></div>`
        : "";
    const legend = doses.some((d) => d.corrected && d.state !== "skipped")
      ? `<div class="legend">${this._correctedLegend()}</div>`
      : "";
    return `${chips}${this._chart(data, doses, chosen, slots)}${legend}${tiles}${bars}${this._insights(data)}`;
  }

  /** Dots: days from left to right, minutes after the scheduled time upwards. */
  _chart(data, doses, chosen, slots) {
    const [W, H, left, right, top, band, bottom] = [342, 236, 46, 4, 4, 28, 20];
    const taken = doses.filter((d) => d.minutes != null);
    const minutes = taken.map((d) => d.minutes);
    // Whole hours that fit the doses: at least 1, at most 4 up and 2 down.
    const up = Math.min(4, Math.max(1, Math.ceil(Math.max(0, ...minutes) / 60)));
    const down = Math.min(2, Math.ceil(Math.max(0, ...minutes.map((m) => -m - 5)) / 60));
    const plotTop = top + band + 8;
    const plotBottom = H - bottom - 8;
    const y = (m) => plotBottom - ((Math.min(Math.max(m, -down * 60 - 5), up * 60) + down * 60) / ((up + down) * 60)) * (plotBottom - plotTop);
    const step = (W - left - right) / data.days.length;
    const x = (i) => left + step * (i + 0.5);

    const clock = (h) => {
      const [hour, minute] = chosen.time.split(":").map(Number);
      return `${String((hour + h + 24) % 24).padStart(2, "0")}:${String(minute).padStart(2, "0")}`;
    };
    const axis = [...Array(up + down + 1).keys()]
      .map((n) => n - down)
      .map((h) => {
        const label = chosen ? clock(h) : h === 0 ? T.atTime : h > 0 ? T.plusHours(h) : T.minusHours(-h);
        return `<line class="gridline" x1="${left}" x2="${W - right}" y1="${y(h * 60)}" y2="${y(h * 60)}"/><text x="0" y="${y(h * 60) + 4}">${esc(label)}</text>`;
      })
      .join("");
    // One "marked missed" line only when it is the same for every dose shown.
    const limits = new Set((chosen ? [chosen] : slots).map((s) => s.missed_after));
    const [limit] = limits;
    const reminders =
      limits.size === 1 && limit && limit <= up * 60
        ? `<rect class="band" x="${left}" width="${W - left - right}" y="${y(limit)}" height="${y(0) - y(limit)}"/>
           <line class="limit" x1="${left}" x2="${W - right}" y1="${y(limit)}" y2="${y(limit)}"/>
           <text class="miss" x="${W - right - 2}" y="${y(limit) - 5}" text-anchor="end">${esc(T.markedMissed)}</text>`
        : "";
    // Doses at about the same height on one day stand next to each other.
    const size = chosen || slots.length === 1 ? 5.5 : 4;
    const placed = [];
    const spot = (d, cy, apart = size) => {
      const near = placed.filter((p) => p.day === d.day && Math.abs(p.cy - cy) < size * 1.5).length;
      placed.push({ day: d.day, cy });
      return x(d.day) + (near ? (near % 2 ? 1 : -1) * Math.ceil(near / 2) * apart : 0);
    };
    const title = (d, words) =>
      `<title>${esc(`${medName(d)} ${d.time}, ${this._date(d.date, { weekday: "short", day: "numeric", month: "short" })}: ${words}`)}</title>`;
    // A corrected dose: the same small mark as in the week grid.
    const marks = []; // drawn last, on top of every dot
    const mark = (d, cx, cy, r) =>
      d.corrected && marks.push(`<circle class="corrected" cx="${(cx + r * 0.85).toFixed(1)}" cy="${(cy - r * 0.85).toFixed(1)}" r="2.6"/>`);
    const words = (d, text) => (d.corrected ? `${text}, ${T.legendCorrected.toLowerCase()}` : text);
    const dots = doses
      .map((d) => {
        if (d.minutes != null) {
          const cy = y(d.minutes);
          const cx = spot(d, cy);
          mark(d, cx, cy, size);
          return `<circle class="halo f-${d.state === "taken" ? "ontime" : "late"}" cx="${cx.toFixed(1)}" cy="${cy.toFixed(1)}" r="${size}">${title(d, words(d, T.afterSchedule(d.minutes)))}</circle>`;
        }
        if (d.state !== "missed") return "";
        const cy = top + band / 2;
        const cx = spot(d, cy, 10);
        mark(d, cx, cy, 5);
        return `<circle class="ring" cx="${cx.toFixed(1)}" cy="${cy}" r="5">${title(d, words(d, T.missed))}</circle>`;
      })
      .join("");
    const labels = data.days
      .map((d, i) => {
        const weekend = [0, 6].includes(parseDay(d.date).getUTCDay());
        return `<text x="${x(i).toFixed(1)}" y="${H - 4}" text-anchor="middle"${weekend ? ' class="we"' : ""}>${Number(d.date.slice(8))}</text>`;
      })
      .join("");
    return `<svg class="chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(T.chart)}">
      <rect class="missband" x="${left}" width="${W - left - right}" y="${top}" height="${band}" rx="6"/>
      <text class="miss" x="0" y="${top + band / 2 + 4}">${esc(T.missedBand)}</text>
      ${reminders}${axis}${dots}${marks.join("")}${labels}</svg>`;
  }
}

class MedTrackHistoryCardEditor extends HTMLElement {
  setConfig(config) {
    this._config = { ...config };
    this._render();
  }

  set hass(hass) {
    this._hass = hass;
    this._render();
  }

  _render() {
    if (!this._hass || !this._config) return;
    if (!this._form) {
      this._form = document.createElement("ha-form");
      this._form.schema = [{ name: "entry_id", selector: { config_entry: { integration: DOMAIN } } }];
      this._form.computeLabel = () => T.editorHub;
      this._form.computeHelper = () => T.editorHubHelper;
      this._form.addEventListener("value-changed", (ev) => {
        const config = { ...this._config, ...ev.detail.value };
        if (!config.entry_id) delete config.entry_id;
        this._config = config;
        this.dispatchEvent(new CustomEvent("config-changed", { detail: { config }, bubbles: true, composed: true }));
      });
      const version = document.createElement("p");
      version.style.cssText = "margin: 12px 0 0; font-size: 12px; color: var(--secondary-text-color);";
      version.textContent = T.editorVersion(VERSION);
      this.append(this._form, version);
    }
    this._form.hass = this._hass;
    this._form.data = this._config;
  }
}

function defineCard() {
  if (customElements.get(CARD_TYPE)) return;
  customElements.define(CARD_TYPE, MedTrackHistoryCard);
  customElements.define(`${CARD_TYPE}-editor`, MedTrackHistoryCardEditor);
  window.customCards = window.customCards || [];
  window.customCards.push({
    type: CARD_TYPE,
    name: "MedTrack History",
    description: "How your doses went: per week, per month, and when you took them.",
    preview: true,
    documentationURL: "https://github.com/s-greg/ha-medtrack",
  });
  console.info(`%c MEDTRACK-HISTORY-CARD %c ${VERSION} `, "background:#1F5FD1;color:#fff", "");
}

// Define the card only once the frontend has registered its own elements; see
// the same function in medtrack-today-card.js for why.
const FRONTEND_WAIT_UNTIL = Date.now() + 15000;
(function defineWhenFrontendReady() {
  if (customElements.get("home-assistant") || Date.now() > FRONTEND_WAIT_UNTIL) defineCard();
  else setTimeout(defineWhenFrontendReady, 50);
})();
