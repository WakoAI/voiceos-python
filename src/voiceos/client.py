"""HTTP predictions and asynchronous OS1 sessions."""

from __future__ import annotations

import asyncio
import base64
import json
import os
from importlib.metadata import version
from typing import AsyncIterable, Callable, Literal, Sequence
from urllib.error import HTTPError
from urllib.parse import urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener

from websockets.asyncio.client import connect
from websockets.exceptions import InvalidStatus

from .types import (
    ACTIONS,
    ActionName,
    AudioState,
    Frame,
    Motion,
    Prediction,
    Status,
    Waypoint,
)

__version__ = version("voiceos")


class OS1Error(Exception):
    """Service error. retry_after is expressed in seconds, when present."""

    def __init__(self, error: dict, status: int | None = None):
        self.code: str = error["code"]
        self.retry_after: int | None = error.get("retry_after")
        self.status = status
        super().__init__(error["message"])


def _muted():
    return OS1Error({"code": "input_muted", "message": "Audio input is muted"})


def _read(raw, status=None):
    try:
        message = json.loads(raw)
    except (ValueError, UnicodeError):
        message = None
    if isinstance(message, dict):
        if isinstance(message.get("error"), dict) and "code" in message["error"]:
            raise OS1Error(message["error"], status)
        if status is None or (200 <= status < 300 and message.get("action")):
            return message
    raise OS1Error(
        {"code": "invalid_response", "message": "Unexpected OS1 response"}, status
    )


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class _Stream(connect):
    # Never send the bearer token to a redirect target.
    def process_redirect(self, exc: Exception) -> Exception:
        return exc


def _actions(allowed):
    items = list(allowed)
    if (
        not items
        or any(a not in ACTIONS for a in items)
        or len(set(items)) != len(items)
    ):
        raise ValueError("Choose a nonempty list of distinct OS1 actions")
    return items


def _frame(frame, binary=False):
    if isinstance(frame, str) and frame.startswith(
        ("data:image/png;base64,", "data:image/jpeg;base64,")
    ):
        return frame
    if not isinstance(frame, (bytes, bytearray, memoryview)):
        raise ValueError("Pass PNG or JPEG bytes or an image data URL")
    data = bytes(frame)
    if len(data) > 4194304:
        raise ValueError("Image exceeds 4 MiB")
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        mime = "png"
    elif data.startswith(b"\xff\xd8\xff"):
        mime = "jpeg"
    else:
        raise ValueError("Expected a PNG or JPEG image")
    if binary:
        return data
    return f"data:image/{mime};base64," + base64.b64encode(data).decode()


class VoiceOS:
    def __init__(
        self, api_key: str | None = None, base_url: str = "https://beta.api.voiceos.com"
    ):
        origin = urlparse(base_url)
        if origin.scheme != "https" and not (
            origin.scheme == "http" and origin.hostname in {"localhost", "127.0.0.1"}
        ):
            raise ValueError("Use HTTPS")
        if (
            not origin.hostname
            or origin.username is not None
            or origin.path not in ("", "/")
            or origin.params
            or origin.query
            or origin.fragment
        ):
            raise ValueError("Pass an API origin without credentials, path or query")
        key = os.environ.get("VOICEOS_API_KEY", "") if api_key is None else api_key
        if not key.strip():
            raise ValueError(
                "Set VOICEOS_API_KEY to your key from https://developer.voiceos.com"
            )
        self._url = f"{origin.scheme}://{origin.netloc}"
        self._auth = {"Authorization": "Bearer " + key.strip()}

    def next(
        self,
        frame: Frame,
        command: str | None = None,
        *,
        audio: str | None = None,
        allowed_actions: Sequence[ActionName] | None = None,
        frame_id: str | None = None,
        audio_input: bool | None = None,
        audio_output: bool | None = None,
        model: Literal["os1"] = "os1",
    ) -> Prediction:
        """Propose one action. Supply PNG/JPEG bytes and either text or an audio data URL."""
        if model != "os1":
            raise ValueError("Only os1 is supported")
        if audio is not None and audio_input is False:
            raise _muted()
        if (command is None) == (audio is None):
            raise ValueError("Provide exactly one command or audio clip")
        if command is not None and (not command.strip() or len(command) > 2000):
            raise ValueError("Use a command of 1–2000 characters")
        options = dict(
            frame=_frame(frame),
            command=command,
            audio=audio,
            frame_id=frame_id,
            audio_input=audio_input,
            audio_output=audio_output,
            model=model,
        )
        if allowed_actions is not None:
            options["allowed_actions"] = _actions(allowed_actions)
        request = Request(
            self._url + "/v1/os1/next",
            data=json.dumps(
                {k: v for k, v in options.items() if v is not None}
            ).encode(),
            headers={
                **self._auth,
                "Content-Type": "application/json",
                "User-Agent": "voiceos-python/" + __version__,
            },
        )
        try:
            with build_opener(_NoRedirect()).open(
                request, timeout=55 if audio_output else 40
            ) as response:
                return _read(response.read(), response.status)
        except HTTPError as exc:
            with exc:
                return _read(exc.read(), exc.code)

    async def connect(
        self,
        allowed_actions: Sequence[ActionName] = ("click",),
        on_partial: Callable[[str], None] | None = None,
        *,
        audio_input: bool | None = None,
        audio_output: bool | None = None,
        on_audio: Callable[[bytes, str], None] | None = None,
        on_audio_stop: Callable[[], None] | None = None,
    ) -> Session:
        """Open one task session. Use async with await client.connect() for automatic cleanup."""
        allowed = _actions(allowed_actions)
        try:
            ws = await _Stream(
                self._url.replace("http", "ws", 1) + "/v1/os1/stream",
                additional_headers=self._auth,
                compression=None,
                user_agent_header="voiceos-python/" + __version__,
                open_timeout=12,
                max_size=65536,
            )
        except InvalidStatus as error:
            status = error.response.status_code
            raise OS1Error(
                {
                    "code": "handshake_failed",
                    "message": f"OS1 refused the WebSocket connection (HTTP {status})",
                },
                status,
            ) from error
        session = Session(ws, allowed, on_partial, on_audio, on_audio_stop)
        settings = {
            k: v
            for k, v in dict(audio_input=audio_input, audio_output=audio_output).items()
            if v is not None
        }
        if settings:
            try:
                await session.update(**settings)
            except BaseException:
                await session.close()
                raise
        return session


