/**
 * MedTrack History: how the doses of one MedTrack hub went, per week, per
 * month, and "When you took it" (the last 14 days).
 *
 * Served and loaded by the MedTrack integration itself (no build step, no
 * dependencies). All counting is done in Python: the card renders the
 * response of the `medtrack.get_adherence` action.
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
  editorHub: "MedTrack hub",
  editorHubHelper: "Optional when you have only one MedTrack hub.",
  editorVersion: (v) => `Card version ${v}`,
};

const ICONS = {
  left: '<path d="m15 5-7 7 7 7"/>',
  right: '<path d="m9 5 7 7-7 7"/>',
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

const symbol = (state, size = 26, label = "") =>
  `<svg class="symbol" width="${size}" height="${size}" viewBox="0 0 26 26" ${
    label ? `role="img" aria-label="${esc(label)}"` : 'aria-hidden="true"'
  }>${label ? `<title>${esc(label)}</title>` : ""}${SYMBOLS[state] || ""}</svg>`;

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
  .symbol { display: block; flex: none; }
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
  .chart .ring { fill: none; stroke: var(--mt-missed); stroke-width: 2; }
  .times { display: grid; grid-template-columns: auto 1fr auto; gap: 10px 12px; align-items: center; font-size: 13px; }
  .times b { font-weight: 600; text-align: right; }
  .empty { text-align: center; padding: 20px 8px 12px; }
  .empty strong { display: block; font-size: 16px; margin: 12px 0 4px; }
  .empty span { font-size: 14px; color: var(--secondary-text-color); }
  .empty .btn { margin-top: 12px; min-height: 44px; padding: 0 16px; border: 1px solid var(--divider-color); border-radius: 12px; background: none; font-weight: 500; }
  .empty .symbols { display: flex; justify-content: center; gap: 10px; }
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
    this.attachShadow({ mode: "open" });
    this.shadowRoot.innerHTML = `<style>${STYLE}</style><ha-card><div id="content"></div></ha-card>`;
    this._content = this.shadowRoot.getElementById("content");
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
      case "day": {
        // A day in the calendar opens its week.
        const today = parseDay(this._data.today);
        const monday = today - ((today.getUTCDay() + 6) % 7) * DAY_MS;
        this._view = "week";
        this._offset = Math.max(0, Math.ceil((monday - parseDay(value)) / (7 * DAY_MS)));
        this._load();
        break;
      }
      case "slot":
        this._slot = value;
        this._render();
        break;
      case "retry":
        this._load();
        break;
    }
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

  _weekdays(data, cls = "") {
    return data.days
      .slice(0, 7)
      .map((d) => {
        const today = cls && d.date === data.today ? " today" : "";
        return `<span class="wd${today}" aria-hidden="true">${esc(this._date(d.date, { weekday: "narrow" }))}</span>`;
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
    const rows = data.slots
      .map((slot) => {
        const name = medName(slot);
        const cells = data.days
          .map((day, i) => {
            const d = byKey.get(`${slot.medication_id} ${slot.time} ${i}`);
            if (!d) return '<div class="cell"></div>';
            const date = this._date(day.date, { weekday: "long", day: "numeric", month: "long" });
            return `<div class="cell">${symbol(d.state, 26, `${name} ${d.time}, ${date}: ${T.state[d.state]}`)}</div>`;
          })
          .join("");
        return `<div class="med"><b title="${esc(name)}">${esc(name)}</b><span>${esc(slot.time)}</span></div>${cells}`;
      })
      .join("");
    const legend = ["taken", "taken_late", "skipped", "missed"]
      .map((s, i) => `<span>${symbol(s, 16)}${esc([T.statOnTime, T.statLate, T.statSkipped, T.statMissed][i])}</span>`)
      .join("");
    return `${summary}<div class="rule"></div>
      <div class="grid"><span></span>${this._weekdays(data, "today")}${rows}</div>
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
    return `${chips}${this._chart(data, doses, chosen, slots)}${tiles}${bars}${this._insights(data)}`;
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
    const dots = doses
      .map((d) => {
        if (d.minutes != null) {
          const cy = y(d.minutes);
          return `<circle class="halo f-${d.state === "taken" ? "ontime" : "late"}" cx="${spot(d, cy).toFixed(1)}" cy="${cy.toFixed(1)}" r="${size}">${title(d, T.afterSchedule(d.minutes))}</circle>`;
        }
        if (d.state !== "missed") return "";
        const cy = top + band / 2;
        return `<circle class="ring" cx="${spot(d, cy, 10).toFixed(1)}" cy="${cy}" r="5">${title(d, T.missed)}</circle>`;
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
      ${reminders}${axis}${dots}${labels}</svg>`;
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
