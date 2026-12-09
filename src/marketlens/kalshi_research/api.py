"""Small public REST client with bounded retries and explicit failures."""
from __future__ import annotations

import datetime as dt
import random
import time
from dataclasses import dataclass
from typing import Any

import httpx

BASE_URL = "https://external-api.kalshi.com/trade-api/v2"


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z")


class APIError(RuntimeError):
    def __init__(self, url: str, status: int | None, detail: str):
        self.url, self.status, self.detail = url, status, detail
        super().__init__(f"{url}: HTTP {status}: {detail[:200]}")


@dataclass(frozen=True)
class Response:
    url: str
    body: dict[str, Any]
    collected_at: str
    status: int


class PublicClient:
    def __init__(self, *, requests_per_second: float = 4, timeout: float = 30):
        if requests_per_second <= 0:
            raise ValueError("requests_per_second must be positive")
        self.session = httpx.Client(timeout=timeout, headers={"User-Agent": "marketlens-kalshi-research/1"})
        self.spacing = 1 / requests_per_second
        self.last = 0.0

    def close(self) -> None:
        self.session.close()

    def __enter__(self) -> "PublicClient":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def get(self, path: str, params: dict[str, Any] | None = None) -> Response:
        if not path.startswith("/") or path.startswith("//"):
            raise ValueError("invalid API path")
        url = BASE_URL + path
        for attempt in range(5):
            wait = self.spacing - (time.monotonic() - self.last)
            if wait > 0:
                time.sleep(wait)
            self.last = time.monotonic()
            try:
                response = self.session.get(url, params=params)
            except httpx.RequestError as exc:
                if attempt == 4:
                    raise APIError(url, None, str(exc)) from exc
                time.sleep(min(8, 0.5 * 2**attempt) + random.uniform(0, 0.1))
                continue
            if response.status_code == 429 or 500 <= response.status_code < 600:
                if attempt < 4:
                    retry_after = response.headers.get("Retry-After", "")
                    try:
                        delay = float(retry_after)
                    except ValueError:
                        delay = 0.5 * 2**attempt
                    time.sleep(min(30, max(0, delay)) + random.uniform(0, 0.1))
                    continue
            if response.status_code != 200:
                raise APIError(str(response.url), response.status_code, response.text)
            try:
                body = response.json()
            except ValueError as exc:
                raise APIError(str(response.url), 200, "invalid JSON") from exc
            if not isinstance(body, dict):
                raise APIError(str(response.url), 200, "expected JSON object")
            return Response(str(response.url), body, utc_now(), response.status_code)
        raise AssertionError("unreachable")