class Session:
    def __init__(self, ws, allowed, partial, audio=None, stop=None):
        self._input, self._output = True, False
        self._updates = []
        self._on_audio, self._on_stop = audio, stop
        self._speech = self._speech_id = None
        self._waiting_audio = False
        self._ws, self._allowed, self._partial = ws, allowed, partial
        self._seq = 0
        self._last = self._waiter = self._transcript = None
        self._reader = asyncio.create_task(self._receive())

    async def __aenter__(self) -> Session:
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        await self.close()

    def _mute_input(self):
        self._input = False
        if self._waiting_audio and self._waiter and not self._waiter.done():
            self._waiter.set_exception(_muted())
        if self._transcript and not self._transcript.done():
            self._transcript.set_exception(_muted())

    def _silence(self):
        if self._speech:
            ended = self._speech.done()
            if not ended:
                self._speech.set_result("interrupted")
            self._speech = self._speech_id = None
            if not ended and self._on_stop:
                self._on_stop()

    async def wait_for_speech(
        self,
    ) -> Literal["complete", "unavailable", "interrupted", "silent"]:
        """Wait until the latest action's PCM has arrived, independent of playback."""
        return await asyncio.shield(self._speech) if self._speech else "silent"

    async def update(self, **settings: bool) -> AudioState:
        if (
            not settings
            or set(settings) - {"audio_input", "audio_output"}
            or any(type(v) is not bool for v in settings.values())
        ):
            raise ValueError("Set audio_input or audio_output to a boolean")
        if self._reader.done():
            raise ConnectionError("OS1 connection closed")
        ack = asyncio.get_running_loop().create_future()
        self._updates.append((settings, ack))
        if settings.get("audio_input") is False:
            self._mute_input()
        if settings.get("audio_output") is False:
            self._output = False
            self._silence()
        await self._ws.send(json.dumps(dict(type="session.update", **settings)))
        return await ack

    def _interrupt(self):
        self._silence()
        for future in (self._waiter, self._transcript):
            if future and not future.done():
                future.cancel()
        self._last = self._waiter = self._transcript = None

    async def _receive(self):
        try:
            async for data in self._ws:
                body = _read(data)
                event = body.get("type")
                if event == "session.updated":
                    _, ack = self._updates.pop(0)
                    self._input = body["audio_input"] and not any(
                        p.get("audio_input") is False for p, _ in self._updates
                    )
                    self._output = body["audio_output"] and not any(
                        p.get("audio_output") is False for p, _ in self._updates
                    )
                    if not ack.done():
                        ack.set_result(body)
                elif event == "audio.muted":
                    if (
                        self._waiter
                        and body.get("frame_id", "audio.ready") == self._expected
                    ):
                        self._mute_input()
                elif event in ("speech.chunk", "speech.end"):
                    if (
                        body["id"] != self._speech_id
                        or not self._speech
                        or self._speech.done()
                    ):
                        continue
                    if event == "speech.end":
                        self._speech.set_result(body["reason"])
                        if body["reason"] != "complete" and self._on_stop:
                            self._on_stop()
                    elif self._output and self._on_audio:
                        self._on_audio(base64.b64decode(body["audio"]), body["id"])
                elif event == "transcript.partial":
                    if (
                        self._partial
                        and self._transcript
                        and not self._transcript.done()
                    ):
                        self._partial(body["text"])
                elif event == "transcript.final":
                    if self._transcript and not self._transcript.done():
                        self._transcript.set_result(body["text"])
                elif (
                    self._waiter
                    and not self._waiter.done()
                    and (event or body.get("frame_id")) == self._expected
                ):
                    self._last = body.get("id")
                    if "action" in body:
                        self._speech = self._speech_id = None
                        if (
                            self._output
                            and body.get("speech", {}).get("status") == "streaming"
                        ):
                            self._speech = asyncio.get_running_loop().create_future()
                            self._speech_id = body["id"]
                    self._waiter.set_result(body)
            raise ConnectionError("OS1 session ended")
        except Exception as exc:
            for _, ack in self._updates:
                if not ack.done():
                    ack.set_exception(exc)
            self._updates.clear()
            self._silence()
            for future in (self._waiter, self._transcript):
                if future and not future.done():
                    future.set_exception(exc)
            await self._ws.close()

    async def _request(self, payload, expected, binary=None):
        if self._reader.done():
            raise ConnectionError("OS1 connection closed")
        if self._waiter and not self._waiter.done():
            raise RuntimeError("Wait for the pending result")
        self._waiting_audio = "audio" in payload or expected == "audio.ready"
        self._expected = expected
        self._waiter = asyncio.get_running_loop().create_future()
        waiter = self._waiter
        await self._ws.send(json.dumps(payload))
        if binary is not None:
            await self._ws.send(binary)
        return await waiter

    async def next(
        self,
        frame: Frame,
        command: str | None = None,
        audio: str | None = None,
        status: Status | None = None,
        answer: str | None = None,
    ) -> Prediction:
        if audio is not None and not self._input:
            raise _muted()
        if self._transcript and not self._transcript.done():
            raise RuntimeError("Wait for the final transcript")
        self._seq += 1
        data = dict(frame_id=str(self._seq), allowed_actions=self._allowed)
        if command is not None:
            data["command"] = command
        if audio is not None:
            data["audio"] = audio
        if status:
            data["previous_action"] = dict(id=self._last, status=status)
            if answer is not None:
                data["previous_action"]["answer"] = answer
        frame = _frame(frame, binary=True)
        binary = not isinstance(frame, str)
        data["frame"] = "binary" if binary else frame
        return await self._request(data, data["frame_id"], frame if binary else None)

    async def listen(
        self, chunks: AsyncIterable[bytes], mode: Literal["vad", "manual"] = "vad"
    ) -> str:
        """Consume a paced async iterable of PCM16 chunks until silence or end."""
        if not self._input:
            raise _muted()
        self._interrupt()
        await self._request(
            dict(type="audio.start", mode=mode, allowed_actions=self._allowed),
            "audio.ready",
        )
        if not self._input:
            raise _muted()
        transcript = self._transcript = asyncio.get_running_loop().create_future()

        async def pump():
            async for chunk in chunks:
                if transcript.done():
                    return
                await self._ws.send(bytes(chunk))
            if not transcript.done():
                await self._ws.send(json.dumps(dict(type="audio.commit")))

        sender = asyncio.create_task(pump())
        try:
            await asyncio.wait(
                (sender, transcript), return_when=asyncio.FIRST_COMPLETED
            )
            if sender.done() and not transcript.done():
                await sender
            return await transcript
        finally:
            sender.cancel()
            await asyncio.gather(sender, return_exceptions=True)

    async def cancel(self) -> dict:
        self._interrupt()
        return await self._request({"type": "cancel"}, "cancelled")

    async def close(self) -> None:
        self._interrupt()
        await self._ws.close()
        await self._reader


def motion(action: Motion, fps: int = 60) -> list[Waypoint]:
    """Generate local drag or swipe waypoints without issuing any device input."""
    import math

    def point(p):
        return (
            isinstance(p, list)
            and len(p) == 2
            and all(type(n) is int and 0 <= n <= 8191 for n in p)
        )

    start, end, ms = action.get("from"), action.get("to"), action.get("duration_ms")
    if (
        action.get("type") not in ("drag", "swipe")
        or not point(start)
        or not point(end)
        or type(ms) is not int
        or not 50 <= ms <= 3000
        or type(fps) is not int
        or not 1 <= fps <= 240
    ):
        raise ValueError("Expected a drag or swipe and 1–240 frames per second")
    steps = math.ceil(ms * fps / 1000)
    path: list[Waypoint] = []
    for i in range(steps + 1):
        t = i / steps
        ease = t * t * (3 - 2 * t)
        x, y = (math.floor(a + (b - a) * ease + 0.5) for a, b in zip(start, end))
        path.append(dict(at_ms=math.floor(ms * t + 0.5), x=x, y=y))
    return path
