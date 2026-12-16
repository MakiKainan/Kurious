"""server.py: static files + WebSocket on one port, one session per connection."""
import asyncio
import json
import urllib.error
import urllib.request

import websockets

import server

PORT = 8797


class EchoSession:
    count = 0

    def __init__(self, send):
        EchoSession.count += 1
        self.n, self.send = EchoSession.count, send

    async def start(self):
        await self.send({"type": "hello", "session": self.n})

    async def audio(self, pcm):
        await self.send({"type": "audio", "bytes": len(pcm), "session": self.n})

    async def command(self, cmd):
        await self.send({"type": "echo", "cmd": cmd, "session": self.n})

    def close(self):
        pass


def get(path):
    return urllib.request.urlopen(f"http://localhost:{PORT}{path}", timeout=3)


async def main():
    started = asyncio.Event()
    task = asyncio.create_task(server.serve_forever(EchoSession, port=PORT, ready=lambda url: started.set()))
    await asyncio.wait_for(started.wait(), 5)

    r = await asyncio.to_thread(get, "/")  # redirect to the page
    assert r.status == 200 and r.geturl().endswith("/Kurious.dc.html")
    assert "<x-dc>" in r.read().decode("utf-8")
    r = await asyncio.to_thread(get, "/mic-worklet.js")
    assert "javascript" in r.headers["Content-Type"]
    for bad in ("/nope.html", "/../asr.py", "/..%2Fasr.py"):
        try:
            await asyncio.to_thread(get, bad)
            raise AssertionError(f"served {bad}")
        except urllib.error.HTTPError as e:
            assert e.code == 404, (bad, e.code)
    print("HTTP ok")

    uri = f"ws://localhost:{PORT}/ws"
    async with websockets.connect(uri) as a, websockets.connect(uri) as b:
        ha, hb = json.loads(await a.recv()), json.loads(await b.recv())
        assert ha["session"] != hb["session"]  # one session per connection
        await a.send(b"\0\0" * 1600)
        assert json.loads(await a.recv()) == {"type": "audio", "bytes": 3200, "session": ha["session"]}
        await b.send(json.dumps({"type": "ptt", "down": True}))
        assert json.loads(await b.recv()) == {"type": "echo", "cmd": {"type": "ptt", "down": True}, "session": hb["session"]}
        await a.send("not json")  # ignored, connection stays up
        await a.send(json.dumps({"type": "stop"}))
        assert json.loads(await a.recv())["cmd"] == {"type": "stop"}
        try:  # nothing leaked to the other client
            await asyncio.wait_for(b.recv(), 0.3)
            raise AssertionError("message leaked to another session")
        except asyncio.TimeoutError:
            pass
    print("WebSocket ok")
    task.cancel()


if __name__ == "__main__":
    asyncio.run(main())
    print("All server tests passed.")
