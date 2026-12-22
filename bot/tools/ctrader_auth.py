"""One-time cTrader login and account listing.

    python -m bot.tools.ctrader_auth login      # get access and refresh tokens
    python -m bot.tools.ctrader_auth accounts   # list the accounts a token can use
    python -m bot.tools.ctrader_auth refresh    # swap the refresh token for new tokens

Before `login`, add this redirect URL to your app at openapi.ctrader.com:

    http://localhost:8765/callback

`login` prints a link. Open it in a browser on this machine, sign in with
your cTrader ID and approve. The tokens are then printed for you to paste
into your .env file. They are secrets: never commit or share them.
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Callable, Mapping

from bot.config import ConfigError, load_settings

AUTH_URL = "https://id.ctrader.com/my/settings/openapi/grantingaccess/"
TOKEN_URL = "https://openapi.ctrader.com/apps/token"
DEFAULT_PORT = 8765


class AuthError(Exception):
    pass


def redirect_uri(port: int = DEFAULT_PORT) -> str:
    return f"http://localhost:{port}/callback"


def authorization_url(client_id: str, port: int = DEFAULT_PORT) -> str:
    query = urllib.parse.urlencode(
        {
            "client_id": client_id,
            "redirect_uri": redirect_uri(port),
            "scope": "trading",
            "product": "web",
        }
    )
    return f"{AUTH_URL}?{query}"


def _http_get_json(url: str) -> dict:
    try:
        with urllib.request.urlopen(url, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.URLError as error:
        # Never echo the URL here: it carries the client secret.
        raise AuthError(f"Could not reach the cTrader token service: {error.reason}") from None


def request_tokens(
    params: Mapping[str, str], fetch: Callable[[str], dict] = _http_get_json
) -> dict:
    """Call the token endpoint and return {'access_token', 'refresh_token', 'expires_in'}."""
    data = fetch(f"{TOKEN_URL}?{urllib.parse.urlencode(params)}")
    if data.get("errorCode"):
        raise AuthError(f"{data['errorCode']}: {data.get('description') or 'no description'}")
    if not data.get("accessToken"):
        raise AuthError("The token service returned no access token")
    return {
        "access_token": data["accessToken"],
        "refresh_token": data.get("refreshToken", ""),
        "expires_in": int(data.get("expiresIn") or 0),
    }


def exchange_code(client_id, client_secret, code, port=DEFAULT_PORT, fetch=_http_get_json):
    return request_tokens(
        {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri(port),
            "client_id": client_id,
            "client_secret": client_secret,
        },
        fetch,
    )


def refresh_tokens(client_id, client_secret, refresh_token, fetch=_http_get_json):
    return request_tokens(
        {
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
            "client_id": client_id,
            "client_secret": client_secret,
        },
        fetch,
    )


def wait_for_code(port: int = DEFAULT_PORT, timeout: float = 300.0) -> str:
    """Run a tiny local web server until cTrader redirects back with a code."""
    received: dict[str, str] = {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 (name required by http.server)
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            if "code" in query:
                received["code"] = query["code"][0]
                body = "Login received. You can close this tab and return to the terminal."
            else:
                body = "No code in this request. Go back and approve access again."
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(body.encode("utf-8"))

        def log_message(self, *args):  # keep the code out of the terminal log
            pass

    server = HTTPServer(("0.0.0.0", port), Handler)
    server.timeout = 1.0
    waited = 0.0
    try:
        while "code" not in received and waited < timeout:
            server.handle_request()
            waited += server.timeout
    finally:
        server.server_close()
    if "code" not in received:
        raise AuthError("Timed out waiting for the login. Run the command again.")
    return received["code"]


def _print_tokens(tokens: dict) -> None:
    days = tokens["expires_in"] / 86400 if tokens["expires_in"] else 0
    print("\nPaste these two lines into your .env file (replace any old values):\n")
    print(f"CTRADER_ACCESS_TOKEN={tokens['access_token']}")
    print(f"CTRADER_REFRESH_TOKEN={tokens['refresh_token']}")
    if days:
        print(f"\nThe access token lasts about {days:.0f} days. Renew it with the refresh command.")
    print("These are secrets. Do not commit them or share them.")


def _credentials() -> Mapping[str, str]:
    try:
        return load_settings().credentials
    except ConfigError as error:
        raise AuthError(f"Configuration error: {error}") from None


def _need(credentials: Mapping[str, str], key: str) -> str:
    value = credentials.get(key, "")
    if not value:
        raise AuthError(f"{key} is not set. Add it to your .env file first.")
    return value


def cmd_login(args) -> None:
    credentials = _credentials()
    client_id = _need(credentials, "CTRADER_CLIENT_ID")
    client_secret = _need(credentials, "CTRADER_CLIENT_SECRET")
    print("Make sure this redirect URL is saved on your app at openapi.ctrader.com:")
    print(f"  {redirect_uri(args.port)}\n")
    print("Open this link in a browser on this machine and approve access:\n")
    print(f"  {authorization_url(client_id, args.port)}\n")
    if args.code:
        code = args.code
    else:
        print(f"Waiting for the login on port {args.port} (up to 5 minutes)...")
        code = wait_for_code(args.port)
    _print_tokens(exchange_code(client_id, client_secret, code, args.port))


def cmd_refresh(args) -> None:
    credentials = _credentials()
    _print_tokens(
        refresh_tokens(
            _need(credentials, "CTRADER_CLIENT_ID"),
            _need(credentials, "CTRADER_CLIENT_SECRET"),
            _need(credentials, "CTRADER_REFRESH_TOKEN"),
        )
    )
    print("The previous tokens no longer work.")


def cmd_accounts(args) -> None:
    from bot.brokers.ctrader_transport import (
        DEMO_HOST,
        LIVE_HOST,
        CTraderConnection,
        load_messages,
    )

    credentials = _credentials()
    _, api = load_messages()
    connection = CTraderConnection(LIVE_HOST if args.live else DEMO_HOST)
    connection.connect()
    try:
        connection.request(
            api.ProtoOAApplicationAuthReq(
                clientId=_need(credentials, "CTRADER_CLIENT_ID"),
                clientSecret=_need(credentials, "CTRADER_CLIENT_SECRET"),
            )
        )
        listing = connection.request(
            api.ProtoOAGetAccountListByAccessTokenReq(
                accessToken=_need(credentials, "CTRADER_ACCESS_TOKEN")
            )
        )
    finally:
        connection.close()
    if not listing.ctidTraderAccount:
        print("This access token has no accounts.")
        return
    print("Accounts this token can use (put the ID in CTRADER_ACCOUNT_ID):\n")
    for account in listing.ctidTraderAccount:
        kind = "LIVE" if account.isLive else "demo"
        print(f"  ID {account.ctidTraderAccountId}   {kind}   broker login {account.traderLogin}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="cTrader login helper")
    commands = parser.add_subparsers(dest="command", required=True)

    login = commands.add_parser("login", help="get access and refresh tokens")
    login.add_argument("--port", type=int, default=DEFAULT_PORT)
    login.add_argument("--code", help="authorization code, if you copied it by hand")
    login.set_defaults(run=cmd_login)

    refresh = commands.add_parser("refresh", help="renew tokens with the refresh token")
    refresh.set_defaults(run=cmd_refresh)

    accounts = commands.add_parser("accounts", help="list accounts the token can use")
    accounts.add_argument("--live", action="store_true", help="ask the live server")
    accounts.set_defaults(run=cmd_accounts)

    args = parser.parse_args(argv)
    try:
        args.run(args)
    except AuthError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    except Exception as error:  # BrokerError and friends, without a traceback
        print(f"Error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
