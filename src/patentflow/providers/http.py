"""Shared HTTP plumbing for live providers: timeouts, bounded retries, rate limit, disk cache."""

from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from pathlib import Path
from typing import Any

import httpx

log = logging.getLogger(__name__)

RETRYABLE_STATUS = {429, 500, 502, 503, 504}


class ProviderError(RuntimeError):
    """A provider could not answer. `retryable` tells the pipeline whether to try again."""

    def __init__(self, message: str, *, status: int | None = None, retryable: bool = False):
        super().__init__(message)
        self.status = status
        self.retryable = retryable


class ProviderAuthError(ProviderError):
    pass


class RateLimiter:
    """Simple minimum-interval limiter (thread safe)."""

    def __init__(self, requests_per_minute: int):
        self.interval = 60.0 / max(1, requests_per_minute)
        self._lock = threading.Lock()
        self._next = 0.0

    def wait(self) -> None:
        with self._lock:
            now = time.monotonic()
            delay = self._next - now
            self._next = max(now, self._next) + self.interval
        if delay > 0:
            time.sleep(delay)


class DiskCache:
    def __init__(self, root: Path | None):
        self.root = root
        if root:
            root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path | None:
        if not self.root:
            return None
        return self.root / (hashlib.sha256(key.encode()).hexdigest() + ".json")

    def get(self, key: str) -> Any | None:
        p = self._path(key)
        if p and p.exists():
            try:
                return json.loads(p.read_text())
            except json.JSONDecodeError:
                return None
        return None

    def set(self, key: str, value: Any) -> None:
        p = self._path(key)
        if p:
            p.write_text(json.dumps(value))


class JsonHttpClient:
    def __init__(
        self,
        *,
        base_url: str,
        headers: dict[str, str],
        timeout_s: float,
        max_retries: int,
        requests_per_minute: int,
        cache_dir: Path | None = None,
        transport: httpx.BaseTransport | None = None,
        sleep: Any = time.sleep,
    ):
        self.client = httpx.Client(
            base_url=base_url.rstrip("/") + "/",
            headers={"Accept": "application/json", "User-Agent": "patentflow-agent/0.1", **headers},
            timeout=timeout_s,
            transport=transport,
        )
        self.max_retries = max_retries
        self.limiter = RateLimiter(requests_per_minute)
        self.cache = DiskCache(cache_dir)
        self._sleep = sleep

    def request_json(
        self,
        method: str,
        path: str,
        *,
        params: dict | None = None,
        body: dict | None = None,
        use_cache: bool = True,
    ) -> Any:
        key = json.dumps([method, str(self.client.base_url), path, params, body], sort_keys=True)
        if use_cache and (hit := self.cache.get(key)) is not None:
            return hit
        last: Exception | None = None
        for attempt in range(self.max_retries + 1):
            self.limiter.wait()
            try:
                resp = self.client.request(method, path.lstrip("/"), params=params, json=body)
            except httpx.TransportError as e:  # DNS, connect, read timeouts
                last = ProviderError(f"network error: {e.__class__.__name__}: {e}", retryable=True)
            else:
                if resp.status_code in (401, 403):
                    raise ProviderAuthError(
                        f"{resp.status_code} from {resp.request.url.host}: check the API key",
                        status=resp.status_code,
                    )
                if resp.status_code == 404:
                    raise ProviderError("not found", status=404)
                if resp.status_code in RETRYABLE_STATUS:
                    last = ProviderError(
                        f"HTTP {resp.status_code}", status=resp.status_code, retryable=True
                    )
                    retry_after = resp.headers.get("Retry-After")
                    if retry_after and retry_after.isdigit() and attempt < self.max_retries:
                        self._sleep(min(int(retry_after), 60))
                        continue
                elif resp.is_error:
                    raise ProviderError(
                        f"HTTP {resp.status_code}: {resp.text[:200]}", status=resp.status_code
                    )
                else:
                    try:
                        data = resp.json()
                    except json.JSONDecodeError as e:
                        raise ProviderError(f"provider returned non-JSON: {e}") from e
                    if use_cache:
                        self.cache.set(key, data)
                    return data
            if attempt < self.max_retries:
                backoff = min(2**attempt, 20)
                log.warning(
                    "provider request failed (%s); retry %d in %ss", last, attempt + 1, backoff
                )
                self._sleep(backoff)
        assert last is not None
        raise last

    def close(self) -> None:
        self.client.close()
