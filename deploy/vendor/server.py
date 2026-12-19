"""Stand-in for the vendor's API, because the documented address does not exist.

Serves the export files in DATA_DIR the way the vendor describes: GET /v1/members?page=N, a bearer
token, and at most 3 requests per second. The files are added at deploy time, never committed. Run it
on a private network only.
"""

import hmac
import os
import socket
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit


def make_server(port: int, data_dir: Path, token: str, host: str = "::") -> ThreadingHTTPServer:
    recent: deque[float] = deque()

    class Vendor(BaseHTTPRequestHandler):
        def do_GET(self):
            url = urlsplit(self.path)
            if url.path != "/v1/members":
                return self.reply(404)
            if not hmac.compare_digest(
                self.headers.get("Authorization", "").encode(), f"Bearer {token}".encode()
            ):
                return self.reply(401)
            now = time.monotonic()
            while recent and now - recent[0] >= 1:
                recent.popleft()
            if len(recent) >= 3:
                return self.reply(429, headers={"Retry-After": "1"})
            recent.append(now)
            page = parse_qs(url.query).get("page", ["1"])[0]
            file = data_dir / f"members_page_{page}.json"
            if not (page.isascii() and page.isdecimal() and file.is_file()):
                return self.reply(404)
            self.reply(200, file.read_bytes())

        def reply(self, status: int, body: bytes = b"{}", headers: dict[str, str] | None = None):
            self.send_response(status)
            for name, value in {"Content-Type": "application/json", **(headers or {})}.items():
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            """No request log."""

    class Server(ThreadingHTTPServer):
        address_family = socket.AF_INET6 if ":" in host else socket.AF_INET

        def server_bind(self):
            if self.address_family == socket.AF_INET6:  # accept IPv4 too
                self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
            super().server_bind()

    return Server((host, port), Vendor)


if __name__ == "__main__":
    data = Path(os.environ.get("DATA_DIR", "/data"))
    make_server(int(os.environ.get("PORT", "8080")), data, os.environ["VENDOR_TOKEN"]).serve_forever()
