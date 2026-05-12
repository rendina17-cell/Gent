# Publish Gent to Fly.io — SQLite Cache + User API Key Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Deploy Gent publicly on Fly.io with a SQLite response cache and user-supplied API key support, so repeat lookups are free and the owner never pays for public usage.

**Architecture:** A new `backend/cache.py` module stores `lookup-parts` results in SQLite keyed by a SHA-256 hash of the normalized request fields. The `lookup-parts` endpoint checks the cache first; on a miss it requires an `X-Api-Key` request header, uses it for the Claude call, caches the result, and returns it. The frontend adds a collapsible API key panel that reads/writes `localStorage` and auto-expands on a 402 response.

**Tech Stack:** Python 3.11, FastAPI, sqlite3 (stdlib), Anthropic SDK, vanilla JS, Fly.io, Docker

---

## File Map

| File | Action | Responsibility |
|---|---|---|
| `backend/cache.py` | Create | SQLite cache: `make_key`, `get`, `put` |
| `tests/test_cache.py` | Create | Unit tests for cache module |
| `backend/claude_client.py` | Modify | Accept optional `api_key` param in `_get_client`, `extract_placard`, `lookup_parts` |
| `backend/app.py` | Modify | Read `X-Api-Key` header, check cache before job dispatch, return 402 on miss + no key, write cache after success |
| `frontend/index.html` | Modify | Add collapsible API key panel card |
| `frontend/script.js` | Modify | localStorage key management, send header, handle 402 |
| `Dockerfile` | Create | Container image for Fly.io |
| `fly.toml` | Create | Fly.io app config with persistent volume mount |
| `.gitignore` | Modify | Add `cache.db` |

---

## Task 1: SQLite cache module

**Files:**
- Create: `backend/cache.py`
- Create: `tests/__init__.py`
- Create: `tests/test_cache.py`

- [ ] **Step 1: Write the failing tests**

Create `tests/__init__.py` (empty) and `tests/test_cache.py`:

```python
# tests/test_cache.py
import pytest
import backend.cache as cache_mod


@pytest.fixture(autouse=True)
def isolated_cache(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    cache_mod._conn = None
    yield
    if cache_mod._conn:
        cache_mod._conn.close()
        cache_mod._conn = None


def test_get_returns_none_on_miss():
    key = cache_mod.make_key({"make": "generac", "service_type": "annual"})
    assert cache_mod.get(key) is None


def test_put_and_get_roundtrip():
    key = cache_mod.make_key({"make": "generac", "model": "22kw", "service_type": "annual"})
    result = {"parts": [{"name": "Oil filter", "category": "Filters"}]}
    cache_mod.put(key, result)
    assert cache_mod.get(key) == result


def test_make_key_normalizes_case():
    key1 = cache_mod.make_key({"make": "Generac", "service_type": "Annual"})
    key2 = cache_mod.make_key({"make": "generac", "service_type": "annual"})
    assert key1 == key2


def test_make_key_treats_none_and_empty_as_equal():
    key1 = cache_mod.make_key({"make": "generac", "repair_target": None})
    key2 = cache_mod.make_key({"make": "generac", "repair_target": ""})
    assert key1 == key2


def test_put_overwrites_existing_key():
    key = cache_mod.make_key({"make": "generac", "service_type": "annual"})
    cache_mod.put(key, {"parts": []})
    cache_mod.put(key, {"parts": [{"name": "New"}]})
    assert cache_mod.get(key) == {"parts": [{"name": "New"}]}
```

- [ ] **Step 2: Run tests to verify they fail**

```bash
cd /workspaces/Gent && pip install pytest -q && pytest tests/test_cache.py -v
```

Expected: `ModuleNotFoundError` or `ImportError` — `backend.cache` does not exist yet.

- [ ] **Step 3: Create `backend/cache.py`**

```python
"""SQLite-backed response cache for lookup-parts results."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_conn: sqlite3.Connection | None = None

_CACHE_FIELDS = (
    "make", "model", "engine_make", "engine_model", "kw_rating",
    "service_type", "repair_target", "parts_request",
)


def _db_path() -> Path:
    return Path(os.environ.get("DATA_DIR", ".")) / "cache.db"


def _get_conn() -> sqlite3.Connection:
    global _conn
    if _conn is None:
        db = _db_path()
        db.parent.mkdir(parents=True, exist_ok=True)
        _conn = sqlite3.connect(str(db), check_same_thread=False)
        _conn.execute(
            """CREATE TABLE IF NOT EXISTS lookups (
                cache_key  TEXT PRIMARY KEY,
                result     TEXT NOT NULL,
                created_at TEXT NOT NULL
            )"""
        )
        _conn.commit()
    return _conn


def make_key(fields: dict[str, Any]) -> str:
    canonical = {
        k: (fields.get(k) or "").strip().lower()
        for k in _CACHE_FIELDS
    }
    return hashlib.sha256(
        json.dumps(canonical, sort_keys=True).encode()
    ).hexdigest()


def get(cache_key: str) -> dict[str, Any] | None:
    row = _get_conn().execute(
        "SELECT result FROM lookups WHERE cache_key = ?", (cache_key,)
    ).fetchone()
    return json.loads(row[0]) if row else None


def put(cache_key: str, result: dict[str, Any]) -> None:
    _get_conn().execute(
        "INSERT OR REPLACE INTO lookups (cache_key, result, created_at) VALUES (?, ?, ?)",
        (cache_key, json.dumps(result), datetime.now(timezone.utc).isoformat()),
    )
    _get_conn().commit()
```

