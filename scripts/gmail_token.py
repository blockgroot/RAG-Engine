"""Print a Gmail ``gmail.send`` refresh token for EMAIL_SENDER=gmail.

Run once on your own machine (stdlib only), signed in as the sending address:

    python scripts/gmail_token.py

It asks for the Desktop OAuth client's id and secret, opens Google's consent
page, catches the redirect on localhost and prints the refresh token. Put the
three values in EMAIL_GMAIL_CLIENT_ID / _CLIENT_SECRET / _REFRESH_TOKEN. Nothing
is written to disk.
"""

from __future__ import annotations

import getpass
import http.server
import json
import secrets
import urllib.parse
import urllib.request
import webbrowser

SCOPE = "https://www.googleapis.com/auth/gmail.send"


def main() -> None:
    client_id = input("OAuth client ID: ").strip()
    client_secret = getpass.getpass("OAuth client secret (hidden): ").strip()
    state = secrets.token_urlsafe(16)
    got: dict[str, str] = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 - http.server's name
            query = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(self.path).query))
            if query.get("state") == state:
                got.update(query)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"Done. You can close this tab and return to the terminal.")

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    redirect = f"http://127.0.0.1:{server.server_port}/"
    url = "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode({
        "client_id": client_id,
        "redirect_uri": redirect,
        "response_type": "code",
        "scope": SCOPE,
        "access_type": "offline",
        "prompt": "consent",  # always return a refresh token
        "state": state,
    })
    print("\nSign in as the SENDING Gmail address in the page that opens.\n"
          f"If no page opens, visit:\n{url}\n")
    webbrowser.open(url)
    while "code" not in got and "error" not in got:
        server.handle_request()
    if "error" in got:
        raise SystemExit(f"Google returned an error: {got['error']}")

    body = urllib.parse.urlencode({
        "code": got["code"],
        "client_id": client_id,
        "client_secret": client_secret,
        "redirect_uri": redirect,
        "grant_type": "authorization_code",
    }).encode()
    with urllib.request.urlopen("https://oauth2.googleapis.com/token", data=body) as response:
        tokens = json.load(response)
    if "refresh_token" not in tokens:
        raise SystemExit(f"No refresh token in Google's answer: {tokens}")
    print("EMAIL_GMAIL_REFRESH_TOKEN=" + tokens["refresh_token"])


if __name__ == "__main__":
    main()
