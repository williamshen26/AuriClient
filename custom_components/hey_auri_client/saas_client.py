"""SaaS client transport and realtime STT helpers."""
from __future__ import annotations

from collections.abc import AsyncGenerator, AsyncIterable, Callable, Sequence
import asyncio
import audioop
import contextlib
from dataclasses import dataclass
from datetime import UTC, datetime
import hashlib
import hmac
import json
import logging
from time import monotonic, perf_counter
import secrets
from typing import Any
from urllib.parse import urlparse

import aiohttp

from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import (
    DOMAIN,
    ERROR_NO_AIOHTTP_CLIENT,
    ERROR_NO_AUDIO_TOO_SHORT,
    ERROR_NO_AUTHENTICATION,
    ERROR_NO_CONNECTION,
    ERROR_NO_EMPTY_TRANSCRIPT,
    ERROR_NO_NO_AUDIO_CHUNKS,
    ERROR_NO_NO_SPEECH,
    ERROR_NO_NO_UPSTREAM_AUDIO,
    ERROR_NO_TIMEOUT,
    ERROR_NO_UNHANDLED,
    ERROR_NO_UPSTREAM_REPORTED_ERROR,
    ERROR_NO_WS_CLOSED_BEFORE_END,
    ERROR_NO_WS_CLOSED_DURING_STREAM,
    ERROR_NO_WS_CLOSED_NO_TRANSCRIPT,
    LATENCY_MEASUREMENT_KEY_AUDIO,
    LATENCY_MEASUREMENT_KEY_AUDIO_STREAM,
    LATENCY_MEASUREMENT_KEY_CONVERSATION,
    LATENCY_MEASUREMENT_KEY_TTS,
    LATENCY_MEASUREMENT_KEY_TTS_STREAM,
    MIN_REALTIME_AUDIO_BYTES,
    TTS_STREAM_PATH,
)
from .exceptions import SaaSRequestError
from .metric_service import RequestLatencyMetricService
from .stickers import is_sticker_name

_LOGGER = logging.getLogger(__name__)

# When this hub last reached each cloud function: hass.data[DOMAIN][_LAST_REQUEST_KEY].
_LAST_REQUEST_KEY = "cloud_last_request"
# After this long without a request, a function's caches and connections may have gone cold
# (the account and voice-map caches last 60 s, provider connections 120 s): warm it up.
_QUIET_SECONDS = 30.0


@dataclass(slots=True)
class SaaSTurnResponse:
    """Normalized SaaS response for one step in the loop."""

    response_type: str
    conversation_id: str
    content: str | None = None
    turn_id: str | None = None
    tool_calls: list[dict[str, Any]] | None = None
    # The account's owner/guest mode for this turn and whether long-term
    # memory is allowed, as decided by the backend (None/False from older
    # backends, which disables memory on this side).
    mode: str | None = None
    memory_allowed: bool = False
    # Whether the user's device should keep listening after this reply ([listen], or a
    # question); None from older backends, where the client checks for a question itself.
    listen: bool | None = None
    # Heard from an open mic and not said to Auri: no answer at all.
    ignored: bool = False
    # False on a tool_calls response whose reply passes on a message from Hey Auri: no canned
    # "OK" this time, the reply is needed. None from older backends.
    fast_path: bool | None = None
    # The part of a final reply that passed on a message from Hey Auri (also in content), kept
    # out of the household's memory archive.
    announcement: str | None = None
    # The sticker the model chose for a reply shown on a screen (stickers.py), never in content.
    sticker: str | None = None


@dataclass(slots=True)
class SaaSRealtimeSTTResult:
    """Normalized realtime STT result for fallback-safe handling."""

    transcript: str | None
    buffered_audio: bytes
    post_speech_latency_ms: int | None = None
    error: str | None = None
    error_no: str | None = None


class AuthenticationError(Exception):
    """Raised when realtime websocket authentication is rejected."""