- [ ] **Step 4: Run tests to verify they pass**

```bash
pytest tests/test_cache.py -v
```

Expected output:
```
tests/test_cache.py::test_get_returns_none_on_miss PASSED
tests/test_cache.py::test_put_and_get_roundtrip PASSED
tests/test_cache.py::test_make_key_normalizes_case PASSED
tests/test_cache.py::test_make_key_treats_none_and_empty_as_equal PASSED
tests/test_cache.py::test_put_overwrites_existing_key PASSED
5 passed
```

- [ ] **Step 5: Commit**

```bash
git add backend/cache.py tests/__init__.py tests/test_cache.py
git commit -m "feat: add SQLite cache module with tests"
```

---

## Task 2: Add optional `api_key` param to `claude_client.py`

**Files:**
- Modify: `backend/claude_client.py`

- [ ] **Step 1: Replace `_get_client` to accept an optional key**

In `backend/claude_client.py`, replace:

```python
def _get_client() -> Anthropic:
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        raise RuntimeError(
            "ANTHROPIC_API_KEY is not set. Copy .env.example to .env and add your key."
        )
    return Anthropic(api_key=api_key)
```

With:

```python
def _get_client(api_key: str | None = None) -> Anthropic:
    key = api_key or os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        raise RuntimeError(
            "ANTHROPIC_API_KEY is not set. Copy .env.example to .env and add your key."
        )
    return Anthropic(api_key=key)
```

- [ ] **Step 2: Add `api_key` param to `extract_placard`**

Replace the function signature:
```python
def extract_placard(
    image_bytes: bytes,
    filename: str | None = None,
    content_type: str | None = None,
) -> dict[str, Any]:
    """Run Claude vision against a placard photo, return extracted fields."""
    client = _get_client()
```

With:
```python
def extract_placard(
    image_bytes: bytes,
    filename: str | None = None,
    content_type: str | None = None,
    api_key: str | None = None,
) -> dict[str, Any]:
    """Run Claude vision against a placard photo, return extracted fields."""
    client = _get_client(api_key)
```

- [ ] **Step 3: Add `api_key` param to `lookup_parts`**

Replace the function signature and client construction:
```python
def lookup_parts(
    placard: dict[str, Any],
    parts_request: str,
    service_type: str = "annual",
    repair_target: str | None = None,
) -> dict[str, Any]:
    """Run Claude with web_search + return_parts to produce a parts report."""
    client = _get_client()
```

With:
```python
def lookup_parts(
    placard: dict[str, Any],
    parts_request: str,
    service_type: str = "annual",
    repair_target: str | None = None,
    api_key: str | None = None,
) -> dict[str, Any]:
    """Run Claude with web_search + return_parts to produce a parts report."""
    client = _get_client(api_key)
```

- [ ] **Step 4: Verify the module imports cleanly**

```bash
python -c "from backend import claude_client; print('ok')"
```

Expected: `ok`

- [ ] **Step 5: Commit**

```bash
git add backend/claude_client.py
git commit -m "feat: accept optional api_key param in claude_client"
```

---

## Task 3: Update `app.py` — cache check + `X-Api-Key` header

**Files:**
- Modify: `backend/app.py`

- [ ] **Step 1: Add imports for `Header` and cache module**

At the top of `backend/app.py`, change the FastAPI import line from:
```python
from fastapi import FastAPI, File, HTTPException, UploadFile
```
To:
```python
from fastapi import FastAPI, File, Header, HTTPException, UploadFile
```

And add after the existing backend imports:
```python
from backend import cache
```

- [ ] **Step 2: Replace the `lookup_parts` endpoint**

Replace the entire `lookup_parts` endpoint function (lines 61–91) with:

