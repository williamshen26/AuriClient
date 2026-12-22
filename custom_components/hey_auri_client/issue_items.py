"""Home Issues items, kept by Hey Auri Client (plan auri-home-issues-panel.md, Phase 1, 2026-12-21).

Until 0.3.0 the list was a Local To-do, "Home Issues": its items had only words, Home Assistant's To-do panel showed
it to every login (a guest tablet too), and nothing could hang a photo or a repair's status on it. Now the client
keeps the items in a Store and shows them in a panel of its own, for administrators only (issues_panel.py):
- an item: a summary, a room, its notes (who reported it and when, details, an "Also:" line each time it's reported
  again, the household's own notes), open or done, and its photos and videos;
- photos: a JPEG at most PHOTO_SIDE across, re-encoded (no EXIF, no location), with a thumbnail, under
  /config/hey_auri_client/issues (in backups);
- videos: sent in pieces (Home Assistant takes at most 16 MB a request), then re-encoded with Home Assistant's own
  ffmpeg to H.264 at most VIDEO_LONG_SIDE across and VIDEO_SECONDS long (longer is cut), with a poster frame, under
  the media folder's hey_auri/issues (left out of backups, like the house journal's walkthroughs);
- each attachment is served by a key of its own (issues_panel.py), as Auri's pictures are: never a 401, which Home
  Assistant counts as a failed login.
A fixed item keeps its attachments (evidence for a damage claim) until someone deletes it.
"""
from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
import io
import logging
from pathlib import Path
import re
import secrets
import shutil
from typing import Any
import uuid

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

STORAGE_VERSION = 1
FOLDER = ("hey_auri_client", "issues")  # photos, under the config folder (in backups)
MEDIA_FOLDER = ("hey_auri", "issues")  # videos, under the media folder (out of backups)
URL_PREFIX = "/api/hey_auri_client/issue_media"
PHOTO_SIDE = 2048
THUMB_SIDE = 400
VIDEO_LONG_SIDE = 1280
VIDEO_SECONDS = 60
MAX_PHOTO_BYTES = 16 * 1024 * 1024  # Home Assistant's own cap on a request body
MAX_VIDEO_BYTES = 1024 * 1024 * 1024  # what a phone takes in a minute at 4K, about
CHUNK_BYTES = 8 * 1024 * 1024  # a video's pieces, under that cap
MAX_ATTACHMENTS = 20
MAX_SUMMARY_CHARS = 100
MAX_ROOM_CHARS = 40
MAX_NOTE_CHARS = 500
UPLOAD_IDLE_SECONDS = 3600  # a video upload nobody finished is dropped after this long
ENCODE_TIMEOUT_SECONDS = 15 * 60
# Who added an attachment.
HOUSEHOLD, GUEST, WALKTHROUGH = "household", "guest", "walkthrough"
_DURATION = re.compile(r"Duration:\s*(\d+):(\d{2}):(\d{2}(?:\.\d+)?)")
_ID = re.compile(r"^[0-9a-f]{12,32}$")


