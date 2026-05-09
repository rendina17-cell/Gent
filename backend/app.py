"""FastAPI app: placard extraction + parts lookup, serves static frontend."""

from __future__ import annotations

import logging
import os
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from backend import claude_client
from backend.schemas import PartsLookupRequest, PartsLookupResponse, PlacardInfo

load_dotenv()

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("gent")

app = FastAPI(title="Gent — Generator Parts Lookup")

MAX_IMAGE_BYTES = 10 * 1024 * 1024
ALLOWED_IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp", "image/gif"}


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


@app.post("/api/lookup-parts", response_model=PartsLookupResponse)
async def lookup_parts(req: PartsLookupRequest) -> PartsLookupResponse:
    placard = req.model_dump(exclude={"parts_request", "service_type", "repair_target"})
    try:
        result = claude_client.lookup_parts(
            placard,
            parts_request=req.parts_request,
            service_type=req.service_type,
            repair_target=req.repair_target,
        )
    except RuntimeError as e:
        raise HTTPException(status_code=500, detail=str(e))
    except Exception as e:
        log.exception("lookup_parts failed")
        raise HTTPException(status_code=502, detail=f"Parts lookup failed: {e}")

    try:
        return PartsLookupResponse(**result)
    except Exception:
        log.exception("Malformed parts lookup result: %s", result)
        return PartsLookupResponse(parts=[], message="Model returned malformed parts data.")


@app.get("/api/health")
async def health() -> JSONResponse:
    has_key = bool(os.environ.get("ANTHROPIC_API_KEY"))
    return JSONResponse({"ok": True, "has_api_key": has_key})


FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"
if FRONTEND_DIR.is_dir():
    app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="frontend")
