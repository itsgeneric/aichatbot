"""Guards that keep a public "fetch any URL" service from being turned against its own network."""
from __future__ import annotations

import asyncio
import ipaddress
import socket
import time
from collections import defaultdict, deque
from urllib.parse import urlsplit

ALLOWED_PORTS = {None, 80, 443, 8080, 8443}


class UnsafeURL(ValueError):
    """The URL is malformed or points somewhere this service refuses to fetch."""


def normalise_input(raw: str) -> str:
    raw = (raw or "").strip()
    if not raw:
        raise UnsafeURL("Enter a website address, for example https://example.com.")
    if "://" not in raw:
        raw = "https://" + raw
    return raw


async def check_url(url: str) -> None:
    """Raise UnsafeURL unless every address the host resolves to is a public one."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise UnsafeURL("Only http:// and https:// addresses are supported.")
    if not parts.hostname:
        raise UnsafeURL("That doesn't look like a web address.")
    if parts.username or parts.password:
        raise UnsafeURL("Addresses with embedded credentials are not allowed.")
    try:
        port = parts.port
    except ValueError as exc:
        raise UnsafeURL("That port number is not valid.") from exc
    if port not in ALLOWED_PORTS:
        raise UnsafeURL("Only the standard web ports are allowed.")

    host = parts.hostname
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(
            host, port or (443 if parts.scheme == "https" else 80), type=socket.SOCK_STREAM
        )
    except socket.gaierror as exc:
        raise UnsafeURL(f"Couldn't find {host}. Check the spelling?") from exc
    if not infos:
        raise UnsafeURL(f"Couldn't find {host}.")
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        if getattr(ip, "ipv4_mapped", None):
            ip = ip.ipv4_mapped
        if not ip.is_global or ip.is_multicast:
            raise UnsafeURL("That address points to a private or reserved network, which this service won't fetch.")


class RateLimiter:
    """Sliding-window limiter keyed by client IP. In memory: fine for a single small replica."""

    def __init__(self, limit: int, window_s: int):
        self.limit, self.window = limit, window_s
        self.hits: dict[str, deque[float]] = defaultdict(deque)

    def check(self, key: str) -> float:
        """Return 0 if allowed (and record the hit), else seconds until the next slot frees up."""
        now = time.monotonic()
        q = self.hits[key]
        while q and now - q[0] > self.window:
            q.popleft()
        if len(q) >= self.limit:
            return self.window - (now - q[0])
        q.append(now)
        if len(self.hits) > 5000:  # keep memory bounded
            for k in [k for k, v in self.hits.items() if not v][:1000]:
                del self.hits[k]
        return 0.0


def client_ip(headers, fallback: str) -> str:
    fwd = headers.get("x-forwarded-for")
    return fwd.split(",")[0].strip() if fwd else fallback
