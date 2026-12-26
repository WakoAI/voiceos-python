import base64
import json
import os
import subprocess
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import voiceos
from voiceos import ACTIONS, OS1Error, VoiceOS, motion

IMAGE = Path(voiceos.__file__).with_name("seat-map.png").read_bytes()
RESULT = {
    "id": "demo",
    "width": 960,
    "height": 540,
    "action": {"type": "click", "x": 199, "y": 289},
}


def cli(*args):
    return subprocess.run(
        [sys.executable, "-m", "voiceos", *args],
        text=True,
        env={**os.environ, "VOICEOS_API_KEY": ""},
        capture_output=True,
        timeout=10,
    )


class Tests(unittest.TestCase):
    def test_cli(self):
        demo = cli("demo", "--json")
        self.assertEqual(demo.returncode, 0)
        self.assertEqual(json.loads(demo.stdout), RESULT)
        self.assertEqual(demo.stderr, "")
        self.assertIn("voiceos demo", cli().stdout)
        self.assertIn("[ 12A ]", cli("demo").stdout)
        missing = cli("demo", "--live", "--json")
        self.assertEqual(missing.stdout, "")
        self.assertEqual(missing.returncode, 1)
        self.assertIn("VOICEOS_API_KEY", json.loads(missing.stderr)["error"]["message"])
        self.assertIn(
            "distinct actions",
            cli("next", "screen.png", "Click", "--allow", "shell").stderr,
        )
        self.assertNotIn("private", cli("demo", "--api-key", "private").stderr)

    def test_validation(self):
        with (
            patch.dict(os.environ, {"VOICEOS_API_KEY": ""}),
            self.assertRaisesRegex(ValueError, "VOICEOS_API_KEY"),
        ):
            VoiceOS()
        with self.assertRaisesRegex(ValueError, "HTTPS"):
            VoiceOS("test", "http://example.com")
        client = VoiceOS("test", "http://127.0.0.1:1")
        for opts in [
            {},
            {"command": "Click", "audio": "clip"},
            {"command": "Click", "model": "other"},
            {"command": "Click", "allowed_actions": ["click", "click"]},
        ]:
            with self.assertRaises(ValueError):
                client.next(IMAGE, **opts)
        with self.assertRaisesRegex(ValueError, "PNG"):
            client.next(b"private", "Select")
        with self.assertRaises(OS1Error) as err:
            client.next(IMAGE, audio="clip", audio_input=False)
        self.assertEqual(err.exception.code, "input_muted")
        self.assertEqual(len(ACTIONS), 17)

    def test_waypoints(self):
        path = motion(
            {"type": "drag", "from": [199, 289], "to": [760, 289], "duration_ms": 800}
        )
        self.assertEqual(len(path), 49)
        self.assertEqual(path[0], {"at_ms": 0, "x": 199, "y": 289})
        self.assertEqual(path[24], {"at_ms": 400, "x": 480, "y": 289})
        self.assertEqual(path[-1], {"at_ms": 800, "x": 760, "y": 289})
        with self.assertRaises(ValueError):
            motion({"type": "confirm"})

    def test_http(self):
        received = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                received.append((self.headers["Authorization"], self.path, data))
                answer = RESULT
                cmd = data.get("command")
                if cmd == "wait":
                    self.send_response(503)
                    answer = {
                        "error": {
                            "code": "warming_up",
                            "message": "Starting",
                            "retry_after": 15,
                        }
                    }
                elif cmd == "redirect":
                    self.send_response(307)
                    self.send_header("Location", "/unexpected")
                elif cmd == "html":
                    self.send_response(502)
                else:
                    self.send_response(200)
                self.end_headers()
                self.wfile.write(
                    b"<html>" if cmd == "html" else json.dumps(answer).encode()
                )

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                client = VoiceOS("test-only", f"http://127.0.0.1:{server.server_port}")
                options = dict(
                    command="Select",
                    allowed_actions=["click", "scroll"],
                    frame_id="example",
                )
                self.assertEqual(client.next(IMAGE, **options), RESULT)
                url = "data:image/png;base64," + base64.b64encode(IMAGE).decode()
                self.assertEqual(
                    received[0],
                    (
                        "Bearer test-only",
                        "/v1/os1/next",
                        dict(options, frame=url, model="os1"),
                    ),
                )
                client.next(
                    IMAGE, audio="data:audio/wav;base64,AAA=", audio_output=True
                )
                self.assertTrue(received[1][2]["audio_output"])
                self.assertNotIn("command", received[1][2])
                with self.assertRaises(OS1Error) as err:
                    client.next(IMAGE, "wait")
                self.assertEqual(err.exception.code, "warming_up")
                self.assertEqual(err.exception.status, 503)
                self.assertEqual(err.exception.retry_after, 15)
                for cmd, status in [("html", 502), ("redirect", 307)]:
                    with self.assertRaises(OS1Error) as err:
                        client.next(IMAGE, cmd)
                    self.assertEqual(err.exception.status, status)
                    self.assertEqual(err.exception.code, "invalid_response")
                self.assertEqual(len(received), 5)
            finally:
                server.shutdown()
                worker.join()
