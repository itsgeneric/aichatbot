"""Chunk crawled pages and retrieve the passages that answer a question (BM25, no heavy dependencies)."""
from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass

STOP = set("""a about above after again against all am an and any are as at be because been before being below between both but by
can could did do does doing down during each few for from further had has have having he her here hers herself him himself his how i
if in into is it its itself just me more most my myself no nor not now of off on once only or other our ours ourselves out over own same
she should so some such than that the their theirs them themselves then there these they this those through to too under until up very
was we were what when where which while who whom why will with would you your yours yourself yourselves s t don also can may us get""".split())


def tokens(text: str) -> list[str]:
    out = []
    for w in re.findall(r"[a-z0-9][a-z0-9+#.\-]*", text.lower()):
        w = w.strip(".-")
        if len(w) < 2 or w in STOP:
            continue
        if len(w) > 4 and w.endswith("ies"):
            w = w[:-3] + "y"
        elif len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]
        out.append(w)
    return out


@dataclass
class Chunk:
    id: int
    url: str
    title: str
    section: str
    text: str


def make_chunks(parsed_pages: list[dict], target_words: int = 140, max_chunks: int = 1500) -> list[Chunk]:
    chunks: list[Chunk] = []
    for p in parsed_pages:
        buf, sec, n = [], None, 0
        def flush():
            nonlocal buf, n
            if buf:
                chunks.append(Chunk(len(chunks), p["url"], p["title"], sec or p["title"], " ".join(buf)))
            buf, n = [], 0
        for b in p["blocks"]:
            if sec is not None and b["section"] != sec:
                flush()
            sec = b["section"]
            w = len(b["text"].split())
            if n and n + w > target_words * 1.4:
                flush()
            buf.append(b["text"])
            n += w
            if n >= target_words:
                flush()
        flush()
        if not p["blocks"] and p.get("description"):
            chunks.append(Chunk(len(chunks), p["url"], p["title"], p["title"], p["description"]))
        if len(chunks) >= max_chunks:
            break
    return chunks[:max_chunks]


class BM25:
    def __init__(self, chunks: list[Chunk], k1: float = 1.4, b: float = 0.72):
        self.chunks, self.k1, self.b = chunks, k1, b
        # title and section words count too, so "pricing" finds the Pricing page
        self.docs = [Counter(tokens(f"{c.title} {c.section} {c.section} {c.text}")) for c in chunks]
        self.lens = [sum(d.values()) for d in self.docs]
        self.avg = sum(self.lens) / max(1, len(self.lens))
        df = Counter(t for d in self.docs for t in d)
        n = len(self.docs)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    def search(self, query: str, k: int = 6) -> list[tuple[Chunk, float]]:
        q = tokens(query)
        if not q:
            return []
        scores = []
        for i, d in enumerate(self.docs):
            s = 0.0
            for t in q:
                f = d.get(t)
                if f:
                    s += self.idf[t] * f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * self.lens[i] / self.avg))
            if s > 0:
                scores.append((i, s))
        scores.sort(key=lambda x: -x[1])
        out, per_page = [], Counter()
        for i, s in scores:
            c = self.chunks[i]
            if per_page[c.url] >= 3:  # spread citations across pages
                continue
            per_page[c.url] += 1
            out.append((c, s))
            if len(out) >= k:
                break
        return out
