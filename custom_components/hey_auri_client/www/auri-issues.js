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
// Home checks (plan auri-home-checks.md, Phase 3, 2026-12-30): the Checks tab, once the home has them. The owner's own
// check link, cleaners' links, the rooms' references; each check's findings with a still and a clip, to put on the
// list (new, or added to an item) or not; the videos by room. The hub's side is checks.py and checks_panel.py.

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
  fromCheck: "From a home check",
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

// Home checks (plan auri-home-checks.md, Phase 3): the Checks tab. The hub's side is checks.py and checks_panel.py.
const AURI_CHECKS_WS = "hey_auri_client/checks";
const AURI_CHECKS_TEXT = {
  tab: (n) => (n ? `Checks (${n})` : "Checks"),
  loading: "Asking Hey Auri…",
  off: "Home checks aren't on for this home.",
  behind: (why) => `Not up to date: ${why}`,
  gone: "That check isn't on the hub any more.",
  loadFailed: "That couldn't be loaded.",
  tryAgain: "Try again",
  title: "Check the home",
  left: (n) => `${n} check${n === 1 ? "" : "s"} left this month`,
  start: "Start a check",
  startHint: "On your phone: film each room, and Hey Auri compares it with the room's reference. A room without one gets its reference filmed first.",
  openPage: "Open the check page",
  until: (time) => `This link works until ${time}.`,
  scan: "Or scan it with your phone's camera.",
  done: "Done",
  cleaners: "Cleaners",
  references: "References",
  toReview: "To review",
  underWay: "Under way",
  reviewed: (n) => `Reviewed (${n})`,
  none: "No checks yet. Add a cleaner, or start a check yourself.",
  reviewCount: (n) => `${n} to review`,
  state: { open: "Under way", checking: "Being compared", followup: "Results in", done: "Done" },
  reference: "Reference",
  copying: "Copying the videos to the hub…",
  copyFailed: (why) => `The videos couldn't be copied to the hub${why ? ` (${why})` : ""}.`,
  expired: "Hey Auri keeps a check's videos for 7 days: what was copied to the hub is here.",
  partFailed: "Part of this check couldn't be compared with the reference.",
  found: "What the check found",
  nothing: "The check found nothing to review.",
  kinds: { missing: "Missing", added: "New", damage: "Damage", stain: "Stain", moved: "Moved", reported: "Said" },
  lowConfidence: "Not sure",
  confirmed: "A closer photo confirmed it",
  cleared: "A closer photo showed it's fine",
  confirmedVideo: "A closer video confirmed it",
  clearedVideo: "A closer video showed it's fine",
  said: "Said during the check",
  at: (time, video) => (video === 1 ? `Reference, ${time}` : time),
  closerPhoto: "Closer photo",
  closerVideo: "Closer video",
  newItem: "New item",
  addTo: "Add to an item",
  notIssue: "Not an issue",
  pickItem: "Add it to",
  add: "Add",
  addedNew: "On Home issues",
  addedTo: (summary) => (summary ? `Added to: ${summary}` : "Added to an item"),
  notAnIssue: "Not an issue",
  change: "Change",
  openItem: "Open",
  knownAgain: "Already on Home issues, seen again",
  asked: "What Auri asked for",
  answered: "Answered",
  notAnswered: "Not answered",
  watch: "Watch the check",
  today: "Today",
  theReference: "Reference",
  newReference: "Make this the new reference",
  newReferenceHint: "If today's video shows a room as it should be, it can become the room's reference.",
  newReferenceSure: (room) => `Replace the reference for ${room} with today's video?`,
  referenceQueued: (room) => `Saving the new reference for ${room}…`,
  replace: "Yes, replace",
  missed: "Did the check miss something?",
  missedHint: "Tell Hey Auri: it learns from what it missed.",
  missedText: "What it missed",
  alsoAdd: "Also put it on Home issues",
  send: "Send",
  missedSent: "Thanks: Hey Auri has it.",
  deleteCheck: "Delete this check from the hub",
  deleteCheckSure: "Delete it and its videos from the hub? What you put on Home issues stays.",
  cleanersHint:
    "Each cleaner has a link of their own. It opens a check only between stays, unless Any time is on. It works on the " +
    "first phone that opens it: another phone needs your OK here.",
  addCleaner: "Add a cleaner",
  name: "Name",
  language: "The language Auri speaks with them",
  anyTime: "Any time, not only between stays",
  create: "Make their link",
  linkFor: (name) => `${name}'s link`,
  linkOnce: "Send it to them now. It's shown only this once: if it's lost, make a new link.",
  copy: "Copy",
  copied: "Copied",
  share: "Share",
  email: "Email",
  emailSubject: "Your home check link",
  emailBody: (url) =>
    `Hi,\n\nHere's your link for the home checks after each stay. Open it on the phone you'll use for the checks:\n${url}\n\nIt works on that phone only.`,
  between: "Between stays",
  always: "Any time",
  onPhone: (date) => `On a phone since ${date}`,
  notOpened: "Not opened yet",
  allowPhone: "Allow a new phone",
  phoneAllowed: "The next phone that opens the link can use it.",
  newLink: "New link",
  newLinkSure: "Make a new link? The old one stops working.",
  remove: "Remove",
  removeSure: (name) => `Remove ${name}? Their link stops working.`,
  noCleaners: "No cleaners yet.",
  refsHint: "A reference shows how each room should look: every check is compared with it. To film one, or replace it, start a check and choose the reference.",
  noRefs: "No references yet. Start a check and film the reference first: each room once, slowly.",
  savedOn: (date) => `saved ${date}`,
  deleteRefSure: (room) => `Delete the reference for ${room}? Checks of it can't be compared until a new one is filmed.`,
  keep:
    "Help improve home checks: Hey Auri keeps this home's check videos and photos for up to a year, to test its checks. " +
    "Off: they're deleted from Hey Auri's cloud 7 days after each check; turning it off deletes the kept ones over 7 days " +
    "old at once. Either way, each room's reference stays until you replace or delete it.",
  languages: [["en", "English"], ["zh", "中文"], ["es", "Español"], ["fr", "Français"], ["pt", "Português"], ["tl", "Tagalog"],
    ["vi", "Tiếng Việt"], ["ko", "한국어"], ["ja", "日本語"], ["pa", "ਪੰਜਾਬੀ"], ["hi", "हिन्दी"], ["ru", "Русский"]],
};

