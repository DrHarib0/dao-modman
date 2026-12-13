from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from urllib.parse import parse_qs, urlsplit

import pytest
from websockets.asyncio.server import ServerConnection, serve

from dao_modman.core import sso

Handler = Callable[[ServerConnection, dict, int], object]


@asynccontextmanager
async def fake_nexus(handler: Handler) -> AsyncIterator[tuple[str, list[dict]]]:
    """A local SSO server: `handler(socket, first message, connection number)` plays Nexus."""
    received: list[dict] = []

    async def serve_one(socket: ServerConnection) -> None:
        first = json.loads(await socket.recv())
        received.append(first)
        await handler(socket, first, len(received))

    async with serve(serve_one, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        yield f"ws://127.0.0.1:{port}", received


def reply(**data: object) -> str:
    return json.dumps({"success": True, "data": data, "error": None})


@pytest.fixture(autouse=True)
def registered(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(sso.SLUG_VAR, "dao-modman-test")


async def test_login_returns_the_approved_key() -> None:
    async def nexus(socket: ServerConnection, first: dict, number: int) -> None:
        await socket.send(reply(connection_token="ct-1"))
        await socket.send(json.dumps({"type": "something new"}))  # not understood: ignored
        await socket.send(reply(api_key="the-key"))
        await socket.wait_closed()

    opened: list[str] = []
    async with fake_nexus(nexus) as (url, received):
        key = await sso.login(opened.append, url=url)

    assert key == "the-key"
    [first] = received
    assert first["token"] is None and first["protocol"] == 2
    [page] = opened
    assert page.startswith(sso.LOGIN_URL + "?")
    assert parse_qs(urlsplit(page).query) == {
        "id": [first["id"]],
        "application": ["dao-modman-test"],
    }


async def test_a_refusal_is_an_error() -> None:
    async def nexus(socket: ServerConnection, first: dict, number: int) -> None:
        await socket.send(json.dumps({"success": False, "data": None, "error": "Invalid app"}))
        await socket.wait_closed()

    async with fake_nexus(nexus) as (url, _received):
        with pytest.raises(sso.SsoError, match="refused the login: Invalid app"):
            await sso.login(lambda _url: None, url=url)


async def test_a_dropped_connection_is_resumed_with_the_token() -> None:
    async def nexus(socket: ServerConnection, first: dict, number: int) -> None:
        if number == 1:
            await socket.send(reply(connection_token="ct-1"))
            return  # drops the connection before the key
        await socket.send(reply(connection_token="ct-1"))
        await socket.send(reply(api_key="the-key"))
        await socket.wait_closed()

    opened: list[str] = []
    async with fake_nexus(nexus) as (url, received):
        key = await sso.login(opened.append, url=url, retry_delay=0)

    assert key == "the-key"
    assert [m["token"] for m in received] == [None, "ct-1"]
    assert received[0]["id"] == received[1]["id"]
    assert len(opened) == 1  # the login page is not opened again


async def test_gives_up_when_the_connection_keeps_failing() -> None:
    async def nexus(socket: ServerConnection, first: dict, number: int) -> None:
        return  # closes at once, every time

    async with fake_nexus(nexus) as (url, received):
        with pytest.raises(sso.SsoError, match="closed the connection"):
            await sso.login(lambda _url: None, url=url, retry_delay=0)
    assert len(received) == sso.RECONNECTS + 1


async def test_no_server_is_an_error() -> None:
    async with fake_nexus(lambda *_args: asyncio.sleep(0)) as (url, _received):
        pass  # the server is gone again
    with pytest.raises(sso.SsoError, match="no connection to Nexus Mods"):
        await sso.login(lambda _url: None, url=url, retry_delay=0)


async def test_times_out_when_nobody_approves() -> None:
    async def nexus(socket: ServerConnection, first: dict, number: int) -> None:
        await socket.send(reply(connection_token="ct-1"))
        await socket.wait_closed()

    async with fake_nexus(nexus) as (url, _received):
        with pytest.raises(sso.SsoError, match="not approved in time"):
            await sso.login(lambda _url: None, url=url, timeout=0.2)


async def test_cancelling_closes_the_connection() -> None:
    closed = asyncio.Event()

    async def nexus(socket: ServerConnection, first: dict, number: int) -> None:
        await socket.send(reply(connection_token="ct-1"))
        await socket.wait_closed()
        closed.set()

    async with fake_nexus(nexus) as (url, _received):
        opened = asyncio.Event()
        task = asyncio.create_task(sso.login(lambda _url: opened.set(), url=url))
        await opened.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await asyncio.wait_for(closed.wait(), 5)


def test_available_only_with_a_slug(monkeypatch: pytest.MonkeyPatch) -> None:
    assert sso.available() and sso.slug() == "dao-modman-test"
    monkeypatch.delenv(sso.SLUG_VAR)
    assert sso.slug() == sso.APP_SLUG
    assert sso.available() == bool(sso.APP_SLUG)


async def test_login_without_a_slug_is_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(sso.SLUG_VAR)
    monkeypatch.setattr(sso, "APP_SLUG", "")
    with pytest.raises(sso.SsoError, match="not registered"):
        await sso.login(lambda _url: None)
