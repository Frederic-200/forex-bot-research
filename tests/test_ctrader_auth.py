import urllib.parse

import pytest

from bot.tools.ctrader_auth import (
    AuthError,
    authorization_url,
    exchange_code,
    redirect_uri,
    refresh_tokens,
)


def query_of(url):
    return dict(urllib.parse.parse_qsl(urllib.parse.urlparse(url).query))


def test_authorization_url_asks_for_trading_scope():
    url = authorization_url("my-client", port=8765)
    assert url.startswith("https://id.ctrader.com/my/settings/openapi/grantingaccess/?")
    assert query_of(url) == {
        "client_id": "my-client",
        "redirect_uri": "http://localhost:8765/callback",
        "scope": "trading",
        "product": "web",
    }


def test_redirect_uri_follows_the_port():
    assert redirect_uri(9000) == "http://localhost:9000/callback"


def test_exchange_code_sends_the_right_parameters_and_reads_tokens():
    seen = {}

    def fetch(url):
        seen["url"] = url
        return {
            "accessToken": "access-1",
            "refreshToken": "refresh-1",
            "expiresIn": 2628000,
            "tokenType": "bearer",
            "errorCode": None,
        }

    tokens = exchange_code("cid", "csecret", "the-code", fetch=fetch)
    assert tokens == {
        "access_token": "access-1",
        "refresh_token": "refresh-1",
        "expires_in": 2628000,
    }
    assert seen["url"].startswith("https://openapi.ctrader.com/apps/token?")
    assert query_of(seen["url"]) == {
        "grant_type": "authorization_code",
        "code": "the-code",
        "redirect_uri": "http://localhost:8765/callback",
        "client_id": "cid",
        "client_secret": "csecret",
    }


def test_refresh_sends_the_refresh_token():
    seen = {}

    def fetch(url):
        seen["url"] = url
        return {"accessToken": "a2", "refreshToken": "r2", "expiresIn": 100}

    assert refresh_tokens("cid", "csecret", "r1", fetch=fetch)["access_token"] == "a2"
    assert query_of(seen["url"])["grant_type"] == "refresh_token"
    assert query_of(seen["url"])["refresh_token"] == "r1"


def test_error_from_the_token_service_is_raised_without_leaking_the_secret():
    def fetch(url):
        return {"errorCode": "INVALID_REQUEST", "description": "code expired"}

    with pytest.raises(AuthError) as caught:
        exchange_code("cid", "very-secret-value", "old-code", fetch=fetch)
    assert "INVALID_REQUEST" in str(caught.value)
    assert "very-secret-value" not in str(caught.value)


def test_missing_access_token_is_an_error():
    with pytest.raises(AuthError):
        exchange_code("cid", "csecret", "code", fetch=lambda url: {})
