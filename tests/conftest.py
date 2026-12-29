import httpx
import pytest

import icu_client
import server


@pytest.fixture(autouse=True)
def reset_client(monkeypatch):
    monkeypatch.setattr(icu_client, "_client", None)
    monkeypatch.setattr(icu_client, "API_KEY", "test-key")


@pytest.fixture
def fake_icu(monkeypatch):
    """Recording fakes for icu_client.get/post/put/delete.

    Returns (calls, state); state[method][path] is a canned response, an
    Exception to raise, or a callable(path, kwargs). "*" is a fallback key.
    """
    calls = []
    state = {"get": {}, "post": {}, "put": {}, "delete": {}}

    def make(method):
        def fake(path, **kwargs):
            calls.append((method.upper(), path, kwargs))
            handler = state[method].get(path, state[method].get("*"))
            if isinstance(handler, Exception):
                raise handler
            if callable(handler):
                return handler(path, kwargs)
            return {} if handler is None else handler

        return fake

    for method in state:
        monkeypatch.setattr(icu_client, method, make(method))
    return calls, state


def call_tool(name, *args, **kwargs):
    """Call a tool whether @mcp.tool returned a Tool object or a plain function."""
    fn = getattr(server, name)
    return getattr(fn, "fn", fn)(*args, **kwargs)


def use_mock_transport(monkeypatch, handler):
    """Let _get_client() build the real client, but over a MockTransport."""
    real_cls = httpx.Client

    def spy(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_cls(*args, **kwargs)

    monkeypatch.setattr(icu_client.httpx, "Client", spy)
