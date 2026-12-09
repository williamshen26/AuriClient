// Hey Auri's chat (Hey Auri Client, frontend.py; plan auri-chat-attachments.md, 2026-12-05).
//
// - A page in Home Assistant's sidebar ("Hey Auri", auri-chat-panel) and a card for dashboards (auri-chat-card), with
//   the same chat (auri-chat) inside. It works in browsers and inside the phone apps, whose Assist button opens the
//   app's own Assist screen, where nothing can be added.
// - It talks to Auri through Home Assistant (conversation/process, with Hey Auri's agent from
//   hey_auri_client/chat_agents) as the signed-in person, with no device: Auri shows pictures and videos in its
//   replies, as in Home Assistant's own chat.
// - Photos: the paperclip (the camera or the gallery on a phone), paste, or drop; up to AURI_CHAT_MAX_PHOTOS a message.
//   The browser shrinks each to AURI_CHAT_UPLOAD_SIDE px as a JPEG, which leaves its EXIF behind (the place it was
//   taken never leaves the device), and sends it to the hub (attachments.py). The hub keeps it with Auri's pictures
//   and answers with its short link. A message goes out as its words plus ![](link) for each photo: the hub turns the
//   links into markers and shows Auri the photos.
// - The person's words reach the page only as text; Auri's replies go through Home Assistant's ha-markdown, which
//   sanitizes them. A YouTube video in a reply comes as YouTube's player, which one tap plays (auriChatVideo); Home
//   Assistant's own chat shows its thumbnail instead (the end of auri-sticky-note-card.js). Messages keep their
//   elements as the chat moves on (_messageNode, _place), so a video goes on playing.
// - The chat is kept for the browser tab, per person (sessionStorage), so it's still there after moving around.
// - Voice, as Home Assistant's own chat does it: the mic records 16-bit audio (an AudioWorklet), and Home Assistant's
//   speech-to-text turns it into words (assist_pipeline/run from "stt" to "stt", the audio as binary frames that start
//   with the run's handler id; an empty frame ends it). The words then go out like a typed message, with the photos
//   attached, which a whole pipeline run couldn't carry. After a spoken message Auri's reply is spoken too (a "tts"
//   run of the same pipeline), unless replies are muted; a reply that asks something opens the mic again.
//   Browsers only give the microphone to secure pages (https, or the hub itself as localhost). On an http address, as
//   hubs are at home, the mic opens the phone app's own Assist screen, which listens anyway; the hub brings what's said
//   there, and Auri's replies, into this chat (chat_voice.py). In a browser there, the mic says it needs https.

const AURI_CHAT_MAX_PHOTOS = 3;
const AURI_CHAT_UPLOAD_SIDE = 2048;
const AURI_CHAT_UPLOAD_QUALITY = 0.9;
const AURI_CHAT_KEPT = 60;
const AURI_CHAT_STORE = "hey-auri-chat:";
const AURI_CHAT_UPLOAD_URL = "/api/hey_auri_client/attachments";
const AURI_CHAT_IMAGE_NAME = /\.(jpe?g|png|webp|gif|bmp|heic|heif|avif|tiff?)$/i;
// "off" when the person muted Auri's spoken replies (this browser).
const AURI_CHAT_SPEAK_KEY = "hey-auri-chat-speak";
// Audio a phone keeps for the listening that's still waiting for its run: 10 s.
const AURI_CHAT_MAX_BUFFERED = 10;
// A silent WAV, played in the tap on the mic: Safari then lets the same audio element play the spoken reply later.
const AURI_CHAT_SILENCE = "data:audio/wav;base64,UklGRiQAAABXQVZFZm10IBAAAAABAAEAQB8AAIA+AAACABAAZGF0YQAAAAA=";
// The microphone's samples as 16-bit integers, in blocks as the browser gives them (Home Assistant resamples).
const AURI_CHAT_RECORDER = `
class AuriChatRecorder extends AudioWorkletProcessor {
  process(inputs) {
    const channel = inputs[0] && inputs[0][0];
    if (channel && channel.length) {
      const data = new Int16Array(channel.length);
      for (let i = 0; i < channel.length; i++) {
        const sample = Math.max(-1, Math.min(1, channel[i]));
        data[i] = sample < 0 ? sample * 0x8000 : sample * 0x7fff;
      }
      this.port.postMessage(data, [data.buffer]);
    }
    return true;
  }
}
registerProcessor("auri-chat-recorder", AuriChatRecorder);
`;

const AURI_CHAT_TEXT = {
  title: "Hey Auri",
  placeholder: "Message Auri",
  attach: "Attach photos",
  send: "Send",
  newChat: "New chat",
  remove: "Remove photo",
  photo: "Photo",
  thinking: "Auri is thinking",
  empty: "Ask Auri anything, or send a photo.",
  drop: "Drop photos here",
  tooMany: `Up to ${AURI_CHAT_MAX_PHOTOS} photos a message.`,
  notPicture: "That isn't a photo Auri can read.",
  tooLarge: "That photo is too large.",
  uploadFailed: "Couldn't add that photo.",
  noAgent: "Hey Auri isn't set up on this hub.",
  failed: "Auri couldn't answer",
  talk: "Talk to Auri",
  stopTalking: "Stop listening",
  listening: "Listening…",
  transcribing: "Getting your words…",
  notHeard: "Auri didn't catch that.",
  voiceInsecure:
    "Voice needs a secure connection. Open Home Assistant at its https address (your remote address) to talk to Auri here.",
  voiceNoPipeline: "No voice assistant with speech-to-text is set up in Home Assistant.",
  voiceNoAuri: "No voice assistant in Home Assistant uses Hey Auri yet (Settings → Voice assistants).",
  micBlocked: "The microphone is blocked: allow it for this site in the browser's settings.",
  micMissing: "No microphone was found.",
  micBusy: "Another app is using the microphone.",
  voiceFailed: "Voice didn't work",
  speakOn: "Auri speaks its replies to what you say. Tap to mute.",
  speakOff: "Auri's replies are muted. Tap to have them spoken.",
};

