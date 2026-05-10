"""FastAPI application entrypoint."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import calibers, candidates, design, engine_sweep, missions, parts, saves

app = FastAPI(title="KSP Rocket Genius", version="0.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(parts.router, prefix="/api")
app.include_router(design.router, prefix="/api")
app.include_router(missions.router, prefix="/api")
app.include_router(candidates.router, prefix="/api")
app.include_router(saves.router, prefix="/api")
app.include_router(calibers.router, prefix="/api")
app.include_router(engine_sweep.router, prefix="/api")


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
