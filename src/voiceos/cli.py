"""The VoiceOS command line. Only explicit live commands send a request."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import cast

from . import ACTIONS, OS1Error, VoiceOS, __version__
from .types import ActionName, Prediction

_EXAMPLE = "Select seat 12A."


def _style(code, text):
    if (
        sys.stdout.isatty()
        and "NO_COLOR" not in os.environ
        and os.getenv("TERM") != "dumb"
    ):
        return f"\033[{code}m{text}\033[0m"
    return text


def _blue(text):
    return _style("1;38;5;75", text)


def _bold(text):
    return _style("1", text)


def _muted(text):
    return _style("2", text)


def _header():
    return (
        "\n  "
        + _blue("◉")
        + _bold("  VoiceOS")
        + "   "
        + _blue("OS1")
        + _muted("   v" + __version__)
    )


def _help():
    print(
        "\n".join(
            [
                _header(),
                "",
                "  One screenshot. One instruction. One proposed action.",
                "",
                "  " + _bold("Try it"),
                "    "
                + _blue("voiceos demo")
                + _muted("             Offline example · no API key"),
                "    "
                + _blue("voiceos demo --live")
                + _muted("      Send the sample to OS1"),
                "    " + _blue('voiceos next screen.png "Select seat 12A."'),
                "",
                "  " + _bold("Options"),
                "    --allow click,scroll     Actions to allow on next (default click)",
                "    --json                   Print the full response as JSON",
                "    -v, --version            Print the installed version",
                "",
                "  Live requests use VOICEOS_API_KEY and may incur charges.",
                "  " + _muted("developer.voiceos.com   ·   docs.voiceos.com"),
                "",
            ]
        )
    )


def _display(result: Prediction, demo: bool, offline: bool, as_json: bool) -> None:
    if as_json:
        print(json.dumps(result, separators=(",", ":")))
        return
    action = result["action"]
    label = "Offline example" if offline else "Live response"
    lines = [_header() + "   " + _muted(label), ""]
    if demo:
        seats = []
        for i, seat in enumerate(("12A", "12B", "12C")):
            x = 80 + i * 280
            hit = (
                action["type"] == "click"
                and 200 <= action["y"] < 340
                and x <= action["x"] < x + 240
            )
            seats.append(_blue(f"[ {seat} ]") if hit else _muted(f"  {seat}  "))
        lines.extend(["  " + _bold(_EXAMPLE), "", "    " + "   ".join(seats), ""])
    proposal = (
        f"click({action['x']}, {action['y']})"
        if action["type"] == "click"
        else json.dumps(action, separators=(",", ":"))
    )
    size = f"{result['width']} × {result['height']} px"
    lines.append("  " + _blue("→") + "  " + _bold(proposal) + "   " + _muted(size))
    lines.extend(
        [
            "",
            "  "
            + _muted(
                "Try voiceos demo --live with your API key."
                if offline
                else "Proposal only. No input was applied."
            ),
            "",
        ]
    )
    print("\n".join(lines))


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError("Invalid flags. Run voiceos --help.")


def _run(as_json: bool) -> None:
    parser = _Parser(prog="voiceos", add_help=False, allow_abbrev=False)
    for option in ("--live", "--json"):
        parser.add_argument(option, action="store_true")
    parser.add_argument("-h", "--help", action="store_true")
    parser.add_argument("-v", "--version", action="store_true")
    parser.add_argument("--allow")
    parser.add_argument("args", nargs="*")
    flags = parser.parse_intermixed_args()
    if flags.version:
        print(__version__)
        return
    args = flags.args
    if flags.help or not args or args[0] == "help":
        _help()
        return
    demo = args[0] == "demo"
    if demo and (len(args) != 1 or flags.allow is not None):
        raise ValueError("Use voiceos demo [--live] [--json]")
    if not demo and (
        args[0] != "next" or len(args) != 3 or not args[2].strip() or flags.live
    ):
        raise ValueError(
            'Use voiceos next screen.png "Select seat 12A." or voiceos --help'
        )
    if demo and not flags.live:
        _display(
            {
                "id": "demo",
                "width": 960,
                "height": 540,
                "action": {"type": "click", "x": 199, "y": 289},
            },
            True,
            True,
            as_json,
        )
        return
    allowed = [
        a.strip() for a in ("click" if flags.allow is None else flags.allow).split(",")
    ]
    if any(a not in ACTIONS for a in allowed) or len(set(allowed)) != len(allowed):
        raise ValueError("Choose distinct actions from " + ", ".join(ACTIONS))
    client = VoiceOS()
    path = Path(__file__).with_name("seat-map.png") if demo else Path(args[1])
    if not path.is_file():
        raise ValueError("Cannot read the screenshot. Check the file path.")
    if path.stat().st_size > 4194304:
        raise ValueError("Choose a PNG or JPEG file up to 4 MiB")
    frame = path.read_bytes()
    progress = sys.stderr.isatty() and not as_json
    if progress:
        print("  Asking OS1…", end="\r", file=sys.stderr, flush=True)
    try:
        result = client.next(
            frame,
            command=_EXAMPLE if demo else args[2],
            allowed_actions=cast(list[ActionName], allowed),
        )
    finally:
        if progress:
            print("              ", end="\r", file=sys.stderr, flush=True)
    _display(result, demo, False, as_json)


def main() -> int:
    as_json = "--json" in sys.argv[1:]
    try:
        _run(as_json)
        return 0
    except KeyboardInterrupt:
        return 130
    except (ValueError, OS1Error, OSError) as exc:
        code = exc.code if isinstance(exc, OS1Error) else "client_error"
        message = re.sub(r"[\x00-\x1f\x7f-\x9f]", " ", str(exc))
        retry = exc.retry_after if isinstance(exc, OS1Error) else None
        if as_json:
            error: dict[str, str | int] = dict(code=code, message=message)
            if retry:
                error["retry_after"] = retry
            print(json.dumps({"error": error}), file=sys.stderr)
        else:
            prefix = code + " · " if isinstance(exc, OS1Error) else ""
            hint = f" Retry with a fresh screenshot in {retry}s." if retry else ""
            print("  VoiceOS · " + prefix + message + hint, file=sys.stderr)
        return 1
