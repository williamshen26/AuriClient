// Home issues: problems with the home (what guests report, and what the household adds), with photos and videos.
// Plan auri-home-issues-panel.md, Phase 1 (2026-12-21). The hub's side is issues_panel.py and issue_items.py.
// - auri-issues-panel: the sidebar page, for administrators only (frontend.py registers it so, and every command
//   behind it checks again);
// - auri-issues-card: the Home dashboard's card, showing the open items to administrators (nothing to anyone else,
//   nor when nothing is open).
// Photos are shrunk here before they go up (as the chat does); videos go up in pieces (Home Assistant takes at most
// 16 MB a request) and the hub re-encodes them.
// Phase 2, Fix for me: tick problems, check what Hey Auri gets (leave photos or videos out, the contact details and
// the address), send; then each problem shows its repair's status (the Repairs tab lists them), and the owner can
// cancel it before it's booked, say it's fixed, or reopen it. The hub's side is issue_repairs.py.

const AURI_ISSUES_WS = "hey_auri_client/issues";
const AURI_ISSUES_API = "/api/hey_auri_client/issues";
const AURI_ISSUES_PANEL = "/hey-auri-issues";
const AURI_ISSUES_PHOTO_SIDE = 2048;
const AURI_ISSUES_PHOTO_QUALITY = 0.85;
const AURI_ISSUES_TEXT = {
  title: "Home issues",
  add: "Add",
  addTitle: "A problem with the home",
  summary: "What's wrong",
  room: "Room",
  note: "Details (optional)",
  save: "Save",
  cancel: "Cancel",
  back: "Back",
  open: "Open Home issues",
  empty: "Nothing to fix. Problems guests report, and ones you add here, show up here.",
  fixed: (n) => `Fixed (${n})`,
  markFixed: "Mark fixed",
  reopen: "Reopen",
  delete: "Delete",
  deleteItem: "Delete this item",
  deleteSure: "Delete it with its photos and videos?",
  yes: "Yes, delete",
  no: "Keep it",
  addMedia: "Add photo or video",
  addNote: "Add a note",
  notes: "Notes",
  media: "Photos and videos",
  noMedia: "No photos or videos yet.",
  preparing: "Preparing video…",
  failed: "This video couldn't be read",
  cut: (s) => `Cut to the first ${s} seconds`,
  uploading: (name, pct) => `Sending ${name}: ${pct}%`,
  fromGuest: "From the guests",
  notReady: "Home issues isn't ready yet.",
  uploadFailed: (name, why) => `${name} wasn't added: ${why}`,
  tooBig: (mb) => `it's over ${mb} MB`,
  tooMany: "the item has as many photos and videos as it can take",
  notPicture: "that file isn't a photo the hub can read",
  openItems: (n) => (n === 1 ? "1 to fix" : `${n} to fix`),
  // Fix for me (issue_repairs.py on the hub).
  fixForMe: "Fix for me",
  tabIssues: "Issues",
  tabRepairs: "Repairs",
  noRepairs: "Nothing has been sent to be fixed yet. Press Fix for me and pick the problems.",
  pickHint: "Pick the problems Hey Auri should get fixed.",
  next: (n) => `Next (${n})`,
  fixIntro: "Hey Auri finds a repair company for these. The company contacts you to quote and book a time.",
  skipHint: "Tap a photo or video to leave it out.",
  left: "Left out",
  yourDetails: "How the repair company reaches you",
  name: "Your name",
  phone: "Phone",
  email: "Email",
  address: "Address of the home",
  consent:
    "Hey Auri's staff and the repair company you're matched with will see these problems, the photos and videos " +
    "left in, and these contact details. Who reported a problem, and when, stays on your hub.",
  send: "Send to Hey Auri",
  sending: "Sending… photos and videos can take a minute.",
  sent: "Sent. Hey Auri will find someone and let you know.",
  sentSome: (missing) =>
    `Sent, but ${missing === 1 ? "1 photo or video" : `${missing} photos or videos`} didn't go up. Hey Auri may ask for ${missing === 1 ? "it" : "them"}.`,
  needDetails: "Your name, a phone or email, and the address are needed.",
  nothingToSend: "These problems are fixed or already being fixed.",
  repair: "Repair",
  cancelRepair: "Cancel the repair",
  itsFixed: "It's fixed",
  reopenRepair: "Reopen the repair",
  finished: (n) => `Finished (${n})`,
  by: { owner: "You", staff: "Hey Auri", company: "The repair company" },
};

const AURI_REPAIR_ACTIVE = ["pending", "approved", "scheduled", "in_progress"];

// One change in a repair's history: when, who, and what.
function auriIssuesHistoryLine(entry, first, company) {
  const by = entry.by === "company" ? company || AURI_ISSUES_TEXT.by.company : AURI_ISSUES_TEXT.by[entry.by] || AURI_ISSUES_TEXT.by.staff;
  const owner = entry.by === "owner";
  const what = {
    pending: owner && !first ? "Reopened" : "Sent to Hey Auri",
    approved: owner ? "Reopened" : "Sent to a repair company",
    scheduled: `Booked for ${auriIssuesWhen(entry.scheduled_for)}`,
    in_progress: "Started",
    resolved: owner ? "Marked fixed" : "Fixed",
    cancelled: "Cancelled",
  }[entry.status] || entry.status;
  return `${auriIssuesWhen(entry.at)} · ${by}: ${what}${entry.note ? ` (${entry.note})` : ""}`;
}

