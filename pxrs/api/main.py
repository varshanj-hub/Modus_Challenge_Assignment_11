"""FastAPI application entry point.

Run with: uvicorn pxrs.api.main:app --reload
Interactive docs at /docs.
"""

from __future__ import annotations

import logging

from fastapi import FastAPI

from pxrs.api.routes import router

logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s %(levelname)s %(name)s %(message)s")

app = FastAPI(
    title="Process x Role x Skill Intelligence Graph",
    description=(
        "Connected enterprise intelligence over IT operations. "
        "No LLM runs at query time: every answer is computed from stored "
        "data, and every score carries the inputs that produced it."
    ),
    version="1.0.0",
)

app.include_router(router, prefix="/api")


@app.get("/")
def root():
    return {"service": "pxrs", "docs": "/docs", "api": "/api"}
