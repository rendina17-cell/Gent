# Gent — Generator Parts Lookup

Web app that identifies and prices replacement parts for a generator. Upload a
placard photo (Claude vision extracts make / model / engine) or type the info
manually, then Claude + web search returns a parts list with part numbers,
price ranges, and source links.

## Stack

- FastAPI + Uvicorn (Python 3.11+)
- Anthropic Python SDK — `claude-opus-4-7` with adaptive thinking
- Server-side `web_search` tool for live part-number/price lookup
- Vanilla HTML / JS / CSS frontend, served same-origin

## Setup

```bash
pip install -r requirements.txt
cp .env.example .env           # then edit .env and paste your ANTHROPIC_API_KEY
./run.sh                        # serves http://localhost:8000
```

## Endpoints

- `POST /api/extract-placard` — multipart `image` file → extracted placard fields
- `POST /api/lookup-parts` — JSON placard + `parts_request` → parts list
- `GET /api/health` — simple health check (reports whether API key is set)

## Notes

- Part numbers and prices are web-search estimates. **Verify with your dealer
  before ordering** — the UI shows this disclaimer on results.
- Max image size: 10 MB. Accepted: JPEG, PNG, WebP, GIF.
