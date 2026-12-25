#!/usr/bin/env python3
"""AMRIL V1.2 Captive Portal HTTP Server (Pure Python 3 stdlib, zero dependencies).

Listens on port 80 on the Raspberry Pi Access Point (10.42.0.1) and responds to
Android, iOS/macOS, and Windows captive-portal probes with a dark-themed AMRIL
landing page offering:
  - Android: Open AMRIL Android App (amril://open) + fallback Web Dashboard
  - iOS / Laptop: Open AMRIL Web Dashboard (http://10.42.0.1:8080)
"""

import argparse
import html
import json
import os
import signal
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit


DEFAULT_AP_IP = os.environ.get("AMRIL_AP_IP", "10.42.0.1")
DEFAULT_DASHBOARD_PORT = os.environ.get("AMRIL_PORT", "8080")
DEFAULT_DASHBOARD_URL = os.environ.get(
    "AMRIL_DASHBOARD_URL", f"http://{DEFAULT_AP_IP}:{DEFAULT_DASHBOARD_PORT}"
)
DEFAULT_APP_URI = os.environ.get("AMRIL_APP_URI", "amril://open")

# Captive portal probe endpoints that benefit from a 302 redirect to the portal root
REDIRECT_PROBE_PATHS = {
    "/generate_204",
    "/gen_204",
    "/mobile/status.php",
    "/connecttest.txt",
    "/ncsi.txt",
    "/redirect",
    "/canonical.html",
    "/success.txt",
}

# Captive portal probe endpoints where returning the 200 HTML portal directly
# triggers the OS sheet reliably (notably Apple Captive Network Assistant)
DIRECT_HTML_PROBE_PATHS = {
    "/hotspot-detect.html",
    "/library/test/success.html",
}


