"""Fixed-window limiter in process memory.

Limits are per API process. Behind several processes, put a shared limiter in the reverse proxy.
"""

import threading
import time

from fastapi import Request

from app.config import get_settings
from app.errors import LimitExceeded


class RateLimiter:
    def __init__(self) -> None:
        self._hits: dict[tuple[str, int], int] = {}
        self._lock = threading.Lock()

    def hit(self, key: str, limit: int) -> None:
        window = int(time.time() // 60)
        with self._lock:
            if len(self._hits) > 10_000:
                self._hits = {k: v for k, v in self._hits.items() if k[1] == window}
            count = self._hits[(key, window)] = self._hits.get((key, window), 0) + 1
        if count > limit:
            raise LimitExceeded("Too many requests. Try again in a minute.", code="rate_limited")

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


limiter = RateLimiter()


def client_ip(request: Request) -> str:
    """The peer address, or the address the configured number of trusted proxies vouches for."""
    hops = get_settings().trusted_proxy_hops
    forwarded = [p.strip() for p in request.headers.get("x-forwarded-for", "").split(",") if p.strip()]
    if hops and len(forwarded) >= hops:
        return forwarded[-hops]
    return request.client.host if request.client else "unknown"
