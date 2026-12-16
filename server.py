"""One port for everything: static frontend over HTTP and the WebSocket at /ws.

Each WebSocket connection gets its own session from `session_factory(send)`;
binary frames go to `session.audio(bytes)`, text frames (JSON) to `session.command(dict)`.
"""
import asyncio
import json
import logging
import mimetypes
import os

from websockets.asyncio.server import serve
from websockets.datastructures import Headers
from websockets.exceptions import ConnectionClosed
from websockets.http11 import Response

logger = logging.getLogger("kurious.server")
INDEX = "/Kurious.dc.html"


def _static(root, path):
    """HTTP response for a static file under root, or 404. Blocks path traversal."""
    path = path.split("?", 1)[0]
    if path in ("", "/"):
        return Response(302, "Found", Headers([("Location", INDEX), ("Content-Length", "0")]))
    full = os.path.realpath(os.path.join(root, path.lstrip("/")))
    if not full.startswith(root + os.sep) or not os.path.isfile(full):
        return Response(404, "Not Found", Headers([("Content-Type", "text/plain"), ("Content-Length", "9")]), b"not found")
    with open(full, "rb") as f:
        body = f.read()
    ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
    return Response(200, "OK", Headers([("Content-Type", ctype), ("Content-Length", str(len(body))),
                                        ("Cache-Control", "no-cache")]), body)


async def serve_forever(session_factory, host="localhost", port=8000, serve_dir="superfront end", ready=None):
    root = os.path.realpath(serve_dir)

    def process_request(connection, request):
        if request.path.split("?", 1)[0] == "/ws":
            return None  # continue with the WebSocket handshake
        return _static(root, request.path)

    async def handler(ws):
        async def send(msg):
            try:
                await ws.send(msg if isinstance(msg, bytes) else json.dumps(msg))
            except ConnectionClosed:
                pass

        session = session_factory(send)
        try:
            await session.start()
            async for message in ws:
                if isinstance(message, bytes):
                    await session.audio(message)
                    continue
                try:
                    cmd = json.loads(message)
                except ValueError:
                    continue
                if isinstance(cmd, dict):
                    await session.command(cmd)
        except ConnectionClosed:
            pass
        except Exception:
            logger.exception("session crashed")
        finally:
            session.close()

    async with serve(handler, host, port, process_request=process_request, max_size=2**20):
        url = f"http://{host}:{port}{INDEX}"
        print(f"\n[frontend ready] {url}  (WebSocket: ws://{host}:{port}/ws)")
        if ready:
            ready(url)
        await asyncio.Future()  # run until cancelled
