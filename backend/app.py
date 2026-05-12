"""FastAPI app: placard extraction + parts lookup, serves static frontend."""

from __future__ import annotations

import asyncio
import logging
import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from fastapi import FastAPI, File, Header, HTTPException, UploadFile
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from backend import cache, claude_client
from backend.schemas import PartsLookupRequest, PartsLookupResponse, PlacardInfo

load_dotenv()

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("gent")

app = FastAPI(title="Gent — Generator Parts Lookup")

MAX_IMAGE_BYTES = 10 * 1024 * 1024
ALLOWED_IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp", "image/gif"}

# Job store: job_id -> {"status": "pending"|"complete"|"error", "result": ..., "detail": ...}
_jobs: dict[str, dict[str, Any]] = {}
_executor = ThreadPoolExecutor(max_workers=4)


@app.post("/api/extract-placard", response_model=PlacardInfo)
async def extract_placard(image: UploadFile = File(...)) -> PlacardInfo:
    content_type = (image.content_type or "").split(";")[0].strip().lower()
    if content_type not in ALLOWED_IMAGE_TYPES:
        raise HTTPException(status_code=400, detail=f"Unsupported image type: {content_type or 'unknown'}")

    data = await image.read()
    if not data:
        raise HTTPException(status_code=400, detail="Empty image upload.")
    if len(data) > MAX_IMAGE_BYTES:
        raise HTTPException(status_code=413, detail="Image exceeds 10 MB limit.")

    try:
        extracted = claude_client.extract_placard(
            data, filename=image.filename, content_type=content_type
        )
    except RuntimeError as e:
        raise HTTPException(status_code=500, detail=str(e))
    except Exception as e:
        log.exception("extract_placard failed")
        raise HTTPException(status_code=502, detail=f"Placard extraction failed: {e}")

    return PlacardInfo(**{k: (v or None) for k, v in extracted.items()})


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
                cache.put(cache_key, validated)
            except Exception:
                log.exception("Malformed parts lookup result: %s", result)
                validated = PartsLookupResponse(parts=[], message="Model returned malformed parts data.").model_dump()
            _jobs[job_id] = {"status": "complete", "result": validated}
        except RuntimeError as e:
            _jobs[job_id] = {"status": "error", "detail": str(e)}
        except Exception as e:
            log.exception("lookup_parts failed")
            _jobs[job_id] = {"status": "error", "detail": f"Parts lookup failed: {e}"}

    loop = asyncio.get_running_loop()
    loop.run_in_executor(_executor, _run)

    return JSONResponse({"job_id": job_id})


@app.get("/api/job/{job_id}")
async def get_job(job_id: str) -> JSONResponse:
    job = _jobs.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found.")
    return JSONResponse(job)


@app.get("/api/health")
async def health() -> JSONResponse:
    has_key = bool(os.environ.get("ANTHROPIC_API_KEY"))
    return JSONResponse({"ok": True, "has_api_key": has_key})


FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"
if FRONTEND_DIR.is_dir():
    app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="frontend")
