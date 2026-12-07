#!/usr/bin/env python3
"""BeoSound 5c HTTP server with no-cache headers.

Drop-in replacement for `python3 -m http.server 8000`.
Adds Cache-Control: no-store to every response so Chromium's
in-memory HTTP cache never serves stale files (playlist JSON,
JS, CSS, etc.).  This is appropriate for a local kiosk app.
"""

import http.server
from ipaddress import ip_address
from pathlib import Path
import sys
import urllib.request
import urllib.error
from urllib.parse import urlsplit

sys.path.insert(0, __file__.rsplit('/', 1)[0])  # ensure services/ is on path
from lib.endpoints import input_url  # noqa: E402

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8000

# Paths proxied to beo-input (port 8767)
_PROXY_PREFIXES = ('/config', '/update/', '/discover/')


def _proxy_to_input(handler, method: str) -> bool:
    """Forward request to beo-input on port 8767. Returns True if handled."""
    if not any(handler.path == p or handler.path.startswith(p)
               for p in _PROXY_PREFIXES):
        return False

    url = input_url(handler.path)
    body = None
    if method == 'POST':
        length = int(handler.headers.get('Content-Length', 0))
        body = handler.rfile.read(length) if length else b''
    ct = handler.headers.get('Content-Type', 'application/json')

    # Device discovery (SSDP + subnet IP-scan fallback) can legitimately take
    # longer than a normal config call, so give /discover/ a wider window —
    # otherwise a slow-but-successful scan surfaces to the UI as a 502.
    timeout = 30 if handler.path.startswith('/discover/') else 15

    try:
        req = urllib.request.Request(url, data=body, method=method,
                                     headers={'Content-Type': ct})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = resp.read()
            handler.send_response(resp.status)
            handler.send_header('Content-Type',
                                 resp.headers.get('Content-Type', 'application/json'))
            handler.send_header('Access-Control-Allow-Origin', '*')
            handler.end_headers()
            handler.wfile.write(data)
    except urllib.error.HTTPError as e:
        data = e.read()
        handler.send_response(e.code)
        handler.send_header('Content-Type', 'application/json')
        handler.send_header('Access-Control-Allow-Origin', '*')
        handler.end_headers()
        handler.wfile.write(data)
    except Exception as e:
        handler.send_response(502)
        handler.send_header('Content-Type', 'text/plain')
        handler.end_headers()
        handler.wfile.write(str(e).encode())
    return True


class NoCacheHandler(http.server.SimpleHTTPRequestHandler):
    def _training_status(self, head=False):
        host = self.headers.get('Host', '').lower()
        host_name = host.split(']:', 1)[0] + ']' if host.startswith('[') and ']:' in host else host
        if not host_name.startswith('['):
            host_name = host_name.split(':', 1)[0]
        if (not ip_address(self.client_address[0]).is_loopback
                or host_name not in ('localhost', '127.0.0.1', '[::1]')
                or self.headers.get('Sec-Fetch-Site') == 'cross-site'):
            self.send_error(403, 'Training data is available on the BS5C display')
            return
        path = Path.home() / '.local/state/bs5c-triathlon/training-status.json'
        try:
            body = path.read_bytes()
        except OSError:
            self.send_error(404, 'Training sync has not published a summary')
            return
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Cross-Origin-Resource-Policy', 'same-origin')
        self.end_headers()
        if not head:
            self.wfile.write(body)

    def _redirect_config(self):
        self.send_response(302)
        self.send_header('Location', '/softarc/config.html')
        self.end_headers()

    def do_OPTIONS(self):
        self.send_response(200)
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, OPTIONS')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type')
        self.end_headers()

    def do_GET(self):
        if urlsplit(self.path).path == '/training-status.json':
            self._training_status()
            return
        if self.path == '/config':
            self._redirect_config()
            return
        if _proxy_to_input(self, 'GET'):
            return
        super().do_GET()

    def do_HEAD(self):
        if urlsplit(self.path).path == '/training-status.json':
            self._training_status(head=True)
            return
        if self.path == '/config':
            self._redirect_config()
            return
        super().do_HEAD()

    def do_POST(self):
        if _proxy_to_input(self, 'POST'):
            return
        self.send_response(404)
        self.end_headers()

    def end_headers(self):
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
        self.send_header("Pragma", "no-cache")
        self.send_header("Expires", "0")
        super().end_headers()


if __name__ == "__main__":
    with http.server.ThreadingHTTPServer(("", PORT), NoCacheHandler) as httpd:
        print(f"Serving on port {PORT} (no-cache)")
        httpd.serve_forever()
