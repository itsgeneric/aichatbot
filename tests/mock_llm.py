"""A fake OpenAI-compatible endpoint for local UI testing without an API key.

    uvicorn tests.mock_llm:app --port 8773
    LLM_BASE_URL=http://127.0.0.1:8773/v1 LLM_API_KEY=test uvicorn app.main:app
"""
import asyncio
import json

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

app = FastAPI()

ANSWER = ("You can add htmx in two ways [1][3]:\n\n"
          "- **From a CDN or a copied file:** download `htmx.min.js` and include it with a `<script>` tag [3].\n"
          "- **With npm:** run `npm install htmx.org` and bundle it with your build tooling [1].\n\n"
          "Extensions install the same way, as separate `htmx-ext-*` packages [2].\n\n"
          "| Method | Best for |\n|---|---|\n| Script tag | quick prototypes |\n| npm | bundled apps |")


@app.post("/v1/chat/completions")
async def chat(req: Request):
    body = await req.json()
    if not body.get("stream"):
        return JSONResponse({"choices": [{"message": {"content": json.dumps({
            "summary": "htmx is a small JavaScript library that lets HTML elements make AJAX requests and swap content using attributes. The site hosts its documentation, examples, essays and reference.",
            "category": "Developer docs", "audience": "web developers who prefer server-rendered HTML", "tone": "playful, technical",
            "questions": ["How do I install htmx?", "What does hx-swap do?", "Does htmx work with Django?", "What changed in htmx 2.0?"]})}}]})

    async def gen():
        for i in range(0, len(ANSWER), 6):
            yield "data: " + json.dumps({"choices": [{"delta": {"content": ANSWER[i:i + 6]}}]}) + "\n\n"
            await asyncio.sleep(0.02)
        yield "data: [DONE]\n\n"
    return StreamingResponse(gen(), media_type="text/event-stream")