const AURI_CHAT_STYLE = `
  :host {
    display: block;
    color: var(--primary-text-color);
    font-family: var(--paper-font-body1_-_font-family, var(--ha-font-family-body, inherit));
  }
  .chat {
    position: relative;
    display: flex;
    flex-direction: column;
    height: 100%;
    min-height: 0;
  }
  .log {
    flex: 1 1 auto;
    min-height: 0;
    overflow-y: auto;
    overscroll-behavior: contain;
  }
  .log-inner {
    box-sizing: border-box;
    min-height: 100%;
    padding: 16px calc(16px + var(--auri-chat-right-inset, 0px)) 16px calc(16px + var(--auri-chat-left-inset, 0px));
    display: flex;
    flex-direction: column;
    gap: 10px;
  }
  .empty {
    margin: auto;
    text-align: center;
    color: var(--secondary-text-color);
    padding: 24px;
  }
  .empty ha-icon {
    --mdc-icon-size: 40px;
    display: block;
    margin: 0 auto 8px;
    color: var(--primary-color);
  }
  .msg {
    max-width: min(80%, 640px);
    padding: 10px 14px;
    border-radius: 16px;
    overflow-wrap: anywhere;
    line-height: 1.45;
  }
  .msg.user {
    align-self: flex-end;
    background: var(--primary-color);
    color: var(--text-primary-color, #fff);
    border-bottom-right-radius: 4px;
  }
  .msg.auri {
    align-self: flex-start;
    background: var(--secondary-background-color);
    border-bottom-left-radius: 4px;
  }
  .msg.error {
    color: var(--error-color, #db4437);
  }
  .msg .text {
    white-space: pre-wrap;
  }
  .msg ha-markdown {
    display: block;
  }
  .msg .sticker {
    display: block;
    width: 96px;
    height: 96px;
    margin: -4px 0 2px -6px;
  }
  .msg .video {
    width: 480px;
    max-width: 100%;
    aspect-ratio: 16 / 9;
    margin: 4px 0;
    border-radius: 10px;
    overflow: hidden;
    background: #000;
  }
  .msg .video iframe {
    display: block;
    width: 100%;
    height: 100%;
    border: 0;
  }
  .photos {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    justify-content: flex-end;
  }
  .text + .photos {
    margin-top: 8px;
  }
  .photos a {
    display: block;
    line-height: 0;
  }
  .photos img {
    width: 160px;
    height: 160px;
    object-fit: cover;
    border-radius: 10px;
    background: rgba(0, 0, 0, 0.1);
  }
  .photos.one img {
    width: auto;
    height: auto;
    max-width: min(260px, 100%);
    max-height: 320px;
    object-fit: contain;
  }
  .thinking {
    display: flex;
    gap: 5px;
    align-items: center;
    min-height: 20px;
  }
  .thinking span {
    width: 7px;
    height: 7px;
    border-radius: 50%;
    background: var(--secondary-text-color);
    animation: auri-dot 1.2s infinite ease-in-out;
  }
  .thinking span:nth-child(2) {
    animation-delay: 0.15s;
  }
  .thinking span:nth-child(3) {
    animation-delay: 0.3s;
  }
  @keyframes auri-dot {
    0%, 80%, 100% { opacity: 0.25; transform: translateY(0); }
    40% { opacity: 1; transform: translateY(-3px); }
  }
  .composer {
    flex: 0 0 auto;
    border-top: 1px solid var(--divider-color);
    padding: 8px calc(12px + var(--auri-chat-right-inset, 0px)) calc(8px + var(--auri-chat-bottom-inset, 0px))
      calc(12px + var(--auri-chat-left-inset, 0px));
    background: var(--card-background-color, var(--primary-background-color));
  }
  .chips {
    display: flex;
    gap: 8px;
    padding: 4px 4px 8px;
    overflow-x: auto;
  }
  .chips:empty {
    display: none;
  }
  .chip {
    position: relative;
    flex: 0 0 auto;
    width: 64px;
    height: 64px;
    border-radius: 10px;
    overflow: hidden;
    background: var(--secondary-background-color);
  }
  .chip img {
    width: 100%;
    height: 100%;
    object-fit: cover;
  }
  .chip.uploading img {
    opacity: 0.45;
  }
  .chip.error {
    outline: 2px solid var(--error-color, #db4437);
    outline-offset: -2px;
  }
  .chip .spinner {
    position: absolute;
    inset: 0;
    margin: auto;
    width: 22px;
    height: 22px;
    border: 3px solid rgba(255, 255, 255, 0.6);
    border-top-color: var(--primary-color);
    border-radius: 50%;
    animation: auri-spin 0.8s linear infinite;
  }
  .chip .bad {
    position: absolute;
    inset: 0;
    display: flex;
    align-items: center;
    justify-content: center;
    color: var(--error-color, #db4437);
    font-weight: bold;
    font-size: 22px;
    background: rgba(255, 255, 255, 0.55);
  }
  @keyframes auri-spin {
    to { transform: rotate(360deg); }
  }
  .chip button {
    position: absolute;
    top: 2px;
    right: 2px;
    width: 22px;
    height: 22px;
    border: none;
    border-radius: 50%;
    padding: 0;
    background: rgba(0, 0, 0, 0.6);
    color: #fff;
    font-size: 14px;
    line-height: 22px;
    cursor: pointer;
  }
  .row {
    display: flex;
    align-items: flex-end;
    gap: 6px;
  }
  textarea {
    flex: 1 1 auto;
    /* _grow sets the height to the scrollHeight, which counts the padding: so does this height. */
    box-sizing: border-box;
    min-height: 42px;
    max-height: 152px;
    resize: none;
    border: none;
    outline: none;
    border-radius: 20px;
    padding: 10px 14px;
    background: var(--secondary-background-color);
    color: var(--primary-text-color);
    font: inherit;
    font-size: 16px;
    line-height: 22px;
  }
  textarea:focus-visible {
    box-shadow: 0 0 0 2px var(--primary-color);
  }
  .icon {
    flex: 0 0 auto;
    width: 42px;
    height: 42px;
    border: none;
    border-radius: 50%;
    background: transparent;
    color: var(--secondary-text-color);
    cursor: pointer;
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 0;
  }
  .icon:hover:not(:disabled) {
    background: var(--secondary-background-color);
  }
  .icon.send {
    color: var(--primary-color);
  }
  .icon:disabled {
    opacity: 0.4;
    cursor: default;
  }
  .icon.mic.unavailable {
    opacity: 0.45;
  }
  .icon.mic.listening {
    color: var(--text-primary-color, #fff);
    background: var(--primary-color);
    box-shadow: 0 0 0 calc(3px + var(--auri-level, 0) * 10px) rgba(var(--rgb-primary-color, 3, 169, 244), 0.25);
    transition: box-shadow 0.08s linear;
  }
  .icon.mic.waiting {
    color: var(--primary-color);
    animation: auri-wait 1s infinite ease-in-out;
  }
  @keyframes auri-wait {
    50% { opacity: 0.35; }
  }
  .drop {
    position: absolute;
    inset: 0;
    display: none;
    align-items: center;
    justify-content: center;
    background: rgba(var(--rgb-primary-color, 3, 169, 244), 0.12);
    border: 2px dashed var(--primary-color);
    border-radius: 12px;
    color: var(--primary-color);
    font-weight: 500;
    pointer-events: none;
  }
  .chat.dragging .drop {
    display: flex;
  }
  .notice {
    color: var(--secondary-text-color);
    text-align: center;
    padding: 8px;
  }
  input[type="file"] {
    display: none;
  }
`;

// The markdown element Home Assistant draws its own chat with; set as an attribute until it's defined.
function auriChatMarkdown(content) {
  const element = document.createElement("ha-markdown");
  if ("content" in element) {
    element.breaks = true;
    element.content = content;
  } else {
    element.setAttribute("breaks", "");
    element.setAttribute("content", content);
  }
  return element;
}

// pictures.py `video_block`: YouTube's thumbnail linking to the video (the same 11-character id), then its credit.
// Home Assistant's own chat drops players from replies, so a video arrives there as its thumbnail, and a tap puts the
// player in (the end of auri-sticky-note-card.js); YouTube's player on a phone then waits for a second tap. This page
// draws its own replies, so the player goes straight in: one tap plays it.
const AURI_CHAT_VIDEO_BLOCK =
  /\[!\[([^\]\n]*)\]\(https:\/\/i\.ytimg\.com\/vi\/([A-Za-z0-9_-]{11})\/hqdefault\.jpg\)\]\(https:\/\/www\.youtube\.com\/watch\?v=([A-Za-z0-9_-]{11})\)(?:\n(<small>[^\n]*<\/small>))?/g;

// stickers.py: a reply's sticker comes as its first line, a markdown picture of one of the client's own stickers.
const AURI_CHAT_STICKER =
  /^!\[([a-z_]{1,40})\]\((\/hey_auri_client\/stickers\/[a-z_]{1,40}\.svg(?:\?v=[0-9a-f]{1,32})?)\)[ \t]*(?:\n+|$)/;

// A reply's sticker, drawn above its words, and the rest of the reply: { sticker: { name, src } or null, rest }.
function auriChatSticker(text) {
  const match = String(text || "").match(AURI_CHAT_STICKER);
  if (!match) {
    return { sticker: null, rest: text };
  }
  return { sticker: { name: match[1], src: match[2] }, rest: text.slice(match[0].length) };
}

function auriChatStickerImage({ name, src }) {
  const image = document.createElement("img");
  image.className = "sticker";
  image.width = 96;
  image.height = 96;
  image.alt = name.replace(/_/g, " ");
  image.src = src;
  return image;
}

// A reply as its markdown and its videos, in order: [{ markdown }, { video: { id, title, credit } }, ...].
function auriChatReplyParts(text) {
  const parts = [];
  let at = 0;
  for (const match of text.matchAll(AURI_CHAT_VIDEO_BLOCK)) {
    if (match[2] !== match[3]) {
      continue;
    }
    if (match.index > at) {
      parts.push({ markdown: text.slice(at, match.index) });
    }
    parts.push({ video: { id: match[2], title: match[1].replace(/^▶\s*/, "").trim(), credit: match[4] || "" } });
    at = match.index + match[0].length;
  }
  if (at < text.length) {
    parts.push({ markdown: text.slice(at) });
  }
  return parts;
}

