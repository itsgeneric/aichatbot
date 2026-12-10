"""A small, polite, same-site crawler: robots.txt-aware, size-capped, and SSRF-checked on every hop."""
from __future__ import annotations

import asyncio
import re
import time
from dataclasses import dataclass, field
from typing import Awaitable, Callable, Optional
from urllib.parse import urldefrag, urljoin, urlsplit, urlunsplit
from urllib.robotparser import RobotFileParser

import httpx
from bs4 import BeautifulSoup

from .safety import UnsafeURL, check_url

UA = "SiteseerBot/2.0 (+https://chatbot.anirudhr.tech/#about)"
BROWSER_UA = "Mozilla/5.0 (compatible; SiteseerBot/2.0; +https://chatbot.anirudhr.tech/#about)"
MAX_BYTES = 2_500_000
SKIP_EXT = re.compile(r"\.(pdf|jpe?g|png|gif|webp|svg|ico|css|js|json|xml|zip|gz|rar|7z|mp[34]|mov|avi|wav|woff2?|ttf|eot|exe|dmg|apk|docx?|xlsx?|pptx?|csv|txt|rss|atom)$", re.I)


@dataclass
class Fetched:
    url: str
    status: int
    headers: dict
    html: str
    elapsed_ms: int
    size: int
    redirects: list = field(default_factory=list)


def site_key(url: str) -> str:
    host = (urlsplit(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def normalise(url: str) -> str:
    url, _ = urldefrag(url)
    p = urlsplit(url)
    path = p.path or "/"
    if path != "/" and path.endswith("/"):
        path = path[:-1]
    return urlunsplit((p.scheme.lower(), (p.netloc or "").lower(), path, p.query, ""))


async def fetch(client: httpx.AsyncClient, url: str, *, html_only: bool = True) -> Fetched:
    """GET with manual redirects so each hop is checked against private networks."""
    hops = []
    t0 = time.perf_counter()
    for _ in range(6):
        await check_url(url)
        async with client.stream("GET", url, follow_redirects=False) as r:
            if r.status_code in (301, 302, 303, 307, 308) and "location" in r.headers:
                hops.append(url)
                url = urljoin(url, r.headers["location"])
                continue
            ctype = r.headers.get("content-type", "")
            if html_only and r.status_code < 400 and "html" not in ctype and "xml" not in ctype:
                raise UnsafeURL(f"That address returned {ctype.split(';')[0] or 'unknown content'}, not a web page.")
            chunks, size = [], 0
            async for chunk in r.aiter_bytes():
                size += len(chunk)
                if size > MAX_BYTES:
                    break
                chunks.append(chunk)
            body = b"".join(chunks)
            enc = r.encoding or "utf-8"
            try:
                text = body.decode(enc, errors="replace")
            except LookupError:
                text = body.decode("utf-8", errors="replace")
            return Fetched(url=str(r.url), status=r.status_code, headers={k.lower(): v for k, v in r.headers.items()},
                           html=text, elapsed_ms=int((time.perf_counter() - t0) * 1000), size=size, redirects=hops)
    raise UnsafeURL("Too many redirects.")


async def load_robots(client: httpx.AsyncClient, base: str) -> RobotFileParser:
    rp = RobotFileParser()
    p = urlsplit(base)
    try:
        f = await fetch(client, f"{p.scheme}://{p.netloc}/robots.txt", html_only=False)
        rp.parse(f.html.splitlines() if f.status < 400 else [])
    except (httpx.HTTPError, UnsafeURL):
        rp.parse([])
    return rp


def extract_links(base: str, html: str) -> list[str]:
    soup = BeautifulSoup(html, "html.parser")
    out = []
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if href.startswith(("mailto:", "tel:", "javascript:", "#")):
            continue
        out.append(normalise(urljoin(base, href)))
    return out


Progress = Callable[[str, dict], Awaitable[None]]


async def crawl(start_url: str, max_pages: int, progress: Optional[Progress] = None) -> tuple[list[Fetched], dict]:
    """Breadth-first crawl of one site. Returns pages and crawl stats (blocked by robots, errors...)."""
    async def emit(kind, data):
        if progress:
            await progress(kind, data)

    stats = {"robots_blocked": 0, "errors": 0, "skipped": 0}
    limits = httpx.Limits(max_connections=6, max_keepalive_connections=6)
    timeout = httpx.Timeout(12.0, connect=6.0)
    async with httpx.AsyncClient(headers={"User-Agent": BROWSER_UA, "Accept": "text/html,application/xhtml+xml"},
                                 timeout=timeout, limits=limits, http2=False) as client:
        await emit("status", {"msg": f"Resolving {urlsplit(start_url).hostname}"})
        first = await fetch(client, start_url)
        if first.status >= 400:
            raise UnsafeURL(f"The site answered with HTTP {first.status}.")
        home = first.url
        key = site_key(home)
        await emit("status", {"msg": "Reading robots.txt"})
        robots = await load_robots(client, home)
        pages = [first]
        await emit("page", {"url": first.url, "ms": first.elapsed_ms, "kb": round(first.size / 1024, 1)})

        seen = {normalise(start_url), normalise(home)}
        queue: list[str] = []

        def enqueue(page: Fetched):
            for link in extract_links(page.url, page.html):
                if link in seen or site_key(link) != key or SKIP_EXT.search(urlsplit(link).path):
                    continue
                if urlsplit(link).query.count("&") > 2:
                    continue
                seen.add(link)
                queue.append(link)
            queue.sort(key=lambda u: (urlsplit(u).path.count("/"), len(u)))

        enqueue(first)
        sem = asyncio.Semaphore(4)

        async def grab(u: str) -> Optional[Fetched]:
            if not robots.can_fetch(UA, u) or not robots.can_fetch("*", u):
                stats["robots_blocked"] += 1
                await emit("skip", {"url": u, "why": "robots.txt"})
                return None
            async with sem:
                try:
                    f = await fetch(client, u)
                    await asyncio.sleep(0.15)  # be gentle
                except UnsafeURL:
                    stats["skipped"] += 1
                    return None
                except httpx.HTTPError:
                    stats["errors"] += 1
                    return None
            if f.status >= 400 or site_key(f.url) != key:
                stats["errors"] += 1
                return None
            await emit("page", {"url": f.url, "ms": f.elapsed_ms, "kb": round(f.size / 1024, 1)})
            return f

        while queue and len(pages) < max_pages:
            batch = []
            while queue and len(batch) < min(4, max_pages - len(pages)):
                batch.append(queue.pop(0))
            for f in await asyncio.gather(*(grab(u) for u in batch)):
                if f and len(pages) < max_pages and normalise(f.url) not in {normalise(p.url) for p in pages}:
                    pages.append(f)
                    enqueue(f)
        stats["robots_txt_present"] = bool(robots.default_entry or getattr(robots, "entries", []))
    return pages, stats