def clean(value: Any, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


def words_key(text: Any) -> str:
    """An item's words for matching: case, spaces and punctuation left out."""
    return "".join(char for char in str(text or "").casefold() if char.isalnum())


@dataclass
class Attachment:
    """A photo or video on an item."""

    id: str
    kind: str  # "photo" or "video"
    key: str  # its links' key (issues_panel.py)
    source: str = HOUSEHOLD
    added_at: str = ""
    state: str = "ready"  # a video is "processing" until ffmpeg is done, or "failed"
    width: int = 0
    height: int = 0
    seconds: float | None = None
    cut: bool = False  # a video longer than VIDEO_SECONDS, cut
    error: str | None = None

    @classmethod
    def from_dict(cls, data: Any) -> Attachment | None:
        if not isinstance(data, dict) or not data.get("id") or data.get("kind") not in ("photo", "video"):
            return None
        known = {name: data[name] for name in cls.__dataclass_fields__ if name in data}
        return cls(**known)


@dataclass
class Item:
    """A problem with the home."""

    id: str
    summary: str
    room: str = ""
    notes: list[str] = field(default_factory=list)
    done: bool = False
    created_at: str = ""
    updated_at: str = ""
    done_at: str | None = None
    attachments: list[Attachment] = field(default_factory=list)
    # Fix for me (issue_repairs.py): the request it went in, its status, the company, the booking and its changes,
    # as Hey Auri last said. None until it's sent.
    repair: dict[str, Any] | None = None

    @property
    def description(self) -> str:
        """The item as the list showed it before 0.3.0: its room, then its notes (Auri's tools still read this)."""
        return "\n".join(([f"Room: {self.room}"] if self.room else []) + self.notes)

    @classmethod
    def from_dict(cls, data: Any) -> Item | None:
        if not isinstance(data, dict) or not data.get("id") or not data.get("summary"):
            return None
        attachments = [a for a in (Attachment.from_dict(x) for x in data.get("attachments") or []) if a is not None]
        return cls(
            id=str(data["id"]), summary=str(data["summary"]), room=str(data.get("room") or ""),
            notes=[str(n) for n in data.get("notes") or []], done=bool(data.get("done")),
            created_at=str(data.get("created_at") or ""), updated_at=str(data.get("updated_at") or ""),
            done_at=data.get("done_at") or None, attachments=attachments,
            repair=data.get("repair") if isinstance(data.get("repair"), dict) else None,
        )


@dataclass
class _Upload:
    """A video coming in pieces."""

    item_id: str
    size: int
    path: Path
    user_id: str
    source: str
    received: int = 0
    touched: float = 0.0


def _now() -> str:
    return dt_util.utcnow().isoformat()


def ffmpeg_binary(hass: HomeAssistant) -> str:
    """Home Assistant's own ffmpeg (its ffmpeg integration's setting), else the one on the path."""
    try:
        from homeassistant.components.ffmpeg import get_ffmpeg_manager  # noqa: PLC0415

        return get_ffmpeg_manager(hass).binary
    except (ImportError, KeyError, ValueError):
        return shutil.which("ffmpeg") or "ffmpeg"


def _photo_files(data: bytes, full: Path, thumb: Path) -> tuple[int, int]:
    """Re-encode a photo (upright, no EXIF or location) at most PHOTO_SIDE across, and its thumbnail."""
    from PIL import Image, ImageOps, UnidentifiedImageError  # noqa: PLC0415 (Home Assistant has Pillow)

    try:
        with Image.open(io.BytesIO(data)) as opened:
            image = ImageOps.exif_transpose(opened).convert("RGB")
    except (UnidentifiedImageError, OSError, ValueError) as err:
        raise ValueError("not_a_picture") from err
    image.thumbnail((PHOTO_SIDE, PHOTO_SIDE))
    full.parent.mkdir(parents=True, exist_ok=True)
    image.save(full, "JPEG", quality=85, optimize=True)
    small = image.copy()
    small.thumbnail((THUMB_SIDE, THUMB_SIDE))
    small.save(thumb, "JPEG", quality=80, optimize=True)
    return image.size


def _remove(*paths: Path) -> None:
    for path in paths:
        try:
            if path.is_dir():
                shutil.rmtree(path, ignore_errors=True)
            else:
                path.unlink(missing_ok=True)
        except OSError as err:
            _LOGGER.debug("Couldn't remove %s: %s", path, err)


def _append(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("ab") as fh:
        fh.write(data)


class IssueItems:
    """The items, their attachments' files, and the panel's listeners."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, f"{DOMAIN}_issue_items_{entry.entry_id}")
        self._items: dict[str, Item] = {}  # in the order they were added
        self.legacy_imported = False
        self._listeners: list[Callable[[], None]] = []
        self._uploads: dict[str, _Upload] = {}
        self._encoding = asyncio.Lock()  # one video at a time: small hubs
        self._tasks: set[asyncio.Task] = set()
        self.photo_root = Path(hass.config.path(*FOLDER))
        media = (getattr(hass.config, "media_dirs", None) or {}).get("local") or hass.config.path("media")
        self.video_root = Path(media).joinpath(*MEDIA_FOLDER)

    # ── storage ─────────────────────────────────────────────────────────────

    async def async_load(self) -> None:
        saved = await self._store.async_load() or {}
        items = [item for item in (Item.from_dict(x) for x in saved.get("items") or []) if item is not None]
        self._items = {item.id: item for item in items}
        self.legacy_imported = bool(saved.get("legacy_imported"))
        # A video that was being re-encoded when Home Assistant stopped won't finish now, nor will a half-sent one.
        for item in self._items.values():
            for attachment in item.attachments:
                if attachment.state == "processing":
                    attachment.state, attachment.error = "failed", "Home Assistant restarted while it was being prepared"
        await self.hass.async_add_executor_job(_remove, self.video_root / ".incoming")

    @callback
    def _save(self) -> None:
        self._store.async_delay_save(
            lambda: {"items": [asdict(item) for item in self._items.values()], "legacy_imported": self.legacy_imported},
            1,
        )

    @callback
    def changed(self) -> None:
        self._save()
        for listener in list(self._listeners):
            listener()

    @callback
    def async_add_listener(self, listener: Callable[[], None]) -> CALLBACK_TYPE:
        """Called after every change (the panel's subscriptions)."""
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener) if listener in self._listeners else None

    @callback
    def stop(self) -> None:
        """The entry unloads: videos being prepared stop (their files go), half-sent ones are dropped at the next start."""
        for task in list(self._tasks):
            task.cancel()
        self._uploads.clear()

    # ── items ───────────────────────────────────────────────────────────────

    def items(self) -> list[Item]:
        return list(self._items.values())

    def open_items(self) -> list[Item]:
        return [item for item in self._items.values() if not item.done]

    def get(self, item_id: str) -> Item | None:
        return self._items.get(str(item_id or ""))

    def by_prefix(self, prefix: str) -> Item | None:
        """An item by the start of its id (Auri's tools show 8 characters, as for shopping lists)."""
        wanted = str(prefix or "").strip().lower()
        if not wanted:
            return None
        found = [item for item in self._items.values() if item.id.startswith(wanted)]
        return found[0] if len(found) == 1 else None

    def find_open(self, summary: str) -> Item | None:
        key = words_key(summary)
        return next((item for item in self.open_items() if words_key(item.summary) == key), None)

    @callback
    def add(self, summary: str, room: str = "", notes: list[str] | None = None) -> Item:
        now = _now()
        item = Item(
            id=uuid.uuid4().hex, summary=clean(summary, MAX_SUMMARY_CHARS), room=clean(room, MAX_ROOM_CHARS),
            notes=[clean(note, MAX_NOTE_CHARS) for note in notes or [] if clean(note, MAX_NOTE_CHARS)],
            created_at=now, updated_at=now,
        )
        self._items[item.id] = item
        self.changed()
        return item

    @callback
    def add_note(self, item: Item, note: str) -> None:
        text = clean(note, MAX_NOTE_CHARS)
        if text:
            item.notes.append(text)
            item.updated_at = _now()
            self.changed()

    @callback
    def update(
        self, item_id: str, *, summary: Any = None, room: Any = None, note: Any = None, done: bool | None = None
    ) -> Item | None:
        item = self.get(item_id)
        if item is None:
            return None
        if summary is not None and clean(summary, MAX_SUMMARY_CHARS):
            item.summary = clean(summary, MAX_SUMMARY_CHARS)
        if room is not None:
            item.room = clean(room, MAX_ROOM_CHARS)
        if note is not None and clean(note, MAX_NOTE_CHARS):
            item.notes.append(clean(note, MAX_NOTE_CHARS))
        if done is not None and done != item.done:
            item.done = done
            item.done_at = _now() if done else None
        item.updated_at = _now()
        self.changed()
        return item

    async def async_delete(self, item_id: str) -> bool:
        item = self._items.pop(str(item_id or ""), None)
        if item is None:
            return False
        await self.hass.async_add_executor_job(_remove, self.photo_root / item.id, self.video_root / item.id)
        self.changed()
        return True

    async def async_delete_done(self) -> int:
        done = [item.id for item in self._items.values() if item.done]
        for item_id in done:
            await self.async_delete(item_id)
        return len(done)

    @callback
    def import_legacy(self, rows: list[dict[str, Any]]) -> int:
        """The items of the Local To-do "Home Issues" (before 0.3.0): words only, kept as they were."""
        count = 0
        for row in rows:
            summary = clean(row.get("summary"), MAX_SUMMARY_CHARS)
            if not summary:
                continue
            lines = [line.strip() for line in str(row.get("description") or "").splitlines() if line.strip()]
            room = ""
            if lines and lines[0].startswith("Room: "):
                room = clean(lines.pop(0).removeprefix("Room: "), MAX_ROOM_CHARS)
            item = Item(
                id=uuid.uuid4().hex, summary=summary, room=room, notes=[clean(line, MAX_NOTE_CHARS) for line in lines],
                done=row.get("status") == "completed", created_at=_now(), updated_at=_now(),
            )
            if item.done:
                item.done_at = item.updated_at
            self._items[item.id] = item
            count += 1
        self.legacy_imported = True
        self.changed()
        return count

    # ── attachments ─────────────────────────────────────────────────────────

    def by_key(self, key: str) -> tuple[Item, Attachment] | None:
        for item in self._items.values():
            for attachment in item.attachments:
                if attachment.key == key:
                    return item, attachment
        return None

    def file_path(self, item: Item, attachment: Attachment, variant: str = "full") -> Path:
        """full (the photo or the video), thumb (a photo's thumbnail, or a video's poster), poster (a video's)."""
        if attachment.kind == "photo":
            name = f"{attachment.id}.thumb.jpg" if variant in ("thumb", "poster") else f"{attachment.id}.jpg"
            return self.photo_root / item.id / name
        name = f"{attachment.id}.mp4" if variant == "full" else f"{attachment.id}.poster.jpg"
        return self.video_root / item.id / name

    def _new_attachment(self, item: Item, kind: str, source: str) -> Attachment:
        if len(item.attachments) >= MAX_ATTACHMENTS:
            raise ValueError("too_many")
        return Attachment(id=uuid.uuid4().hex[:12], kind=kind, key=secrets.token_urlsafe(24), source=source, added_at=_now())

    async def async_add_photo(self, item_id: str, data: bytes, source: str = HOUSEHOLD) -> Attachment:
        """Raises ValueError: no_item, too_many, too_large, not_a_picture."""
        item = self.get(item_id)
        if item is None:
            raise ValueError("no_item")
        if len(data) > MAX_PHOTO_BYTES:
            raise ValueError("too_large")
        attachment = self._new_attachment(item, "photo", source)
        width, height = await self.hass.async_add_executor_job(
            _photo_files, data, self.file_path(item, attachment), self.file_path(item, attachment, "thumb")
        )
        attachment.width, attachment.height = width, height
        item.attachments.append(attachment)
        item.updated_at = _now()
        self.changed()
        return attachment

    async def async_delete_attachment(self, item_id: str, attachment_id: str) -> bool:
        item = self.get(item_id)
        attachment = next((a for a in item.attachments if a.id == attachment_id), None) if item else None
        if item is None or attachment is None:
            return False
        item.attachments.remove(attachment)
        await self.hass.async_add_executor_job(
            _remove, self.file_path(item, attachment), self.file_path(item, attachment, "thumb")
        )
        item.updated_at = _now()
        self.changed()
        return True

    # A video comes in pieces: start, then each piece at its offset, the last one finishing it.

    def start_video(self, item_id: str, size: int, user_id: str, source: str = HOUSEHOLD) -> str:
        """Raises ValueError: no_item, too_many, too_large, empty."""
        item = self.get(item_id)
        if item is None:
            raise ValueError("no_item")
        if size <= 0:
            raise ValueError("empty")
        if size > MAX_VIDEO_BYTES:
            raise ValueError("too_large")
        if len(item.attachments) >= MAX_ATTACHMENTS:
            raise ValueError("too_many")
        self._drop_idle_uploads()
        upload_id = uuid.uuid4().hex
        self._uploads[upload_id] = _Upload(
            item_id=item.id, size=size, path=self.video_root / ".incoming" / f"{upload_id}.part", user_id=user_id,
            source=source, touched=asyncio.get_running_loop().time(),
        )
        return upload_id

    async def async_video_piece(
        self, upload_id: str, user_id: str, offset: int, data: bytes, last: bool
    ) -> dict[str, Any]:
        """Raises ValueError: no_upload, wrong_offset, too_large, incomplete, no_item, too_many."""
        upload = self._uploads.get(str(upload_id or ""))
        if upload is None or upload.user_id != user_id:
            raise ValueError("no_upload")
        if offset != upload.received:
            raise ValueError("wrong_offset")
        if upload.received + len(data) > upload.size:
            raise ValueError("too_large")
        if data:
            await self.hass.async_add_executor_job(_append, upload.path, data)
        upload.received += len(data)
        upload.touched = asyncio.get_running_loop().time()
        if not last:
            return {"received": upload.received}
        self._uploads.pop(str(upload_id), None)
        if upload.received != upload.size:
            await self.hass.async_add_executor_job(_remove, upload.path)
            raise ValueError("incomplete")
        attachment = await self.async_add_video_file(upload.item_id, upload.path, upload.source)
        return {"received": upload.received, "attachment_id": attachment.id}

    def _drop_idle_uploads(self) -> None:
        now = asyncio.get_running_loop().time()
        for upload_id, upload in list(self._uploads.items()):
            if now - upload.touched > UPLOAD_IDLE_SECONDS:
                self._uploads.pop(upload_id)
                self.hass.async_add_executor_job(_remove, upload.path)

    async def async_add_video_file(self, item_id: str, source_path: Path, source: str = HOUSEHOLD) -> Attachment:
        """A video already on the hub (moved here, then re-encoded in the background). Raises ValueError: no_item,
        too_many."""
        item = self.get(item_id)
        if item is None:
            await self.hass.async_add_executor_job(_remove, Path(source_path))
            raise ValueError("no_item")
        try:
            attachment = self._new_attachment(item, "video", source)
        except ValueError:
            await self.hass.async_add_executor_job(_remove, Path(source_path))
            raise
        attachment.state = "processing"
        item.attachments.append(attachment)
        item.updated_at = _now()
        self.changed()
        task = self.hass.async_create_background_task(
            self._async_encode(item, attachment, Path(source_path)), f"{DOMAIN} issue video {attachment.id}"
        )
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return attachment

    async def _async_encode(self, item: Item, attachment: Attachment, source_path: Path) -> None:
        target = self.file_path(item, attachment)
        poster = self.file_path(item, attachment, "poster")
        binary = ffmpeg_binary(self.hass)
        try:
            async with self._encoding:
                await self.hass.async_add_executor_job(lambda: target.parent.mkdir(parents=True, exist_ok=True))
                seconds, error = await _run_encode(binary, source_path, target)
                if error is None:
                    error = await _run_poster(binary, target, poster, seconds)
        except asyncio.CancelledError:
            await self.hass.async_add_executor_job(_remove, source_path, target, poster)
            raise
        finally:
            await self.hass.async_add_executor_job(_remove, source_path)
        if attachment not in item.attachments or item.id not in self._items:
            await self.hass.async_add_executor_job(_remove, target, poster)  # deleted meanwhile
            return
        if error is None:
            attachment.state = "ready"
            attachment.seconds = round(min(seconds, VIDEO_SECONDS), 1) if seconds else None
            attachment.cut = bool(seconds and seconds > VIDEO_SECONDS + 0.5)
        else:
            _LOGGER.warning("Couldn't prepare a video for the Home Issues item %r: %s", item.summary, error)
            attachment.state, attachment.error = "failed", "This video couldn't be read"
            await self.hass.async_add_executor_job(_remove, target, poster)
        item.updated_at = _now()
        self.changed()


async def _run(command: list[str]) -> tuple[int, str]:
    process = await asyncio.create_subprocess_exec(
        *command, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE
    )
    try:
        _, stderr = await asyncio.wait_for(process.communicate(), ENCODE_TIMEOUT_SECONDS)
    except TimeoutError:
        process.kill()
        await process.wait()
        return -1, "took too long"
    return process.returncode or 0, stderr.decode("utf-8", "replace")


async def _run_encode(binary: str, source: Path, target: Path) -> tuple[float | None, str | None]:
    """H.264 and AAC in an MP4 every browser plays, the long side at most VIDEO_LONG_SIDE, at most VIDEO_SECONDS.
    ffmpeg turns a phone's rotated video upright itself. Returns the source's length and any error."""
    side = VIDEO_LONG_SIDE
    scale = (
        f"scale=w='min({side},iw)':h='min({side},ih)':force_original_aspect_ratio=decrease:force_divisible_by=2"
    )
    code, log = await _run([
        binary, "-nostdin", "-hide_banner", "-nostats", "-y", "-i", str(source), "-t", str(VIDEO_SECONDS),
        "-map", "0:v:0", "-map", "0:a:0?", "-vf", scale,
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "26", "-pix_fmt", "yuv420p", "-threads", "2",
        "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart", str(target),
    ])
    match = _DURATION.search(log)
    seconds = int(match.group(1)) * 3600 + int(match.group(2)) * 60 + float(match.group(3)) if match else None
    if code != 0:
        return seconds, (log.strip().splitlines() or ["ffmpeg failed"])[-1][:200]
    return seconds, None


async def _run_poster(binary: str, video: Path, poster: Path, seconds: float | None) -> str | None:
    at = min(1.0, (seconds or 0) / 2)
    code, log = await _run([
        binary, "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{at:.2f}", "-i", str(video),
        "-frames:v", "1", "-vf", f"scale='min({THUMB_SIDE * 2},iw)':-2", str(poster),
    ])
    return None if code == 0 else (log.strip().splitlines() or ["ffmpeg failed"])[-1][:200]


def valid_id(value: Any) -> bool:
    return bool(_ID.match(str(value or "")))