// YouTube's player (no cookies before it plays), then the video's title, channel and YouTube link. A player loads as
// it comes near the screen, so older replies' videos wait until scrolled to.
function auriChatVideo({ id, title, credit }) {
  const box = document.createElement("div");
  box.className = "video";
  const frame = document.createElement("iframe");
  frame.title = title || "YouTube video";
  frame.loading = "lazy";
  frame.allow = "autoplay; encrypted-media; picture-in-picture; fullscreen";
  frame.allowFullscreen = true;
  // Home Assistant's pages send no referrer (Referrer-Policy: no-referrer), and YouTube's player won't play without
  // one ("Error 153"). This frame sends the page's origin, nothing more.
  frame.referrerPolicy = "strict-origin-when-cross-origin";
  frame.src = `https://www.youtube-nocookie.com/embed/${id}?rel=0&playsinline=1`;
  box.appendChild(frame);
  return credit ? [box, auriChatMarkdown(credit)] : [box];
}

// Home Assistant loads ha-markdown with its markdown card: outside a dashboard (this page), ask for one.
let auriChatMarkdownLoading;
function auriChatLoadMarkdown() {
  if (customElements.get("ha-markdown")) {
    return Promise.resolve();
  }
  if (!auriChatMarkdownLoading) {
    auriChatMarkdownLoading = (async () => {
      try {
        const helpers = await window.loadCardHelpers?.();
        helpers?.createCardElement?.({ type: "markdown", content: " " });
      } catch (err) {
        // The replies show as plain text until it's there.
      }
    })();
  }
  return auriChatMarkdownLoading;
}

// A photo as the hub gets it: a JPEG at most AURI_CHAT_UPLOAD_SIDE across, drawn upright (EXIF orientation) on white
// (no transparency in a JPEG). A file the browser can't draw (HEIC in some browsers) goes as it is.
async function auriChatShrink(file) {
  try {
    const bitmap = await createImageBitmap(file, { imageOrientation: "from-image" });
    const scale = Math.min(1, AURI_CHAT_UPLOAD_SIDE / Math.max(bitmap.width, bitmap.height));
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
    const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", AURI_CHAT_UPLOAD_QUALITY));
    return blob || file;
  } catch (err) {
    return file;
  }
}

// Browsers give the microphone only to secure pages (https, or localhost), and need an AudioWorklet to record.
function auriChatVoiceSupported() {
  return Boolean(
    window.isSecureContext && window.AudioContext && window.AudioWorkletNode && navigator.mediaDevices?.getUserMedia
  );
}

function auriChatMicError(err) {
  const name = err?.name || "";
  if (name === "NotAllowedError" || name === "SecurityError") {
    return AURI_CHAT_TEXT.micBlocked;
  }
  if (name === "NotFoundError" || name === "OverconstrainedError") {
    return AURI_CHAT_TEXT.micMissing;
  }
  if (name === "NotReadableError") {
    return AURI_CHAT_TEXT.micBusy;
  }
  return `${AURI_CHAT_TEXT.voiceFailed}: ${err?.message || name || err}`;
}