```python
@app.post("/api/lookup-parts")
async def lookup_parts(
    req: PartsLookupRequest,
    x_api_key: str | None = Header(default=None, alias="X-Api-Key"),
) -> JSONResponse:
    job_id = str(uuid.uuid4())

    cache_key = cache.make_key(req.model_dump())
    cached = cache.get(cache_key)
    if cached is not None:
        _jobs[job_id] = {"status": "complete", "result": cached}
        return JSONResponse({"job_id": job_id})

    if not x_api_key:
        raise HTTPException(status_code=402, detail="api_key_required")

    _jobs[job_id] = {"status": "pending"}
    placard = req.model_dump(exclude={"parts_request", "service_type", "repair_target"})

    def _run() -> None:
        try:
            result = claude_client.lookup_parts(
                placard,
                parts_request=req.parts_request,
                service_type=req.service_type,
                repair_target=req.repair_target,
                api_key=x_api_key,
            )
            try:
                validated = PartsLookupResponse(**result).model_dump()
            except Exception:
                log.exception("Malformed parts lookup result: %s", result)
                validated = PartsLookupResponse(parts=[], message="Model returned malformed parts data.").model_dump()
            cache.put(cache_key, validated)
            _jobs[job_id] = {"status": "complete", "result": validated}
        except RuntimeError as e:
            _jobs[job_id] = {"status": "error", "detail": str(e)}
        except Exception as e:
            log.exception("lookup_parts failed")
            _jobs[job_id] = {"status": "error", "detail": f"Parts lookup failed: {e}"}

    loop = asyncio.get_event_loop()
    loop.run_in_executor(_executor, _run)

    return JSONResponse({"job_id": job_id})
```

- [ ] **Step 3: Verify the server starts cleanly**

```bash
python -m uvicorn backend.app:app --port 8001 &
sleep 2
curl -s http://localhost:8001/api/health
kill %1
```

Expected: `{"ok":true,"has_api_key":...}`

- [ ] **Step 4: Verify 402 is returned on cache miss with no key**

```bash
python -m uvicorn backend.app:app --port 8001 &
sleep 2
curl -s -o /dev/null -w "%{http_code}" -X POST http://localhost:8001/api/lookup-parts \
  -H "Content-Type: application/json" \
  -d '{"make":"generac","service_type":"annual"}'
kill %1
```

Expected: `402`

- [ ] **Step 5: Commit**

```bash
git add backend/app.py
git commit -m "feat: cache lookup-parts responses, require X-Api-Key on cache miss"
```

---

## Task 4: Frontend HTML — API key panel

**Files:**
- Modify: `frontend/index.html`

- [ ] **Step 1: Add the API key card between the service card and results card**

In `frontend/index.html`, find this line:

```html
    <section class="card" id="results-card" hidden>
```

Insert the following block immediately before it:

```html
    <section class="card" id="apikey-card">
      <div class="card-header" id="apikey-toggle" style="cursor:pointer;user-select:none;">
        <span class="step-badge" id="apikey-chevron">▶</span>
        <h2>Use your own Anthropic API key <span style="font-weight:400;opacity:.6;">(required for new lookups)</span></h2>
      </div>
      <div class="card-body" id="apikey-panel" hidden>
        <div class="disclaimer">Your key is sent with this request only and never stored on our servers. Get one at <a href="https://console.anthropic.com/" target="_blank" rel="noopener noreferrer">console.anthropic.com</a>.</div>
        <div class="upload-row" style="margin-top:.75rem;">
          <input type="password" id="api-key-input" placeholder="sk-ant-…" autocomplete="off" style="flex:1;min-width:0;" />
          <button id="apikey-clear-btn" type="button">Clear</button>
        </div>
      </div>
    </section>

```

- [ ] **Step 2: Verify the HTML is well-formed**

```bash
python -c "
from html.parser import HTMLParser
class Check(HTMLParser): pass
with open('frontend/index.html') as f: Check().feed(f.read())
print('ok')
"
```

Expected: `ok`

- [ ] **Step 3: Commit**

```bash
git add frontend/index.html
git commit -m "feat: add API key panel to frontend"
```

---

## Task 5: Frontend JS — localStorage, header, 402 handling

**Files:**
- Modify: `frontend/script.js`

- [ ] **Step 1: Add DOM references and localStorage init at the top of the file**

After the existing `const notesContainer = ...` line (line 28), add:

```javascript
const apikeyToggle = document.getElementById("apikey-toggle");
const apikeyPanel = document.getElementById("apikey-panel");
const apikeyChevron = document.getElementById("apikey-chevron");
const apikeyInput = document.getElementById("api-key-input");
const apikeyClearBtn = document.getElementById("apikey-clear-btn");

const LS_KEY = "gent_api_key";
apikeyInput.value = localStorage.getItem(LS_KEY) || "";

apikeyToggle.addEventListener("click", () => toggleApiKeyPanel());
apikeyInput.addEventListener("input", () => {
  const v = apikeyInput.value.trim();
  if (v) localStorage.setItem(LS_KEY, v);
  else localStorage.removeItem(LS_KEY);
});
apikeyClearBtn.addEventListener("click", () => {
  apikeyInput.value = "";
  localStorage.removeItem(LS_KEY);
});

function toggleApiKeyPanel(forceOpen) {
  const open = forceOpen !== undefined ? forceOpen : apikeyPanel.hidden;
  apikeyPanel.hidden = !open;
  apikeyChevron.textContent = open ? "▼" : "▶";
}
```

- [ ] **Step 2: Update the `lookup-parts` fetch to send the header and handle 402**

In the `lookupBtn` click handler, replace the fetch block:

```javascript
    const startRes = await fetch("/api/lookup-parts", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (!startRes.ok) {
      const err = await startRes.json().catch(() => ({ detail: startRes.statusText }));
      throw new Error(err.detail || `HTTP ${startRes.status}`);
    }
```

With:

```javascript
    const apiKey = (localStorage.getItem(LS_KEY) || "").trim();
    const startRes = await fetch("/api/lookup-parts", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        ...(apiKey ? { "X-Api-Key": apiKey } : {}),
      },
      body: JSON.stringify(body),
    });
    if (startRes.status === 402) {
      toggleApiKeyPanel(true);
      partsContainer.innerHTML = "";
      resultsMessage.textContent =
        "A new lookup requires your Anthropic API key. Enter it above and try again.";
      return;
    }
    if (!startRes.ok) {
      const err = await startRes.json().catch(() => ({ detail: startRes.statusText }));
      throw new Error(err.detail || `HTTP ${startRes.status}`);
    }
```

- [ ] **Step 3: Commit**

```bash
git add frontend/script.js
git commit -m "feat: send X-Api-Key header, handle 402 with api key panel"
```

---

## Task 6: Deployment files

**Files:**
- Create: `Dockerfile`
- Create: `fly.toml`
- Modify: `.gitignore`

- [ ] **Step 1: Create `Dockerfile`**

```dockerfile
FROM python:3.11-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
EXPOSE 8080
CMD ["uvicorn", "backend.app:app", "--host", "0.0.0.0", "--port", "8080"]
```

- [ ] **Step 2: Create `fly.toml`**

```toml
app = "gent"
primary_region = "iad"

[build]

[env]
  PORT = "8080"
  DATA_DIR = "/data"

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

Note: `DATA_DIR = "/data"` is set here so the app writes `cache.db` to the persistent volume on Fly.io automatically.

- [ ] **Step 3: Add `cache.db` to `.gitignore`**

Append to `.gitignore`:
```
cache.db
```

- [ ] **Step 4: Verify Docker build succeeds locally**

```bash
docker build -t gent-test . && echo "Build OK"
```

Expected: `Build OK`

- [ ] **Step 5: Commit**

```bash
git add Dockerfile fly.toml .gitignore
git commit -m "feat: add Dockerfile and fly.toml for Fly.io deployment"
```

---

## Task 7: Deploy to Fly.io (one-time setup)

These steps are run manually in the terminal. They require `flyctl` to be installed and authenticated.

- [ ] **Step 1: Install flyctl if not already installed**

```bash
curl -L https://fly.io/install.sh | sh
```

Then authenticate:
```bash
fly auth login
```

- [ ] **Step 2: Create the Fly.io app (run once)**

```bash
fly launch --no-deploy --name gent
```

This reads `fly.toml` and registers the app. When prompted about existing `fly.toml`, answer **yes** to use it.

- [ ] **Step 3: Set the Anthropic API key secret**

```bash
fly secrets set ANTHROPIC_API_KEY=sk-ant-YOUR_KEY_HERE
```

- [ ] **Step 4: Create the persistent volume (run once)**

```bash
fly volumes create gent_data --size 1 --region iad
```

Expected: volume created with 1 GB in `iad`.

- [ ] **Step 5: Deploy**

```bash
fly deploy
```

Expected: deployment completes, app URL printed (e.g. `https://gent.fly.dev`).

- [ ] **Step 6: Verify the live app**

```bash
curl https://gent.fly.dev/api/health
```

Expected: `{"ok":true,"has_api_key":true}`

- [ ] **Step 7: Test cache miss returns 402**

```bash
curl -s -o /dev/null -w "%{http_code}" -X POST https://gent.fly.dev/api/lookup-parts \
  -H "Content-Type: application/json" \
  -d '{"make":"generac","service_type":"annual"}'
```

Expected: `402`