function auriChecksDuration(seconds) {
  const total = Math.max(0, Math.round(Number(seconds) || 0));
  return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, "0")}`;
}

// A link as a QR code, by the generator session-qr-card.js already loads on every page (null without it). Drawn
// square by square: nothing on this page goes in as HTML.
function auriQrCode(text) {
  const make = globalThis.auriQrcode;
  if (typeof make !== "function" || !text) {
    return null;
  }
  try {
    const qr = make(0, "M");
    qr.addData(text);
    qr.make();
    const count = qr.getModuleCount();
    const margin = 2;
    const size = count + margin * 2;
    const ns = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(ns, "svg");
    svg.setAttribute("viewBox", `0 0 ${size} ${size}`);
    svg.setAttribute("width", "100%");
    svg.setAttribute("shape-rendering", "crispEdges");
    const back = document.createElementNS(ns, "rect");
    back.setAttribute("width", String(size));
    back.setAttribute("height", String(size));
    back.setAttribute("fill", "#fff");
    let squares = "";
    for (let row = 0; row < count; row += 1) {
      for (let col = 0; col < count; col += 1) {
        if (qr.isDark(row, col)) {
          squares += `M${col + margin},${row + margin}h1v1h-1z`;
        }
      }
    }
    const dark = document.createElementNS(ns, "path");
    dark.setAttribute("d", squares);
    dark.setAttribute("fill", "#000");
    svg.append(back, dark);
    return auriIssuesEl("div", { class: "qr", role: "img", "aria-label": "QR code" }, svg);
  } catch (err) {
    return null;
  }
}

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

// The home's checks, as the hub sends them. Subscribing also has the hub sync with Hey Auri (unless it just did).
class AuriChecksSource {
  constructor(onChange) {
    this._onChange = onChange;
    this.status = null;
    this.sessions = [];
  }

  async attach(hass) {
    if (this._subscribed || !hass?.connection || !hass?.user?.is_admin) {
      return;
    }
    this._subscribed = true;
    try {
      this._unsubscribe = await hass.connection.subscribeMessage(
        (message) => {
          this.status = message.status || {};
          this.sessions = message.sessions || [];
          this._onChange();
        },
        { type: `${AURI_CHECKS_WS}/subscribe` }
      );
    } catch (err) {
      this._subscribed = false;
      this.error = err?.message || String(err);
    }
  }

  detach() {
    this._unsubscribe?.();
    this._unsubscribe = null;
    this._subscribed = false;
  }

  find(id) {
    return this.sessions.find((session) => session.session_id === id) || null;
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
  input, textarea, select {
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
  .tile img, .tile video { width: 100%; height: 100%; object-fit: cover; }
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
  a.button { text-decoration: none; }
  .subhead { font-size: 14px; font-weight: 500; color: var(--secondary-text-color); margin: 8px 0 0; }
  .chip.count { background: var(--primary-color); color: var(--text-primary-color, #fff); }
  .chip.warn { background: #fff3e0; color: #8a4b00; }
  .chip.good { background: #e8f5e9; color: #1b5e20; }
  .finding { display: flex; flex-direction: column; gap: 6px; padding: 12px 0; border-top: 1px solid var(--divider-color); }
  .card > .summary + .finding { border-top: none; }
  .finding .media { display: grid; grid-template-columns: repeat(auto-fill, minmax(220px, 1fr)); gap: 8px; }
  .finding .row { margin-top: 4px; }
  .tile.wide { aspect-ratio: 16 / 9; }
  .chapters { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 8px; align-items: center; }
  .chapters .meta { margin: 0 4px 0 0; min-width: 64px; }
  .chapter {
    border: 1px solid var(--divider-color); background: var(--card-background-color, #fff); color: var(--primary-text-color);
    border-radius: 14px; padding: 4px 12px; font: inherit; font-size: 13px; cursor: pointer;
  }
  .qr { width: 200px; max-width: 100%; background: #fff; border-radius: 8px; padding: 6px; margin-top: 10px; box-sizing: border-box; }
  .qr svg { display: block; width: 100%; height: auto; }
  input.link { font-family: monospace; font-size: 13px; margin-top: 8px; }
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
    // Home checks: the tab's data, the view open (null, "cleaners", "references" or a check's id), the owner's link,
    // cleaners' links and the references (null until asked for, false when that failed), a new link shown once, the
    // finding being added to an item, the decision being changed, "also put it on Home issues" by check.
    this._checks = new AuriChecksSource(() => this._render());
    this._checkView = null;
    this._ownerLink = null;
    this._links = null;
    this._refs = null;
    this._newLink = null;
    this._pickingFor = null;
    this._changing = null;
    this._missedAdd = {};
    this._cleanerAnyTime = false;
    this._showReviewed = false;
    this._checkBusy = false;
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
    this._checks.attach(hass);
  }

  set narrow(narrow) {
    this._menu.narrow = narrow;
  }

  set panel(panel) {
    this._panel = panel;
  }

  // The item open in the page: /hey-auri-issues/<id> (the card links straight to one). Home checks:
  // /hey-auri-issues/checks (the tab), /checks/<check's id>, /checks/cleaners and /checks/references.
  set route(route) {
    const path = String(route?.path || "").replace(/^\//, "");
    if (path !== this._routePath) {
      this._routePath = path;
      const parts = path.split("/");
      const checks = parts[0] === "checks";
      const view = checks ? parts[1] || null : null;
      if (view !== this._checkView) {
        // Asked for again each time: cleaners' links and the references are kept by Hey Auri.
        this._links = view === "cleaners" ? null : this._links;
        this._refs = view === "references" ? null : this._refs;
        this._pickingFor = null;
        this._changing = null;
      }
      this._checkView = view;
      if (checks) {
        this._tab = "checks";
      }
      this._itemId = checks ? null : parts[0] || null;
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
    this._checks.attach(this._hass);
    this._render();
  }

  disconnectedCallback() {
    this._source.detach();
    this._checks.detach();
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
    } else if (this._checkView) {
      tools = [tool("mdi:arrow-left", AURI_ISSUES_TEXT.back, () => this._openCheck(null))];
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
    } else if (this._checkView) {
      page.append(...this._renderCheckView(this._checkView, items));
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
      auriIssuesEl("div", { class: "tabs", style: "flex:1 1 auto" }, tab("issues", AURI_ISSUES_TEXT.tabIssues), tab("repairs", AURI_ISSUES_TEXT.tabRepairs),
        this._checksShown() ? tab("checks", AURI_CHECKS_TEXT.tab(this._checksToReview())) : null),
      this._tab !== "checks" && open.some((x) => this._canFix(x))
        ? auriIssuesEl("button", { class: "button", type: "button",
            onclick: () => { this._picking = true; this._adding = false; this._tab = "issues"; this._picked.clear(); this._render(); } },
            auriIssuesIcon("mdi:hammer-wrench"), AURI_ISSUES_TEXT.fixForMe)
        : null));
    if (this._tab === "repairs") {
      return out.concat(this._renderRepairs(items));
    }
    if (this._tab === "checks") {
      return out.concat(this._renderChecks());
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
    } else if (attachment.source === "walkthrough") {
      badges.push(AURI_ISSUES_TEXT.fromCheck);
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
    this._viewMedia(attachment.kind, attachment.url, attachment.thumb);
  }

  // A photo or video full screen; a video can start at a moment (a room in a check's joined video).
  _viewMedia(kind, url, poster, start) {
    this._viewer?.remove();
    const media = kind === "video"
      ? auriIssuesEl("video", { src: start ? `${url}#t=${Number(start).toFixed(1)}` : url, controls: true, autoplay: true, playsinline: true,
          poster: poster || null })
      : auriIssuesEl("img", { src: url, alt: "" });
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

  // ── Home checks: the Checks tab, a check, the cleaners and the references ──

  _openCheck(view) {
    auriIssuesNavigate(this, view ? `${AURI_ISSUES_PANEL}/checks/${view}` : `${AURI_ISSUES_PANEL}/checks`);
  }

  // The tab shows once the home has checks (or had some).
  _checksShown() {
    return Boolean(this._checks.status?.enabled || this._checks.sessions.length || this._tab === "checks");
  }

  _checksToReview() {
    return this._checks.sessions.reduce((count, session) => count + (session.to_review || 0), 0);
  }

  _checkState(session) {
    return session.kind === "reference" ? AURI_CHECKS_TEXT.reference : AURI_CHECKS_TEXT.state[session.state] || session.state || "";
  }

  _renderChecks() {
    const text = AURI_CHECKS_TEXT;
    const status = this._checks.status;
    if (!status) {
      return [auriIssuesEl("div", { class: "empty", text: text.loading })];
    }
    const out = [];
    if (status.error) {
      out.push(auriIssuesEl("div", { class: "hint", text: text.behind(status.error) }));
    }
    out.push(status.enabled ? this._renderStart(status) : auriIssuesEl("div", { class: "empty", text: text.off }));
    const sessions = this._checks.sessions;
    const live = sessions.filter((s) => ["open", "checking"].includes(s.state));
    const review = sessions.filter((s) => !live.includes(s) && s.to_review > 0);
    const rest = sessions.filter((s) => !live.includes(s) && !review.includes(s));
    const heading = (words) => auriIssuesEl("div", { class: "subhead", text: words });
    if (review.length) {
      out.push(heading(text.toReview), ...review.map((s) => this._renderCheckRow(s)));
    }
    if (live.length) {
      out.push(heading(text.underWay), ...live.map((s) => this._renderCheckRow(s)));
    }
    if (!sessions.length && status.enabled) {
      out.push(auriIssuesEl("div", { class: "empty", text: text.none }));
    }
    if (rest.length) {
      out.push(auriIssuesEl("button", { class: "section", type: "button", onclick: () => { this._showReviewed = !this._showReviewed; this._render(); } },
        auriIssuesIcon(this._showReviewed ? "mdi:chevron-down" : "mdi:chevron-right"), text.reviewed(rest.length)));
      if (this._showReviewed) {
        out.push(...rest.map((s) => this._renderCheckRow(s)));
      }
    }
    if (status.enabled) {
      out.push(this._renderKeep(status));
    }
    return out;
  }

  // "Start a check": the owner's own link (12 hours) to the check page, opened here or scanned with a phone.
  _renderStart(status) {
    const text = AURI_CHECKS_TEXT;
    const link = this._ownerLink && new Date(this._ownerLink.expires_at) > new Date() ? this._ownerLink : null;
    const left = status.sessions_left ?? 0;
    const qr = link ? auriQrCode(link.url) : null;
    return auriIssuesEl("div", { class: "card" },
      auriIssuesEl("div", { class: "summary", text: text.title }),
      auriIssuesEl("div", { class: "meta", text: text.left(left) }),
      auriIssuesEl("div", { class: "row" },
        link
          ? auriIssuesEl("a", { class: "button", href: link.url, target: "_blank", rel: "noopener noreferrer" }, auriIssuesIcon("mdi:open-in-new"), text.openPage)
          : auriIssuesEl("button", { class: "button", type: "button", disabled: this._checkBusy || !left, onclick: () => this._startCheck() },
              auriIssuesIcon("mdi:video-outline"), text.start),
        auriIssuesEl("button", { class: "button plain", type: "button", text: text.cleaners, onclick: () => this._openCheck("cleaners") }),
        auriIssuesEl("button", { class: "button plain", type: "button", text: text.references, onclick: () => this._openCheck("references") })),
      ...(link
        ? [auriIssuesEl("div", { class: "hint", text: text.until(auriIssuesWhen(link.expires_at)) }),
           qr,
           qr ? auriIssuesEl("div", { class: "hint", text: text.scan }) : null,
           auriIssuesEl("div", { class: "row" }, auriIssuesEl("button", { class: "button plain", type: "button", text: text.done,
             onclick: () => { this._ownerLink = null; this._render(); } }))]
        : [auriIssuesEl("div", { class: "hint", text: text.startHint })]));
  }

  async _startCheck() {
    this._checkBusy = true;
    this._render();
    const result = await this._ws({ type: `${AURI_CHECKS_WS}/owner_link`, language: this._hass?.language || "en" });
    this._checkBusy = false;
    if (result) {
      this._ownerLink = result;
    }
    this._render();
  }

  _renderKeep(status) {
    const box = auriIssuesEl("input", { type: "checkbox", checked: Boolean(status.keep_for_testing), disabled: this._checkBusy,
      onchange: async (event) => {
        const enabled = event.target.checked;
        this._checkBusy = true;
        const result = await this._ws({ type: `${AURI_CHECKS_WS}/keep_for_testing`, enabled });
        this._checkBusy = false;
        if (result === false) {
          event.target.checked = !enabled;
        }
        this._render();
      } });
    return auriIssuesEl("div", { class: "card" }, auriIssuesEl("label", { class: "consent" }, box, auriIssuesEl("span", { text: AURI_CHECKS_TEXT.keep })));
  }

  _renderCheckRow(session) {
    const still = session.findings.find((f) => f.still && f.to_review)?.still || session.findings.find((f) => f.still)?.still;
    const open = () => this._openCheck(session.session_id);
    return auriIssuesEl("div", { class: "card item", role: "button", tabindex: "0", onclick: open,
        onkeydown: (event) => { if (event.key === "Enter") { event.preventDefault(); open(); } } },
      auriIssuesEl("div", { class: "text" },
        auriIssuesEl("div", { class: "summary", text: session.title }),
        auriIssuesEl("div", { class: "meta" },
          session.to_review ? auriIssuesEl("span", { class: "chip count", text: AURI_CHECKS_TEXT.reviewCount(session.to_review) }) : null,
          auriIssuesEl("span", { class: "chip", text: this._checkState(session) }),
          [auriIssuesWhen(session.created_at), (session.rooms || []).join(", ")].filter(Boolean).join(" · "))),
      still ? auriIssuesEl("div", { class: "thumbs" }, auriIssuesEl("img", { src: still, alt: "", loading: "lazy" })) : null);
  }

  _renderCheckView(view, items) {
    if (view === "cleaners") {
      return this._renderCleaners();
    }
    if (view === "references") {
      return this._renderReferences();
    }
    const session = this._checks.find(view);
    if (!session) {
      return [auriIssuesEl("div", { class: "empty", text: this._checks.status ? AURI_CHECKS_TEXT.gone : AURI_CHECKS_TEXT.loading })];
    }
    return this._renderCheckSession(session, items);
  }

  _renderCheckSession(session, items) {
    const text = AURI_CHECKS_TEXT;
    const copy = session.copy || {};
    const notes = [];
    if (copy.state === "copying") {
      notes.push(text.copying);
    } else if (copy.state === "failed") {
      notes.push(text.copyFailed(copy.error));
    } else if (copy.state === "expired") {
      notes.push(text.expired);
    }
    if (session.error || session.groups.some((g) => g.error)) {
      notes.push(text.partFailed);
    }
    const out = [auriIssuesEl("div", { class: "card" },
      auriIssuesEl("div", { class: "summary", text: session.title }),
      auriIssuesEl("div", { class: "meta" },
        auriIssuesEl("span", { class: "chip", text: this._checkState(session) }),
        [auriIssuesWhen(session.created_at), (session.rooms || []).join(", ")].filter(Boolean).join(" · ")),
      ...notes.map((line) => auriIssuesEl("div", { class: "hint", text: line })))];
    const finished = ["followup", "done"].includes(session.state);
    if (session.kind === "check") {
      if (session.findings.length) {
        out.push(auriIssuesEl("div", { class: "card" }, auriIssuesEl("div", { class: "summary", text: text.found }),
          ...session.findings.map((f) => this._renderFinding(session, f, items))));
      } else if (finished) {
        out.push(auriIssuesEl("div", { class: "card" }, auriIssuesEl("div", { class: "meta", text: text.nothing })));
      }
      if (session.known_again.length) {
        out.push(auriIssuesEl("div", { class: "card" }, auriIssuesEl("div", { class: "summary", text: text.knownAgain }),
          auriIssuesEl("div", { class: "row" }, ...session.known_again.map((item) =>
            auriIssuesEl("button", { class: "button plain", type: "button", text: item.summary, onclick: () => this._open(item.id) })))));
      }
      if (session.requests.length) {
        out.push(this._renderRequests(session));
      }
      const watch = this._renderWatch(session);
      if (watch) {
        out.push(watch);
      }
      // Only while Hey Auri still has the check's videos (7 days, or a year while the home keeps its checks).
      const inCloud = !session.cloud_until || Date.parse(session.cloud_until) > Date.now();
      if (session.role === "owner" && finished && inCloud && (session.rooms || []).length) {
        out.push(this._renderNewReference(session));
      }
      if (finished) {
        out.push(this._renderMissed(session));
      }
    }
    out.push(this._renderDeleteCheck(session));
    return out;
  }

  _renderFinding(session, finding, items) {
    const text = AURI_CHECKS_TEXT;
    const tiles = [];
    if (finding.still) {
      tiles.push(auriIssuesEl("div", { class: "tile wide", role: "button", tabindex: "0",
          onclick: () => this._viewMedia(finding.clip ? "video" : "photo", finding.clip || finding.still, finding.still) },
        auriIssuesEl("img", { src: finding.still, alt: "", loading: "lazy" }),
        finding.clip ? auriIssuesEl("ha-icon", { class: "play", icon: "mdi:play-circle" }) : null,
        finding.time ? auriIssuesEl("span", { class: "badge", text: text.at(finding.time, finding.video) }) : null));
    }
    if (finding.photo) {
      tiles.push(auriIssuesEl("div", { class: "tile wide", role: "button", tabindex: "0", onclick: () => this._viewMedia("photo", finding.photo) },
        auriIssuesEl("img", { src: finding.photo, alt: "", loading: "lazy" }),
        auriIssuesEl("span", { class: "badge", text: text.closerPhoto })));
    }
    if (finding.closer_video) {  // the video sent for the request that decided it
      tiles.push(auriIssuesEl("div", { class: "tile wide", role: "button", tabindex: "0",
          onclick: () => this._viewMedia("video", finding.closer_video) },
        auriIssuesEl("video", { src: finding.closer_video, preload: "metadata", muted: true, playsinline: true }),
        auriIssuesEl("ha-icon", { class: "play", icon: "mdi:play-circle" }),
        auriIssuesEl("span", { class: "badge", text: text.closerVideo })));
    }
    const title = finding.object || text.kinds[finding.kind] || "";
    return auriIssuesEl("div", { class: "finding" },
      tiles.length ? auriIssuesEl("div", { class: "media" }, ...tiles) : null,
      auriIssuesEl("div", { class: "summary", text: title }),
      auriIssuesEl("div", { class: "meta" },
        auriIssuesEl("span", { class: "chip", text: text.kinds[finding.kind] || finding.kind }),
        finding.room ? auriIssuesEl("span", { class: "chip", text: finding.room }) : null,
        finding.confidence === "low" ? auriIssuesEl("span", { class: "chip warn", text: text.lowConfidence }) : null,
        finding.status === "confirmed"
          ? auriIssuesEl("span", { class: "chip warn", text: finding.closer_video ? text.confirmedVideo : text.confirmed }) : null,
        finding.status === "cleared"
          ? auriIssuesEl("span", { class: "chip good", text: finding.closer_video ? text.clearedVideo : text.cleared }) : null,
        finding.source === "said" ? auriIssuesEl("span", { class: "chip", text: text.said }) : null),
      finding.description && finding.description !== title ? auriIssuesEl("div", { text: finding.description }) : null,
      finding.verdict_reason ? auriIssuesEl("div", { class: "meta", text: finding.verdict_reason }) : null,
      this._renderDecision(session, finding, items));
  }

  // New item, add to an item, or not an issue; then what was decided (one put on Home issues stays so).
  _renderDecision(session, finding, items) {
    const text = AURI_CHECKS_TEXT;
    const key = `${session.session_id}/${finding.id}`;
    const decided = finding.decided;
    const button = (words, onclick, plain = true) => auriIssuesEl("button", { class: `button${plain ? " plain" : ""}`, type: "button", text: words,
      disabled: this._checkBusy, onclick });
    if (decided && this._changing !== key) {
      if (decided.decision === "not_an_issue") {
        return auriIssuesEl("div", { class: "row" }, auriIssuesEl("span", { class: "chip", text: text.notAnIssue }),
          button(text.change, () => { this._changing = key; this._render(); }));
      }
      const item = decided.item_id ? items.find((x) => x.id === decided.item_id) : null;
      return auriIssuesEl("div", { class: "row" },
        auriIssuesEl("span", { class: "chip good", text: decided.decision === "new" ? text.addedNew : text.addedTo(item?.summary) }),
        item ? button(text.openItem, () => this._open(item.id)) : null);
    }
    const open = items.filter((x) => !x.done)
      .sort((a, b) => Number(b.room === finding.room) - Number(a.room === finding.room) || (b.created_at || "").localeCompare(a.created_at || ""));
    if (this._pickingFor === key && open.length) {
      const field = `pick:${key}`;
      const select = this._field("select", field, { "aria-label": text.pickItem });
      for (const x of open) {
        select.append(auriIssuesEl("option", { value: x.id, text: x.room ? `${x.summary} (${x.room})` : x.summary }));
      }
      select.value = open.some((x) => x.id === this._drafts[field]) ? this._drafts[field] : open[0].id;
      return auriIssuesEl("div", {},
        auriIssuesEl("label", { text: text.pickItem }), select,
        auriIssuesEl("div", { class: "row" },
          button(text.add, () => this._decide(session, finding, "add", select.value), false),
          button(AURI_ISSUES_TEXT.cancel, () => { this._pickingFor = null; this._render(); })));
    }
    return auriIssuesEl("div", { class: "row" },
      auriIssuesEl("button", { class: "button", type: "button", disabled: this._checkBusy, onclick: () => this._decide(session, finding, "new") },
        auriIssuesIcon("mdi:plus"), text.newItem),
      open.length ? button(text.addTo, () => { this._pickingFor = key; this._render(); }) : null,
      button(text.notIssue, () => this._decide(session, finding, "not_an_issue")));
  }

  async _decide(session, finding, decision, itemId) {
    if (this._checkBusy) {
      return;
    }
    this._checkBusy = true;
    this._render();
    const result = await this._ws({ type: `${AURI_CHECKS_WS}/review`, session_id: session.session_id, finding_id: finding.id, decision,
      ...(itemId ? { item_id: itemId } : {}) });
    this._checkBusy = false;
    if (result !== false) {
      this._pickingFor = null;
      this._changing = null;
      this._forget(`pick:${session.session_id}/${finding.id}`);
    }
    this._render();
  }

  _renderRequests(session) {
    const text = AURI_CHECKS_TEXT;
    return auriIssuesEl("div", { class: "card" }, auriIssuesEl("div", { class: "summary", text: text.asked }),
      ...session.requests.map((request) => auriIssuesEl("div", { class: "finding" },
        auriIssuesEl("div", { text: request.ask }),
        auriIssuesEl("div", { class: "meta" },
          request.room ? auriIssuesEl("span", { class: "chip", text: request.room }) : null,
          auriIssuesEl("span", { class: `chip${request.status === "answered" ? " good" : ""}`,
            text: request.status === "answered" ? text.answered : text.notAnswered })),
        request.photos.length || request.video
          ? auriIssuesEl("div", { class: "grid small" }, ...request.photos.map((url) =>
              auriIssuesEl("div", { class: "tile", role: "button", tabindex: "0", onclick: () => this._viewMedia("photo", url) },
                auriIssuesEl("img", { src: url, alt: "", loading: "lazy" }))),
              request.video
                ? auriIssuesEl("div", { class: "tile", role: "button", tabindex: "0", onclick: () => this._viewMedia("video", request.video) },
                    auriIssuesEl("video", { src: request.video, preload: "metadata", muted: true, playsinline: true }),
                    auriIssuesEl("ha-icon", { class: "play", icon: "mdi:play-circle" }))
                : null)
          : null)));
  }

  // Today's video and the reference, each the rooms joined in order: a button per room starts it there.
  _renderWatch(session) {
    const text = AURI_CHECKS_TEXT;
    const rows = [];
    for (const group of session.groups) {
      for (const [url, layout, label] of [[group.today, group.layout_today, text.today], [group.reference, group.layout_reference, text.theReference]]) {
        if (!url) {
          continue;
        }
        const seen = new Set();
        const rooms = (layout || []).filter((span) => !seen.has(span.room) && seen.add(span.room));
        rows.push(auriIssuesEl("div", { class: "chapters" }, auriIssuesEl("span", { class: "meta", text: label }),
          ...(rooms.length ? rooms : [{ room: label, start: 0 }]).map((span) => auriIssuesEl("button", { class: "chapter", type: "button",
            text: span.room, onclick: () => this._viewMedia("video", url, null, span.start) }))));
      }
    }
    return rows.length ? auriIssuesEl("div", { class: "card" }, auriIssuesEl("div", { class: "summary", text: text.watch }), ...rows) : null;
  }

  _renderNewReference(session) {
    const text = AURI_CHECKS_TEXT;
    const prefix = `ref:${session.session_id}:`;
    const asking = (this._confirm || "").startsWith(prefix) ? this._confirm.slice(prefix.length) : null;
    const set = async (room) => {
      this._confirm = null;
      this._checkBusy = true;
      this._render();
      const result = await this._ws({ type: `${AURI_CHECKS_WS}/reference_set`, session_id: session.session_id, room });
      this._checkBusy = false;
      if (result !== false) {
        auriIssuesToast(this, text.referenceQueued(room));
      }
      this._render();
    };
    return auriIssuesEl("div", { class: "card" },
      auriIssuesEl("div", { class: "summary", text: text.newReference }),
      auriIssuesEl("div", { class: "hint", text: text.newReferenceHint }),
      asking
        ? auriIssuesEl("div", { class: "row" },
            auriIssuesEl("span", { class: "sure", text: text.newReferenceSure(asking) }),
            auriIssuesEl("button", { class: "button", type: "button", text: text.replace, onclick: () => set(asking) }),
            auriIssuesEl("button", { class: "button plain", type: "button", text: AURI_ISSUES_TEXT.no, onclick: () => { this._confirm = null; this._render(); } }))
        : auriIssuesEl("div", { class: "row" }, ...session.rooms.map((room) => auriIssuesEl("button", { class: "button plain", type: "button", text: room,
            disabled: this._checkBusy, onclick: () => { this._confirm = `${prefix}${room}`; this._render(); } }))));
  }

  _renderMissed(session) {
    const text = AURI_CHECKS_TEXT;
    const id = session.session_id;
    const words = this._field("textarea", `missed:${id}`, { maxlength: "300", "aria-label": text.missedText, placeholder: text.missedText });
    const room = this._field("input", `missed-room:${id}`, { type: "text", maxlength: "40", "aria-label": AURI_ISSUES_TEXT.room,
      placeholder: AURI_ISSUES_TEXT.room, style: "margin-top:8px" });
    const add = auriIssuesEl("input", { type: "checkbox", checked: Boolean(this._missedAdd[id]),
      onchange: (event) => { this._missedAdd[id] = event.target.checked; } });
    const send = async () => {
      const said = words.value.trim();
      if (!said || this._checkBusy) {
        words.focus();
        return;
      }
      const where = room.value.trim();
      this._checkBusy = true;
      this._render();
      const result = await this._ws({ type: `${AURI_CHECKS_WS}/missed`, session_id: id, text: said, room: where,
        add_item: Boolean(this._missedAdd[id]) });
      this._checkBusy = false;
      if (result !== false) {
        this._forget(`missed:${id}`, `missed-room:${id}`);
        this._missedAdd[id] = false;
        auriIssuesToast(this, text.missedSent);
      }
      this._render();
    };
    return auriIssuesEl("div", { class: "card" },
      auriIssuesEl("div", { class: "summary", text: text.missed }),
      auriIssuesEl("div", { class: "hint", text: text.missedHint }),
      session.missed.length
        ? auriIssuesEl("ul", { class: "notes" }, ...session.missed.map((m) => auriIssuesEl("li", { text: m.room ? `${m.text} (${m.room})` : m.text })))
        : null,
      words, room,
      auriIssuesEl("label", { class: "consent" }, add, auriIssuesEl("span", { text: text.alsoAdd })),
      auriIssuesEl("div", { class: "row" }, auriIssuesEl("button", { class: "button", type: "button", text: text.send, disabled: this._checkBusy, onclick: send })));
  }

  _renderDeleteCheck(session) {
    const text = AURI_CHECKS_TEXT;
    const key = `delete:${session.session_id}`;
    const remove = async () => {
      this._confirm = null;
      if (await this._ws({ type: `${AURI_CHECKS_WS}/delete`, session_id: session.session_id }) !== false) {
        this._openCheck(null);
      }
    };
    return auriIssuesEl("div", { class: "row" }, ...(this._confirm === key
      ? [auriIssuesEl("span", { class: "sure", text: text.deleteCheckSure }),
         auriIssuesEl("button", { class: "button danger", type: "button", text: AURI_ISSUES_TEXT.yes, onclick: remove }),
         auriIssuesEl("button", { class: "button plain", type: "button", text: AURI_ISSUES_TEXT.no, onclick: () => { this._confirm = null; this._render(); } })]
      : [auriIssuesEl("button", { class: "button plain", type: "button", text: text.deleteCheck, onclick: () => { this._confirm = key; this._render(); } })]));
  }

  // Cleaners' links: Hey Auri keeps them (a hash of each), so the list is asked for each time the view opens.
  async _loadLinks() {
    if (this._linksLoading) {
      return;
    }
    this._linksLoading = true;
    const result = await this._ws({ type: `${AURI_CHECKS_WS}/links` });
    this._linksLoading = false;
    this._links = result ? result.links || [] : false;
    this._render();
  }

  _renderCleaners() {
    const text = AURI_CHECKS_TEXT;
    if (this._links === null) {
      this._loadLinks();
      return [auriIssuesEl("div", { class: "empty", text: text.loading })];
    }
    if (this._links === false) {
      return [auriIssuesEl("div", { class: "empty", text: text.loadFailed }),
        auriIssuesEl("div", { class: "row" }, auriIssuesEl("button", { class: "button plain", type: "button", text: text.tryAgain,
          onclick: () => { this._links = null; this._render(); } }))];
    }
    const out = [];
    if (this._newLink) {
      out.push(this._renderLinkShare(this._newLink));
    }
    out.push(auriIssuesEl("div", { class: "hint", text: text.cleanersHint }));
    out.push(...this._links.map((link) => this._renderCleaner(link)));
    if (!this._links.length) {
      out.push(auriIssuesEl("div", { class: "meta", text: text.noCleaners }));
    }
    out.push(this._renderAddCleaner());
    return out;
  }

  _renderAddCleaner() {
    const text = AURI_CHECKS_TEXT;
    const name = this._field("input", "cleaner-name", { type: "text", maxlength: "60", autocomplete: "off", "aria-label": text.name });
    const language = this._field("select", "cleaner-language", { "aria-label": text.language });
    for (const [code, label] of text.languages) {
      language.append(auriIssuesEl("option", { value: code, text: label }));
    }
    language.value = this._drafts["cleaner-language"] || "en";
    const anyTime = auriIssuesEl("input", { type: "checkbox", checked: Boolean(this._cleanerAnyTime),
      onchange: (event) => { this._cleanerAnyTime = event.target.checked; } });
    const create = async () => {
      const value = name.value.trim();
      if (!value) {
        name.focus();
        return;
      }
      const chosen = language.value;
      this._checkBusy = true;
      this._render();
      const result = await this._ws({ type: `${AURI_CHECKS_WS}/link_create`, name: value, language: chosen,
        allow_any_time: Boolean(this._cleanerAnyTime) });
      this._checkBusy = false;
      if (result) {
        this._forget("cleaner-name", "cleaner-language");
        this._cleanerAnyTime = false;
        this._newLink = { name: result.link?.name || value, url: result.url };
        this._links = null;
      }
      this._render();
    };
    return auriIssuesEl("div", { class: "card" },
      auriIssuesEl("div", { class: "summary", text: text.addCleaner }),
      auriIssuesEl("label", { text: text.name }), name,
      auriIssuesEl("label", { text: text.language }), language,
      auriIssuesEl("label", { class: "consent" }, anyTime, auriIssuesEl("span", { text: text.anyTime })),
      auriIssuesEl("div", { class: "row" }, auriIssuesEl("button", { class: "button", type: "button", text: text.create, disabled: this._checkBusy, onclick: create })));
  }

  _renderCleaner(link) {
    const text = AURI_CHECKS_TEXT;
    const language = (text.languages.find(([code]) => code === link.language) || [null, link.language])[1];
    const asking = this._confirm === `rotate:${link.link_id}` ? "rotate" : this._confirm === `revoke:${link.link_id}` ? "revoke" : null;
    const call = async (type, changes = {}) => {
      this._confirm = null;
      this._checkBusy = true;
      this._render();
      const result = await this._ws({ type: `${AURI_CHECKS_WS}/${type}`, link_id: link.link_id, ...changes });
      this._checkBusy = false;
      if (result) {
        if (result.url) {
          this._newLink = { name: link.name, url: result.url };
        }
        if (changes.approve_device) {
          auriIssuesToast(this, text.phoneAllowed);
        }
        this._links = null;
      }
      this._render();
    };
    const button = (words, onclick, kind = "plain") => auriIssuesEl("button", { class: `button ${kind}`, type: "button", text: words,
      disabled: this._checkBusy, onclick });
    const anyTime = auriIssuesEl("input", { type: "checkbox", checked: Boolean(link.allow_any_time), disabled: this._checkBusy,
      onchange: (event) => call("link_update", { allow_any_time: event.target.checked }) });
    const actions = asking
      ? [auriIssuesEl("span", { class: "sure", text: asking === "rotate" ? text.newLinkSure : text.removeSure(link.name) }),
         button(asking === "rotate" ? text.newLink : text.remove, () => (asking === "rotate" ? call("link_update", { rotate: true }) : call("link_revoke")), "danger"),
         button(AURI_ISSUES_TEXT.no, () => { this._confirm = null; this._render(); })]
      : [link.bound ? button(text.allowPhone, () => call("link_update", { approve_device: true })) : null,
         button(text.newLink, () => { this._confirm = `rotate:${link.link_id}`; this._render(); }),
         button(text.remove, () => { this._confirm = `revoke:${link.link_id}`; this._render(); })];
    return auriIssuesEl("div", { class: "card" },
      auriIssuesEl("div", { class: "summary", text: link.name }),
      auriIssuesEl("div", { class: "meta" },
        auriIssuesEl("span", { class: "chip", text: language }),
        auriIssuesEl("span", { class: "chip", text: link.allow_any_time ? text.always : text.between }),
        link.bound ? text.onPhone(auriIssuesDate(link.bound_at)) : text.notOpened),
      auriIssuesEl("label", { class: "consent" }, anyTime, auriIssuesEl("span", { text: text.anyTime })),
      auriIssuesEl("div", { class: "row" }, ...actions));
  }

  // A cleaner's new link: shown this once (Hey Auri keeps only a hash of it, the hub nothing).
  _renderLinkShare(newLink) {
    const text = AURI_CHECKS_TEXT;
    const url = newLink.url;
    const field = auriIssuesEl("input", { type: "text", readonly: true, class: "link", value: url, "aria-label": text.linkFor(newLink.name),
      onfocus: (event) => event.target.select() });
    const copy = async () => {
      try {
        await navigator.clipboard.writeText(url);
        auriIssuesToast(this, text.copied);
      } catch (err) {
        field.focus();
        field.select();
      }
    };
    const qr = auriQrCode(url);
    return auriIssuesEl("div", { class: "card" },
      auriIssuesEl("div", { class: "summary", text: text.linkFor(newLink.name) }),
      auriIssuesEl("div", { class: "hint", text: text.linkOnce }),
      field,
      auriIssuesEl("div", { class: "row" },
        auriIssuesEl("button", { class: "button", type: "button", onclick: copy }, auriIssuesIcon("mdi:content-copy"), text.copy),
        navigator.share
          ? auriIssuesEl("button", { class: "button plain", type: "button", text: text.share,
              onclick: () => navigator.share({ title: text.emailSubject, url }).catch(() => {}) })
          : null,
        auriIssuesEl("a", { class: "button plain", text: text.email,
          href: `mailto:?subject=${encodeURIComponent(text.emailSubject)}&body=${encodeURIComponent(text.emailBody(url))}` })),
      qr,
      auriIssuesEl("div", { class: "row" }, auriIssuesEl("button", { class: "button plain", type: "button", text: text.done,
        onclick: () => { this._newLink = null; this._render(); } })));
  }

  async _loadReferences() {
    if (this._refsLoading) {
      return;
    }
    this._refsLoading = true;
    const result = await this._ws({ type: `${AURI_CHECKS_WS}/references` });
    this._refsLoading = false;
    this._refs = result ? result.references || [] : false;
    this._render();
  }

  _renderReferences() {
    const text = AURI_CHECKS_TEXT;
    if (this._refs === null) {
      this._loadReferences();
      return [auriIssuesEl("div", { class: "empty", text: text.loading })];
    }
    if (this._refs === false) {
      return [auriIssuesEl("div", { class: "empty", text: text.loadFailed }),
        auriIssuesEl("div", { class: "row" }, auriIssuesEl("button", { class: "button plain", type: "button", text: text.tryAgain,
          onclick: () => { this._refs = null; this._render(); } }))];
    }
    const out = [auriIssuesEl("div", { class: "hint", text: text.refsHint })];
    if (!this._refs.length) {
      out.push(auriIssuesEl("div", { class: "empty", text: text.noRefs }));
    }
    const sorted = [...this._refs].sort((a, b) => (a.order ?? 0) - (b.order ?? 0));
    for (const ref of sorted) {
      const key = `deleteref:${ref.room}`;
      const remove = async () => {
        this._confirm = null;
        this._checkBusy = true;
        this._render();
        const result = await this._ws({ type: `${AURI_CHECKS_WS}/reference_delete`, room: ref.room });
        this._checkBusy = false;
        if (result) {
          this._refs = null;
        }
        this._render();
      };
      out.push(auriIssuesEl("div", { class: "card" },
        auriIssuesEl("div", { class: "summary", text: ref.room }),
        auriIssuesEl("div", { class: "meta", text: [auriChecksDuration(ref.seconds), text.savedOn(auriIssuesDate(ref.updated_at))].join(" · ") }),
        auriIssuesEl("div", { class: "row" }, ...(this._confirm === key
          ? [auriIssuesEl("span", { class: "sure", text: text.deleteRefSure(ref.room) }),
             auriIssuesEl("button", { class: "button danger", type: "button", text: AURI_ISSUES_TEXT.yes, disabled: this._checkBusy, onclick: remove }),
             auriIssuesEl("button", { class: "button plain", type: "button", text: AURI_ISSUES_TEXT.no, onclick: () => { this._confirm = null; this._render(); } })]
          : [auriIssuesEl("button", { class: "button plain", type: "button", text: AURI_ISSUES_TEXT.delete,
              onclick: () => { this._confirm = key; this._render(); } })]))));
    }
    if (this._checks.status?.enabled) {
      out.push(this._renderStart(this._checks.status));
    }
    return out;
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
