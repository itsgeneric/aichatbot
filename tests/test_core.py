import asyncio

import pytest

from app.safety import UnsafeURL, check_url, normalise_input
from app.retrieval import BM25, Chunk, tokens
from app.keywords import guess_category


@pytest.mark.parametrize("url", [
    "http://127.0.0.1/", "http://localhost:80/", "http://10.0.0.5/", "http://192.168.1.1/",
    "http://169.254.169.254/latest/meta-data/", "http://[::1]/", "http://0.0.0.0/", "ftp://example.com/",
    "http://user:pw@example.com/", "http://example.com:22/",
])
def test_blocks_private_and_odd_urls(url):
    with pytest.raises(UnsafeURL):
        asyncio.run(check_url(url))


def test_normalise_adds_scheme():
    assert normalise_input(" example.com ") == "https://example.com"


def test_bm25_prefers_matching_chunk():
    chunks = [Chunk(0, "u1", "Home", "Welcome", "We build boats and sell sailing gear."),
              Chunk(1, "u2", "Pricing", "Plans", "The pro plan costs 20 dollars per month."),
              Chunk(2, "u3", "About", "Team", "Our team lives in Bengaluru.")]
    hits = BM25(chunks).search("how much does the pro plan cost?")
    assert hits and hits[0][0].url == "u2"


def test_tokens_strip_stopwords_and_plurals():
    assert tokens("The prices of the plans") == ["price", "plan"]


def test_keyword_classifier_finds_shopping():
    g = guess_category("add to cart checkout discount sale shop buy product price order shipping")
    assert g["category"] == "shopping"
