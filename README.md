# Siteseer: chat with any website

Paste a link. Siteseer crawls the site politely, builds a report card, and answers questions about it with citations to the exact passage it used.

This is version 2 of my 2025 website chatbot. The original Flask app and its keyword classifier are kept in [`v1/`](v1/).

## Features

- **Polite crawler.** Breadth-first and same-site, up to 15 pages, shortest paths first. It honours robots.txt and caps page size and request rate.
- **Safe to expose.** Every URL and every redirect hop is resolved and checked. Private, loopback, link-local and other reserved addresses are refused (so no `169.254.169.254`). There are per-IP rate limits and a daily cap on LLM calls.
- **Report card:**
  - SEO, security-header and accessibility checklists, each scored out of 100;
  - 40+ technology fingerprints from page source and response headers;
  - the home page's heading outline, word counts per page, and a map of internal and external links;
  - export to Markdown.
- **Grounded chat:**
  - Pages are split into passages tagged with their page and section, and BM25 retrieves the best ones for each question.
  - An LLM (Llama 3.3 70B via Together AI by default; any OpenAI-compatible API works) streams an answer that cites each passage it used.
  - Click a citation to see the passage and open the page.
- **Slash commands** keep v1's features: `/title`, `/describe`, `/headings`, `/links`, `/words`, `/tech`, plus `/seo`, `/security`, `/pages` and `/help`.
- **v1's keyword classifier** (six categories, about 60 weighted keywords each) still runs as an offline first guess, next to the LLM's summary.
- **24-hour memory, reworked.** v1 remembered each URL for 24 hours. Here a site analysed again within 24 hours reuses its earlier crawl (Re-crawl forces a fresh one). Sessions live in memory and expire after an hour; nothing is written to disk.
- **Works without an API key.** Without a key, answers quote the closest passages instead.
- **Interface:**
  - light and dark themes, a mobile layout, and full keyboard use (`/` focuses the chat);
  - shareable links: `/?url=example.com&ask=What%20do%20they%20sell%3F`.

## Stack

Python 3.12 · FastAPI · httpx · BeautifulSoup · server-sent events. The front end is vanilla HTML/CSS/JS with no build step, and Docker is used for deployment.

## Run it

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
export TOGETHER_API_KEY=...          # optional
uvicorn app.main:app --reload
```

Open http://127.0.0.1:8000.

| Variable | Default | Purpose |
|---|---|---|
| `TOGETHER_API_KEY` / `LLM_API_KEY` | none | API key; without it, chat answers quote passages |
| `LLM_BASE_URL` | `https://api.together.xyz/v1` | Any OpenAI-compatible endpoint |
| `LLM_MODEL` | `meta-llama/Llama-3.3-70B-Instruct-Turbo` | Model name |
| `LLM_DAILY_CAP` | `3000` | Daily limit on LLM calls |
| `ANALYZE_PER_HOUR` / `CHAT_PER_HOUR` | `15` / `90` | Per-IP rate limits |

To develop the front end without a key, run `uvicorn tests.mock_llm:app --port 8773` and set `LLM_BASE_URL=http://127.0.0.1:8773/v1 LLM_API_KEY=test`.

## Tests

```bash
pip install pytest && pytest -q
```

## Layout

```
app/        main.py (API + SSE) · crawler.py · analyze.py · retrieval.py (BM25) · llm.py · safety.py · keywords.py (from v1)
static/     index.html · app.css · app.js · md.js (safe markdown renderer)
tests/      unit tests and a mock LLM server
v1/         the original 2025 Flask chatbot
```
