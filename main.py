"""Main FastAPI application."""

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.encoders import jsonable_encoder
from contextlib import asynccontextmanager
from beanie import PydanticObjectId
from bson import ObjectId
from core.config import settings
from core.database import db


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan events."""
    # Startup
    await db.connect_db()
    yield
    # Shutdown
    await db.close_db()


app = FastAPI(
    title=settings.APP_NAME,
    version=settings.VERSION,
    lifespan=lifespan,
    # Serialize ObjectId / PydanticObjectId as plain strings in all responses
    json_encoders={
        PydanticObjectId: str,
        ObjectId: str,
    },
)

# CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# Import routers
from api.v1 import users, flights, bookings, transport, insurance, admin, admin_panel, support, contact

# Include routers
app.include_router(users.router, prefix="/api/v1/users", tags=["users"])
app.include_router(flights.router, prefix="/api/v1/flights", tags=["flights"])
app.include_router(bookings.router, prefix="/api/v1/bookings", tags=["bookings"])
app.include_router(transport.router, prefix="/api/v1/transport", tags=["transport"])
app.include_router(insurance.router, prefix="/api/v1/insurance", tags=["insurance"])
app.include_router(admin.router, prefix="/api/v1/admin", tags=["admin"])
app.include_router(
    admin_panel.router, prefix="/api/v1/admin/panel", tags=["admin-panel"]
)
app.include_router(support.router, prefix="/api/v1/support", tags=["support"])
app.include_router(contact.router, prefix="/api/v1/contact", tags=["contact"])


@app.get("/")
async def root():
    """Root endpoint."""
    return {
        "message": "Aircraft Tickets API",
        "version": settings.VERSION,
        "docs": "/docs",
    }


@app.get("/health")
async def health_check():
    """Health check endpoint."""
    return {"status": "healthy"}


# Made with Bob
