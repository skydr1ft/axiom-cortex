from fastapi import FastAPI

from app.api.routers.memory import router as memory_router

app = FastAPI(title="Axiom Cortex")

app.include_router(memory_router)


@app.get("/health")
def health_check() -> dict:
    return {
        "status": "healthy",
        "service": "Axiom Cortex",
    }