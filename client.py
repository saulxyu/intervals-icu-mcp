import os
import threading
from typing import Any

import httpx
from dotenv import load_dotenv

load_dotenv()

BASE_URL = "https://intervals.icu"
API_KEY = os.getenv("INTERVALS_ICU_API_KEY", "")

_client: httpx.Client | None = None
_client_lock = threading.Lock()


def _get_client() -> httpx.Client:
    global _client
    if _client is None:
        with _client_lock:
            if _client is None:
                if not API_KEY:
                    raise RuntimeError("INTERVALS_ICU_API_KEY is not set")
                _client = httpx.Client(
                    base_url=BASE_URL,
                    auth=("API_KEY", API_KEY),
                    headers={"Accept": "application/json"},
                    timeout=30,
                    # Retire idle connections before the server drops them;
                    # reusing a stale socket fails the next request.
                    limits=httpx.Limits(keepalive_expiry=30.0),
                )
    return _client


def _clean(params: dict | None) -> dict | None:
    if params is None:
        return None
    return {k: v for k, v in params.items() if v is not None and v != ""}


def _json_or_status(r: httpx.Response) -> Any:
    if not r.content:
        return {"status": "ok", "code": r.status_code}
    return r.json()


def get(path: str, params: dict | None = None) -> Any:
    r = _get_client().get(path, params=_clean(params))
    r.raise_for_status()
    return r.json()


def post(
    path: str,
    json: Any = None,
    data: Any = None,
    files: Any = None,
    params: dict | None = None,
) -> Any:
    r = _get_client().post(
        path, json=json, data=data, files=files, params=_clean(params)
    )
    r.raise_for_status()
    return _json_or_status(r)


def put(path: str, json: Any, params: dict | None = None) -> Any:
    r = _get_client().put(path, json=json, params=_clean(params))
    r.raise_for_status()
    return _json_or_status(r)


def delete(path: str) -> dict:
    r = _get_client().delete(path)
    r.raise_for_status()
    return {"status": "deleted", "code": r.status_code}
