"""Backend ligero en FastAPI para Macro Quant Terminal.

Sirve el frontend (index.html), expone datos macro + CFTC COT (/api/data, /api/cot)
con fallback automático a datos semilla (sample_macro_data.json) y provee un endpoint
POST /api/refresh protegido por bloqueo asíncrono para refrescar datos en vivo
desde FRED, Yahoo Finance y CFTC Socrata sin reiniciar el servidor.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Any, Optional

import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse

import fetch_macro

logger = logging.getLogger("macro_terminal.server")
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)

BASE_DIR = Path(__file__).resolve().parent
INDEX_FILE = BASE_DIR / "index.html"
LIVE_DATA_FILE = BASE_DIR / "macro_dashboard_data.json"
SAMPLE_DATA_FILE = BASE_DIR / "sample_macro_data.json"

refresh_lock = asyncio.Lock()
refresh_state: dict[str, Any] = {
    "is_refreshing": False,
    "last_error": None,
    "last_duration_sec": None,
    "last_refreshed_at": None,
}
_bg_task: Optional[asyncio.Task[Any]] = None


def _read_active_payload() -> tuple[dict[str, Any], str]:
    """Carga macro_dashboard_data.json si existe; si no, usa sample_macro_data.json."""
    for candidate, mode in ((LIVE_DATA_FILE, "live"), (SAMPLE_DATA_FILE, "sample")):
        if candidate.exists():
            try:
                data = json.loads(candidate.read_text(encoding="utf-8"))
                detected_mode = str(data.get("data_mode") or mode)
                return data, detected_mode
            except Exception as exc:
                logger.warning("Error leyendo %s: %s", candidate.name, exc)
    raise HTTPException(
        status_code=404,
        detail="No se encontró macro_dashboard_data.json ni sample_macro_data.json.",
    )


async def _run_refresh_locked() -> dict[str, Any]:
    """Ejecuta la actualización de datos en un thread pool bajo refresh_lock."""
    started = time.perf_counter()
    refresh_state["is_refreshing"] = True
    try:
        payload = await asyncio.to_thread(
            fetch_macro.build_dashboard_payload,
            output_path=LIVE_DATA_FILE,
        )
        duration_sec = round(time.perf_counter() - started, 2)
        refresh_state["last_error"] = None
        refresh_state["last_duration_sec"] = duration_sec
        refresh_state["last_refreshed_at"] = payload.get("updated_at")
        return {
            "status": "ok",
            "refreshed_at": payload.get("updated_at"),
            "duration_sec": duration_sec,
            "warnings": payload.get("warnings", []),
            "data": payload,
        }
    except Exception as exc:
        duration_sec = round(time.perf_counter() - started, 2)
        refresh_state["last_error"] = str(exc)
        refresh_state["last_duration_sec"] = duration_sec
        logger.exception("Fallo al actualizar datos macro en vivo: %s", exc)
        raise
    finally:
        refresh_state["is_refreshing"] = False


async def _background_refresh() -> None:
    """Refresco inicial no bloqueante cuando MACRO_AUTO_REFRESH=1 y falta JSON live."""
    if refresh_lock.locked():
        return
    try:
        async with refresh_lock:
            logger.info("Iniciando descarga inicial automática en segundo plano...")
            await _run_refresh_locked()
            logger.info("Descarga inicial automática completada.")
    except Exception as exc:
        logger.warning(
            "Descarga inicial automática omitida/fallida (%s); usando fallback disponible.",
            exc,
        )


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global _bg_task
    if os.getenv("MACRO_AUTO_REFRESH") == "1" and not LIVE_DATA_FILE.exists():
        _bg_task = asyncio.create_task(_background_refresh())
    try:
        yield
    finally:
        if _bg_task is not None and not _bg_task.done():
            _bg_task.cancel()
            with suppress(asyncio.CancelledError):
                await _bg_task


app = FastAPI(
    title="Macro Quant Terminal FX",
    version="2.0.0",
    description="Terminal macro-cuantitativo con Real Yields, CFTC COT 52s y Filtro Pre-NY.",
    lifespan=lifespan,
)


@app.get("/", include_in_schema=False)
async def serve_index():
    if not INDEX_FILE.exists():
        raise HTTPException(status_code=404, detail="index.html no encontrado.")
    return FileResponse(
        INDEX_FILE,
        media_type="text/html; charset=utf-8",
        headers={"Cache-Control": "no-cache"},
    )


@app.get("/api/health")
async def get_health():
    mode = "none"
    updated_at = None
    try:
        payload, mode = _read_active_payload()
        updated_at = payload.get("updated_at")
    except HTTPException:
        pass

    return {
        "status": "ok",
        "data_mode": mode,
        "updated_at": updated_at,
        "is_refreshing": refresh_state["is_refreshing"] or refresh_lock.locked(),
        "last_error": refresh_state["last_error"],
        "last_duration_sec": refresh_state["last_duration_sec"],
        "last_refreshed_at": refresh_state["last_refreshed_at"],
        "assets": fetch_macro.ASSETS_ORDER,
    }


@app.get("/api/data")
@app.get("/macro_dashboard_data.json")
async def get_dashboard_data():
    payload, mode = _read_active_payload()
    return JSONResponse(
        content=payload,
        headers={
            "Cache-Control": "no-store",
            "X-Data-Source": mode,
        },
    )


@app.get("/api/cot")
async def get_cot_data():
    payload, mode = _read_active_payload()
    return JSONResponse(
        content={
            "updated_at": payload.get("updated_at"),
            "data_mode": mode,
            "cot": payload.get("cot", {}),
        },
        headers={
            "Cache-Control": "no-store",
            "X-Data-Source": mode,
        },
    )


@app.post("/api/refresh")
async def refresh_dashboard_data():
    if refresh_lock.locked():
        return JSONResponse(
            status_code=409,
            content={
                "status": "busy",
                "detail": "Actualización ya en curso. Espera unos segundos.",
            },
        )

    async with refresh_lock:
        try:
            result = await _run_refresh_locked()
            return JSONResponse(
                status_code=200,
                content=result,
                headers={"Cache-Control": "no-store"},
            )
        except Exception as exc:
            has_fallback = LIVE_DATA_FILE.exists() or SAMPLE_DATA_FILE.exists()
            return JSONResponse(
                status_code=503,
                content={
                    "status": "error",
                    "detail": str(exc),
                    "has_fallback": has_fallback,
                },
            )


if __name__ == "__main__":
    host = os.getenv("MACRO_HOST", "127.0.0.1")
    port = int(os.getenv("MACRO_PORT", "8000"))
    uvicorn.run("server:app", host=host, port=port, log_level="info")
