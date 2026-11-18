"""Minimal API with a health check."""

from fastapi import FastAPI

app = FastAPI(title="PR Predictor API")


@app.get("/health")
def health_check() -> dict[str, str]:
    return {"status": "ok"}