class SaaSClient:
    """HTTP client for the SaaS conversation backend."""

    def __init__(
        self,
        hass: HomeAssistant,
        endpoint: str,
        timeout: int,
        client_id: str,
        shared_secret: str,
        tts_stream_endpoint: str | None = None,
        metrics_service: RequestLatencyMetricService | None = None,
    ) -> None:
        self.hass = hass
        self.endpoint = endpoint.rstrip("/")
        self.timeout = timeout
        self.client_id = client_id
        self.shared_secret = shared_secret
        self.tts_stream_endpoint = (
            tts_stream_endpoint.strip() if tts_stream_endpoint else None
        )
        self.metrics_service = metrics_service
        # Told the account's settings whenever a conversation answer carries them: its mode (owner, guest
        # or auto; calendars.AuriCalendars.note_account_mode), and its cloud copy switch (whether the
        # hub's backups also go to Hey Auri's off-site location; backup.note_cloud_copy).
        self.on_account_mode: Callable[[str], None] | None = None
        self.on_cloud_copy: Callable[[bool], None] | None = None
        # And when the account's repair requests last changed (Fix for me, issue_repairs.py): the hub fetches their
        # statuses when it moves.
        self.on_repairs_changed: Callable[[str], None] | None = None

    def _note_account(self, answer: Any) -> None:
        """The account's settings from a conversation answer. A backend from before the cloud copy switch
        sends none: off-site backups were on for every account then."""
        if not isinstance(answer, dict):
            return
        mode = answer.get("account_mode")
        if self.on_account_mode is not None and mode in ("owner", "guest", "auto"):
            try:
                self.on_account_mode(mode)
            except Exception as err:  # noqa: BLE001
                _LOGGER.debug("Couldn't note the account's mode: %s", err)
        cloud_copy = answer.get("cloud_copy")
        if not isinstance(cloud_copy, bool) and mode in ("owner", "guest", "auto"):
            cloud_copy = True
        if self.on_cloud_copy is not None and isinstance(cloud_copy, bool):
            try:
                self.on_cloud_copy(cloud_copy)
            except Exception as err:  # noqa: BLE001
                _LOGGER.debug("Couldn't note the account's cloud copy setting: %s", err)
        repairs_changed = answer.get("repairs_changed_at")
        if self.on_repairs_changed is not None and isinstance(repairs_changed, str) and repairs_changed:
            try:
                self.on_repairs_changed(repairs_changed)
            except Exception as err:  # noqa: BLE001
                _LOGGER.debug("Couldn't note that the account's repairs changed: %s", err)

    async def async_check_account(self) -> None:
        """Ask the conversation function for the account's settings (a warm-up, no turn). Never raises."""
        await self._async_warm_function(f"{self.endpoint}/conversation", "/conversation", {"type": "warm_up"})

    def _session(self) -> aiohttp.ClientSession:
        """Home Assistant's shared session: its pool keeps connections to the API open between requests.

        A new session per request paid for a new TCP and TLS connection each time: about 130 ms
        from Vancouver to the API in Ohio, on every request of every turn. Never close it.
        """
        return async_get_clientsession(self.hass)

    async def async_warm_up(self, tts_stream_endpoint: str | None = None) -> None:
        """Get ready for a turn's requests while the person speaks. Called when Home Assistant
        starts listening (the agent's async_prepare). Never raises.

        - A cloud function quiet for _QUIET_SECONDS gets a signed warm-up request: it refreshes its
          caches and opens its connections to the model, the embedding API or Cartesia, which go
          cold after a minute or two idle. The first turn after a quiet spell paid for that: about
          0.3 s before the embedding and 0.2 to 0.4 s before the speech (AuriServiceTest/first_turn).
        - Otherwise a HEAD on the bare host, which API Gateway answers itself (404: no route, no
          Lambda), so this hub's own connection is open: Home Assistant's pool keeps idle ones
          15 seconds, API Gateway at least a minute.
        """
        last = self.hass.data.get(DOMAIN, {}).get(_LAST_REQUEST_KEY, {})
        now = monotonic()
        calls = []
        if now - last.get("conversation", -_QUIET_SECONDS) >= _QUIET_SECONDS:
            calls.append(self._async_warm_function(f"{self.endpoint}/conversation", "/conversation", {"type": "warm_up"}))
        if now - last.get("speech", -_QUIET_SECONDS) >= _QUIET_SECONDS:
            url, sign_path = (
                _resolve_tts_stream_target(tts_stream_endpoint)
                if tts_stream_endpoint
                else (f"{self.endpoint}{TTS_STREAM_PATH}", TTS_STREAM_PATH)
            )
            calls.append(self._async_warm_function(url, sign_path, {"warm_up": True}))
        if not calls:
            calls.append(self._async_open_connection())
        await asyncio.gather(*calls)

    async def _async_warm_function(self, url: str, path: str, payload: dict[str, Any]) -> None:
        """A signed warm-up request to one cloud function (it answers without a turn or speech)."""
        body = json.dumps(payload, separators=(",", ":"))
        try:
            async with self._session().post(
                url,
                data=body,
                headers=self._build_signed_headers(path, body, content_type="application/json"),
                timeout=aiohttp.ClientTimeout(total=5),
            ) as response:
                text = await response.text()
            if path == "/conversation" and response.status < 400:
                try:
                    self._note_account(json.loads(text))
                except ValueError:
                    pass
            # Warm now, whatever it answered: an older backend refuses the request, after the
            # same signature check and table reads a turn does.
            self.hass.data.setdefault(DOMAIN, {}).setdefault(_LAST_REQUEST_KEY, {})[_cloud_function(path) or path] = monotonic()
        except (aiohttp.ClientError, TimeoutError) as err:
            _LOGGER.debug("Couldn't warm up Auri's cloud (%s) ahead of the turn: %s", path, err)

    async def _async_open_connection(self) -> None:
        try:
            async with self._session().head(
                f"{self.endpoint}/", timeout=aiohttp.ClientTimeout(total=5)
            ) as response:
                await response.read()
        except (aiohttp.ClientError, TimeoutError) as err:
            _LOGGER.debug("Couldn't open a connection to Auri's cloud ahead of the turn: %s", err)

    def _build_signed_headers(
        self,
        path: str,
        body: str | bytes,
        *,
        content_type: str = "application/json",
    ) -> dict[str, str]:
        timestamp = str(int(datetime.now(UTC).timestamp()))
        nonce = secrets.token_hex(16)
        if isinstance(body, bytes):
            body_to_sign = body.decode("latin-1")
        else:
            body_to_sign = body
        signature = hmac.new(
            self.shared_secret.encode("utf-8"),
            "\n".join(["POST", path, timestamp, nonce, body_to_sign]).encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        return {
            "Content-Type": content_type,
            "X-Client-Id": self.client_id,
            "X-Timestamp": timestamp,
            "X-Nonce": nonce,
            "X-Signature": signature,
        }

    def _build_websocket_auth_headers(self, path: str) -> dict[str, str]:
        """Build HMAC-signed headers for WebSocket upgrade request (GET with empty body)."""
        timestamp = str(int(datetime.now(UTC).timestamp()))
        nonce = secrets.token_hex(16)
        signature = hmac.new(
            self.shared_secret.encode("utf-8"),
            "\n".join(["GET", path, timestamp, nonce, ""]).encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        return {
            "X-Client-Id": self.client_id,
            "X-Timestamp": timestamp,
            "X-Nonce": nonce,
            "X-Signature": signature,
        }

    async def post_json(
        self,
        path: str,
        payload: dict[str, Any],
        *,
        timeout_seconds: int | None = None,
        measurement_key: str = LATENCY_MEASUREMENT_KEY_CONVERSATION,
    ) -> dict[str, Any]:
        body = json.dumps(payload, separators=(",", ":"), sort_keys=True)
        return await self.post_raw(
            path,
            body=body,
            content_type="application/json",
            measurement_key=measurement_key,
            timeout_seconds=timeout_seconds,
        )

    async def request_session_url(self, *, if_missing: bool = False) -> str:
        """Ask the backend for a session page (the QR code's) and return its URL.

        A new session, or with ``if_missing`` the account's current one, which the backend
        creates only when the account has none. Raises SaaSRequestError (status_code 401 when
        the client ID and secret aren't accepted), aiohttp.ClientError or TimeoutError.
        """
        response = await self.post_json("/session/refresh", {"if_missing": True} if if_missing else {})
        session_url = str(response.get("session_url") or "").strip()
        if not session_url:
            raise SaaSRequestError(f"Session response did not include a session_url: {response}")
        return session_url

    async def post_raw(
        self,
        path: str,
        *,
        body: str | bytes,
        content_type: str,
        measurement_key: str = LATENCY_MEASUREMENT_KEY_CONVERSATION,
        timeout_seconds: int | None = None,
    ) -> dict[str, Any]:
        started = perf_counter()
        success = False
        status_code: int | None = None
        error_type: str | None = None
        timeout = aiohttp.ClientTimeout(total=timeout_seconds or self.timeout)
        headers = self._build_signed_headers(path, body, content_type=content_type)
        try:
            async with self._session().post(
                f"{self.endpoint}{path}",
                data=body,
                headers=headers,
                timeout=timeout,
            ) as response:
                status_code = response.status
                body = await response.text()
                if response.status >= 400:
                    error_type = "http_error"
                    raise SaaSRequestError(
                        f"SaaS request failed: {response.status} {body}",
                        status_code=response.status,
                        response_body=body,
                    )
                try:
                    parsed = json.loads(body)
                    success = True
                    if path == "/conversation":
                        self._note_account(parsed)
                    return parsed
                except json.JSONDecodeError as err:
                    error_type = "json_decode_error"
                    raise SaaSRequestError(
                        f"Invalid JSON response: {body}",
                        response_body=body,
                    ) from err
        except Exception as err:
            if error_type is None:
                error_type = type(err).__name__
            raise
        finally:
            latency_ms = max(int((perf_counter() - started) * 1000), 0)
            await self._record_request_latency(
                path=path,
                measurement_key=measurement_key,
                latency_ms=latency_ms,
                success=success,
                status_code=status_code,
                error_type=error_type,
            )

    async def post_binary(
        self,
        path: str,
        *,
        body: str | bytes,
        content_type: str,
        measurement_key: str = LATENCY_MEASUREMENT_KEY_TTS,
        timeout_seconds: int | None = None,
    ) -> tuple[bytes, str]:
        """POST and return binary response bytes with content-type."""
        started = perf_counter()
        success = False
        status_code: int | None = None
        error_type: str | None = None
        effective_timeout = timeout_seconds or self.timeout
        timeout = aiohttp.ClientTimeout(total=effective_timeout)
        headers = self._build_signed_headers(path, body, content_type=content_type)
        try:
            async with self._session().post(
                f"{self.endpoint}{path}",
                data=body,
                headers=headers,
                timeout=timeout,
            ) as response:
                status_code = response.status
                response_bytes = await response.read()
                if response.status >= 400:
                    error_type = "http_error"
                    raise SaaSRequestError(
                        f"SaaS request failed: {response.status} {_extract_error_message(response_bytes)}",
                        status_code=response.status,
                        response_body=response_bytes.decode("utf-8", errors="ignore"),
                    )
                success = True
                response_content_type = str(response.headers.get("Content-Type") or "application/octet-stream")
                return response_bytes, response_content_type
        except Exception as err:
            if error_type is None:
                error_type = type(err).__name__
            raise
        finally:
            latency_ms = max(int((perf_counter() - started) * 1000), 0)
            await self._record_request_latency(
                path=path,
                measurement_key=measurement_key,
                latency_ms=latency_ms,
                success=success,
                status_code=status_code,
                error_type=error_type,
            )

    async def stream_binary(
        self,
        path: str,
        *,
        body: str | bytes,
        content_type: str,
        measurement_key: str = LATENCY_MEASUREMENT_KEY_TTS_STREAM,
        chunk_size: int = 4096,
        timeout_seconds: int | None = None,
        request_url: str | None = None,
    ) -> AsyncGenerator[bytes, None]:
        """POST and yield binary response chunks progressively."""
        started = perf_counter()
        success = False
        status_code: int | None = None
        error_type: str | None = None
        effective_timeout = timeout_seconds or self.timeout
        timeout = aiohttp.ClientTimeout(
            total=None,
            connect=effective_timeout,
            sock_connect=effective_timeout,
            sock_read=effective_timeout,
        )
        headers = self._build_signed_headers(path, body, content_type=content_type)
        url = request_url or f"{self.endpoint}{path}"

        response: aiohttp.ClientResponse | None = None
        try:
            response = await self._session().post(
                url,
                data=body,
                headers=headers,
                timeout=timeout,
            )
            status_code = response.status
            if response.status >= 400:
                error_type = "http_error"
                response_bytes = await response.read()
                raise SaaSRequestError(
                    f"SaaS request failed: {response.status} {_extract_error_message(response_bytes)}",
                    status_code=response.status,
                    response_body=response_bytes.decode("utf-8", errors="ignore"),
                )

            async for chunk in response.content.iter_chunked(chunk_size):
                if chunk:
                    yield chunk

            success = True
        except asyncio.CancelledError:
            error_type = "cancelled"
            raise
        except Exception as err:
            if error_type is None:
                error_type = type(err).__name__
            raise
        finally:
            try:
                if response is not None:
                    # Back to the shared pool, for the next request.
                    response.release()
            finally:
                latency_ms = max(int((perf_counter() - started) * 1000), 0)
                await self._record_request_latency(
                    path=path,
                    measurement_key=measurement_key,
                    latency_ms=latency_ms,
                    success=success,
                    status_code=status_code,
                    error_type=error_type,
                )

    async def post_multipart_audio(
        self,
        path: str,
        *,
        fields: dict[str, str],
        audio: bytes,
        filename: str,
        audio_content_type: str,
    ) -> dict[str, Any]:
        body, content_header = _build_multipart_body(
            fields,
            audio=audio,
            filename=filename,
            audio_content_type=audio_content_type,
        )
        return await self.post_raw(
            path,
            body=body,
            content_type=content_header,
            measurement_key=LATENCY_MEASUREMENT_KEY_AUDIO,
        )

    async def stream_realtime_transcription(
        self,
        *,
        endpoint: str,
        language: str,
        stream: AsyncIterable[bytes],
        client_session_id: str | None = None,
        on_words: Callable[[str], None] | None = None,
        keywords: Sequence[str] | None = None,
    ) -> SaaSRealtimeSTTResult:
        """Stream STT audio to realtime gateway and return transcript + buffered audio.

        ``keywords`` are the words speech-to-text is told to expect (speech_to_text/keywords.py): the gateway passes
        them on to OpenAI as audio.input.transcription.keywords.

        ``on_words`` is called when the audio has ended, with the words streamed so far (maybe
        none), then with all of them each time more arrive, until the transcript is final. Work
        that needs the words (memory recall) can start before the final transcript.
        """
        session_id = client_session_id or "unknown"
        post_speech_started: float | None = None
        post_speech_latency_ms: int | None = None
        success = False
        status_code: int | None = None
        error_type: str | None = None

        buffered_audio = bytearray()
        sent_any = False
        realtime_bytes_sent = 0
        header_processed = False
        header_probe = bytearray()
        ratecv_state: tuple[int, ...] | None = None
        final_completed_transcript: str | None = None
        completed_transcripts: list[str] = []
        transcript_chunks: list[str] = []
        heard_no_words = False  # OpenAI's final transcript came back empty
        timeout = aiohttp.ClientTimeout(total=self.timeout)
        path = _extract_path_from_url(endpoint)
        ws_auth_headers = self._build_websocket_auth_headers(path)

        # Unbounded: the gateway now defers accepting this connection until its own
        # upstream OpenAI connect resolves (up to connect_timeout), so this queue must
        # not backpressure-block read_ha_audio() while that's in flight. Chunks are
        # small and bounded by utterance length, so unbounded growth here is safe.
        audio_queue: asyncio.Queue[bytes | None] = asyncio.Queue()
        stream_stats: dict[str, Any] = {
            "chunk_count": 0,
            "ended_reason": "stream_exhausted",
            "time_to_first_chunk_ms": None,
            "elapsed_ms": None,
        }

        async def read_ha_audio() -> None:
            read_started = perf_counter()
            first_chunk_at: float | None = None
            try:
                async for chunk in stream:
                    if not chunk:
                        stream_stats["ended_reason"] = "empty_chunk_received"
                        _LOGGER.warning(
                            "Auri realtime STT stream reader got a falsy chunk and is ending "
                            "capture early session_id=%s chunk_count=%d elapsed_ms=%d",
                            session_id,
                            stream_stats["chunk_count"],
                            int((perf_counter() - read_started) * 1000),
                        )
                        break
                    if first_chunk_at is None:
                        first_chunk_at = perf_counter()
                    stream_stats["chunk_count"] += 1
                    buffered_audio.extend(chunk)
                    await audio_queue.put(chunk)
            except BaseException as exc:
                stream_stats["ended_reason"] = f"exception:{type(exc).__name__}"
                raise
            finally:
                stream_stats["elapsed_ms"] = int((perf_counter() - read_started) * 1000)
                stream_stats["time_to_first_chunk_ms"] = (
                    int((first_chunk_at - read_started) * 1000)
                    if first_chunk_at is not None
                    else None
                )
                _LOGGER.debug(
                    "Auri realtime STT stream reader finished session_id=%s reason=%s "
                    "chunk_count=%d bytes=%d elapsed_ms=%d time_to_first_chunk_ms=%s",
                    session_id,
                    stream_stats["ended_reason"],
                    stream_stats["chunk_count"],
                    len(buffered_audio),
                    stream_stats["elapsed_ms"],
                    stream_stats["time_to_first_chunk_ms"],
                )
                await audio_queue.put(None)

        reader_task = asyncio.create_task(read_ha_audio())

        try:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with (
                    session.ws_connect(endpoint, headers=ws_auth_headers, heartbeat=20) as ws,
                    _GatewayEvents(ws, transcript_chunks) as events,
                ):
                    session_update: dict[str, Any] = {
                        "language": language,
                        "input_audio_format": "pcm16",
                        "client_session_id": client_session_id,
                    }
                    if keywords:
                        session_update["audio"] = {"input": {"transcription": {"keywords": list(keywords)}}}
                    await ws.send_json({"type": "session.update", "session": session_update})

                    while True:
                        chunk = await audio_queue.get()
                        if chunk is None:
                            break

                        if ws.closed or ws.close_code is not None:
                            if ws.close_code == 1008:
                                raise AuthenticationError(
                                    "Realtime websocket authentication failed (close_code=1008)"
                                )
                            raise ConnectionError(
                                f"Realtime websocket closed before audio finished (close_code={ws.close_code})"
                            )

                        sent_any = True
                        outbound_payload = chunk
                        if not header_processed:
                            header_probe.extend(chunk)
                            (
                                header_processed,
                                outbound_payload,
                                _,
                            ) = _prepare_initial_realtime_audio_payload(
                                bytes(header_probe),
                                probe_limit=128,
                            )
                            if not header_processed:
                                continue

                        try:
                            if outbound_payload:
                                upsampled_payload, ratecv_state = _upsample_pcm16_mono_16k_to_24k(
                                    outbound_payload,
                                    ratecv_state,
                                )
                                if upsampled_payload:
                                    await ws.send_bytes(upsampled_payload)
                                    realtime_bytes_sent += len(upsampled_payload)
                        except ConnectionResetError as err:
                            raise ConnectionError(
                                "Realtime websocket transport closed while sending audio chunk"
                            ) from err
                        except RuntimeError as err:
                            raise ConnectionError(
                                "Realtime websocket is closing while sending audio chunk"
                            ) from err

                    if not sent_any:
                        _LOGGER.warning(
                            "Auri realtime STT no audio chunks sent before stream ended session_id=%s",
                            session_id,
                        )
                        return SaaSRealtimeSTTResult(
                            transcript=None,
                            buffered_audio=bytes(buffered_audio),
                            error="No audio chunks were sent",
                            error_no=ERROR_NO_NO_AUDIO_CHUNKS,
                        )

                    if not header_processed:
                        # Stream ended before header probe was resolved; flush any pending bytes.
                        (
                            _,
                            pending_payload,
                            _,
                        ) = _prepare_initial_realtime_audio_payload(
                            bytes(header_probe),
                            probe_limit=0,
                        )
                        if pending_payload:
                            upsampled_payload, ratecv_state = _upsample_pcm16_mono_16k_to_24k(
                                pending_payload,
                                ratecv_state,
                            )
                            if upsampled_payload:
                                await ws.send_bytes(upsampled_payload)
                                realtime_bytes_sent += len(upsampled_payload)

                    if len(buffered_audio) < MIN_REALTIME_AUDIO_BYTES:
                        duration_ms = int(len(buffered_audio) / 32000 * 1000)
                        _LOGGER.warning(
                            "Auri realtime STT aborted because audio was too short: %d bytes (%d ms) "
                            "session_id=%s chunk_count=%d stream_ended_reason=%s "
                            "stream_elapsed_ms=%s time_to_first_chunk_ms=%s (threshold=%d bytes)",
                            len(buffered_audio),
                            duration_ms,
                            session_id,
                            stream_stats["chunk_count"],
                            stream_stats["ended_reason"],
                            stream_stats["elapsed_ms"],
                            stream_stats["time_to_first_chunk_ms"],
                            MIN_REALTIME_AUDIO_BYTES,
                        )
                        return SaaSRealtimeSTTResult(
                            transcript=None,
                            buffered_audio=bytes(buffered_audio),
                            error="Realtime audio too short",
                            error_no=ERROR_NO_AUDIO_TOO_SHORT,
                        )

                    if realtime_bytes_sent <= 0:
                        return SaaSRealtimeSTTResult(
                            transcript=None,
                            buffered_audio=bytes(buffered_audio),
                            error="No realtime audio bytes were sent upstream",
                            error_no=ERROR_NO_NO_UPSTREAM_AUDIO,
                        )

                    if ws.closed or ws.close_code is not None:
                        if ws.close_code == 1008:
                            raise AuthenticationError(
                                "Realtime websocket authentication failed (close_code=1008)"
                            )
                        raise ConnectionError(
                            f"Realtime websocket closed before audio.end (close_code={ws.close_code})"
                        )

                    await ws.send_json({"type": "audio.end"})
                    post_speech_started = perf_counter()
                    if on_words is not None:
                        events.report_words(on_words)
                    idle_timeout_seconds = 0.3
                    max_wait_seconds = 1.5
                    last_transcription_event_at = post_speech_started
                    saw_transcription_event = False

                    while True:
                        if post_speech_started is None:
                            remaining_total = max_wait_seconds
                        else:
                            elapsed = perf_counter() - post_speech_started
                            remaining_total = max_wait_seconds - elapsed

                        if remaining_total <= 0:
                            break

                        receive_timeout = min(idle_timeout_seconds, remaining_total)
                        if saw_transcription_event:
                            # 300 ms after the last words, not after the last event: the gateway
                            # also relays OpenAI's committed, item.added and item.done meanwhile,
                            # and they used to restart the wait (AuriServiceTest/stt_check,
                            # flush_check.py: about 70 ms more a turn).
                            words_wait_left = idle_timeout_seconds - (perf_counter() - last_transcription_event_at)
                            if words_wait_left <= 0:
                                break
                            receive_timeout = min(words_wait_left, remaining_total)

                        try:
                            kind, value = await events.next(receive_timeout)
                        except asyncio.TimeoutError:
                            if (
                                saw_transcription_event
                                and perf_counter() - last_transcription_event_at >= idle_timeout_seconds
                            ):
                                break
                            continue

                        if kind == "event":
                            # The words themselves are already in transcript_chunks (_GatewayEvents).
                            _, delta_fragment, completed_text, error_message = value
                            if error_message:
                                raise ConnectionError(error_message)
                            if delta_fragment:
                                saw_transcription_event = True
                                last_transcription_event_at = perf_counter()
                            if completed_text is not None:
                                # The gateway commits the audio once, with OpenAI's turn
                                # detection off, so this is the whole transcript: no other
                                # segment can follow. (It used to wait 300 ms more.)
                                completed = completed_text.strip()
                                if completed:
                                    completed_transcripts.append(completed)
                                else:
                                    heard_no_words = True
                                break
                            continue

                        _LOGGER.warning(
                            "Auri realtime STT websocket ended type=%s close_code=%s",
                            value,
                            ws.close_code,
                        )
                        if not transcript_chunks:
                            if ws.close_code == 1008:
                                raise AuthenticationError(
                                    "Realtime websocket authentication failed (close_code=1008)"
                                )
                            raise ConnectionError(
                                f"Realtime websocket closed without transcript (close_code={ws.close_code})"
                            )
                        break

            if completed_transcripts:
                final_completed_transcript = " ".join(completed_transcripts).strip()

            transcript = (
                (final_completed_transcript or "").strip()
                or "".join(transcript_chunks).strip()
            )
            success = bool(transcript)
            if post_speech_started is not None:
                post_speech_latency_ms = max(
                    int((perf_counter() - post_speech_started) * 1000),
                    0,
                )

            if transcript:
                error, error_no = None, None
            elif heard_no_words:
                # Normal on an open mic that nobody answered.
                error, error_no = "No words were said", ERROR_NO_NO_SPEECH
                _LOGGER.debug(
                    "Auri realtime STT: no words in %d ms of audio session_id=%s",
                    int(len(buffered_audio) / 32000 * 1000),
                    session_id,
                )
            else:
                error, error_no = "Realtime transcript was empty", ERROR_NO_EMPTY_TRANSCRIPT
                _LOGGER.warning(
                    "Auri realtime STT returned empty transcript after sending %d bytes and "
                    "buffering %d bytes (%d ms of 16k audio) session_id=%s",
                    realtime_bytes_sent,
                    len(buffered_audio),
                    int(len(buffered_audio) / 32000 * 1000),
                    session_id,
                )

            return SaaSRealtimeSTTResult(
                transcript=transcript or None,
                buffered_audio=bytes(buffered_audio),
                post_speech_latency_ms=post_speech_latency_ms,
                error=error,
                error_no=error_no,
            )
        except Exception as err:
            error_type = type(err).__name__
            if not reader_task.done():
                await reader_task
            return SaaSRealtimeSTTResult(
                transcript=None,
                buffered_audio=bytes(buffered_audio),
                post_speech_latency_ms=post_speech_latency_ms,
                error=str(err),
                error_no=self._classify_realtime_error_no(err),
            )
        finally:
            if not reader_task.done():
                await reader_task
            if post_speech_latency_ms is not None:
                await self._record_request_latency(
                    path=path,
                    measurement_key=LATENCY_MEASUREMENT_KEY_AUDIO_STREAM,
                    latency_ms=post_speech_latency_ms,
                    success=success,
                    status_code=status_code,
                    error_type=error_type,
                )

    async def _record_request_latency(
        self,
        *,
        path: str,
        measurement_key: str,
        latency_ms: int,
        success: bool,
        status_code: int | None,
        error_type: str | None,
    ) -> None:
        """Emit one request latency datapoint if metrics are enabled (and note the request, see async_warm_up)."""
        if (function := _cloud_function(path)) is not None:
            self.hass.data.setdefault(DOMAIN, {}).setdefault(_LAST_REQUEST_KEY, {})[function] = monotonic()
        if self.metrics_service is None or not self.metrics_service.enabled:
            return

        await self.metrics_service.async_record_request_latency(
            client_id=self.client_id,
            path=path,
            measurement_key=measurement_key,
            latency_ms=latency_ms,
            success=success,
            status_code=status_code,
            error_type=error_type,
        )

    def _classify_realtime_error_no(self, err: Exception) -> str:
        """Map runtime exceptions to stable realtime STT error numbers."""
        if isinstance(err, AuthenticationError):
            return ERROR_NO_AUTHENTICATION

        if isinstance(err, asyncio.TimeoutError):
            return ERROR_NO_TIMEOUT

        if isinstance(err, aiohttp.ClientError):
            return ERROR_NO_AIOHTTP_CLIENT

        if isinstance(err, ConnectionError):
            message = str(err)
            if "closed before audio finished" in message:
                return ERROR_NO_WS_CLOSED_DURING_STREAM
            if "closed before audio.end" in message:
                return ERROR_NO_WS_CLOSED_BEFORE_END
            if "closed without transcript" in message:
                return ERROR_NO_WS_CLOSED_NO_TRANSCRIPT
            if "Realtime upstream error" in message:
                return ERROR_NO_UPSTREAM_REPORTED_ERROR
            return ERROR_NO_CONNECTION

        return ERROR_NO_UNHANDLED

    async def send_user_turn(self, payload: dict[str, Any]) -> SaaSTurnResponse:
        response = await self.post_json("/conversation", payload)
        return normalize_turn_response(response)

    async def send_tool_results(self, payload: dict[str, Any]) -> SaaSTurnResponse:
        response = await self.post_json("/conversation", payload)
        return normalize_turn_response(response)

    async def request_tts_audio(
        self,
        payload: dict[str, Any],
    ) -> bytes:
        """Request complete WAV audio by collecting stream chunks."""
        collected = bytearray()
        async for chunk in self.stream_tts_audio(payload):
            if chunk:
                collected.extend(chunk)
        return bytes(collected)

    async def stream_tts_audio(
        self,
        payload: dict[str, Any],
    ) -> AsyncGenerator[bytes, None]:
        """Request stream-first TTS WAV audio chunks."""
        body = json.dumps(payload, separators=(",", ":"), sort_keys=True)

        if self.tts_stream_endpoint:
            request_url, sign_path = _resolve_tts_stream_target(self.tts_stream_endpoint)
            async for chunk in self.stream_binary(
                sign_path,
                body=body,
                content_type="application/json",
                measurement_key=LATENCY_MEASUREMENT_KEY_TTS_STREAM,
                timeout_seconds=max(self.timeout, 120),
                request_url=request_url,
            ):
                yield chunk
            return

        async for chunk in self.stream_binary(
            TTS_STREAM_PATH,
            body=body,
            content_type="application/json",
            measurement_key=LATENCY_MEASUREMENT_KEY_TTS_STREAM,
            timeout_seconds=max(self.timeout, 120),
        ):
            yield chunk


def normalize_turn_response(response: dict[str, Any]) -> SaaSTurnResponse:
    """Normalize the SaaS contract into a typed object."""
    response_type = response.get("type")
    if response_type not in {"final", "tool_calls"}:
        raise SaaSRequestError(f"Unknown response type: {response}")

    mode = response.get("mode")
    listen = response.get("listen")
    fast_path = response.get("fast_path")
    announcement = response.get("announcement")
    sticker = response.get("sticker")
    return SaaSTurnResponse(
        response_type=response_type,
        conversation_id=response["conversation_id"],
        content=response.get("content"),
        turn_id=response.get("turn_id"),
        tool_calls=response.get("tool_calls"),
        mode=mode if mode in {"owner", "guest"} else None,
        memory_allowed=response.get("memory_allowed") is True,
        listen=listen if isinstance(listen, bool) else None,
        ignored=response.get("ignored") is True,
        fast_path=fast_path if isinstance(fast_path, bool) else None,
        announcement=announcement if isinstance(announcement, str) and announcement.strip() else None,
        sticker=sticker if is_sticker_name(sticker) else None,
    )


def _build_multipart_body(
    fields: dict[str, str],
    *,
    audio: bytes,
    filename: str,
    audio_content_type: str,
) -> tuple[bytes, str]:
    """Build a deterministic multipart payload for body signing."""
    boundary = f"auri-{secrets.token_hex(12)}"
    boundary_bytes = boundary.encode("utf-8")

    chunks: list[bytes] = []
    for key, value in fields.items():
        chunks.extend(
            [
                b"--" + boundary_bytes + b"\r\n",
                f'Content-Disposition: form-data; name="{key}"\r\n\r\n'.encode("utf-8"),
                str(value).encode("utf-8"),
                b"\r\n",
            ]
        )

    chunks.extend(
        [
            b"--" + boundary_bytes + b"\r\n",
            (
                f'Content-Disposition: form-data; name="audio"; filename="{filename}"\r\n'
            ).encode("utf-8"),
            f"Content-Type: {audio_content_type}\r\n\r\n".encode("utf-8"),
            audio,
            b"\r\n",
            b"--" + boundary_bytes + b"--\r\n",
        ]
    )

    body = b"".join(chunks)
    return body, f"multipart/form-data; boundary={boundary}"


def _extract_path_from_url(url: str) -> str:
    parsed = urlparse(url)
    return parsed.path or "/"


def _cloud_function(path: str) -> str | None:
    """Which of the cloud's functions a request path reaches: the two a voice turn waits for."""
    if path == TTS_STREAM_PATH:
        return "speech"
    if path == "/conversation" or path.startswith("/memory/"):
        return "conversation"  # the conversation function also answers /memory/embed
    return None


def _resolve_tts_stream_target(endpoint: str) -> tuple[str, str]:
    """Return (request_url, signing_path) for configured TTS stream endpoint.

    Accepts either:
    - full endpoint: https://.../tts/stream
    - base Function URL: https://.../
    """
    parsed = urlparse(endpoint.strip())
    normalized_path = (parsed.path or "/").strip()

    if not normalized_path or normalized_path == "/":
        # Function URL base was provided; append the stream route.
        normalized_path = TTS_STREAM_PATH
    elif normalized_path != "/" and normalized_path.endswith("/"):
        normalized_path = normalized_path.rstrip("/")

    request_url = parsed._replace(path=normalized_path).geturl()
    return request_url, normalized_path


def _extract_error_message(body: bytes) -> str:
    """Extract readable error text from HTTP response bytes."""
    if not body:
        return ""

    try:
        payload = json.loads(body.decode("utf-8", errors="ignore"))
    except json.JSONDecodeError:
        return body.decode("utf-8", errors="ignore")[:300]

    if isinstance(payload, dict):
        message = payload.get("message") or payload.get("error")
        if message:
            return str(message)

    return str(payload)[:300]


_WS_ENDED = frozenset({aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.CLOSING, aiohttp.WSMsgType.ERROR})


class _GatewayEvents:
    """The gateway's events for one listen, read from the moment it connects.

    The words stream in while the person speaks. Reading them as they come means they're known
    when speech ends, so work that needs them can start before the final transcript. A websocket
    takes one reader at a time, so the listen gets its events from ``next``, never from
    ``ws.receive``.
    """

    def __init__(self, ws: aiohttp.ClientWebSocketResponse, words: list[str]) -> None:
        self._ws = ws
        self._words = words  # each delta's text, in order
        self._queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()
        self._task: asyncio.Task[None] | None = None
        self._on_words: Callable[[str], None] | None = None
        self._reported: str | None = None

    async def __aenter__(self) -> _GatewayEvents:
        self._task = asyncio.create_task(self._read())
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        if self._task is not None and not self._task.done():
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task

    async def next(self, timeout: float) -> tuple[str, Any]:
        """("event", the parsed event) or ("ended", why), in arrival order; TimeoutError if none comes."""
        return await asyncio.wait_for(self._queue.get(), timeout)

    def report_words(self, on_words: Callable[[str], None]) -> None:
        """Call on_words with the words so far now, then with all of them whenever more arrive."""
        self._on_words = on_words
        self._report()

    def _report(self) -> None:
        words = "".join(self._words).strip()
        if self._on_words is None or words == self._reported:
            return
        self._reported = words
        try:
            self._on_words(words)
        except Exception:  # noqa: BLE001
            _LOGGER.exception("Auri realtime STT words callback failed")

    async def _read(self) -> None:
        try:
            while True:
                message = await self._ws.receive()
                if message.type == aiohttp.WSMsgType.TEXT:
                    event = _extract_realtime_transcript_fragment(message.data)
                    if event[1]:
                        self._words.append(event[1])
                        self._report()
                    self._queue.put_nowait(("event", event))
                elif message.type in _WS_ENDED:
                    self._queue.put_nowait(("ended", message.type))
                    return
        except Exception as err:  # noqa: BLE001
            # Whatever broke the connection, the listen ends as if it had closed.
            self._queue.put_nowait(("ended", err))


def _extract_realtime_transcript_fragment(
    raw_event: str,
) -> tuple[bool, str | None, str | None, str | None]:
    """Return (done, delta_fragment, completed_text, error_message) for one server event."""
    try:
        event = json.loads(raw_event)
    except json.JSONDecodeError:
        return False, None, None, None

    event_type = str(event.get("type") or "")

    if event_type == "error":
        error = event.get("error") or {}
        message = str(error.get("message") or event.get("message") or "Unknown realtime error")
        return False, None, None, f"Realtime upstream error: {message}"

    if event_type in {
        "conversation.item.input_audio_transcription.delta",
    }:
        fragment = str(event.get("delta") or "")
        return False, fragment or None, None, None

    if event_type in {
        "conversation.item.input_audio_transcription.completed",
    }:
        fragment = str(event.get("text") or event.get("transcript") or "")
        if not fragment:
            item = event.get("item") or {}
            if isinstance(item, dict):
                content = item.get("content")
                if isinstance(content, list):
                    for part in content:
                        if isinstance(part, dict):
                            part_text = str(part.get("text") or part.get("transcript") or "")
                            if part_text:
                                fragment = part_text
                                break
        # "" (not None): a final transcript with no words is an answer too, that nothing was said.
        return False, None, fragment, None

    if event_type in {"response.done", "response.completed"}:
        return True, None, None, None

    return False, None, None, None


def _prepare_initial_realtime_audio_payload(
    initial_bytes: bytes,
    *,
    probe_limit: int,
) -> tuple[bool, bytes, bool]:
    """Prepare first payload bytes for realtime by stripping WAV header when possible."""
    if not initial_bytes:
        return False, b"", False

    if len(initial_bytes) < 12:
        return False, b"", False

    is_wav = initial_bytes[:4] == b"RIFF" and initial_bytes[8:12] == b"WAVE"
    if not is_wav:
        return True, initial_bytes, False

    data_index = initial_bytes.find(b"data")
    if data_index != -1 and len(initial_bytes) >= data_index + 8:
        return True, initial_bytes[data_index + 8 :], True

    if probe_limit > 0 and len(initial_bytes) < probe_limit:
        return False, b"", False

    stripped = _strip_wav_header_if_present(initial_bytes)
    if stripped is initial_bytes:
        return True, initial_bytes, False
    return True, stripped, True


def _strip_wav_header_if_present(audio: bytes) -> bytes:
    """Strip RIFF/WAVE header and return PCM bytes for realtime upstream."""
    if len(audio) >= 12 and audio[:4] == b"RIFF" and audio[8:12] == b"WAVE":
        data_index = audio.find(b"data")
        if data_index != -1 and len(audio) >= data_index + 8:
            return audio[data_index + 8 :]
        if len(audio) > 44:
            return audio[44:]
        return b""
    return audio


def _upsample_pcm16_mono_16k_to_24k(
    chunk: bytes,
    state: tuple[int, ...] | None,
) -> tuple[bytes, tuple[int, ...] | None]:
    """Upsample signed 16-bit mono PCM from 16kHz to 24kHz."""
    if not chunk:
        return b"", state
    converted, next_state = audioop.ratecv(chunk, 2, 1, 16000, 24000, state)
    return converted, next_state
