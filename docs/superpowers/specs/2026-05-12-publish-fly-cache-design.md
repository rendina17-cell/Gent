# Gent — Publish to Fly.io with SQLite Cache + User API Key

**Date:** 2026-05-12
**Status:** Approved

## Goal

Deploy Gent publicly on Fly.io at zero ongoing cost to the owner. Repeat lookups are served from a SQLite cache; new lookups require the user to supply their own Anthropic API key.

## Architecture

Three changes to the existing app plus a new deployment config:

1. **SQLite cache** — `backend/cache.py`, persistent at `/data/cache.db` on Fly.io
2. **User API key support** — frontend collapsible panel + backend header passthrough
3. **Fly.io deployment** — `Dockerfile` + `fly.toml` + 1 GB persistent volume

## 1. Cache (`backend/cache.py`)

Uses Python's built-in `sqlite3` — no new dependencies.

### Schema

```sql
CREATE TABLE IF NOT EXISTS lookups (
  cache_key  TEXT PRIMARY KEY,
  result     TEXT NOT NULL,
  created_at TEXT NOT NULL
);
```

### Cache key

SHA-256 of a canonical JSON string built from these fields, lowercased and stripped:

- `make`, `model`, `engine_make`, `engine_model`, `kw_rating`
- `service_type`, `repair_target`, `parts_request`

`None`/empty values are normalized to `""` before hashing. Only `lookup-parts` responses are cached — placard extraction is image-specific and not repeatable.

### Database path

- Fly.io: `/data/cache.db` (persistent volume)
- Local dev: `./cache.db` (project root, gitignored)

Resolved at startup via `os.environ.get("DATA_DIR", ".")`.

### Lookup flow in `app.py`

1. Compute cache key from request fields
2. Cache hit → return stored result immediately, no API call
3. Cache miss + `X-Api-Key` header present → run Claude with user's key, store result, return
4. Cache miss + no key → return `HTTP 402` with `{"detail": "api_key_required"}`

## 2. User API Key Flow

### Frontend (`index.html` + `script.js`)

A collapsible panel between the service card and the submit button:

```
[ Use your own Anthropic API key (optional) ▼ ]
  API Key  [sk-ant-••••••••••••••••]  [Clear]
  Your key is used directly and never stored on our servers.
```

- Collapsed by default
- Auto-expands when backend returns `api_key_required`
- Key persisted in `localStorage` under `gent_api_key`
- Sent as `X-Api-Key` header on every `lookup-parts` request
- "Clear" button wipes `localStorage` and blanks the field

### Backend (`app.py` + `claude_client.py`)

- `lookup_parts` reads the `X-Api-Key` request header
- Passes it to `claude_client` as an optional `api_key` parameter
- `claude_client` functions use it if present, otherwise fall back to `os.environ["ANTHROPIC_API_KEY"]`
- Key is never logged or stored — lives only in the request cycle

## 3. Fly.io Deployment

### `Dockerfile`

```dockerfile
FROM python:3.11-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
EXPOSE 8080
CMD ["uvicorn", "backend.app:app", "--host", "0.0.0.0", "--port", "8080"]
```

### `fly.toml`

```toml
app = "gent"
primary_region = "iad"

[build]

[env]
  PORT = "8080"

[http_service]
  internal_port = 8080
  force_https = true
  auto_stop_machines = "stop"
  auto_start_machines = true
  min_machines_running = 0

[[mounts]]
  source = "gent_data"
  destination = "/data"
```

`auto_stop_machines = "stop"` lets the VM sleep when idle (free tier friendly). Cold start is ~2–3 seconds. The SQLite volume persists across restarts and redeployments.

### One-time setup

```bash
fly launch --no-deploy    # creates the app, imports fly.toml
fly secrets set ANTHROPIC_API_KEY=sk-ant-...
fly volumes create gent_data --size 1 --region iad
fly deploy
```

### Subsequent deploys

```bash
fly deploy
```

## Error Handling

| Scenario | Backend response | Frontend action |
|---|---|---|
| Cache hit | 200 with cached result | Render normally |
| Cache miss + user key | 200 after Claude call | Render normally |
| Cache miss + no key | 402 `api_key_required` | Expand key panel, show prompt |
| Invalid user key (Claude rejects) | 502 with detail | Show error in status area |
| Volume unavailable | Falls back to `./cache.db` | Transparent to user |

## Files Changed

| File | Change |
|---|---|
| `backend/cache.py` | New — SQLite cache module |
| `backend/app.py` | Add cache lookup, read `X-Api-Key` header |
| `backend/claude_client.py` | Add optional `api_key` param to lookup functions |
| `frontend/index.html` | Add API key panel |
| `frontend/script.js` | Send header, handle 402, localStorage |
| `Dockerfile` | New |
| `fly.toml` | New |
| `.gitignore` | Add `cache.db` |

## Out of Scope

- Rate limiting (can be added later if abuse occurs)
- Cache invalidation UI (manual DB wipe via `fly ssh console` if needed)
- Auth / login
