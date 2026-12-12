#!/usr/bin/env python3
"""
Gravure Automation v4 — Local Proxy Server
Serves dashboard_v4.html and proxies ERP API requests server-to-server
to bypass CORS restrictions.

Usage:
    python proxy_server.py

Then open: http://localhost:8080/dashboard_v4.html
"""

from http.server import HTTPServer, BaseHTTPRequestHandler
from urllib.request import Request, urlopen
from urllib.error import URLError, HTTPError
import json
import os
import mimetypes

HOST = "127.0.0.1"
PORT = 8080
ERP_SITE = "https://krunal.kreativgravures.com"

WEB_ROOT = os.path.dirname(os.path.abspath(__file__)) + "/.."  # project root


class GravureHandler(BaseHTTPRequestHandler):
    def do_OPTIONS(self):
        """Handle CORS preflight for the proxy itself (browser -> proxy)."""
        self.send_response(200)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, DELETE, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type, Accept")
        self.send_header("Access-Control-Max-Age", "3600")
        self.end_headers()

    def do_GET(self):
        if self.path.startswith("/api/"):
            self._proxy("GET")
        else:
            self._serve_static()

    def do_POST(self):
        if self.path.startswith("/api/"):
            self._proxy("POST")
        else:
            self.send_error(404)

    def _proxy(self, method):
        """Forward request to ERP, add auth token, return response."""
        erp_path = self.path  # /api/resource/Sales Order/...
        url = ERP_SITE + erp_path

        # Read body for POST
        body = None
        if method == "POST":
            length = int(self.headers.get("Content-Length", 0))
            if length:
                body = self.rfile.read(length)

        # Forward Authorization header if present
        headers = {}
        auth = self.headers.get("Authorization")
        if auth:
            headers["Authorization"] = auth
        headers["Accept"] = "application/json"
        headers["User-Agent"] = "gravure-v4-proxy/1.0"

        try:
            req = Request(url, data=body, headers=headers, method=method)
            with urlopen(req, timeout=30) as resp:
                data = resp.read()
                self.send_response(resp.status)
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Content-Type", resp.headers.get("Content-Type", "application/json"))
                self.end_headers()
                self.wfile.write(data)
        except HTTPError as e:
            data = e.read() if e.fp else b""
            self.send_response(e.code)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(data or b"{}")
        except URLError as e:
            self.send_response(502)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"error": str(e)}).encode())

    def _serve_static(self):
        """Serve dashboard_v4.html and other static files."""
        # Default to dashboard
        path = self.path if self.path != "/" else "/dashboard_v4.html"
        file_path = os.path.join(WEB_ROOT, path.lstrip("/"))

        if not os.path.isfile(file_path):
            # Try serving dashboard_v4.html for any non-API route (SPA fallback)
            file_path = os.path.join(WEB_ROOT, "dashboard_v4.html")

        try:
            with open(file_path, "rb") as f:
                data = f.read()
            self.send_response(200)
            self.send_header("Access-Control-Allow-Origin", "*")
            ctype, _ = mimetypes.guess_type(file_path)
            self.send_header("Content-Type", ctype or "text/html")
            self.end_headers()
            self.wfile.write(data)
        except FileNotFoundError:
            self.send_error(404)

    def log_message(self, format, *args):
        print(f"[{self.address_string()}] {format % args}")


if __name__ == "__main__":
    server = HTTPServer((HOST, PORT), GravureHandler)
    print(f"Gravure v4 Proxy running at http://{HOST}:{PORT}")
    print(f"Open: http://{HOST}:{PORT}/dashboard_v4.html")
    print("Press Ctrl+C to stop")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down...")
        server.server_close()