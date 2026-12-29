import base64
import json
import threading

import httpx
import pytest
from conftest import use_mock_transport

import icu_client


def test_singleton_identity_and_construction_settings(monkeypatch):
    captured = {}
    real_cls = httpx.Client

    def spy(*args, **kwargs):
        captured.update(kwargs)
        return real_cls(*args, **kwargs)

    monkeypatch.setattr(icu_client.httpx, "Client", spy)
    c1 = icu_client._get_client()
    c2 = icu_client._get_client()
    try:
        assert c1 is c2
        assert captured["base_url"] == "https://intervals.icu"
        assert captured["auth"] == ("API_KEY", "test-key")
        assert captured["timeout"] == 30
        assert captured["limits"].keepalive_expiry == 30.0
    finally:
        c1.close()


def test_missing_api_key_raises(monkeypatch):
    monkeypatch.setattr(icu_client, "API_KEY", "")
    with pytest.raises(RuntimeError, match="INTERVALS_ICU_API_KEY"):
        icu_client._get_client()


def test_concurrent_first_use_creates_exactly_one_client(monkeypatch):
    created = []
    real_cls = httpx.Client

    def spy(*args, **kwargs):
        client = real_cls(*args, **kwargs)
        created.append(client)
        return client

    monkeypatch.setattr(icu_client.httpx, "Client", spy)
    threads = [threading.Thread(target=icu_client._get_client) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(created) == 1
    created[0].close()


def test_auth_header_and_param_cleaning(monkeypatch):
    seen = {}

    def handler(request):
        seen["auth"] = request.headers.get("Authorization")
        seen["params"] = dict(request.url.params)
        return httpx.Response(200, json={"ok": True})

    use_mock_transport(monkeypatch, handler)
    result = icu_client.get("/api/v1/x", params={"a": None, "b": "", "c": 0, "e": "x"})
    assert result == {"ok": True}
    expected = base64.b64encode(b"API_KEY:test-key").decode()
    assert seen["auth"] == f"Basic {expected}"
    assert "a" not in seen["params"]
    assert "b" not in seen["params"]
    assert seen["params"]["c"] == "0"
    assert seen["params"]["e"] == "x"


def test_http_errors_propagate(monkeypatch):
    def handler(request):
        return httpx.Response(404, text="not found")

    use_mock_transport(monkeypatch, handler)
    with pytest.raises(httpx.HTTPStatusError) as exc_info:
        icu_client.get("/api/v1/x")
    assert exc_info.value.response.status_code == 404


def test_empty_bodies_become_status_dicts(monkeypatch):
    def handler(request):
        return httpx.Response(200, content=b"")

    use_mock_transport(monkeypatch, handler)
    assert icu_client.put("/api/v1/x", json={"a": 1}) == {"status": "ok", "code": 200}
    assert icu_client.post("/api/v1/x", json={"a": 1}) == {"status": "ok", "code": 200}
    assert icu_client.delete("/api/v1/x") == {"status": "deleted", "code": 200}


def test_request_body_sent_and_client_reused(monkeypatch):
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"ok": True})

    use_mock_transport(monkeypatch, handler)
    client = icu_client._get_client()
    icu_client.post("/api/v1/x", json={"a": 1})
    assert json.loads(seen[0].content) == {"a": 1}
    assert icu_client.get("/api/v1/x") == {"ok": True}
    # a closed client would raise on this call
    assert icu_client._get_client() is client
    assert icu_client.get("/api/v1/x") == {"ok": True}