function auriIssuesWhen(iso) {
  const date = iso ? new Date(iso) : null;
  if (!date || Number.isNaN(date.getTime())) {
    return "";
  }
  return date.toLocaleString(undefined, { weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
}

// A repair's status in a few words: the chip on a problem, and the repair card's first line.
function auriIssuesRepairLabel(repair) {
  const company = repair?.company?.name;
  return {
    pending: "Waiting for Hey Auri",
    approved: company ? `${company} will contact you` : "Sent to a repair company",
    scheduled: `Booked ${auriIssuesWhen(repair?.scheduled_for)}`,
    in_progress: "Being fixed",
    resolved: "Fixed",
    cancelled: "Repair cancelled",
  }[repair?.status] || "";
}

function auriIssuesEl(tag, attrs = {}, ...children) {
  const element = document.createElement(tag);
  for (const [name, value] of Object.entries(attrs)) {
    if (value === undefined || value === null || value === false) {
      continue;
    }
    if (name === "class") {
      element.className = value;
    } else if (name.startsWith("on") && typeof value === "function") {
      element.addEventListener(name.slice(2), value);
    } else if (name === "text") {
      element.textContent = value;
    } else {
      element.setAttribute(name, value === true ? "" : value);
    }
  }
  for (const child of children.flat()) {
    if (child !== undefined && child !== null && child !== false) {
      element.append(child instanceof Node ? child : document.createTextNode(String(child)));
    }
  }
  return element;
}

function auriIssuesIcon(icon) {
  const element = document.createElement("ha-icon");
  element.setAttribute("icon", icon);
  return element;
}

function auriIssuesToast(from, message) {
  from.dispatchEvent(new CustomEvent("hass-notification", { detail: { message }, bubbles: true, composed: true }));
}

function auriIssuesNavigate(from, path) {
  history.pushState(null, "", path);
  window.dispatchEvent(new CustomEvent("location-changed", { detail: { replace: false } }));
}

function auriIssuesDate(iso) {
  const date = iso ? new Date(iso) : null;
  if (!date || Number.isNaN(date.getTime())) {
    return "";
  }
  return date.toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" });
}

// A photo as the hub gets it: a JPEG at most AURI_ISSUES_PHOTO_SIDE across, drawn upright, on white. A file the
// browser can't draw (HEIC in some browsers) goes as it is, and the hub says whether it can read it.
async function auriIssuesShrink(file) {
  try {
    const bitmap = await createImageBitmap(file, { imageOrientation: "from-image" });
    const scale = Math.min(1, AURI_ISSUES_PHOTO_SIDE / Math.max(bitmap.width, bitmap.height));
    const width = Math.max(1, Math.round(bitmap.width * scale));
    const height = Math.max(1, Math.round(bitmap.height * scale));
    const canvas = document.createElement("canvas");
    canvas.width = width;
    canvas.height = height;
    const context = canvas.getContext("2d");
    context.fillStyle = "#fff";
    context.fillRect(0, 0, width, height);
    context.drawImage(bitmap, 0, 0, width, height);
    bitmap.close?.();
    const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", AURI_ISSUES_PHOTO_QUALITY));
    return blob || file;
  } catch (err) {
    return file;
  }
}

function auriIssuesWhy(code, limits) {
  const mb = (bytes) => Math.round((bytes || 0) / (1024 * 1024));
  return {
    too_large: AURI_ISSUES_TEXT.tooBig(mb(code === "too_large_video" ? limits?.video_bytes : limits?.photo_bytes)),
    too_large_video: AURI_ISSUES_TEXT.tooBig(mb(limits?.video_bytes)),
    too_many: AURI_ISSUES_TEXT.tooMany,
    not_a_picture: AURI_ISSUES_TEXT.notPicture,
  }[code] || code || "it couldn't be sent";
}

// The items, as the hub sends them (one subscription per element, kept across reconnects by Home Assistant).
class AuriIssuesSource {
  constructor(onChange) {
    this._onChange = onChange;
    this.items = null;
    this.limits = {};
  }

  async attach(hass) {
    if (this._subscribed || !hass?.connection) {
      return;
    }
    this._subscribed = true;
    try {
      this._unsubscribe = await hass.connection.subscribeMessage(
        (message) => {
          this.items = message.items || [];
          this.limits = message.limits || {};
          this._onChange();
        },
        { type: `${AURI_ISSUES_WS}/subscribe` }
      );
    } catch (err) {
      this._subscribed = false;
      this.error = err?.message || String(err);
      this._onChange();
    }
  }

  detach() {
    this._unsubscribe?.();
    this._unsubscribe = null;
    this._subscribed = false;
  }
}

const AURI_ISSUES_STYLE = `
  :host {
    --auri-inset-top: var(--safe-area-inset-top, env(safe-area-inset-top, 0px));
    --auri-inset-bottom: var(--safe-area-inset-bottom, env(safe-area-inset-bottom, 0px));
    --auri-inset-left: var(--safe-area-content-inset-left, var(--safe-area-inset-left, env(safe-area-inset-left, 0px)));
    --auri-inset-right: var(--safe-area-content-inset-right, var(--safe-area-inset-right, env(safe-area-inset-right, 0px)));
    display: flex;
    flex-direction: column;
    height: 100vh;
    height: 100dvh;
    background: var(--primary-background-color);
    color: var(--primary-text-color);
  }
  .toolbar {
    flex: 0 0 auto;
    display: flex;
    align-items: center;
    gap: 4px;
    height: var(--header-height, 56px);
    padding: var(--auri-inset-top) calc(8px + var(--auri-inset-right)) 0 calc(4px + var(--auri-inset-left));
    background: var(--app-header-background-color, var(--primary-color));
    color: var(--app-header-text-color, var(--text-primary-color, #fff));
    border-bottom: var(--app-header-border-bottom, none);
    box-sizing: content-box;
  }
  .title { flex: 1 1 auto; margin-left: 12px; font-size: 20px; font-weight: 400; }
  .tool {
    border: none; background: transparent; color: inherit; font: inherit; font-size: 14px; display: flex;
    align-items: center; gap: 6px; padding: 8px 12px; border-radius: 18px; cursor: pointer;
  }
  .tool:hover { background: rgba(255, 255, 255, 0.12); }
  .body {
    flex: 1 1 auto; overflow-y: auto; padding: 16px calc(16px + var(--auri-inset-right)) calc(24px + var(--auri-inset-bottom))
      calc(16px + var(--auri-inset-left));
  }
  .page { max-width: 900px; margin: 0 auto; display: flex; flex-direction: column; gap: 12px; }
  .card {
    background: var(--card-background-color, #fff); border-radius: var(--ha-card-border-radius, 12px);
    box-shadow: var(--ha-card-box-shadow, none); border: var(--ha-card-border-width, 1px) solid var(--divider-color);
    padding: 12px 16px;
  }
  .item { cursor: pointer; display: flex; gap: 12px; align-items: flex-start; }
  .item.done { opacity: 0.6; }
  .item .text { flex: 1 1 auto; min-width: 0; }
  .summary { font-size: 16px; font-weight: 500; }
  .meta { color: var(--secondary-text-color); font-size: 13px; margin-top: 2px; }
  .chip {
    display: inline-block; font-size: 12px; padding: 1px 8px; border-radius: 10px; margin-right: 6px;
    background: var(--secondary-background-color); color: var(--secondary-text-color);
  }
  .thumbs { display: flex; gap: 4px; flex: 0 0 auto; }
  .thumbs img { width: 48px; height: 48px; object-fit: cover; border-radius: 6px; background: var(--secondary-background-color); }
  .more { font-size: 12px; color: var(--secondary-text-color); align-self: center; }
  .empty { color: var(--secondary-text-color); text-align: center; padding: 32px 8px; }
  .section { margin: 8px 0 0; font-size: 14px; color: var(--secondary-text-color); background: none; border: none;
    cursor: pointer; padding: 4px 0; text-align: left; }
  label { display: block; font-size: 13px; color: var(--secondary-text-color); margin: 8px 0 4px; }
  input, textarea {
    width: 100%; box-sizing: border-box; font: inherit; font-size: 16px; padding: 8px 10px; border-radius: 8px;
    border: 1px solid var(--divider-color); background: var(--card-background-color, #fff); color: var(--primary-text-color);
  }
  textarea { min-height: 64px; resize: vertical; }
  .row { display: flex; gap: 8px; flex-wrap: wrap; margin-top: 12px; align-items: center; }
  .button {
    border: none; border-radius: 18px; padding: 8px 16px; font: inherit; font-size: 14px; cursor: pointer;
    background: var(--primary-color); color: var(--text-primary-color, #fff); display: inline-flex; gap: 6px; align-items: center;
  }
  .button.plain { background: var(--secondary-background-color); color: var(--primary-text-color); }
  .button:disabled { opacity: 0.45; cursor: default; }
  .button.danger { background: var(--error-color, #db4437); }
  .notes { margin: 0; padding-left: 18px; }
  .notes li { margin: 4px 0; }
  .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(140px, 1fr)); gap: 8px; margin-top: 8px; }
  .grid.small { grid-template-columns: repeat(auto-fill, minmax(88px, 1fr)); }
  .tile {
    position: relative; aspect-ratio: 1; border-radius: 8px; overflow: hidden; background: var(--secondary-background-color);
    display: flex; align-items: center; justify-content: center; text-align: center; font-size: 13px;
    color: var(--secondary-text-color); cursor: pointer;
  }
  .tile img { width: 100%; height: 100%; object-fit: cover; }
  .tile .play { position: absolute; color: #fff; filter: drop-shadow(0 0 4px rgba(0, 0, 0, 0.7)); --mdc-icon-size: 40px; }
  .tile .badge {
    position: absolute; left: 6px; bottom: 6px; font-size: 11px; padding: 1px 6px; border-radius: 8px;
    background: rgba(0, 0, 0, 0.55); color: #fff;
  }
  .tile .remove {
    position: absolute; top: 4px; right: 4px; border: none; border-radius: 50%; width: 28px; height: 28px;
    background: rgba(0, 0, 0, 0.55); color: #fff; cursor: pointer; display: flex; align-items: center; justify-content: center;
    --mdc-icon-size: 18px;
  }
  .progress { font-size: 13px; color: var(--secondary-text-color); }
  .viewer {
    position: fixed; inset: 0; background: rgba(0, 0, 0, 0.9); z-index: 10; display: flex; align-items: center;
    justify-content: center; padding: calc(16px + var(--auri-inset-top)) 16px calc(16px + var(--auri-inset-bottom));
  }
  .viewer img, .viewer video { max-width: 100%; max-height: 100%; border-radius: 8px; }
  .viewer .close {
    position: absolute; top: calc(12px + var(--auri-inset-top)); right: 12px; border: none; border-radius: 50%;
    width: 40px; height: 40px; background: rgba(255, 255, 255, 0.15); color: #fff; cursor: pointer;
  }
  .sure { color: var(--error-color, #db4437); font-size: 14px; }
  .tabs { display: flex; gap: 6px; }
  .tab {
    border: 1px solid var(--divider-color); background: var(--card-background-color, #fff); color: var(--primary-text-color);
    border-radius: 16px; padding: 6px 14px; font: inherit; font-size: 14px; cursor: pointer;
  }
  .tab[aria-pressed="true"] { background: var(--primary-color); color: var(--text-primary-color, #fff); border-color: var(--primary-color); }
  .pick { width: 22px; height: 22px; margin: 2px 0 0; flex: 0 0 auto; accent-color: var(--primary-color); }
  .item.off { opacity: 0.45; cursor: default; }
  .hint { color: var(--secondary-text-color); font-size: 14px; }
  .bar {
    position: sticky; bottom: 0; display: flex; gap: 8px; justify-content: flex-end; padding: 12px 0 0;
    background: linear-gradient(transparent, var(--primary-background-color) 30%);
  }
  .chip.repair { background: #e3f2fd; color: #0d47a1; }
  .chip.repair.pending { background: #fff3e0; color: #8a4b00; }
  .chip.repair.scheduled, .chip.repair.in_progress { background: #e8f5e9; color: #1b5e20; }
  .chip.repair.resolved { background: #e8f5e9; color: #1b5e20; }
  .chip.repair.cancelled { background: var(--secondary-background-color); color: var(--secondary-text-color); }
  .tile.skipped img { opacity: 0.3; }
  .tile.skipped .badge { background: var(--error-color, #db4437); }
  .history { margin: 8px 0 0; padding-left: 18px; color: var(--secondary-text-color); font-size: 14px; }
  .history li { margin: 3px 0; }
  .status { font-size: 16px; font-weight: 500; margin-top: 4px; }
  .consent { display: flex; gap: 10px; align-items: flex-start; margin-top: 12px; font-size: 14px; }
  .consent input { width: 20px; height: 20px; flex: 0 0 auto; margin: 2px 0 0; }
  a.phone { color: var(--primary-color); }
`;

// The sidebar page.
class AuriIssuesPanel extends HTMLElement {
  constructor() {
    super();
    this._source = new AuriIssuesSource(() => this._render());
    this._uploads = new Map(); // id -> {itemId, text, el}: shown while a file goes up
    this._showDone = false;
    this._adding = false;
    this._confirm = null; // what's waiting for "Yes, delete": "item" or an attachment id
    // What's typed and not saved yet, by field: the page redraws when an item changes, and must not lose it.
    this._drafts = {};
    this._focusNext = null;
    // Fix for me: the list's tab, picking problems, and the confirm screen ({ids, skip, sending}).
    this._tab = "issues";
    this._showFinished = false;
    this._picking = false;
    this._picked = new Set();
    this._fix = null;
    this._busy = false; // a repair change on its way to Hey Auri
    const root = this.attachShadow({ mode: "open" });
    const style = document.createElement("style");
    style.textContent = AURI_ISSUES_STYLE;
    this._menu = document.createElement("ha-menu-button");
    this._title = auriIssuesEl("div", { class: "title", text: AURI_ISSUES_TEXT.title });
    this._tools = auriIssuesEl("div", { class: "row", style: "margin:0;flex-wrap:nowrap" });
    const toolbar = auriIssuesEl("div", { class: "toolbar" }, this._menu, this._title, this._tools);
    this._body = auriIssuesEl("div", { class: "body" });
    this._file = auriIssuesEl("input", { type: "file", accept: "image/*,video/*", multiple: true, hidden: true });
    this._file.addEventListener("change", () => this._sendFiles([...this._file.files]));
    this._viewer = null;
    root.append(style, toolbar, this._body, this._file);
  }

  set hass(hass) {
    this._hass = hass;
    this._menu.hass = hass;
    this._source.attach(hass);
  }

  set narrow(narrow) {
    this._menu.narrow = narrow;
  }

  set panel(panel) {
    this._panel = panel;
  }

  // The item open in the page: /hey-auri-issues/<id> (the card links straight to one).
  set route(route) {
    const id = String(route?.path || "").replace(/^\//, "").split("/")[0] || null;
    if (id !== this._itemId) {
      this._itemId = id;
      this._confirm = null;
      // The browser's back button leaves picking and the confirm screen too (not while sending).
      if (!this._fix?.sending) {
        this._fix = null;
        this._picking = false;
        this._picked.clear();
      }
      this._render();
    }
  }

  connectedCallback() {
    this._source.attach(this._hass);
    this._render();
  }

  disconnectedCallback() {
    this._source.detach();
  }

  _open(id) {
    auriIssuesNavigate(this, id ? `${AURI_ISSUES_PANEL}/${id}` : AURI_ISSUES_PANEL);
  }

  // A command's answer, or false when it failed (said in a toast). Some commands answer null when they worked.
  async _ws(message) {
    try {
      return await this._hass.callWS(message);
    } catch (err) {
      auriIssuesToast(this, err?.message || String(err));
      return false;
    }
  }

  // Open, and not already being fixed: Fix for me can send it.
  _canFix(item) {
    return !item.done && !AURI_REPAIR_ACTIVE.includes(item.repair?.status);
  }

  // A text field that keeps what's typed in it across redraws.
  _field(tag, field, attrs, initial) {
    const element = auriIssuesEl(tag, { ...attrs, "data-field": field });
    element.value = field in this._drafts ? this._drafts[field] : initial || "";
    element.addEventListener("input", () => {
      this._drafts[field] = element.value;
    });
    return element;
  }

  _forget(...fields) {
    for (const field of fields) {
      delete this._drafts[field];
    }
  }

  _render() {
    // The field being typed in keeps its focus and caret through the redraw.
    const active = this.shadowRoot.activeElement;
    const focused = this._focusNext || active?.dataset?.field || null;
    const caret = !this._focusNext && active && "selectionStart" in active ? [active.selectionStart, active.selectionEnd] : null;
    this._focusNext = null;
    this._draw();
    const again = focused ? this.shadowRoot.querySelector(`[data-field="${focused}"]`) : null;
    if (again) {
      again.focus();
      if (caret) {
        try {
          again.setSelectionRange(...caret);
        } catch (err) {
          // Not a text field.
        }
      }
    }
  }

  _draw() {
    const items = this._source.items;
    const item = items && this._itemId ? items.find((x) => x.id === this._itemId) : null;
    const tool = (icon, text, onclick) => auriIssuesEl("button", { class: "tool", type: "button", onclick }, auriIssuesIcon(icon), text);
    let tools;
    if (this._fix) {
      tools = this._fix.sending ? [] : [tool("mdi:arrow-left", AURI_ISSUES_TEXT.back, () => { this._fix = null; this._render(); })];
    } else if (item) {
      tools = [tool("mdi:arrow-left", AURI_ISSUES_TEXT.back, () => this._open(null))];
    } else if (this._picking) {
      tools = [tool("mdi:close", AURI_ISSUES_TEXT.cancel, () => this._stopPicking())];
    } else {
      tools = [tool("mdi:plus", AURI_ISSUES_TEXT.add, () => { this._adding = true; this._tab = "issues"; this._focusNext = "add-summary"; this._render(); })];
    }
    this._tools.replaceChildren(...tools);
    const page = auriIssuesEl("div", { class: "page" });
    if (!items) {
      page.append(auriIssuesEl("div", { class: "empty", text: this._source.error || AURI_ISSUES_TEXT.notReady }));
    } else if (this._fix) {
      page.append(...this._renderFix(items));
    } else if (item) {
      page.append(...this._renderItem(item));
    } else {
      if (this._adding && !this._picking) {
        page.append(this._renderAdd());
      }
      page.append(...this._renderList(items));
    }
    this._body.replaceChildren(page);
  }

  _stopPicking() {
    this._picking = false;
    this._picked.clear();
    this._render();
  }

  _renderAdd() {
    const summary = this._field("input", "add-summary", { type: "text", maxlength: "100", "aria-label": AURI_ISSUES_TEXT.summary });
    const room = this._field("input", "add-room", { type: "text", maxlength: "40", "aria-label": AURI_ISSUES_TEXT.room });
    const note = this._field("textarea", "add-note", { maxlength: "500", "aria-label": AURI_ISSUES_TEXT.note });
    const save = async () => {
      if (!summary.value.trim()) {
        summary.focus();
        return;
      }
      const result = await this._ws({ type: `${AURI_ISSUES_WS}/add`, summary: summary.value, room: room.value, note: note.value });
      if (result) {
        this._adding = false;
        this._forget("add-summary", "add-room", "add-note");
        this._open(result.item_id);
      }
    };
    return auriIssuesEl(
      "div",
      { class: "card" },
      auriIssuesEl("div", { class: "summary", text: AURI_ISSUES_TEXT.addTitle }),
      auriIssuesEl("label", { text: AURI_ISSUES_TEXT.summary }), summary,
      auriIssuesEl("label", { text: AURI_ISSUES_TEXT.room }), room,
      auriIssuesEl("label", { text: AURI_ISSUES_TEXT.note }), note,
      auriIssuesEl(
        "div",
        { class: "row" },
        auriIssuesEl("button", { class: "button", type: "button", onclick: save, text: AURI_ISSUES_TEXT.save }),
        auriIssuesEl("button", { class: "button plain", type: "button", text: AURI_ISSUES_TEXT.cancel,
          onclick: () => { this._adding = false; this._forget("add-summary", "add-room", "add-note"); this._render(); } })
      )
    );
  }

  _renderList(items) {
    const open = items.filter((x) => !x.done).sort((a, b) => (b.created_at || "").localeCompare(a.created_at || ""));
    const out = [];
    if (this._picking) {
      // Fix for me, step 1: tick the problems. One that's being fixed already can't be ticked.
      out.push(auriIssuesEl("div", { class: "hint", text: AURI_ISSUES_TEXT.pickHint }));
      out.push(...open.map((x) => this._renderRow(x)));
      const count = [...this._picked].filter((id) => open.some((x) => x.id === id && this._canFix(x))).length;
      out.push(auriIssuesEl("div", { class: "bar" },
        auriIssuesEl("button", { class: "button plain", type: "button", text: AURI_ISSUES_TEXT.cancel, onclick: () => this._stopPicking() }),
        auriIssuesEl("button", { class: "button", type: "button", text: AURI_ISSUES_TEXT.next(count), disabled: !count,
          onclick: () => this._startFix([...this._picked]) })));
      return out;
    }
    const tab = (name, text) => auriIssuesEl("button", { class: "tab", type: "button", "aria-pressed": String(this._tab === name), text,
      onclick: () => { this._tab = name; this._render(); } });
    out.push(auriIssuesEl("div", { class: "row", style: "margin:0" },
      auriIssuesEl("div", { class: "tabs", style: "flex:1 1 auto" }, tab("issues", AURI_ISSUES_TEXT.tabIssues), tab("repairs", AURI_ISSUES_TEXT.tabRepairs)),
      open.some((x) => this._canFix(x))
        ? auriIssuesEl("button", { class: "button", type: "button",
            onclick: () => { this._picking = true; this._adding = false; this._tab = "issues"; this._picked.clear(); this._render(); } },
            auriIssuesIcon("mdi:hammer-wrench"), AURI_ISSUES_TEXT.fixForMe)
        : null));
    if (this._tab === "repairs") {
      return out.concat(this._renderRepairs(items));
    }
    const done = items.filter((x) => x.done).sort((a, b) => (b.done_at || "").localeCompare(a.done_at || ""));
    if (!open.length && !this._adding) {
      out.push(auriIssuesEl("div", { class: "empty", text: AURI_ISSUES_TEXT.empty }));
    }
    out.push(...open.map((x) => this._renderRow(x)));
    if (done.length) {
      out.push(auriIssuesEl("button", { class: "section", type: "button", onclick: () => { this._showDone = !this._showDone; this._render(); } },
        auriIssuesIcon(this._showDone ? "mdi:chevron-down" : "mdi:chevron-right"), AURI_ISSUES_TEXT.fixed(done.length)));
      if (this._showDone) {
        out.push(...done.map((x) => this._renderRow(x)));
      }
    }
    return out;
  }

  // The Repairs tab: what was sent to be fixed, the ones still going first.
  _renderRepairs(items) {
    const sent = items.filter((x) => x.repair);
    if (!sent.length) {
      return [auriIssuesEl("div", { class: "empty", text: AURI_ISSUES_TEXT.noRepairs })];
    }
    const last = (x) => (x.repair.history || []).slice(-1)[0]?.at || x.repair.sent_at || "";
    const going = sent.filter((x) => AURI_REPAIR_ACTIVE.includes(x.repair.status)).sort((a, b) => last(b).localeCompare(last(a)));
    const finished = sent.filter((x) => !AURI_REPAIR_ACTIVE.includes(x.repair.status)).sort((a, b) => last(b).localeCompare(last(a)));
    const out = going.map((x) => this._renderRow(x));
    if (finished.length) {
      out.push(auriIssuesEl("button", { class: "section", type: "button", onclick: () => { this._showFinished = !this._showFinished; this._render(); } },
        auriIssuesIcon(this._showFinished || !going.length ? "mdi:chevron-down" : "mdi:chevron-right"), AURI_ISSUES_TEXT.finished(finished.length)));
      if (this._showFinished || !going.length) {
        out.push(...finished.map((x) => this._renderRow(x)));
      }
    }
    return out;
  }

  _renderRow(item) {
    const ready = item.attachments.filter((a) => a.thumb);
    const first = item.notes[0] || "";
    const picking = this._picking;
    const can = this._canFix(item);
    const picked = can && this._picked.has(item.id);
    const activate = () => {
      if (!picking) {
        this._open(item.id);
      } else if (can) {
        picked ? this._picked.delete(item.id) : this._picked.add(item.id);
        this._render();
      }
    };
    return auriIssuesEl(
      "div",
      { class: `card item${item.done ? " done" : ""}${picking && !can ? " off" : ""}`, role: picking ? "checkbox" : "button",
        "aria-checked": picking ? String(picked) : null, "aria-disabled": picking && !can ? "true" : null, tabindex: "0",
        onclick: activate, onkeydown: (event) => { if (event.key === "Enter" || (picking && event.key === " ")) { event.preventDefault(); activate(); } } },
      picking ? auriIssuesEl("input", { class: "pick", type: "checkbox", checked: picked, disabled: !can, tabindex: "-1", "aria-hidden": "true" }) : null,
      auriIssuesEl(
        "div",
        { class: "text" },
        auriIssuesEl("div", { class: "summary", text: item.summary }),
        auriIssuesEl("div", { class: "meta" },
          item.repair ? auriIssuesEl("span", { class: `chip repair ${item.repair.status}`, text: auriIssuesRepairLabel(item.repair) }) : null,
          item.room ? auriIssuesEl("span", { class: "chip", text: item.room }) : null,
          first || auriIssuesDate(item.created_at))
      ),
      ready.length
        ? auriIssuesEl("div", { class: "thumbs" },
            ...ready.slice(0, 3).map((a) => auriIssuesEl("img", { src: a.thumb, alt: "", loading: "lazy" })),
            ready.length > 3 ? auriIssuesEl("span", { class: "more", text: `+${ready.length - 3}` }) : null)
        : null
    );
  }

  // Fix for me, step 2: the confirm screen. What Hey Auri gets: each problem's words and room, the details that
  // aren't about who reported it (the hub's issue_repairs.shared_details), the photos and videos left in, and how
  // the repair company reaches the owner.
  async _startFix(ids) {
    this._fix = { ids: [...new Set(ids)], skip: new Set(), sending: false, consent: false };
    this._render();
    const defaults = await this._ws({ type: `${AURI_ISSUES_WS}/repair_defaults` });
    if (!defaults || !this._fix) {
      return;
    }
    const prefill = {
      "fix-name": defaults.contact?.name || this._hass?.user?.name,
      "fix-phone": defaults.contact?.phone,
      "fix-email": defaults.contact?.email,
      "fix-address": defaults.address,
    };
    for (const [field, value] of Object.entries(prefill)) {
      if (value && !(field in this._drafts)) {
        this._drafts[field] = value;
      }
    }
    this._render();
  }

  _renderFix(items) {
    const fix = this._fix;
    const chosen = fix.ids.map((id) => items.find((x) => x.id === id)).filter((x) => x && (fix.sending || this._canFix(x)));
    if (!chosen.length) {
      return [auriIssuesEl("div", { class: "empty", text: AURI_ISSUES_TEXT.nothingToSend })];
    }
    const out = [auriIssuesEl("div", { class: "hint", text: AURI_ISSUES_TEXT.fixIntro })];
    if (chosen.some((x) => x.attachments.some((a) => a.state === "ready"))) {
      out.push(auriIssuesEl("div", { class: "hint", text: AURI_ISSUES_TEXT.skipHint }));
    }
    for (const item of chosen) {
      const ready = item.attachments.filter((a) => a.state === "ready");
      const details = item.details || [];
      out.push(auriIssuesEl("div", { class: "card" },
        auriIssuesEl("div", { class: "summary", text: item.summary }),
        item.room ? auriIssuesEl("div", { class: "meta" }, auriIssuesEl("span", { class: "chip", text: item.room })) : null,
        details.length ? auriIssuesEl("ul", { class: "notes" }, ...details.map((line) => auriIssuesEl("li", { text: line }))) : null,
        ready.length ? auriIssuesEl("div", { class: "grid small" }, ...ready.map((a) => this._renderSkipTile(a))) : null));
    }
    const disabled = fix.sending;
    const name = this._field("input", "fix-name", { type: "text", maxlength: "120", autocomplete: "name", disabled });
    const phone = this._field("input", "fix-phone", { type: "tel", maxlength: "120", autocomplete: "tel", disabled });
    const email = this._field("input", "fix-email", { type: "email", maxlength: "120", autocomplete: "email", disabled });
    const address = this._field("textarea", "fix-address", { maxlength: "200", autocomplete: "street-address", rows: "2", disabled });
    const sendButton = auriIssuesEl("button", { class: "button", type: "button", text: AURI_ISSUES_TEXT.send, disabled: disabled || !fix.consent });
    const consent = auriIssuesEl("input", { type: "checkbox", checked: fix.consent, disabled,
      onchange: (event) => { fix.consent = event.target.checked; sendButton.disabled = !fix.consent; } });
    sendButton.addEventListener("click", async () => {
      const contact = { name: name.value.trim(), phone: phone.value.trim(), email: email.value.trim() };
      const where = address.value.trim();
      if (!contact.name || !(contact.phone || contact.email) || !where) {
        auriIssuesToast(this, AURI_ISSUES_TEXT.needDetails);
        (!contact.name ? name : !(contact.phone || contact.email) ? phone : address).focus();
        return;
      }
      fix.sending = true;
      this._render();
      const result = await this._ws({ type: `${AURI_ISSUES_WS}/fix`, item_ids: chosen.map((x) => x.id), skip: [...fix.skip], contact,
        address: where });
      fix.sending = false;
      if (result === false) {
        this._render();
        return;
      }
      this._forget("fix-name", "fix-phone", "fix-email", "fix-address");
      this._fix = null;
      this._picking = false;
      this._picked.clear();
      this._tab = "repairs";
      const missing = (result?.attachments || 0) - (result?.sent || 0);
      auriIssuesToast(this, missing > 0 ? AURI_ISSUES_TEXT.sentSome(missing) : AURI_ISSUES_TEXT.sent);
      this._render();
    });
    out.push(auriIssuesEl("div", { class: "card" },
      auriIssuesEl("div", { class: "summary", text: AURI_ISSUES_TEXT.yourDetails }),
      auriIssuesEl("label", { text: AURI_ISSUES_TEXT.name }), name,
      auriIssuesEl("label", { text: AURI_ISSUES_TEXT.phone }), phone,
      auriIssuesEl("label", { text: AURI_ISSUES_TEXT.email }), email,
      auriIssuesEl("label", { text: AURI_ISSUES_TEXT.address }), address,
      auriIssuesEl("label", { class: "consent" }, consent, auriIssuesEl("span", { text: AURI_ISSUES_TEXT.consent })),
      auriIssuesEl("div", { class: "row" },
        fix.sending ? auriIssuesEl("span", { class: "progress", text: AURI_ISSUES_TEXT.sending }) : sendButton)));
    return out;
  }

  // On the confirm screen: tap a photo or video to leave it out (or put it back).
  _renderSkipTile(attachment) {
    const fix = this._fix;
    const skipped = fix.skip.has(attachment.id);
    const toggle = () => {
      if (fix.sending) {
        return;
      }
      skipped ? fix.skip.delete(attachment.id) : fix.skip.add(attachment.id);
      this._render();
    };
    const seconds = attachment.kind === "video" && attachment.seconds ? `${Math.round(attachment.seconds)} s` : null;
    return auriIssuesEl(
      "div",
      { class: `tile${skipped ? " skipped" : ""}`, role: "checkbox", "aria-checked": String(!skipped), tabindex: "0", onclick: toggle,
        onkeydown: (event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); toggle(); } } },
      auriIssuesEl("img", { src: attachment.thumb, alt: "", loading: "lazy" }),
      attachment.kind === "video" ? auriIssuesEl("ha-icon", { class: "play", icon: "mdi:play-circle" }) : null,
      skipped || seconds ? auriIssuesEl("span", { class: "badge", text: skipped ? AURI_ISSUES_TEXT.left : seconds }) : null
    );
  }

  // A problem's repair: its status, the company, the booking, the changes, and what the owner can do now.
  _renderRepair(item) {
    const repair = item.repair;
    const company = repair.company || null;
    const act = async (action) => {
      if (this._busy) {
        return;
      }
      this._busy = true;
      this._render();
      await this._ws({ type: `${AURI_ISSUES_WS}/repair_update`, item_id: item.id, action });
      this._busy = false;
      this._render();
    };
    const button = (text, action, plain) => auriIssuesEl("button", { class: `button${plain ? " plain" : ""}`, type: "button", text,
      disabled: this._busy, onclick: () => act(action) });
    const buttons = [];
    if (["pending", "approved"].includes(repair.status)) {
      buttons.push(button(AURI_ISSUES_TEXT.cancelRepair, "cancel", true));
    }
    if (AURI_REPAIR_ACTIVE.includes(repair.status)) {
      buttons.push(button(AURI_ISSUES_TEXT.itsFixed, "resolved"));
    } else {
      buttons.push(button(AURI_ISSUES_TEXT.reopenRepair, "reopen", true));
    }
    const history = repair.history || [];
    const phone = company?.phone ? String(company.phone) : "";
    return auriIssuesEl(
      "div",
      { class: "card" },
      auriIssuesEl("div", { class: "summary", text: AURI_ISSUES_TEXT.repair }),
      auriIssuesEl("div", { class: "status" }, auriIssuesEl("span", { class: `chip repair ${repair.status}`, text: auriIssuesRepairLabel(repair) })),
      company?.name
        ? auriIssuesEl("div", { class: "meta" }, company.name,
            phone ? [" · ", auriIssuesEl("a", { class: "phone", href: `tel:${phone.replace(/[^\d+]/g, "")}`, text: phone })] : null)
        : null,
      history.length
        ? auriIssuesEl("ul", { class: "history" }, ...history.map((entry, index) => auriIssuesEl("li", { text: auriIssuesHistoryLine(entry, index === 0, company?.name) })))
        : null,
      auriIssuesEl("div", { class: "row" }, ...buttons)
    );
  }

  _renderItem(item) {
    const fields = [`summary:${item.id}`, `room:${item.id}`, `note:${item.id}`];
    const summary = this._field("input", fields[0], { type: "text", maxlength: "100", "aria-label": AURI_ISSUES_TEXT.summary }, item.summary);
    const room = this._field("input", fields[1], { type: "text", maxlength: "40", "aria-label": AURI_ISSUES_TEXT.room }, item.room);
    const note = this._field("textarea", fields[2], { maxlength: "500", "aria-label": AURI_ISSUES_TEXT.addNote, placeholder: AURI_ISSUES_TEXT.addNote });
    const update = async (changes, ...saved) => {
      const result = await this._ws({ type: `${AURI_ISSUES_WS}/update`, item_id: item.id, ...changes });
      if (result) {
        // The list's update may have redrawn the fields already, with the draft still kept: draw them again
        // without it, so an added note's box is empty.
        this._forget(...saved);
        if (saved.length) {
          this._render();
        }
      }
      return result;
    };
    // Being fixed: the repair card's "It's fixed" takes the place of "Mark fixed" (it tells Hey Auri, and the hub
    // ticks the item off when Hey Auri answers).
    const repairing = AURI_REPAIR_ACTIVE.includes(item.repair?.status);
    const head = auriIssuesEl(
      "div",
      { class: "card" },
      auriIssuesEl("label", { text: AURI_ISSUES_TEXT.summary }), summary,
      auriIssuesEl("label", { text: AURI_ISSUES_TEXT.room }), room,
      auriIssuesEl(
        "div",
        { class: "row" },
        auriIssuesEl("button", { class: "button", type: "button", text: AURI_ISSUES_TEXT.save,
          onclick: () => summary.value.trim() && update({ summary: summary.value, room: room.value }, fields[0], fields[1]) }),
        repairing
          ? null
          : auriIssuesEl("button", { class: "button plain", type: "button", text: item.done ? AURI_ISSUES_TEXT.reopen : AURI_ISSUES_TEXT.markFixed,
              onclick: () => update({ done: !item.done }) }),
        this._canFix(item)
          ? auriIssuesEl("button", { class: "button plain", type: "button", onclick: () => this._startFix([item.id]) },
              auriIssuesIcon("mdi:hammer-wrench"), AURI_ISSUES_TEXT.fixForMe)
          : null
      )
    );
    const notes = auriIssuesEl(
      "div",
      { class: "card" },
      auriIssuesEl("div", { class: "summary", text: AURI_ISSUES_TEXT.notes }),
      item.notes.length ? auriIssuesEl("ul", { class: "notes" }, ...item.notes.map((line) => auriIssuesEl("li", { text: line }))) : null,
      note,
      auriIssuesEl("div", { class: "row" },
        auriIssuesEl("button", { class: "button plain", type: "button", text: AURI_ISSUES_TEXT.addNote,
          onclick: () => note.value.trim() && update({ note: note.value }, fields[2]) }))
    );
    const uploads = [...this._uploads.entries()].filter(([, up]) => up.itemId === item.id);
    const media = auriIssuesEl(
      "div",
      { class: "card" },
      auriIssuesEl("div", { class: "summary", text: AURI_ISSUES_TEXT.media }),
      item.attachments.length ? auriIssuesEl("div", { class: "grid" }, ...item.attachments.map((a) => this._renderTile(item, a)))
        : auriIssuesEl("div", { class: "meta", text: AURI_ISSUES_TEXT.noMedia }),
      ...uploads.map(([, up]) => {
        up.el = auriIssuesEl("div", { class: "progress", text: up.text });
        return up.el;
      }),
      auriIssuesEl("div", { class: "row" },
        auriIssuesEl("button", { class: "button", type: "button", onclick: () => { this._file.value = ""; this._file.click(); } },
          auriIssuesIcon("mdi:camera-plus-outline"), AURI_ISSUES_TEXT.addMedia))
    );
    // Not while it's being fixed: the owner would lose the repair's status and the buttons to cancel it.
    const danger = repairing
      ? null
      : auriIssuesEl(
          "div",
          { class: "row" },
          ...(this._confirm === "item"
            ? [auriIssuesEl("span", { class: "sure", text: AURI_ISSUES_TEXT.deleteSure }),
               auriIssuesEl("button", { class: "button danger", type: "button", text: AURI_ISSUES_TEXT.yes,
                 onclick: async () => { this._confirm = null; if (await this._ws({ type: `${AURI_ISSUES_WS}/delete`, item_id: item.id }) !== false) this._open(null); } }),
               auriIssuesEl("button", { class: "button plain", type: "button", text: AURI_ISSUES_TEXT.no, onclick: () => { this._confirm = null; this._render(); } })]
            : [auriIssuesEl("button", { class: "button plain", type: "button", text: AURI_ISSUES_TEXT.deleteItem, onclick: () => { this._confirm = "item"; this._render(); } })])
        );
    return [head, item.repair ? this._renderRepair(item) : null, media, notes, danger].filter(Boolean);
  }

  _renderTile(item, attachment) {
    const remove = () => {
      if (this._confirm !== attachment.id) {
        this._confirm = attachment.id;
        this._render();
        return;
      }
      this._confirm = null;
      this._ws({ type: `${AURI_ISSUES_WS}/delete_attachment`, item_id: item.id, attachment_id: attachment.id });
    };
    const removeButton = auriIssuesEl("button", {
      class: "remove", type: "button", title: this._confirm === attachment.id ? AURI_ISSUES_TEXT.yes : AURI_ISSUES_TEXT.delete,
      "aria-label": AURI_ISSUES_TEXT.delete, onclick: (event) => { event.stopPropagation(); remove(); },
    }, auriIssuesIcon(this._confirm === attachment.id ? "mdi:check" : "mdi:close"));
    if (attachment.state === "processing") {
      return auriIssuesEl("div", { class: "tile" }, AURI_ISSUES_TEXT.preparing);
    }
    if (attachment.state !== "ready") {
      return auriIssuesEl("div", { class: "tile" }, attachment.error || AURI_ISSUES_TEXT.failed, removeButton);
    }
    const badges = [];
    if (attachment.source === "guest") {
      badges.push(AURI_ISSUES_TEXT.fromGuest);
    }
    if (attachment.kind === "video" && attachment.seconds) {
      badges.push(`${Math.round(attachment.seconds)} s`);
    }
    return auriIssuesEl(
      "div",
      { class: "tile", role: "button", tabindex: "0", onclick: () => this._view(attachment),
        title: attachment.cut ? AURI_ISSUES_TEXT.cut(this._source.limits.video_seconds || 60) : "" },
      auriIssuesEl("img", { src: attachment.thumb, alt: "", loading: "lazy" }),
      attachment.kind === "video" ? auriIssuesEl("ha-icon", { class: "play", icon: "mdi:play-circle" }) : null,
      badges.length ? auriIssuesEl("span", { class: "badge", text: badges.join(" · ") }) : null,
      removeButton
    );
  }

  _view(attachment) {
    this._viewer?.remove();
    const media = attachment.kind === "video"
      ? auriIssuesEl("video", { src: attachment.url, controls: true, autoplay: true, playsinline: true, poster: attachment.thumb })
      : auriIssuesEl("img", { src: attachment.url, alt: "" });
    const close = () => {
      this._viewer?.remove();
      this._viewer = null;
    };
    this._viewer = auriIssuesEl(
      "div",
      { class: "viewer", onclick: (event) => { if (event.target === this._viewer) close(); } },
      media,
      auriIssuesEl("button", { class: "close", type: "button", "aria-label": AURI_ISSUES_TEXT.cancel, onclick: close }, auriIssuesIcon("mdi:close"))
    );
    this.shadowRoot.append(this._viewer);
  }

  async _sendFiles(files) {
    const itemId = this._itemId;
    if (!itemId) {
      return;
    }
    for (const file of files) {
      const key = `${Date.now()}-${Math.random()}`;
      const name = file.name || "file";
      this._uploads.set(key, { itemId, text: AURI_ISSUES_TEXT.uploading(name, 0) });
      this._render();
      try {
        if ((file.type || "").startsWith("video/")) {
          await this._sendVideo(itemId, file, (pct) => {
            // In place: a full redraw on every piece would get in the way of typing.
            const up = this._uploads.get(key);
            up.text = AURI_ISSUES_TEXT.uploading(name, pct);
            if (up.el) {
              up.el.textContent = up.text;
            }
          });
        } else {
          await this._sendPhoto(itemId, file);
        }
      } catch (err) {
        auriIssuesToast(this, AURI_ISSUES_TEXT.uploadFailed(name, err?.message || String(err)));
      } finally {
        this._uploads.delete(key);
        this._render();
      }
    }
  }

  async _sendPhoto(itemId, file) {
    const body = await auriIssuesShrink(file);
    const response = await this._hass.fetchWithAuth(`${AURI_ISSUES_API}/photo?item=${encodeURIComponent(itemId)}`, {
      method: "POST",
      body,
    });
    if (!response.ok) {
      const answer = await response.json().catch(() => ({}));
      throw new Error(auriIssuesWhy(answer.error || `HTTP ${response.status}`, this._source.limits));
    }
  }

  async _sendVideo(itemId, file, progress) {
    let started;
    try {
      started = await this._hass.callWS({ type: `${AURI_ISSUES_WS}/video_start`, item_id: itemId, size: file.size });
    } catch (err) {
      throw new Error(auriIssuesWhy(err?.code === "too_large" ? "too_large_video" : err?.code, this._source.limits) || err?.message);
    }
    const step = started.chunk_bytes || 8 * 1024 * 1024;
    for (let offset = 0; offset < file.size; offset += step) {
      const last = offset + step >= file.size;
      const url = `${AURI_ISSUES_API}/video?upload=${started.upload_id}&offset=${offset}&last=${last ? 1 : 0}`;
      const response = await this._hass.fetchWithAuth(url, { method: "POST", body: file.slice(offset, offset + step) });
      if (!response.ok) {
        const answer = await response.json().catch(() => ({}));
        throw new Error(auriIssuesWhy(answer.error || `HTTP ${response.status}`, this._source.limits));
      }
      progress(Math.min(100, Math.round(((offset + step) / file.size) * 100)));
    }
  }
}

// The Home dashboard's card: `type: custom:auri-issues-card`, optional `panel` (the page's address).
class AuriIssuesCard extends HTMLElement {
  constructor() {
    super();
    this._source = new AuriIssuesSource(() => this._render());
  }

  setConfig(config) {
    this._config = { panel: AURI_ISSUES_PANEL, ...(config || {}) };
    if (!this.shadowRoot) {
      const root = this.attachShadow({ mode: "open" });
      const style = document.createElement("style");
      style.textContent = `
        :host { display: none; }
        :host([shown]) { display: block; }
        ha-card { padding: 12px 16px; }
        .header { display: flex; align-items: center; gap: 8px; margin-bottom: 4px; }
        .name { flex: 1 1 auto; font-size: 18px; }
        .count { color: var(--secondary-text-color); font-size: 14px; }
        .item { display: flex; gap: 10px; align-items: center; padding: 6px 0; cursor: pointer; border-top: 1px solid var(--divider-color); }
        .item:first-of-type { border-top: none; }
        .item img, .item .icon { width: 40px; height: 40px; border-radius: 6px; object-fit: cover; flex: 0 0 auto; }
        .item .icon { display: flex; align-items: center; justify-content: center; color: var(--secondary-text-color);
          background: var(--secondary-background-color); }
        .item .text { min-width: 0; }
        .summary { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
        .room { color: var(--secondary-text-color); font-size: 13px; }
        .open { margin-top: 8px; border: none; background: none; color: var(--primary-color); font: inherit; cursor: pointer; padding: 4px 0; }
      `;
      this._card = document.createElement("ha-card");
      root.append(style, this._card);
    }
    this._render();
  }

  set hass(hass) {
    this._hass = hass;
    // Administrators only: the page and its commands are theirs (guests use Home Assistant too, on a tablet login).
    // Home Assistant sets hass on every state change in the house: draw only when it matters here.
    const admin = Boolean(hass?.user?.is_admin);
    if (admin) {
      this._source.attach(hass);
    }
    if (admin !== this._admin) {
      this._admin = admin;
      this._render();
    }
  }

  disconnectedCallback() {
    this._source.detach();
  }

  _render() {
    if (!this._card) {
      return;
    }
    const open = (this._source.items || []).filter((x) => !x.done)
      .sort((a, b) => (b.created_at || "").localeCompare(a.created_at || ""));
    const shown = Boolean(this._hass?.user?.is_admin && open.length);
    this.toggleAttribute("shown", shown);
    if (!shown) {
      this._card.replaceChildren();
      return;
    }
    const go = (id) => auriIssuesNavigate(this, id ? `${this._config.panel}/${id}` : this._config.panel);
    this._card.replaceChildren(
      auriIssuesEl("div", { class: "header" },
        auriIssuesIcon("mdi:home-alert-outline"),
        auriIssuesEl("div", { class: "name", text: AURI_ISSUES_TEXT.title }),
        auriIssuesEl("div", { class: "count", text: AURI_ISSUES_TEXT.openItems(open.length) })),
      ...open.slice(0, 5).map((item) => {
        const thumb = item.attachments.find((a) => a.thumb);
        return auriIssuesEl("div", { class: "item", role: "button", tabindex: "0", onclick: () => go(item.id) },
          thumb ? auriIssuesEl("img", { src: thumb.thumb, alt: "" })
            : auriIssuesEl("div", { class: "icon" }, auriIssuesIcon("mdi:alert-circle-outline")),
          auriIssuesEl("div", { class: "text" },
            auriIssuesEl("div", { class: "summary", text: item.summary }),
            item.room || item.repair
              ? auriIssuesEl("div", { class: "room", text: [item.room, item.repair ? auriIssuesRepairLabel(item.repair) : ""].filter(Boolean).join(" · ") })
              : null));
      }),
      auriIssuesEl("button", { class: "open", type: "button", text: AURI_ISSUES_TEXT.open, onclick: () => go(null) })
    );
  }

  getCardSize() {
    return 3;
  }

  static getStubConfig() {
    return {};
  }
}

if (!customElements.get("auri-issues-panel")) {
  customElements.define("auri-issues-panel", AuriIssuesPanel);
}
if (!customElements.get("auri-issues-card")) {
  customElements.define("auri-issues-card", AuriIssuesCard);
  window.customCards = window.customCards || [];
  window.customCards.push({
    type: "auri-issues-card",
    name: "Home issues",
    description: "What needs fixing in the home, with photos. Shown to administrators only.",
  });
}
