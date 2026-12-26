"""Run with python3 -B -m unittest discover -s tests after installing websockets>=15."""

import asyncio
import json
import unittest

from websockets.asyncio.server import serve

from voiceos import OS1Error, VoiceOS


class AudioControls(unittest.IsolatedAsyncioTestCase):
    async def test_stream(self):
        state = {"audio_input": True, "audio_output": False}

        async def server(ws):
            async for packet in ws:
                if isinstance(packet, bytes):
                    continue
                msg = json.loads(packet)
                event = msg.pop("type", "")
                if event == "session.update":
                    state.update(msg)
                    await ws.send(json.dumps(dict(type="session.updated", **state)))
                elif event == "audio.start":
                    await ws.send(json.dumps(dict(type="audio.ready")))
                else:
                    await ws.send(
                        json.dumps(
                            dict(
                                id="a",
                                frame_id=msg["frame_id"],
                                action={"type": "done"},
                                speech={"status": "streaming"},
                            )
                        )
                    )
                    await ws.send(
                        json.dumps(dict(type="speech.chunk", id="a", audio="AAE="))
                    )

        async with serve(server, "127.0.0.1", 0) as app:
            port = app.sockets[0].getsockname()[1]
            audio, stops = [], []
            client = VoiceOS("test", f"http://127.0.0.1:{port}")
            session = await client.connect(
                audio_input=False,
                audio_output=True,
                on_audio=lambda b, i: audio.append((b, i)),
                on_audio_stop=lambda: stops.append(True),
            )
            try:
                with self.assertRaises(ValueError):
                    await session.update(audio_output=1)
                with self.assertRaises(OS1Error):
                    await session.next("data:image/png;base64,AA==", audio="clip")
                await session.next("data:image/png;base64,AA==", command="describe")
                await session.update(audio_input=True)
                self.assertEqual(audio, [(b"\x00\x01", "a")])
                waiting = asyncio.create_task(session.wait_for_speech())
                await asyncio.sleep(0)
                await session.update(audio_output=False)
                self.assertEqual(await waiting, "interrupted")
                self.assertEqual(stops, [True])
                started = asyncio.Event()

                async def source():
                    started.set()
                    yield b"\0\0"
                    await asyncio.sleep(5)

                listen = asyncio.create_task(session.listen(source()))
                await asyncio.wait_for(started.wait(), timeout=2)
                await session.update(audio_input=False)
                with self.assertRaises(OS1Error) as exc:
                    await listen
                self.assertEqual(exc.exception.code, "input_muted")
                self.assertEqual(state, {"audio_input": False, "audio_output": False})
            finally:
                await session.close()

    async def test_no_redirect(self):
        from http import HTTPStatus

        requests = []

        def redirect(connection, request):
            requests.append(request.path)
            reply = connection.respond(HTTPStatus.FOUND, "Redirect")
            reply.headers["Location"] = "/redirected"
            return reply

        async def unused(ws):
            await ws.close()

        async with serve(unused, "127.0.0.1", 0, process_request=redirect) as app:
            port = app.sockets[0].getsockname()[1]
            client = VoiceOS("test", f"http://127.0.0.1:{port}")
            with self.assertRaises(OS1Error) as exc:
                await client.connect()
            self.assertEqual(exc.exception.status, 302)
            self.assertEqual(exc.exception.code, "handshake_failed")
            self.assertEqual(requests, ["/v1/os1/stream"])
