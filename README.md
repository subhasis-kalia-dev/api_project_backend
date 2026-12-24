# AI Web Summarizer - Backend

Paste a web page's address and get a one-paragraph AI summary.

**Live demo:** https://subhasisapi.netlify.app

This is the FastAPI service. The web page is in [api_project](https://github.com/subhasis-kalia-dev/api_project).

## How it works

`POST /summarize` downloads the page, removes menus, scripts and styling, and asks OpenAI (`gpt-4o-mini`) for a summary of about 300 words.

```bash
curl -X POST http://localhost:8000/summarize \
  -H "Content-Type: application/json" \
  -d '{"url": "https://example.com"}'
```

```json
{"summary": "..."}
```

Problems come back as `{"detail": "..."}` with status 400 (page can't be read), 422 (invalid request), 429 (too many requests) or 500 (summary failed).

## Run locally

Needs Python 3.10+ and an OpenAI API key.

```bash
git clone https://github.com/subhasis-kalia-dev/api_project_backend.git
cd api_project_backend
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirement.txt
export OPENAI_API_KEY=your-key   # PowerShell: $env:OPENAI_API_KEY="your-key"
uvicorn main:app --reload
```

Interactive API docs: http://localhost:8000/docs

## Settings

The app reads environment variables directly. It does not load a `.env` file.

| Variable | Default | Purpose |
| --- | --- | --- |
| `OPENAI_API_KEY` | required | OpenAI key |
| `RATE_LIMIT_PER_MINUTE` | `10` | Requests per visitor per minute |
| `RATE_LIMIT_PER_DAY` | `200` | Total requests per day |
| `FORWARDED_ALLOW_IPS` | `127.0.0.1` | Uvicorn setting: proxies trusted to report the visitor's address |

Websites allowed to call the API are listed in `origins` in `main.py`.

## Safety limits

- Only public `http` and `https` sites are fetched. Private and internal addresses are refused, including after a redirect.
- Downloads stop at 2 MB, and at most 30,000 characters go to the AI model.
- Request limits are kept in memory per server process and reset on restart. Behind a proxy that isn't trusted, all visitors can share one per-minute limit.

Also set a spending limit in your OpenAI account.

## Tests

```bash
pip install pytest httpx
pytest
```