def build_landing_html(ap_ip: str, dashboard_url: str, app_uri: str) -> bytes:
    """Render the self-contained, offline-ready dark-themed AMRIL portal page.

    Note: Intentionally avoids the literal word 'Success' so Apple iOS/macOS
    Captive Network Assistant always presents the portal sheet.
    """
    safe_ip = html.escape(ap_ip, quote=True)
    safe_dash = html.escape(dashboard_url, quote=True)
    safe_app = html.escape(app_uri, quote=True)

    page = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
  <title>AMRIL V1.2 — Rover Access Point</title>
  <style>
    :root {{
      --bg: #0b1120;
      --card: #111827;
      --card-border: #1f2937;
      --text: #f8fafc;
      --muted: #94a3b8;
      --android: #10b981;
      --android-hover: #059669;
      --ios: #38bdf8;
      --ios-hover: #0284c7;
      --secondary: #1e293b;
      --secondary-border: #334155;
    }}
    * {{
      box-sizing: border-box;
      margin: 0;
      padding: 0;
    }}
    body {{
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
      background: radial-gradient(circle at top, #172554 0%, var(--bg) 58%);
      color: var(--text);
      min-height: 100vh;
      display: flex;
      align-items: center;
      justify-content: center;
      padding: 20px;
      line-height: 1.5;
    }}
    .shell {{
      width: 100%;
      max-width: 460px;
      background: var(--card);
      border: 1px solid var(--card-border);
      border-radius: 20px;
      padding: 28px 22px;
      box-shadow: 0 20px 50px rgba(0, 0, 0, 0.55);
    }}
    .badge {{
      display: inline-flex;
      align-items: center;
      gap: 8px;
      font-size: 12px;
      font-weight: 700;
      letter-spacing: 0.08em;
      text-transform: uppercase;
      color: var(--ios);
      background: rgba(56, 189, 248, 0.12);
      border: 1px solid rgba(56, 189, 248, 0.3);
      border-radius: 999px;
      padding: 5px 12px;
      margin-bottom: 14px;
    }}
    .dot {{
      width: 8px;
      height: 8px;
      border-radius: 50%;
      background: var(--android);
      box-shadow: 0 0 8px var(--android);
    }}
    h1 {{
      font-size: 26px;
      font-weight: 800;
      letter-spacing: -0.02em;
      margin-bottom: 6px;
    }}
    .subtitle {{
      color: var(--muted);
      font-size: 14px;
      margin-bottom: 24px;
    }}
    .section {{
      background: rgba(15, 23, 42, 0.7);
      border: 1px solid var(--card-border);
      border-radius: 14px;
      padding: 16px;
      margin-bottom: 14px;
    }}
    .section-label {{
      font-size: 12px;
      font-weight: 700;
      text-transform: uppercase;
      letter-spacing: 0.07em;
      color: var(--muted);
      margin-bottom: 10px;
    }}
    .btn {{
      display: block;
      width: 100%;
      text-align: center;
      text-decoration: none;
      font-size: 16px;
      font-weight: 700;
      padding: 15px 18px;
      border-radius: 12px;
      transition: transform 0.12s ease, opacity 0.12s ease;
    }}
    .btn:active {{
      transform: scale(0.98);
    }}
    .btn-android {{
      background: var(--android);
      color: #022c22;
      margin-bottom: 10px;
    }}
    .btn-android:hover {{
      background: var(--android-hover);
      color: #ecfdf5;
    }}
    .btn-secondary {{
      background: var(--secondary);
      color: var(--text);
      border: 1px solid var(--secondary-border);
      font-size: 14px;
      padding: 12px 16px;
    }}
    .btn-ios {{
      background: var(--ios);
      color: #082f49;
    }}
    .btn-ios:hover {{
      background: var(--ios-hover);
      color: #f0f9ff;
    }}
    .footer {{
      margin-top: 18px;
      font-size: 12px;
      color: var(--muted);
      text-align: center;
    }}
    .mono {{
      font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
      color: #cbd5e1;
    }}
  </style>
</head>
<body>
  <main class="shell">
    <div class="badge"><span class="dot"></span>AMRIL-Bot Standalone AP</div>
    <h1>AMRIL V1.2 Control</h1>
    <p class="subtitle">Connected directly to the rover at <span class="mono">{safe_ip}</span>. Choose how you want to drive AMRIL:</p>

    <section class="section">
      <div class="section-label">Android</div>
      <a class="btn btn-android" href="{safe_app}">Open AMRIL Android App</a>
      <a class="btn btn-secondary" href="{safe_dash}">Open Web Dashboard</a>
    </section>

    <section class="section">
      <div class="section-label">iOS / Laptop</div>
      <a class="btn btn-ios" href="{safe_dash}">Open AMRIL Web Dashboard</a>
    </section>

    <p class="footer">
      Direct dashboard URL: <span class="mono">{safe_dash}</span><br>
      If the system popup blocks app links, choose <em>Use network as is</em> and open the AMRIL app or browser directly.
    </p>
  </main>
</body>
</html>
"""
    return page.encode("utf-8")


class CaptivePortalServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        server_address,
        handler_class,
        *,
        ap_ip: str,
        dashboard_url: str,
        app_uri: str,
    ):
        super().__init__(server_address, handler_class)
        self.ap_ip = ap_ip
        self.dashboard_url = dashboard_url
        self.app_uri = app_uri
        self.portal_url = f"http://{ap_ip}/"
        self.landing_html = build_landing_html(ap_ip, dashboard_url, app_uri)


class CaptivePortalHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format, *args):
        sys.stdout.write(
            "[amril-captive] %s - %s\n" % (self.address_string(), format % args)
        )
        sys.stdout.flush()

    def _send_common_headers(self, content_type: str, content_length: int) -> None:
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(content_length))
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
        self.send_header("Pragma", "no-cache")
        self.send_header("Expires", "0")
        self.send_header("Connection", "close")

    def _handle_request(self, send_body: bool) -> None:
        parsed = urlsplit(self.path)
        path = parsed.path.lower()
        server: CaptivePortalServer = self.server  # type: ignore[assignment]

        if path == "/health":
            payload = json.dumps(
                {
                    "status": "ok",
                    "service": "amril-captive",
                    "ap_ip": server.ap_ip,
                    "dashboard_url": server.dashboard_url,
                }
            ).encode("utf-8")
            self.send_response(200)
            self._send_common_headers("application/json; charset=utf-8", len(payload))
            self.end_headers()
            if send_body:
                self.wfile.write(payload)
            return

        if path in REDIRECT_PROBE_PATHS:
            body = server.landing_html
            self.send_response(302)
            self.send_header("Location", server.portal_url)
            self._send_common_headers("text/html; charset=utf-8", len(body))
            self.end_headers()
            if send_body:
                self.wfile.write(body)
            return

        if path in DIRECT_HTML_PROBE_PATHS or path in ("/", "/index.html"):
            body = server.landing_html
            self.send_response(200)
            self._send_common_headers("text/html; charset=utf-8", len(body))
            self.end_headers()
            if send_body:
                self.wfile.write(body)
            return

        # Any other HTTP path (e.g., user typing any domain while on AMRIL-Bot)
        body = server.landing_html
        self.send_response(200)
        self._send_common_headers("text/html; charset=utf-8", len(body))
        self.end_headers()
        if send_body:
            self.wfile.write(body)

    def do_GET(self) -> None:
        self._handle_request(send_body=True)

    def do_HEAD(self) -> None:
        self._handle_request(send_body=False)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="AMRIL V1.2 Captive Portal HTTP Server"
    )
    parser.add_argument(
        "--host",
        default="0.0.0.0",
        help="Interface to bind (default: 0.0.0.0)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("AMRIL_CAPTIVE_PORT", "80")),
        help="HTTP port to listen on (default: 80)",
    )
    parser.add_argument(
        "--ap-ip",
        default=DEFAULT_AP_IP,
        help=f"Raspberry Pi AP IP address (default: {DEFAULT_AP_IP})",
    )
    parser.add_argument(
        "--dashboard-url",
        default=DEFAULT_DASHBOARD_URL,
        help=f"AMRIL Web Dashboard URL (default: {DEFAULT_DASHBOARD_URL})",
    )
    parser.add_argument(
        "--app-uri",
        default=DEFAULT_APP_URI,
        help=f"AMRIL Android deep-link URI (default: {DEFAULT_APP_URI})",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    httpd = CaptivePortalServer(
        (args.host, args.port),
        CaptivePortalHandler,
        ap_ip=args.ap_ip,
        dashboard_url=args.dashboard_url,
        app_uri=args.app_uri,
    )

    def _shutdown_handler(signum, _frame):
        sys.stdout.write(f"[amril-captive] Received signal {signum}, shutting down...\n")
        sys.stdout.flush()
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, _shutdown_handler)
    signal.signal(signal.SIGINT, _shutdown_handler)

    sys.stdout.write(
        f"[amril-captive] Listening on http://{args.host}:{args.port} "
        f"(AP={args.ap_ip}, Dashboard={args.dashboard_url}, App={args.app_uri})\n"
    )
    sys.stdout.flush()
    try:
        httpd.serve_forever()
    except (KeyboardInterrupt, SystemExit):
        pass
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