// A reply as it's spoken: without its pictures, videos and credits (as pictures.py `without_pictures` does for Hey
// Auri's own voice; another voice would read them), and without markdown's marks.
function auriChatSpeakable(text) {
  return String(text || "")
    .replace(/\[!\[[^\]\n]*\]\([^)\s]*\)\]\([^)\s]*\)/g, " ")
    .replace(/!\[[^\]\n]*\]\([^)\s]*\)/g, " ")
    .replace(/<small>[\s\S]*?<\/small>/g, " ")
    .replace(/\[([^\]\n]+)\]\([^)\s]*\)/g, "$1")
    .replace(/<[^>]+>/g, " ")
    .replace(/^\s{0,3}(#{1,6}\s+|[-*+]\s+|\d+[.)]\s+|>\s?)/gm, "")
    .replace(/(\*\*|__)(.+?)\1/g, "$2")
    .replace(/(^|[^\w*])[*_]([^*_\n]+)[*_](?=[^\w*]|$)/g, "$1$2")
    .replace(/`{1,3}|~~/g, "")
    .replace(/[ \t]+/g, " ")
    .replace(/ ?\n ?/g, "\n")
    .replace(/\n{2,}/g, "\n")
    .trim();
}

function auriChatIsImage(file) {
  return Boolean(file) && ((file.type || "").startsWith("image/") || AURI_CHAT_IMAGE_NAME.test(file.name || ""));
}

function auriChatIcon(icon) {
  const element = document.createElement("ha-icon");
  element.setAttribute("icon", icon);
  return element;
}

// The mute button in the page's and the card's header.
function auriChatRenderSpeak(button, icon, on) {
  const name = on ? "mdi:volume-high" : "mdi:volume-off";
  icon.setAttribute("icon", name);
  icon.icon = name;
  const label = on ? AURI_CHAT_TEXT.speakOn : AURI_CHAT_TEXT.speakOff;
  button.title = label;
  button.setAttribute("aria-label", label);
  button.setAttribute("aria-pressed", String(!on));
}

function auriChatToast(from, message) {
  from.dispatchEvent(new CustomEvent("hass-notification", { detail: { message }, bubbles: true, composed: true }));
}

class AuriChat extends HTMLElement {
  constructor() {
    super();
    this._hass = null;
    this._agentId = null;
    this._agentChecked = false;
    this._conversationId = null;
    this._messages = [];
    this._nodes = new WeakMap(); // each message → its element (_messageNode)
    this._chips = [];
    this._busy = false;
    this._storeKey = null;
    this._dragDepth = 0;
    this._voice = null; // the listening under way: its recorder, its run and its audio
    this._pipeline = undefined; // the pipeline voice uses (undefined: not looked up yet; null: none)
    this._player = null; // plays the spoken replies (made in a tap on the mic, which Safari needs)
    this._speaking = 0; // the spoken reply under way, so a newer one wins
    this._spokenTurns = null; // what's said through the app's Assist screen: the subscription, a promise
    this._build();
  }

  connectedCallback() {
    this._followApp();
  }

  disconnectedCallback() {
    // Leaving the page stops the microphone and the speaking.
    this._cancelVoice();
    this._stopSpeaking();
    this._unfollowApp();
  }

  get speakReplies() {
    try {
      return window.localStorage.getItem(AURI_CHAT_SPEAK_KEY) !== "off";
    } catch (err) {
      return true;
    }
  }

  set speakReplies(on) {
    try {
      window.localStorage.setItem(AURI_CHAT_SPEAK_KEY, on ? "on" : "off");
    } catch (err) {
      // Kept for this page only.
    }
    if (!on) {
      this._stopSpeaking();
    }
  }

  set hass(hass) {
    const first = !this._hass;
    this._hass = hass;
    if (first && hass) {
      this._restore();
      this._followApp();
      this._findAgent();
      auriChatLoadMarkdown().then(() => customElements.whenDefined("ha-markdown")).then(() => this._renderLog());
    }
  }

  get hass() {
    return this._hass;
  }

  // Whether the message box has the focus: on a phone, its keyboard is up.
  get typing() {
    return Boolean(this.shadowRoot) && this.shadowRoot.activeElement === this._input;
  }

  // From the card's or the page's header.
  newChat() {
    if (this._busy) {
      return;
    }
    this._cancelVoice();
    this._stopSpeaking();
    this._messages = [];
    this._conversationId = null;
    for (const chip of this._chips) {
      this._forgetChip(chip);
    }
    this._chips = [];
    this._save();
    this._renderLog();
    this._renderChips();
    this._updateSend();
    this._input.focus();
  }

  _build() {
    const root = this.attachShadow({ mode: "open" });
    const style = document.createElement("style");
    style.textContent = AURI_CHAT_STYLE;

    this._chat = document.createElement("div");
    this._chat.className = "chat";
    this._log = document.createElement("div");
    this._log.className = "log";
    this._log.setAttribute("role", "log");
    this._log.setAttribute("aria-live", "polite");
    this._logInner = document.createElement("div");
    this._logInner.className = "log-inner";
    this._log.appendChild(this._logInner);
    // The chat stays at its newest message while anything in it grows: Auri's replies (Home Assistant draws its
    // markdown a moment later), photos as they load, the page coming into view. Scrolling up lets go of it; scrolling
    // back to the bottom, or sending, holds it again. Only the person's own scrolling (wheel, touch, the scroll bar,
    // keys) lets go: a scroll event arrives after the fact, when another reply may already have grown below, and
    // judging by the distance alone then let go on its own (2026-12-06, the chat stopping short of a new reply).
    this._stick = true;
    this._userScrollAt = 0;
    const byPerson = () => {
      this._userScrollAt = Date.now();
    };
    for (const type of ["wheel", "touchstart", "touchmove", "pointerdown", "keydown"]) {
      this._log.addEventListener(type, byPerson, { passive: true });
    }
    this._log.addEventListener(
      "scroll",
      () => {
        if (this._log.scrollHeight - this._log.scrollTop - this._log.clientHeight < 48) {
          this._stick = true;
        } else if (Date.now() - this._userScrollAt < 1000) {
          this._stick = false;
        }
      },
      { passive: true }
    );
    if (window.ResizeObserver) {
      const keepDown = new ResizeObserver(() => {
        if (this._stick) {
          this._log.scrollTop = this._log.scrollHeight;
        }
      });
      keepDown.observe(this._logInner);
      keepDown.observe(this._log);
    }

    const composer = document.createElement("div");
    composer.className = "composer";
    this._chipsBox = document.createElement("div");
    this._chipsBox.className = "chips";
    const row = document.createElement("div");
    row.className = "row";

    this._attach = document.createElement("button");
    this._attach.className = "icon attach";
    this._attach.type = "button";
    this._attach.title = AURI_CHAT_TEXT.attach;
    this._attach.setAttribute("aria-label", AURI_CHAT_TEXT.attach);
    this._attach.appendChild(auriChatIcon("mdi:paperclip"));

    this._input = document.createElement("textarea");
    this._input.rows = 1;
    this._input.placeholder = AURI_CHAT_TEXT.placeholder;
    this._input.setAttribute("aria-label", AURI_CHAT_TEXT.placeholder);
    this._input.setAttribute("enterkeyhint", "send");

    this._sendButton = document.createElement("button");
    this._sendButton.className = "icon send";
    this._sendButton.type = "button";
    this._sendButton.title = AURI_CHAT_TEXT.send;
    this._sendButton.setAttribute("aria-label", AURI_CHAT_TEXT.send);
    this._sendButton.appendChild(auriChatIcon("mdi:send"));

    this._mic = document.createElement("button");
    this._mic.className = `icon mic${auriChatVoiceSupported() ? "" : " unavailable"}`;
    this._mic.type = "button";
    this._mic.title = AURI_CHAT_TEXT.talk;
    this._mic.setAttribute("aria-label", AURI_CHAT_TEXT.talk);
    this._mic.setAttribute("aria-pressed", "false");
    this._micIcon = auriChatIcon("mdi:microphone");
    this._mic.appendChild(this._micIcon);

    this._file = document.createElement("input");
    this._file.type = "file";
    this._file.accept = "image/*";
    this._file.multiple = true;

    const drop = document.createElement("div");
    drop.className = "drop";
    drop.textContent = AURI_CHAT_TEXT.drop;

    row.append(this._attach, this._input, this._mic, this._sendButton);
    composer.append(this._chipsBox, row, this._file);
    this._chat.append(this._log, composer, drop);
    root.append(style, this._chat);

    this._attach.addEventListener("click", () => this._file.click());
    this._file.addEventListener("change", () => {
      const files = [...(this._file.files || [])];
      this._file.value = "";
      this._addFiles(files);
    });
    this._sendButton.addEventListener("click", () => this._send());
    this._mic.addEventListener("click", () => this._toggleVoice());
    this._input.addEventListener("input", () => {
      this._grow();
      this._updateSend();
    });
    this._input.addEventListener("keydown", (event) => {
      // Enter sends on a keyboard (Shift+Enter is a new line); on a touch screen Enter is a new line and the button
      // sends. Never while an input method is still composing (Chinese, Japanese...).
      if (event.key !== "Enter" || event.shiftKey || event.isComposing || event.keyCode === 229) {
        return;
      }
      if (window.matchMedia?.("(pointer: coarse)").matches) {
        return;
      }
      event.preventDefault();
      this._send();
    });
    this._chat.addEventListener("paste", (event) => {
      const files = [...(event.clipboardData?.files || [])].filter(auriChatIsImage);
      if (files.length) {
        event.preventDefault();
        this._addFiles(files);
      }
    });
    this._chat.addEventListener("dragenter", (event) => {
      if (this._hasFiles(event)) {
        event.preventDefault();
        this._dragDepth += 1;
        this._chat.classList.add("dragging");
      }
    });
    this._chat.addEventListener("dragover", (event) => {
      if (this._hasFiles(event)) {
        event.preventDefault();
        event.dataTransfer.dropEffect = "copy";
      }
    });
    this._chat.addEventListener("dragleave", () => {
      this._dragDepth = Math.max(0, this._dragDepth - 1);
      if (!this._dragDepth) {
        this._chat.classList.remove("dragging");
      }
    });
    this._chat.addEventListener("drop", (event) => {
      if (!this._hasFiles(event)) {
        return;
      }
      event.preventDefault();
      this._dragDepth = 0;
      this._chat.classList.remove("dragging");
      this._addFiles([...(event.dataTransfer.files || [])]);
    });
    this._renderLog();
    this._updateSend();
  }

  _hasFiles(event) {
    return [...(event.dataTransfer?.types || [])].includes("Files");
  }

  _grow() {
    this._input.style.height = "auto";
    this._input.style.height = `${Math.min(this._input.scrollHeight, 152)}px`;
  }

  // ── The agent, and the chat kept for the tab ───────────────────────────────

  async _findAgent() {
    try {
      const result = await this._hass.callWS({ type: "hey_auri_client/chat_agents" });
      this._agentId = result?.agents?.[0]?.agent_id || null;
    } catch (err) {
      this._agentId = null;
    }
    this._agentChecked = true;
    this._renderLog();
    this._updateSend();
  }

  _restore() {
    const userId = this._hass?.user?.id;
    this._storeKey = userId ? `${AURI_CHAT_STORE}${userId}` : null;
    if (!this._storeKey) {
      return;
    }
    try {
      const kept = JSON.parse(window.sessionStorage.getItem(this._storeKey) || "null");
      if (kept && Array.isArray(kept.messages)) {
        this._messages = kept.messages
          .filter((message) => message && (message.who === "user" || message.who === "auri"))
          .map((message) => ({
            who: message.who,
            text: String(message.text || ""),
            photos: Array.isArray(message.photos) ? message.photos.map(String) : [],
            error: Boolean(message.error),
            notice: Boolean(message.notice),
            turn: typeof message.turn === "string" ? message.turn : undefined,
          }));
        this._conversationId = typeof kept.conversationId === "string" ? kept.conversationId : null;
      }
    } catch (err) {
      this._messages = [];
    }
    this._renderLog();
  }

  _save() {
    if (!this._storeKey) {
      return;
    }
    try {
      window.sessionStorage.setItem(
        this._storeKey,
        JSON.stringify({ conversationId: this._conversationId, messages: this._messages.slice(-AURI_CHAT_KEPT) })
      );
    } catch (err) {
      // Not kept for the tab: the chat on screen is unaffected.
    }
  }

  // ── Photos ─────────────────────────────────────────────────────────────────

  _addFiles(files) {
    const images = files.filter(auriChatIsImage);
    if (files.length && !images.length) {
      auriChatToast(this, AURI_CHAT_TEXT.notPicture);
      return;
    }
    const room = AURI_CHAT_MAX_PHOTOS - this._chips.length;
    if (images.length > room) {
      auriChatToast(this, AURI_CHAT_TEXT.tooMany);
    }
    for (const file of images.slice(0, Math.max(room, 0))) {
      const chip = { state: "uploading", preview: URL.createObjectURL(file), link: null, thumb: null };
      this._chips.push(chip);
      this._upload(chip, file);
    }
    this._renderChips();
    this._updateSend();
  }

  async _upload(chip, file) {
    let message = AURI_CHAT_TEXT.uploadFailed;
    try {
      const body = await auriChatShrink(file);
      const name = encodeURIComponent(file.name || "photo");
      const response = await this._hass.fetchWithAuth(`${AURI_CHAT_UPLOAD_URL}?name=${name}`, {
        method: "POST",
        body,
        headers: { "Content-Type": body.type || "application/octet-stream" },
      });
      const answer = await response.json().catch(() => ({}));
      if (response.ok && answer.link) {
        chip.link = answer.link;
        chip.thumb = answer.thumb || answer.link;
        chip.state = "ready";
      } else {
        message =
          answer.error === "not_a_picture"
            ? AURI_CHAT_TEXT.notPicture
            : answer.error === "too_large"
              ? AURI_CHAT_TEXT.tooLarge
              : AURI_CHAT_TEXT.uploadFailed;
        chip.state = "error";
      }
    } catch (err) {
      chip.state = "error";
    }
    if (chip.state === "error" && this._chips.includes(chip)) {
      auriChatToast(this, message);
    }
    this._renderChips();
    this._updateSend();
  }

  _forgetChip(chip) {
    if (chip.preview) {
      URL.revokeObjectURL(chip.preview);
      chip.preview = null;
    }
  }

  _renderChips() {
    this._chipsBox.replaceChildren(
      ...this._chips.map((chip) => {
        const box = document.createElement("div");
        box.className = `chip ${chip.state}`;
        const image = document.createElement("img");
        image.alt = AURI_CHAT_TEXT.photo;
        image.src = chip.thumb || chip.preview || "";
        // A file the browser can't show (HEIC) shows its thumbnail once the hub has made one.
        image.addEventListener("error", () => image.removeAttribute("src"), { once: true });
        box.appendChild(image);
        if (chip.state === "uploading") {
          const spinner = document.createElement("div");
          spinner.className = "spinner";
          box.appendChild(spinner);
        } else if (chip.state === "error") {
          const bad = document.createElement("div");
          bad.className = "bad";
          bad.textContent = "!";
          box.appendChild(bad);
        }
        const remove = document.createElement("button");
        remove.type = "button";
        remove.textContent = "✕";
        remove.title = AURI_CHAT_TEXT.remove;
        remove.setAttribute("aria-label", AURI_CHAT_TEXT.remove);
        remove.addEventListener("click", () => {
          this._chips = this._chips.filter((item) => item !== chip);
          this._forgetChip(chip);
          this._renderChips();
          this._updateSend();
        });
        box.appendChild(remove);
        return box;
      })
    );
  }

  // ── Sending ────────────────────────────────────────────────────────────────

  _updateSend() {
    const uploading = this._chips.some((chip) => chip.state === "uploading");
    const ready = this._chips.some((chip) => chip.state === "ready");
    const words = this._input.value.trim();
    const usable = Boolean(this._agentId);
    const listening = Boolean(this._voice);
    this._sendButton.disabled = !usable || this._busy || uploading || listening || (!words && !ready);
    this._attach.disabled = !usable || this._chips.length >= AURI_CHAT_MAX_PHOTOS;
    this._input.disabled = (this._agentChecked && !usable) || listening;
    // The mic stops a listening at any time, and starts one when a message could go out.
    this._mic.disabled = !listening && (!usable || this._busy || uploading);
  }

  // reopened: heard from the mic that opened by itself after Auri's question, so it may not have been said to Auri.
  async _send(spoken = false, reopened = false) {
    this._updateSend();
    if (this._sendButton.disabled) {
      return;
    }
    this._stopSpeaking();
    const words = this._input.value.trim();
    const photos = this._chips.filter((chip) => chip.state === "ready").map((chip) => chip.link);
    // What Auri gets: the words, then each photo's link as a markdown image (the hub swaps them for markers).
    const text = [words, ...photos.map((link) => `![](${link})`)].filter(Boolean).join("\n");
    for (const chip of this._chips) {
      this._forgetChip(chip);
    }
    this._chips = [];
    this._input.value = "";
    this._grow();
    this._messages.push({ who: "user", text: words, photos, error: false });
    this._busy = true;
    this._save();
    this._renderChips();
    this._renderLog();
    this._updateSend();
    try {
      const request = { type: "conversation/process", text, agent_id: this._agentId };
      if (this._conversationId) {
        request.conversation_id = this._conversationId;
        if (!reopened) {
          // Typed, or said after a tap: Auri always answers it. Not awaited: the hub takes messages in order.
          const mine = { type: "hey_auri_client/chat_voice/mine", conversation_id: this._conversationId };
          this._hass.callWS(mine).catch(() => {});
        }
      }
      const result = await this._hass.callWS(request);
      this._conversationId = result?.conversation_id || this._conversationId;
      const response = result?.response || {};
      const speech = response.speech?.plain?.speech || "";
      const error = response.response_type === "error";
      if (speech || error || !reopened) {
        this._messages.push({ who: "auri", text: speech || AURI_CHAT_TEXT.failed, photos: [], error });
      } // else Auri stayed silent: it wasn't said to Auri
      if (spoken && speech && !error) {
        // Spoken back, as Assist does after a spoken question; a reply that asks something opens the mic again.
        this._speakReply(speech, Boolean(result?.continue_conversation));
      }
    } catch (err) {
      const why = err?.message || err?.code || String(err || "");
      this._messages.push({ who: "auri", text: why ? `${AURI_CHAT_TEXT.failed}: ${why}` : AURI_CHAT_TEXT.failed,
        photos: [], error: true });
    } finally {
      this._busy = false;
      this._save();
      this._renderLog();
      this._updateSend();
      if (!window.matchMedia?.("(pointer: coarse)").matches) {
        this._input.focus();
      }
    }
  }

  // ── Voice ──────────────────────────────────────────────────────────────────

  async _toggleVoice() {
    if (this._voice) {
      // A second tap ends it: Home Assistant writes down what it heard so far, and it was said to Auri.
      this._voice.reopened = false;
      this._endAudio(this._voice);
      return;
    }
    if (!auriChatVoiceSupported()) {
      const app = this._app();
      if (app) {
        await this._talkInApp(app);
      } else {
        this._say(AURI_CHAT_TEXT.voiceInsecure);
      }
      return;
    }
    this._unlockPlayer(); // in the tap itself, before anything is awaited
    this._stopSpeaking();
    await this._listen();
  }

  // The pipeline whose speech-to-text (and voice) the chat uses: Hey Auri's, the preferred one if that's Auri's.
  async _voicePipeline() {
    if (this._pipeline) {
      return this._pipeline;
    }
    try {
      const result = await this._hass.callWS({ type: "assist_pipeline/pipeline/list" });
      const preferred = result?.preferred_pipeline;
      const listening = (result?.pipelines || []).filter((pipeline) => pipeline.stt_engine);
      const auris = listening.filter((pipeline) => pipeline.conversation_engine === this._agentId);
      this._pipeline =
        auris.find((pipeline) => pipeline.id === preferred) ||
        auris[0] ||
        listening.find((pipeline) => pipeline.id === preferred) ||
        listening[0] ||
        null;
    } catch (err) {
      this._pipeline = null;
    }
    return this._pipeline;
  }

  // The phone app, when the mic needs its Assist screen: this page isn't secure (null: it is, or it's in a browser).
  _app() {
    const app = this._hass?.auth?.external;
    return !auriChatVoiceSupported() && app?.config?.hasAssist && typeof app.fireMessage === "function" ? app : null;
  }

  // What's said on the app's Assist screen, from now on and lately (the app may have reloaded this page meanwhile).
  _followApp() {
    const app = this.isConnected ? this._app() : null;
    this._mic.classList.toggle("unavailable", !auriChatVoiceSupported() && !this._app());
    if (!app || this._spokenTurns) {
      return this._spokenTurns;
    }
    const following = this._hass.connection.subscribeMessage((turn) => this._spokenTurn(turn), {
      type: "hey_auri_client/chat_voice/subscribe",
    });
    this._spokenTurns = following;
    following.catch(() => {
      if (this._spokenTurns === following) {
        this._spokenTurns = null; // the next tap on the mic tries again
      }
    });
    return following;
  }

  _unfollowApp() {
    const following = this._spokenTurns;
    this._spokenTurns = null;
    following?.then((unsubscribe) => unsubscribe()).catch(() => {});
  }

  // The app's Assist screen comes up listening, with Auri's pipeline: the hub knows it's for this chat.
  async _talkInApp(app) {
    const pipeline = await this._voicePipeline();
    if (!pipeline || pipeline.conversation_engine !== this._agentId) {
      this._say(AURI_CHAT_TEXT.voiceNoAuri);
      return;
    }
    if (this._busy) {
      return;
    }
    try {
      await this._followApp();
      const started = await this._hass.callWS({
        type: "hey_auri_client/chat_voice/start",
        conversation_id: this._conversationId,
        photos: this._chips.filter((chip) => chip.state === "ready").map((chip) => chip.link),
      });
      this._conversationId = started.conversation_id;
      this._save();
      app.fireMessage({ type: "assist/show", payload: { pipeline_id: pipeline.id, start_listening: true } });
    } catch (err) {
      this._say(`${AURI_CHAT_TEXT.voiceFailed}: ${err?.message || err?.code || err}`);
    }
  }

  // Said on the app's Assist screen, and Auri's reply: each once, and only this chat's.
  _spokenTurn(turn) {
    if (
      !turn?.id ||
      turn.conversation_id !== this._conversationId ||
      this._messages.some((message) => message.turn === turn.id)
    ) {
      return;
    }
    const photos = Array.isArray(turn.photos) ? turn.photos.map(String) : [];
    this._messages.push({ who: "user", text: String(turn.said || ""), photos, error: false, turn: turn.id });
    this._messages.push({
      who: "auri",
      text: String(turn.reply || AURI_CHAT_TEXT.failed),
      photos: [],
      error: Boolean(turn.error),
      turn: turn.id,
    });
    // The photos attached here went with the words.
    const sent = this._chips.filter((chip) => photos.includes(chip.link));
    sent.forEach((chip) => this._forgetChip(chip));
    this._chips = this._chips.filter((chip) => !sent.includes(chip));
    this._save();
    this._renderChips();
    this._renderLog();
    this._updateSend();
  }

  async _listen(reopened = false) {
    const pipeline = await this._voicePipeline();
    if (!pipeline) {
      this._say(AURI_CHAT_TEXT.voiceNoPipeline);
      return;
    }
    if (this._voice || this._busy) {
      return;
    }
    const voice = {
      reopened, // by itself, after Auri's reply: not by a tap
      handlerId: null,
      sttStarted: false,
      ended: false, // no more audio (Home Assistant heard the end, or a tap)
      done: false, // the words came, or it failed: nothing more from this run
      buffered: [],
      bufferedSamples: 0,
      unsubscribe: null,
    };
    this._voice = voice;
    this._renderVoice();
    try {
      voice.stream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      });
      voice.context = new AudioContext();
      await voice.context.resume?.();
      const url = URL.createObjectURL(new Blob([AURI_CHAT_RECORDER], { type: "text/javascript" }));
      try {
        await voice.context.audioWorklet.addModule(url);
      } finally {
        URL.revokeObjectURL(url);
      }
      if (voice.ended || voice.done) {
        // Tapped off (or a new chat) before the microphone was ready: it goes off again.
        this._releaseAudio(voice);
        this._finishVoice(voice);
        return;
      }
      voice.source = voice.context.createMediaStreamSource(voice.stream);
      voice.node = new AudioWorkletNode(voice.context, "auri-chat-recorder");
      voice.node.port.onmessage = (event) => this._audio(voice, event.data);
      voice.source.connect(voice.node);
      voice.sampleRate = voice.context.sampleRate;
    } catch (err) {
      this._finishVoice(voice);
      this._say(auriChatMicError(err));
      return;
    }
    try {
      voice.unsubscribe = await this._hass.connection.subscribeMessage((event) => this._sttEvent(voice, event), {
        type: "assist_pipeline/run",
        start_stage: "stt",
        end_stage: "stt",
        input: { sample_rate: voice.sampleRate },
        pipeline: pipeline.id,
      });
      if (voice.done) {
        voice.unsubscribe();
      }
    } catch (err) {
      this._finishVoice(voice);
      this._say(`${AURI_CHAT_TEXT.voiceFailed}: ${err?.message || err?.code || err}`);
    }
  }

  // One block of the microphone's audio: sent once the run is listening, kept until then.
  _audio(voice, chunk) {
    if (voice.done || voice.ended) {
      return;
    }
    let peak = 0;
    for (let index = 0; index < chunk.length; index += 8) {
      peak = Math.max(peak, Math.abs(chunk[index]));
    }
    this._mic.style.setProperty("--auri-level", Math.min(1, peak / 12000).toFixed(2));
    if (voice.handlerId !== null && voice.sttStarted) {
      this._sendAudio(voice, chunk);
    } else if (voice.bufferedSamples < AURI_CHAT_MAX_BUFFERED * (voice.sampleRate || 48000)) {
      voice.buffered.push(chunk);
      voice.bufferedSamples += chunk.length;
    }
  }

  // A binary frame: the run's handler id, then the audio (an empty one ends the audio).
  _sendAudio(voice, chunk) {
    const socket = this._hass?.connection?.socket;
    if (!socket || socket.readyState !== 1) {
      return;
    }
    const bytes = new Uint8Array(1 + chunk.byteLength);
    bytes[0] = voice.handlerId;
    bytes.set(new Uint8Array(chunk.buffer, chunk.byteOffset, chunk.byteLength), 1);
    socket.send(bytes);
  }

  _flushAudio(voice) {
    for (const chunk of voice.buffered) {
      this._sendAudio(voice, chunk);
    }
    voice.buffered = [];
    voice.bufferedSamples = 0;
  }

  _sttEvent(voice, event) {
    if (voice.done) {
      return;
    }
    const data = event?.data || {};
    if (event?.type === "run-start") {
      voice.handlerId = data.runner_data?.stt_binary_handler_id ?? null;
    } else if (event?.type === "stt-start") {
      voice.sttStarted = true;
      this._flushAudio(voice);
      if (voice.ended) {
        this._sendAudio(voice, new Int16Array(0)); // tapped off before the run was listening
      }
    } else if (event?.type === "stt-vad-end") {
      this._endAudio(voice); // Home Assistant heard the end of speech
    } else if (event?.type === "stt-end") {
      const words = String(data.stt_output?.text || "").trim();
      this._finishVoice(voice);
      if (words) {
        this._input.value = words;
        this._grow();
        this._sendWhenUploaded(voice.reopened);
      } else {
        auriChatToast(this, AURI_CHAT_TEXT.notHeard);
      }
    } else if (event?.type === "error") {
      this._finishVoice(voice);
      auriChatToast(
        this,
        data.code === "stt-no-text-recognized"
          ? AURI_CHAT_TEXT.notHeard
          : `${AURI_CHAT_TEXT.voiceFailed}: ${data.message || data.code || ""}`
      );
    } else if (event?.type === "run-end") {
      this._finishVoice(voice);
    }
  }

  // No more audio: the microphone goes off, and Home Assistant is told that was all.
  _endAudio(voice) {
    if (!voice || voice.ended) {
      return;
    }
    voice.ended = true;
    this._releaseAudio(voice);
    if (voice.handlerId !== null && voice.sttStarted) {
      this._flushAudio(voice);
      this._sendAudio(voice, new Int16Array(0));
    }
    if (voice === this._voice) {
      this._renderVoice();
    }
  }

  _releaseAudio(voice) {
    try {
      voice.source?.disconnect();
    } catch (err) {
      // Already disconnected.
    }
    if (voice.node) {
      voice.node.port.onmessage = null;
    }
    voice.stream?.getTracks().forEach((track) => track.stop());
    voice.context?.close().catch(() => {});
    voice.source = null;
    voice.node = null;
    voice.stream = null;
    voice.context = null;
  }

  _finishVoice(voice) {
    if (!voice || voice.done) {
      return;
    }
    voice.done = true;
    if (!voice.ended) {
      voice.ended = true;
      this._releaseAudio(voice);
    }
    const unsubscribe = voice.unsubscribe;
    voice.unsubscribe = null;
    if (unsubscribe) {
      Promise.resolve()
        .then(() => unsubscribe())
        .catch(() => {});
    }
    if (this._voice === voice) {
      this._voice = null;
      this._renderVoice();
    }
  }

  // Leaving the page, or a new chat: nothing heard so far is sent.
  _cancelVoice() {
    const voice = this._voice;
    if (voice) {
      this._endAudio(voice);
      this._finishVoice(voice);
    }
  }

  // The spoken words go out as soon as the photos attached meanwhile are up (at most 30 s).
  async _sendWhenUploaded(reopened) {
    for (let waited = 0; waited < 30000 && this._chips.some((chip) => chip.state === "uploading"); waited += 200) {
      await new Promise((resolve) => setTimeout(resolve, 200));
    }
    this._send(true, reopened);
  }

  _renderVoice() {
    const voice = this._voice;
    const listening = Boolean(voice) && !voice.ended;
    const waiting = Boolean(voice) && voice.ended;
    this._mic.classList.toggle("listening", listening);
    this._mic.classList.toggle("waiting", waiting);
    this._mic.setAttribute("aria-pressed", String(Boolean(voice)));
    const label = voice ? AURI_CHAT_TEXT.stopTalking : AURI_CHAT_TEXT.talk;
    this._mic.title = label;
    this._mic.setAttribute("aria-label", label);
    const icon = listening ? "mdi:stop" : "mdi:microphone";
    this._micIcon.setAttribute("icon", icon);
    this._micIcon.icon = icon;
    if (!listening) {
      this._mic.style.removeProperty("--auri-level");
    }
    this._input.placeholder = listening
      ? AURI_CHAT_TEXT.listening
      : waiting
        ? AURI_CHAT_TEXT.transcribing
        : AURI_CHAT_TEXT.placeholder;
    this._updateSend();
  }

  // ── Speaking the replies ───────────────────────────────────────────────────

  // Safari plays audio only from a tap: an element played (silently) in the tap on the mic may play later on.
  _unlockPlayer() {
    if (!this._player) {
      this._player = new Audio();
    }
    this._player.onended = null;
    this._player.src = AURI_CHAT_SILENCE;
    this._player.play().catch(() => {});
  }

  async _speakReply(text, listenAfter) {
    const pipeline = this._pipeline;
    const words = auriChatSpeakable(text);
    if (!this.speakReplies || !pipeline?.tts_engine || !words) {
      return;
    }
    const token = ++this._speaking;
    let played = false;
    let ended = false;
    let unsubscribe = null;
    const play = (url) => {
      if (played || token !== this._speaking) {
        return;
      }
      played = true;
      if (!this._player) {
        this._player = new Audio();
      }
      this._player.onended = () => {
        if (token === this._speaking && listenAfter && !this._voice && !this._busy && auriChatVoiceSupported()) {
          this._listen(true);
        }
      };
      this._player.src = this._hass.hassUrl ? this._hass.hassUrl(url) : url;
      this._player.play().catch(() => {});
    };
    try {
      unsubscribe = await this._hass.connection.subscribeMessage(
        (event) => {
          const output = event?.data?.tts_output;
          if ((event?.type === "run-start" || event?.type === "tts-end") && output?.url) {
            play(output.url); // run-start's address streams the reply as it's made
          }
          if (event?.type === "run-end" || event?.type === "error") {
            ended = true;
            unsubscribe?.();
            unsubscribe = null;
          }
        },
        { type: "assist_pipeline/run", start_stage: "tts", end_stage: "tts", input: { text: words }, pipeline: pipeline.id }
      );
      if (ended) {
        unsubscribe?.();
      }
    } catch (err) {
      // Not spoken: the reply is on screen.
    }
  }

  _stopSpeaking() {
    this._speaking += 1;
    if (this._player) {
      this._player.onended = null;
      this._player.pause();
    }
  }

  // A note from the chat itself (not from Auri, and nothing is sent): why voice can't work here, say.
  _say(text) {
    this._messages.push({ who: "auri", text, photos: [], error: false, notice: true });
    this._save();
    this._renderLog();
  }

  // ── The messages ───────────────────────────────────────────────────────────

  _renderLog() {
    const items = [];
    if (this._agentChecked && !this._agentId) {
      const notice = document.createElement("div");
      notice.className = "notice";
      notice.textContent = AURI_CHAT_TEXT.noAgent;
      items.push(notice);
    } else if (!this._messages.length && !this._busy) {
      const empty = document.createElement("div");
      empty.className = "empty";
      empty.append(auriChatIcon("mdi:chat-processing-outline"), document.createTextNode(AURI_CHAT_TEXT.empty));
      items.push(empty);
    }
    for (const message of this._messages) {
      items.push(this._messageNode(message));
    }
    if (this._busy) {
      const thinking = document.createElement("div");
      thinking.className = "msg auri";
      thinking.setAttribute("aria-label", AURI_CHAT_TEXT.thinking);
      const dots = document.createElement("div");
      dots.className = "thinking";
      dots.append(document.createElement("span"), document.createElement("span"), document.createElement("span"));
      thinking.appendChild(dots);
      items.push(thinking);
    }
    this._place(items);
    this._scrollDown();
  }

  // Each message keeps its element while it's drawn the same way (messages don't change once added), so a video
  // that's playing goes on playing as the chat moves on.
  _messageNode(message) {
    const markdown = Boolean(customElements.get("ha-markdown"));
    const kept = this._nodes.get(message);
    if (kept && kept.markdown === markdown) {
      return kept.node;
    }
    const node = this._message(message);
    this._nodes.set(message, { node, markdown });
    return node;
  }

  // The log's elements become items, in order, without taking out the ones that stay: a player taken out of the page
  // reloads, and stops.
  _place(items) {
    const wanted = new Set(items);
    for (const child of [...this._logInner.children]) {
      if (!wanted.has(child)) {
        child.remove();
      }
    }
    items.forEach((node, index) => {
      const current = this._logInner.children[index];
      if (current !== node) {
        this._logInner.insertBefore(node, current || null);
      }
    });
  }

  _message(message) {
    const box = document.createElement("div");
    box.className = `msg ${message.who}${message.error ? " error" : ""}`;
    let words = message.text;
    if (message.who === "auri" && !message.error && !message.notice) {
      // Auri's sticker above the reply, drawn here (as markdown it would be a plain picture, or text before
      // ha-markdown loads).
      const { sticker, rest } = auriChatSticker(words);
      if (sticker) {
        box.appendChild(auriChatStickerImage(sticker));
        words = rest;
      }
      if (customElements.get("ha-markdown")) {
        for (const part of auriChatReplyParts(words)) {
          if (part.video) {
            box.append(...auriChatVideo(part.video));
          } else if (part.markdown.trim()) {
            box.appendChild(auriChatMarkdown(part.markdown));
          }
        }
        return box;
      }
    }
    if (words) {
      const text = document.createElement("div");
      text.className = "text";
      text.textContent = words;
      box.appendChild(text);
    }
    if (message.photos?.length) {
      const photos = document.createElement("div");
      photos.className = `photos${message.photos.length === 1 ? " one" : ""}`;
      for (const link of message.photos) {
        const anchor = document.createElement("a");
        anchor.href = link;
        anchor.target = "_blank";
        anchor.rel = "noopener";
        const image = document.createElement("img");
        image.alt = AURI_CHAT_TEXT.photo;
        image.loading = "lazy";
        image.src = link;
        // Held at the bottom by the ResizeObserver; this is for browsers without one.
        image.addEventListener("load", () => this._holdBottom(), { once: true });
        anchor.appendChild(image);
        photos.appendChild(anchor);
      }
      box.appendChild(photos);
    }
    return box;
  }

  // To the newest message, and held there while the messages finish drawing (see _build).
  _scrollDown() {
    this._stick = true;
    this._holdBottom();
    requestAnimationFrame(() => this._holdBottom());
  }

  _holdBottom() {
    if (this._stick) {
      this._log.scrollTop = this._log.scrollHeight;
    }
  }
}

// The page in the sidebar: a header like Home Assistant's own (the menu button on a phone), and the chat below.
class AuriChatPanel extends HTMLElement {
  constructor() {
    super();
    const root = this.attachShadow({ mode: "open" });
    const style = document.createElement("style");
    style.textContent = `
      /* The page keeps clear of the status bar, the home indicator and the notch itself (it's registered with
         handle_safe_area, so Home Assistant doesn't pad it too), with Home Assistant's own values: the app's, or the
         browser's. On the left, none beside a docked sidebar, which has it. */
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
      .title {
        flex: 1 1 auto;
        margin-left: 12px;
        font-size: 20px;
        font-weight: 400;
      }
      .new {
        border: none;
        background: transparent;
        color: inherit;
        font: inherit;
        font-size: 14px;
        display: flex;
        align-items: center;
        gap: 6px;
        padding: 8px 12px;
        border-radius: 18px;
        cursor: pointer;
      }
      .new:hover {
        background: rgba(255, 255, 255, 0.12);
      }
      auri-chat {
        flex: 1 1 auto;
        min-height: 0;
        width: 100%;
        max-width: 900px;
        margin: 0 auto;
        --auri-chat-bottom-inset: var(--auri-inset-bottom);
        --auri-chat-left-inset: var(--auri-inset-left);
        --auri-chat-right-inset: var(--auri-inset-right);
      }
      /* The keyboard covers the home indicator: the message box sits right on it. */
      :host([keyboard]) auri-chat {
        --auri-chat-bottom-inset: 0px;
      }
    `;
    const toolbar = document.createElement("div");
    toolbar.className = "toolbar";
    this._menu = document.createElement("ha-menu-button");
    const title = document.createElement("div");
    title.className = "title";
    title.textContent = AURI_CHAT_TEXT.title;
    const newChat = document.createElement("button");
    newChat.className = "new";
    newChat.type = "button";
    newChat.append(auriChatIcon("mdi:plus"), document.createTextNode(AURI_CHAT_TEXT.newChat));
    newChat.addEventListener("click", () => this._chat.newChat());
    this._speak = document.createElement("button");
    this._speak.className = "new speak";
    this._speak.type = "button";
    this._speakIcon = auriChatIcon("mdi:volume-high");
    this._speak.appendChild(this._speakIcon);
    this._speak.addEventListener("click", () => {
      this._chat.speakReplies = !this._chat.speakReplies;
      this._renderSpeak();
    });
    toolbar.append(this._menu, title, this._speak, newChat);
    this._chat = document.createElement("auri-chat");
    root.append(style, toolbar, this._chat);
    this._renderSpeak();
    this._shift = 0; // how far the page is moved down to where iOS scrolled it, while the keyboard is up
    this._touches = 0;
    this._fit = () => this._fitViewport();
    this._settleSoon = () => this._settle();
    this._touchDown = (event) => {
      this._touches = event.touches.length;
    };
    this._touchUp = (event) => {
      this._touches = event.touches.length;
      if (!this._touches) {
        this._settle();
      }
    };
  }

  // iOS moves the whole page to show the message box above the keyboard. While the keyboard is up, the page takes the
  // part of the screen above it, wherever iOS scrolled to, so the header stays in view and the message box sits on the
  // keyboard. Otherwise a page that fits the screen has nothing to scroll, so if iOS leaves it moved (after the
  // keyboard goes, or coming back to the app) it's put back; one taller than the screen is left for the user to scroll.
  connectedCallback() {
    const viewport = window.visualViewport;
    viewport?.addEventListener("resize", this._fit);
    viewport?.addEventListener("scroll", this._fit);
    window.addEventListener("scroll", this._fit, { passive: true });
    window.addEventListener("resize", this._fit);
    window.addEventListener("pageshow", this._settleSoon);
    window.addEventListener("touchstart", this._touchDown, { passive: true });
    window.addEventListener("touchend", this._touchUp, { passive: true });
    window.addEventListener("touchcancel", this._touchUp, { passive: true });
    document.addEventListener("visibilitychange", this._settleSoon);
    this.addEventListener("focusin", this._fit);
    this.addEventListener("focusout", this._settleSoon);
    this._settle();
  }

  disconnectedCallback() {
    const viewport = window.visualViewport;
    viewport?.removeEventListener("resize", this._fit);
    viewport?.removeEventListener("scroll", this._fit);
    window.removeEventListener("scroll", this._fit);
    window.removeEventListener("resize", this._fit);
    window.removeEventListener("pageshow", this._settleSoon);
    window.removeEventListener("touchstart", this._touchDown);
    window.removeEventListener("touchend", this._touchUp);
    window.removeEventListener("touchcancel", this._touchUp);
    document.removeEventListener("visibilitychange", this._settleSoon);
    this.removeEventListener("focusin", this._fit);
    this.removeEventListener("focusout", this._settleSoon);
    clearTimeout(this._settleTimer);
    this._unfit();
  }

  _fitViewport() {
    const viewport = window.visualViewport;
    const typing = this._chat.typing;
    if (viewport && typing && window.innerHeight - viewport.height > 80) {
      // The keyboard is up: the page takes the part of the screen above it, so the header stays in view and the
      // message box sits on the keyboard.
      const naturalTop = this.getBoundingClientRect().top + window.scrollY - this._shift;
      const visibleTop = viewport.pageTop ?? window.scrollY + viewport.offsetTop;
      this._shift = Math.max(0, Math.round(visibleTop - naturalTop));
      this.style.height = `${Math.round(viewport.height)}px`;
      this.style.transform = this._shift ? `translateY(${this._shift}px)` : "";
      this.setAttribute("keyboard", "");
      return;
    }
    if (this.hasAttribute("keyboard")) {
      this._unfit();
    }
    // Not while a finger is on the screen (a scroll or a pull to refresh), nor while the keyboard is coming up.
    if (typing || this._touches || document.visibilityState === "hidden") {
      return;
    }
    const fits = document.documentElement.scrollHeight <= window.innerHeight + 1;
    if (fits && (window.scrollX || window.scrollY)) {
      window.scrollTo(0, 0);
    }
  }

  _unfit() {
    this._shift = 0;
    this.style.height = "";
    this.style.transform = "";
    this.removeAttribute("keyboard");
  }

  // Now, and a few times over the next second: the keyboard and the app take a moment to settle.
  _settle() {
    clearTimeout(this._settleTimer);
    let round = 0;
    const again = () => {
      this._fitViewport();
      round += 1;
      if (round < 4) {
        this._settleTimer = setTimeout(again, 120 * round);
      }
    };
    again();
  }

  _renderSpeak() {
    auriChatRenderSpeak(this._speak, this._speakIcon, this._chat.speakReplies);
  }

  set hass(hass) {
    this._menu.hass = hass;
    this._chat.hass = hass;
  }

  set narrow(narrow) {
    this._menu.narrow = narrow;
  }

  set panel(panel) {
    this._panel = panel;
  }

  set route(route) {
    this._route = route;
  }
}

// The same chat on a dashboard: `type: custom:auri-chat-card`, optional `height` (default 480px) and `title`.
class AuriChatCard extends HTMLElement {
  setConfig(config) {
    this._config = { height: "480px", title: AURI_CHAT_TEXT.title, ...(config || {}) };
    if (!this.shadowRoot) {
      const root = this.attachShadow({ mode: "open" });
      const style = document.createElement("style");
      style.textContent = `
        ha-card {
          display: flex;
          flex-direction: column;
          overflow: hidden;
        }
        .header {
          display: flex;
          align-items: center;
          padding: 8px 8px 8px 16px;
          border-bottom: 1px solid var(--divider-color);
        }
        .header .name {
          flex: 1 1 auto;
          font-size: 18px;
        }
        .header button {
          border: none;
          background: transparent;
          color: var(--secondary-text-color);
          cursor: pointer;
          width: 36px;
          height: 36px;
          border-radius: 50%;
        }
        auri-chat {
          display: block;
        }
      `;
      this._card = document.createElement("ha-card");
      const header = document.createElement("div");
      header.className = "header";
      this._name = document.createElement("div");
      this._name.className = "name";
      const newChat = document.createElement("button");
      newChat.type = "button";
      newChat.title = AURI_CHAT_TEXT.newChat;
      newChat.setAttribute("aria-label", AURI_CHAT_TEXT.newChat);
      newChat.appendChild(auriChatIcon("mdi:plus"));
      newChat.addEventListener("click", () => this._chat.newChat());
      const speak = document.createElement("button");
      speak.type = "button";
      const speakIcon = auriChatIcon("mdi:volume-high");
      speak.appendChild(speakIcon);
      speak.addEventListener("click", () => {
        this._chat.speakReplies = !this._chat.speakReplies;
        auriChatRenderSpeak(speak, speakIcon, this._chat.speakReplies);
      });
      header.append(this._name, speak, newChat);
      this._chat = document.createElement("auri-chat");
      this._card.append(header, this._chat);
      root.append(style, this._card);
      auriChatRenderSpeak(speak, speakIcon, this._chat.speakReplies);
    }
    this._name.textContent = this._config.title;
    this._chat.style.height = this._config.height;
  }

  set hass(hass) {
    this._chat.hass = hass;
  }

  getCardSize() {
    return 8;
  }

  static getStubConfig() {
    return {};
  }
}

if (!customElements.get("auri-chat")) {
  customElements.define("auri-chat", AuriChat);
}
if (!customElements.get("auri-chat-panel")) {
  customElements.define("auri-chat-panel", AuriChatPanel);
}
if (!customElements.get("auri-chat-card")) {
  customElements.define("auri-chat-card", AuriChatCard);
  window.customCards = window.customCards || [];
  window.customCards.push({
    type: "auri-chat-card",
    name: "Hey Auri chat",
    description: "Chat with Auri, and send it photos.",
  });
}
