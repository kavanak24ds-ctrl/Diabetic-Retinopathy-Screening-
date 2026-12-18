"""
Dedicated Static Frontend Server for DR-Scan ("Inside the Retina").
Serves ONLY the static UI under ui/ (no backend API routes) and injects
window.DR_SCAN_CONFIG.apiBaseUrl via /config.js so Frontend and Backend can run
on completely separate origins/ports.
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
import threading
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Optional

ROOT_DIR = Path(__file__).resolve().parent.parent
UI_DIR = (ROOT_DIR / "ui").resolve()

MIME_OVERRIDES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
    ".txt": "text/plain; charset=utf-8",
}

CONFIGURED_API_URL = os.environ.get("DR_API_BASE_URL", "http://127.0.0.1:8000").strip().rstrip("/")


class FrontendHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def handle(self) -> None:
        try:
            super().handle()
        except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError):
            pass

    def log_message(self, fmt: str, *args) -> None:
        print(f"[FRONTEND] {self.address_string()} - {fmt % args}")

    def _send_bytes(self, raw: bytes, content_type: str, status: int = 200, cache_control: str = "no-cache") -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", cache_control)
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        clean_path = parsed.path

        if clean_path == "/health":
            payload = json.dumps({
                "ok": True,
                "service": "dr-scan-frontend",
                "apiBaseUrl": CONFIGURED_API_URL,
            }).encode("utf-8")
            self._send_bytes(payload, "application/json; charset=utf-8", 200, "no-store")
            return

        if clean_path == "/config.js":
            js = (
                "// Dynamically served runtime API configuration\n"
                f"window.DR_SCAN_CONFIG = {{ apiBaseUrl: {json.dumps(CONFIGURED_API_URL)} }};\n"
            ).encode("utf-8")
            self._send_bytes(js, "application/javascript; charset=utf-8", 200, "no-store")
            return

        if clean_path.startswith("/api/") or clean_path.startswith("/reports/"):
            err = json.dumps({
                "error": "This is the decoupled Frontend static server. Send API requests to the Backend URL.",
                "apiBaseUrl": CONFIGURED_API_URL,
            }).encode("utf-8")
            self._send_bytes(err, "application/json; charset=utf-8", 404, "no-store")
            return

        rel_ui = "index.html" if clean_path in ("/", "") else clean_path.lstrip("/")
        target = (UI_DIR / rel_ui).resolve()
        if target != UI_DIR and UI_DIR not in target.parents:
            self._send_bytes(b"Forbidden", "text/plain; charset=utf-8", 403, "no-store")
            return

        if not target.exists() or not target.is_file():
            self._send_bytes(b"Not Found", "text/plain; charset=utf-8", 404, "no-store")
            return

        ext = target.suffix.lower()
        mime = MIME_OVERRIDES.get(ext) or mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        self._send_bytes(target.read_bytes(), mime, 200, "no-cache")


def main(
    port: Optional[int] = None,
    host: Optional[str] = None,
    api_url: Optional[str] = None,
    open_browser: bool = False,
) -> None:
    global CONFIGURED_API_URL
    if api_url is not None:
        CONFIGURED_API_URL = api_url.strip().rstrip("/")

    env_port = os.environ.get("PORT")
    resolved_port = int(port if port is not None else (env_port or "5173"))
    default_host = "0.0.0.0" if env_port else "127.0.0.1"
    resolved_host = host or os.environ.get("HOST") or default_host

    server = ThreadingHTTPServer((resolved_host, resolved_port), FrontendHandler)
    display_host = "127.0.0.1" if resolved_host == "0.0.0.0" else resolved_host
    url = f"http://{display_host}:{resolved_port}/"
    print(f"DR-Scan Frontend running at {url} -> Backend API: {CONFIGURED_API_URL or '(same-origin)'}")
    print("Press Ctrl+C to stop.")
    if open_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down frontend server...")
        server.server_close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="DR-Scan Static Frontend Server")
    parser.add_argument("--host", default=None, help="Bind address (default 127.0.0.1)")
    parser.add_argument("--port", type=int, default=None, help="Port to listen on (default 5173)")
    parser.add_argument("--api-url", default=None, help="Backend API base URL (default http://127.0.0.1:8000)")
    parser.add_argument("--open-browser", action="store_true", help="Launch browser on start")
    args = parser.parse_args()
    main(port=args.port, host=args.host, api_url=args.api_url, open_browser=args.open_browser)
