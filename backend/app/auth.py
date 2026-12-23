import secrets

from fastapi import HTTPException, Request

from app.config import Settings


def _matches(value: str, expected: str) -> bool:
    return secrets.compare_digest(value.encode(), expected.encode())


def require_auth(request: Request) -> None:
    token = request.app.state.settings.api_token
    if token and not _matches(request.headers.get("Authorization", ""), f"Bearer {token}"):
        raise HTTPException(
            status_code=401,
            detail="Missing or invalid bearer token",
            headers={"WWW-Authenticate": "Bearer"},
        )


def verify_ws_token(token: str | None, settings: Settings) -> bool:
    """Accept either a raw query token or the full Authorization header."""
    expected = settings.api_token
    if not expected:
        return True
    if token is None:
        return False
    return _matches(token, expected) or _matches(token, f"Bearer {expected}")
