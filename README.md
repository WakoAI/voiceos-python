<p align="center">
  <a href="https://docs.voiceos.com"><img src="https://docs.voiceos.com/logo/os1-sphere.webp" width="110" height="110" alt="OS1"></a>
</p>

# VoiceOS for Python

Give **OS1** a screenshot and a command. Get back one proposed action in the screenshot’s original coordinates. Your application decides whether to carry it out.

[Get an API key](https://developer.voiceos.com) · [Documentation](https://docs.voiceos.com) · [Action reference](https://docs.voiceos.com/guides/actions) · [Node.js SDK](https://github.com/WakoAI/voiceos-web)

## Try it in 10 seconds

Install the **0.9 GitHub preview** with Python 3.9 or newer and Git. The PyPI release still serves the previous API.

```sh
python -m pip install git+https://github.com/WakoAI/voiceos-python.git
python -m voiceos demo
```

```text
  ◉  VoiceOS   OS1   v0.9.0   Offline example

  Select seat 12A.

    [ 12A ]     12B       12C

  →  click(199, 289)   960 × 540 px
```

The demo replays a fixed example offline. No key, microphone, screen capture or network request is involved. For a live prediction, set `VOICEOS_API_KEY` in your server environment and run the same demo with `--live`. Only the bundled [seat map](https://developer.voiceos.com/examples/seat-map.png) and instruction are sent. Live requests require preview access and can incur charges.

```sh
python -m voiceos demo --live
python -m voiceos next screen.png "Click the search field" --json
python -m voiceos next screen.png "Circle the search field" --allow draw
```

Use `--json` to pipe a full response to another tool. Errors go to stderr with a nonzero exit code. Set `NO_COLOR=1` for plain text.

## Your first prediction

Save a PNG or JPEG as `screen.png`, or [use our sample](https://developer.voiceos.com/examples/seat-map.png). Save this example as `first.py` and run `python first.py`.

```python
from pathlib import Path
from voiceos import VoiceOS

client = VoiceOS()
result = client.next(
    frame=Path("screen.png").read_bytes(),
    command="Select seat 12A.",
)

action = result["action"]
if action["type"] == "click":
    print(action["x"], action["y"])
```

By default, OS1 may suggest a click. It can also return `wait`, `done` or `blocked`. Pass `allowed_actions` to opt into more capabilities. Keep this list as narrow as the task allows.

| Task | Allowed actions |
| --- | --- |
| Navigate a desktop | `click`, `double_click`, `right_click`, `move`, `drag`, `scroll` |
| Enter text | `type`, `key`, `hotkey` |
| Use a touch screen | `tap`, `swipe`, `long_press` |
| Show someone where to look | `point`, `draw`, `describe` |
| Ask the user first | `ask`, `confirm` |

Frames can be bytes or image data URLs up to 4 MiB decoded. For a recorded command, replace `command` with an `audio` data URL. [HTTP request and response fields](https://docs.voiceos.com/api-reference/os1)

## Keep a task open

A WebSocket session remembers the instruction across frames. For example, ask OS1 to describe the seat map and collect the spoken reply as raw PCM.

```python
import asyncio
from pathlib import Path
from voiceos import VoiceOS

async def main():
    chunks = []
    async with await VoiceOS().connect(
        allowed_actions=["describe"],
        audio_input=False,
        audio_output=True,
        on_audio=lambda pcm, response_id: chunks.append(pcm),
    ) as session:
        reply = await session.next(
            Path("screen.png").read_bytes(),
            command="Which seats are available?",
        )
        print(reply["action"])
        if await session.wait_for_speech() == "complete":
            Path("reply.pcm").write_bytes(b"".join(chunks))
        await session.update(audio_output=False)

asyncio.run(main())
```

### Speak instead of typing

Your app controls microphone access. Feed a paced async iterable of mono 16 kHz signed 16-bit little-endian PCM chunks into an open session. A 20 ms chunk contains 640 bytes. The following helper finishes when the audio source ends. Capture a **fresh** frame after the final transcript.

```python
async def listen(session, chunks, capture):
    await session.update(audio_input=True, audio_output=False)
    await session.listen(chunks, mode="manual")
    return await session.next(await capture())
```

Switch to `"vad"` for automatic end-of-speech detection. Toggle either audio channel independently with `update`. Input starts enabled and idle. Output starts muted. [Live voice](https://docs.voiceos.com/api-reference/audio) · [WebSocket protocol](https://docs.voiceos.com/api-reference/stream)

## Build a safe action loop

1. Capture only the pixels you intend to share. Keep the key on your server.
2. Check the action against your app’s permissions. For `confirm`, show the proposed action to the user and wait for explicit approval.
3. After applying or declining an action, send a fresh frame with `status` set to `executed`, `skipped`, `denied` or `failed`. For `ask`, use `status="answered"` and supply `answer`. The session attaches the previous action ID.
4. Stop on `done` or `blocked`. For `wait`, take another frame after the interface settles. Call `cancel` to interrupt a task.

Catch `OS1Error` to inspect `code`, HTTP `status` and optional `retry_after` in seconds. For `warming_up`, wait and capture a new frame. The client never silently replays a billable request. Reconnect after a stream error.

## Upgrading from 0.8

Version 0.9 is an OS1-only rewrite for Python. Existing phone, agent and conversation clients must stay pinned to `voiceos==0.8.1.3` until migrated. The 0.9 SDK exposes no transcription-only endpoint.

## Development

```sh
python -m pip install -e .
python -m unittest discover -s tests
python -m pip install build "twine>=6.2"
python -m build
python -m twine check --strict dist/*
```

The test suite runs without a VoiceOS key or GPU access.
