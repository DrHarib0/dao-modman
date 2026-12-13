"""Log in with a Nexus Mods account (SSO): the browser hands dao-modman an API key.

The flow, from Nexus' sso-integration-demo: connect to the SSO server and send an id of our
choosing; the server answers with a connection token. The user then opens Nexus' login page
for that id and approves the application, and the server sends the API key. A dropped
connection is resumed with the same id and the connection token.

The application is named by a slug that only Nexus staff hand out. Until dao-modman has one,
`available()` is false and the login is not offered. Never borrow another application's slug:
Nexus' API policy forbids impersonating one.
"""

from __future__ import annotations

import asyncio
import json
import os
import uuid
from collections.abc import Callable
from urllib.parse import urlencode

from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException

SSO_URL = "wss://sso.nexusmods.com"
LOGIN_URL = "https://www.nexusmods.com/sso"
APP_SLUG = ""  # issued by Nexus with the registration
SLUG_VAR = "DAO_MODMAN_SSO_APP"  # to try a slug before it is released
PROTOCOL = 2
RECONNECTS = 3


class SsoError(Exception):
    pass


def slug() -> str:
    """dao-modman's application slug, or "" if there is none (yet)."""
    return os.environ.get(SLUG_VAR, "").strip() or APP_SLUG


def available() -> bool:
    return bool(slug())


def login_url(session_id: str, application: str) -> str:
    return f"{LOGIN_URL}?{urlencode({'id': session_id, 'application': application})}"


async def login(
    open_browser: Callable[[str], None],
    *,
    url: str | None = None,
    timeout: float = 600,
    retry_delay: float = 5,
    shown: Callable[[str], None] | None = None,
) -> str:
    """Log in through the browser; returns the API key the user approved.

    `open_browser` is called once with Nexus' login page, when the server is ready for it;
    `shown` too, e.g. to show the address in case no browser opens. Raises `SsoError` if
    Nexus refuses, the connection cannot be resumed or `timeout` seconds pass. Cancelling
    the task closes the connection.
    """
    application = slug()
    if not application:
        raise SsoError("dao-modman is not registered with Nexus Mods yet: enter an API key")
    url = url or SSO_URL
    session_id, token = str(uuid.uuid4()), None
    page: str | None = None
    failures = 0
    try:
        async with asyncio.timeout(timeout):
            while True:
                try:
                    async with connect(url) as socket:
                        await socket.send(
                            json.dumps({"id": session_id, "token": token, "protocol": PROTOCOL})
                        )
                        async for raw in socket:
                            data = _data(raw)
                            if key := data.get("api_key"):
                                return str(key)
                            if new_token := data.get("connection_token"):
                                token, failures = str(new_token), 0
                                if page is None:  # not again on a resumed connection
                                    page = login_url(session_id, application)
                                    open_browser(page)
                                    if shown:
                                        shown(page)
                except (OSError, WebSocketException) as exc:
                    failures += 1
                    if failures > RECONNECTS:
                        raise SsoError(f"no connection to Nexus Mods: {exc}") from exc
                else:
                    failures += 1  # the server closed the connection without a key
                    if failures > RECONNECTS:
                        raise SsoError("Nexus Mods closed the connection")
                await asyncio.sleep(retry_delay)
    except TimeoutError:
        raise SsoError("the login was not approved in time") from None


def _data(raw: str | bytes) -> dict:
    """The `data` of a server message; raises SsoError for a refusal."""
    try:
        message = json.loads(raw)
    except ValueError:
        return {}  # not ours to understand
    if not isinstance(message, dict):
        return {}
    if message.get("success") is False:
        raise SsoError(f"Nexus Mods refused the login: {message.get('error') or 'no reason given'}")
    data = message.get("data")
    return data if isinstance(data, dict) else {}
