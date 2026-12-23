"""Ortak HTTP istemcisi: tarayıcı benzeri başlıklar, tekrar deneme ve istekler arası bekleme."""
from __future__ import annotations

import logging
import time
from typing import Any

import httpx

from .config import settings

log = logging.getLogger(__name__)

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)
RETRY_STATUS = {429, 500, 502, 503, 504}


class HttpError(RuntimeError):
    pass


class Http:
    """Basit, senkron HTTP sarmalayıcısı.

    pause: aynı istemciden yapılan ardışık istekler arasında en az bu kadar saniye beklenir.
    """

    def __init__(self, headers: dict[str, str] | None = None, pause: float = 0.0,
                 retry_pause: float | None = None):
        cfg = settings()["http"]
        self.max_retries: int = cfg["max_retries"]
        self.retry_pause: float = cfg["retry_pause"] if retry_pause is None else retry_pause
        self.pause = pause
        self._last = 0.0
        self.client = httpx.Client(
            headers={"User-Agent": USER_AGENT, **(headers or {})},
            timeout=cfg["timeout"],
            follow_redirects=True,
        )

    def _wait(self) -> None:
        delta = time.monotonic() - self._last
        if delta < self.pause:
            time.sleep(self.pause - delta)

    def request(self, method: str, url: str, **kw: Any) -> httpx.Response:
        last_err: Exception | None = None
        for attempt in range(1, self.max_retries + 1):
            self._wait()
            try:
                r = self.client.request(method, url, **kw)
            except httpx.TransportError as e:
                last_err = e
                log.warning("Bağlantı hatası (%s/%s) %s: %s", attempt, self.max_retries, url, e)
            else:
                self._last = time.monotonic()
                if r.status_code not in RETRY_STATUS:
                    if r.status_code >= 400:
                        raise HttpError(f"{r.status_code} {url}: {r.text[:200]}")
                    return r
                last_err = HttpError(f"{r.status_code} {url}")
                log.warning("HTTP %s (%s/%s) %s", r.status_code, attempt, self.max_retries, url)
            self._last = time.monotonic()
            if attempt < self.max_retries:
                time.sleep(self.retry_pause)
        raise HttpError(f"{self.max_retries} denemede başarısız: {url}") from last_err

    def get(self, url: str, **kw: Any) -> httpx.Response:
        return self.request("GET", url, **kw)

    def post(self, url: str, **kw: Any) -> httpx.Response:
        return self.request("POST", url, **kw)

    def close(self) -> None:
        self.client.close()

    def __enter__(self) -> "Http":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
