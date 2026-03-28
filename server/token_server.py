"""
JWT Token Sharing Server

Simple HTTP server for sharing JWT tokens between machines.
Run this on one machine; other machines poll it for token updates.

Usage:
    python token_server.py --port 8555
"""

import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Optional, Dict, Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
import uvicorn

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger(__name__)

# Default configuration
DEFAULT_PORT = 8555
TOKENS_FILE = Path("tokens.json")


# ==================== Data Models ====================

class TokenData(BaseModel):
    """JWT token with metadata."""
    jwt_token: str = Field(..., min_length=10)
    device_id: Optional[str] = None
    expires_at: Optional[str] = None
    source: Optional[str] = None  # Which machine registered this token


class TokenResponse(BaseModel):
    """Response from GET /tokens."""
    status: str
    token: Optional[TokenData] = None
    updated_at: Optional[str] = None


class TokenRegisterResponse(BaseModel):
    """Response from POST /tokens."""
    status: str
    message: str


class HealthResponse(BaseModel):
    """Health check response."""
    status: str
    timestamp: str
    token_age_hours: Optional[float] = None


# ==================== App ====================

app = FastAPI(
    title="JWT Token Sharing Server",
    description="Share JWT tokens between machines",
    version="1.0.0",
)

# Global state
_current_token: Optional[TokenData] = None
_last_updated: Optional[datetime] = None


def load_tokens() -> None:
    """Load tokens from disk on startup."""
    global _current_token, _last_updated
    if TOKENS_FILE.exists():
        try:
            data = json.loads(TOKENS_FILE.read_text())
            if data.get("active_token"):
                _current_token = TokenData(**data["active_token"])
                _last_updated = datetime.fromisoformat(data["updated_at"])
                logger.info(f"Loaded token from {TOKENS_FILE}")
        except Exception as e:
            logger.warning(f"Failed to load tokens: {e}")


def save_tokens() -> None:
    """Save current token to disk."""
    data = {
        "active_token": _current_token.model_dump() if _current_token else None,
        "updated_at": _last_updated.isoformat() if _last_updated else None,
    }
    TOKENS_FILE.write_text(json.dumps(data, indent=2))
    logger.info(f"Saved token to {TOKENS_FILE}")


# ==================== Lifespan ====================

@app.on_event("startup")
async def startup():
    """Load tokens on startup."""
    load_tokens()


# ==================== Endpoints ====================

@app.get("/health", response_model=HealthResponse)
async def health_check():
    """Health check endpoint."""
    token_age = None
    if _last_updated:
        age = datetime.now() - _last_updated
        token_age = round(age.total_seconds() / 3600, 2)  # hours

    return HealthResponse(
        status="healthy",
        timestamp=datetime.now().isoformat(),
        token_age_hours=token_age,
    )


@app.get("/tokens", response_model=TokenResponse)
async def get_tokens():
    """
    Get the current active JWT token.

    Returns 404 if no token has been registered yet.
    """
    if not _current_token:
        return TokenResponse(
            status="no_token",
            token=None,
            updated_at=None,
        )

    return TokenResponse(
        status="ok",
        token=_current_token,
        updated_at=_last_updated.isoformat() if _last_updated else None,
    )


@app.post("/tokens", response_model=TokenRegisterResponse)
async def register_token(token: TokenData):
    """
    Register a new JWT token.

    This replaces any existing token. Other machines polling
    this endpoint will receive the updated token on their next request.
    """
    global _current_token, _last_updated

    _current_token = token
    _last_updated = datetime.now()

    save_tokens()

    logger.info(f"Token registered from {token.source or 'unknown'}")
    return TokenRegisterResponse(
        status="success",
        message="Token registered successfully",
    )


@app.delete("/tokens")
async def delete_token():
    """Delete the current token."""
    global _current_token, _last_updated

    if not _current_token:
        return {"status": "no_token"}

    _current_token = None
    _last_updated = None

    if TOKENS_FILE.exists():
        TOKENS_FILE.unlink()

    logger.info("Token deleted")
    return {"status": "deleted"}


# ==================== Main ====================

if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="JWT Token Sharing Server")
    parser.add_argument(
        "--port", "-p",
        type=int,
        default=DEFAULT_PORT,
        help=f"Port to listen on (default: {DEFAULT_PORT})",
    )
    parser.add_argument(
        "--host",
        type=str,
        default="0.0.0.0",
        help="Host to bind to (default: 0.0.0.0)",
    )

    args = parser.parse_args()

    logger.info(f"Starting token server on {args.host}:{args.port}")
    logger.info(f"Tokens will be stored in: {TOKENS_FILE.absolute()}")

    uvicorn.run(
        app,
        host=args.host,
        port=args.port,
        log_level="info",
    )
