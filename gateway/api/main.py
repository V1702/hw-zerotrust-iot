"""FastAPI gateway application."""
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from loguru import logger
from gateway.api.routes import auth, devices, policies, monitoring

app = FastAPI(
    title="Hardware Zero-Trust IoT Gateway",
    version="1.0.0",
    description="Zero-trust authentication and side-channel defense gateway",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["https://localhost"],
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE"],
    allow_headers=["Authorization", "Content-Type"],
)

app.include_router(auth.router, prefix="/api/v1/auth", tags=["auth"])
app.include_router(devices.router, prefix="/api/v1/devices", tags=["devices"])
app.include_router(policies.router, prefix="/api/v1/policies", tags=["policies"])
app.include_router(monitoring.router, prefix="/api/v1/monitoring", tags=["monitoring"])


@app.get("/health")
async def health():
    return {"status": "ok", "service": "ztiot-gateway"}


@app.on_event("startup")
async def startup():
    logger.info("Gateway starting up")


@app.on_event("shutdown")
async def shutdown():
    logger.info("Gateway shutting down")
